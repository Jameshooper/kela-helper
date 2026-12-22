"""Uploads waiting to be read or reviewed. Reading runs in a background thread so the page never times out."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from kelahelper.fsutil import write_private
from kelahelper.reader import ReadResult, TooLarge
from kelahelper.vault import Locked, Sealer, ram_tmpdir

LOG = logging.getLogger(__name__)
ID_RE = re.compile(r"^[0-9a-f]{32}$")
STUCK_AFTER = 600  # a read still "reading" after 10 minutes died with the worker (restart, crash)
EXT = {b"%PDF": ".pdf", b"\x89PNG": ".png", b"\xff\xd8": ".jpg"}


def ext_for(data: bytes) -> str | None:
    return next((e for magic, e in EXT.items() if data.startswith(magic)), None)


@dataclass
class Job:
    id: str
    profile_id: str
    keep: bool
    form_hint: tuple[str, str] | None
    status: str  # "reading" | "done" | "failed"
    error: str
    created: float
    files: list[Path] = field(default_factory=list)
    result: ReadResult | None = None

    def pictures(self) -> list[Path]:
        """The uploaded pages that are pictures, in order."""
        return [p for p in self.files if p.suffix in (".jpg", ".png")]

    def sealed_files(self) -> list[tuple[str, Path]]:
        """(context, path) of each sealed upload, for ApplicationStore.add."""
        return [(f"jobs/{self.id}/{p.name}", p) for p in self.files]


_READER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="kela-read")  # one read at a time, bounded


class ScanJobs:
    """Pending uploads, sealed on disk. A read decrypts them into a RAM temp folder for as long as it runs.

    Reads run one at a time on a single background thread, so several uploads queue up instead
    of each starting its own thread and its own copy of the pictures in memory."""

    def __init__(self, root: Path, run: Callable[[list[Path], tuple[str, str] | None], ReadResult],
                 sealer: Callable[[], Sealer], background: bool = True):
        self.root = Path(root)
        self.run = run
        self.sealer = sealer
        self.background = background
        self._lock = threading.Lock()
        self.cleanup()

    def _dir(self, job_id: str) -> Path | None:
        return self.root / job_id if ID_RE.match(job_id or "") else None

    def _write(self, d: Path, meta: dict, sealer: Sealer) -> None:
        data = sealer.seal(json.dumps(meta, ensure_ascii=False).encode("utf-8"), f"jobs/{d.name}/job.json")
        with self._lock:
            write_private(d / "job.json", data)

    def _read(self, d: Path, sealer: Sealer) -> dict | None:
        try:
            with self._lock:
                raw = (d / "job.json").read_bytes()
            return json.loads(sealer.open(raw, f"jobs/{d.name}/job.json"))
        except (OSError, ValueError):
            return None

    def start(self, profile_id: str, uploads: list[tuple[str, bytes]], keep: bool,
              form_hint: tuple[str, str] | None = None) -> str:
        sealer = self.sealer()
        self.cleanup()
        for old in self._all():
            if old.profile_id == profile_id:
                self.discard(old.id)
        job_id = uuid.uuid4().hex
        self.root.mkdir(parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        d = self.root / job_id
        d.mkdir()
        os.chmod(d, 0o700)
        files = []
        for n, (_, data) in enumerate(uploads, 1):
            p = d / f"in-{n}{ext_for(data) or '.bin'}"
            write_private(p, sealer.seal(data, f"jobs/{job_id}/{p.name}"))
            files.append(p)
        meta = {"profile_id": profile_id, "keep": keep, "form_hint": list(form_hint) if form_hint else None,
                "status": "reading", "error": "", "created": time.time(), "files": [p.name for p in files], "result": None}
        self._write(d, meta, sealer)
        if self.background:
            _READER.submit(self._work, d, files, form_hint, sealer)
        else:
            self._work(d, files, form_hint, sealer)
        return job_id

    def _work(self, d: Path, files: list[Path], hint, sealer: Sealer) -> None:
        """Runs with the sealer captured at start, so an idle lock meanwhile does not stop it."""
        try:
            with ram_tmpdir() as tmp:
                plain = []
                for f in files:
                    p = Path(tmp) / f.name
                    p.write_bytes(sealer.open(f.read_bytes(), f"jobs/{d.name}/{f.name}"))
                    plain.append(p)
                result, status, error = self.run(plain, hint).to_dict(), "done", ""
        except TooLarge as exc:
            result, status, error = None, "failed", str(exc)
        except Exception as exc:  # noqa: BLE001 - the reason may hold paths or personal data: log only its type
            LOG.warning("reading an upload failed: %s", type(exc).__name__)
            result, status, error = None, "failed", "Could not read the file."
        meta = self._read(d, sealer)
        if meta is None:  # discarded while reading
            return
        meta.update(status=status, error=error, result=result)
        self._write(d, meta, sealer)

    def get(self, job_id: str) -> Job | None:
        d = self._dir(job_id)
        meta = self._read(d, self.sealer()) if d else None
        if meta is None:
            return None
        if meta["status"] == "reading" and time.time() - meta["created"] > STUCK_AFTER:
            meta.update(status="failed", error="Reading stopped before it finished. Please upload the file again.")
        return Job(job_id, meta["profile_id"], meta["keep"], tuple(meta["form_hint"]) if meta["form_hint"] else None,
                   meta["status"], meta["error"], meta["created"], [d / f for f in meta["files"]],
                   ReadResult.from_dict(meta["result"]) if meta["result"] else None)

    def _all(self) -> list[Job]:
        if not self.root.is_dir():
            return []
        return [j for j in (self.get(p.name) for p in self.root.iterdir()) if j]

    def picture(self, job: Job, number: int) -> bytes | None:
        """Picture `number` (from 1) of an upload."""
        pages = job.pictures()
        if not 1 <= number <= len(pages):
            return None
        p = pages[number - 1]
        return self.sealer().open(p.read_bytes(), f"jobs/{job.id}/{p.name}")

    def waiting(self, profile_id: str) -> list[Job]:
        """This person's uploads that are still being read or not yet checked, oldest first."""
        self.cleanup()
        return sorted((j for j in self._all() if j.profile_id == profile_id), key=lambda j: j.created)

    def discard_for_profile(self, profile_id: str) -> None:
        for job in self._all():
            if job.profile_id == profile_id:
                self.discard(job.id)

    def discard(self, job_id: str) -> None:
        d = self._dir(job_id)
        if d:
            shutil.rmtree(d, ignore_errors=True)

    def cleanup(self, max_age: float = 86400) -> None:
        if not self.root.is_dir():
            return
        try:
            sealer = self.sealer()
        except Locked:
            sealer = None  # locked (e.g. at start-up): judge age by the folder's time only
        for p in self.root.iterdir():
            if sealer is None:
                if time.time() - p.stat().st_mtime > max_age:
                    shutil.rmtree(p, ignore_errors=True)
                continue
            meta = self._read(p, sealer) if ID_RE.match(p.name) else None
            if meta is None or time.time() - meta.get("created", 0) > max_age:
                shutil.rmtree(p, ignore_errors=True)
