"""Uploads waiting to be read or reviewed. Reading runs in a background thread so the page never times out."""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from kelahelper.fsutil import write_private
from kelahelper.reader import ReadResult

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


class ScanJobs:
    def __init__(self, root: Path, run: Callable[[list[Path], tuple[str, str] | None], ReadResult], background: bool = True):
        self.root = Path(root)
        self.run = run
        self.background = background
        self._lock = threading.Lock()
        self.cleanup()

    def _dir(self, job_id: str) -> Path | None:
        return self.root / job_id if ID_RE.match(job_id or "") else None

    def _write(self, d: Path, meta: dict) -> None:
        with self._lock:
            write_private(d / "job.json", json.dumps(meta, ensure_ascii=False).encode("utf-8"))

    def _read(self, d: Path) -> dict | None:
        try:
            with self._lock:
                return json.loads((d / "job.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def start(self, profile_id: str, uploads: list[tuple[str, bytes]], keep: bool,
              form_hint: tuple[str, str] | None = None) -> str:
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
            write_private(p, data)
            files.append(p)
        meta = {"profile_id": profile_id, "keep": keep, "form_hint": list(form_hint) if form_hint else None,
                "status": "reading", "error": "", "created": time.time(), "files": [p.name for p in files], "result": None}
        self._write(d, meta)
        if self.background:
            threading.Thread(target=self._work, args=(d, files, form_hint), daemon=True).start()
        else:
            self._work(d, files, form_hint)
        return job_id

    def _work(self, d: Path, files: list[Path], hint) -> None:
        try:
            result, status, error = self.run(files, hint).to_dict(), "done", ""
        except Exception:  # the reason may hold paths or personal data: show a plain message
            result, status, error = None, "failed", "Could not read the file."
        meta = self._read(d)
        if meta is None:  # discarded while reading
            return
        meta.update(status=status, error=error, result=result)
        self._write(d, meta)

    def get(self, job_id: str) -> Job | None:
        d = self._dir(job_id)
        meta = self._read(d) if d else None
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

    def set_profile(self, job_id: str, profile_id: str) -> None:
        d = self._dir(job_id)
        meta = self._read(d) if d else None
        if meta is not None:
            meta["profile_id"] = profile_id
            self._write(d, meta)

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
        for p in self.root.iterdir():
            meta = self._read(p) if ID_RE.match(p.name) else None
            if meta is None or time.time() - meta.get("created", 0) > max_age:
                shutil.rmtree(p, ignore_errors=True)
