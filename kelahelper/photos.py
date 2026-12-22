"""Photos of a paper form, taken one after another, waiting to be read.

Each person has at most one set. It is kept, sealed, on this machine, so it can be started on a phone and
finished on a computer. Both the photo as taken and the cleaned page are kept until the set is read.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from kelahelper.fsutil import write_private
from kelahelper.scanner import clean
from kelahelper.vault import Locked, Sealer

MAX_PAGES = 12
MAX_AGE = 7 * 86400
ACTIONS = ("turn", "crop", "earlier", "remove")


class Photos:
    def __init__(self, root: Path, sealer: Callable[[], Sealer]):
        self.root = Path(root)
        self.sealer = sealer
        self._lock = threading.RLock()  # one change at a time; it also keeps one big picture in memory at a time

    # --- files: <set>/set.json, <set>/<page>.photo (as taken) and <set>/<page>.jpg (cleaned)

    def _write(self, path: Path, data: bytes) -> None:
        write_private(path, self.sealer().seal(data, f"photos/{path.parent.name}/{path.name}"))

    def _open(self, path: Path) -> bytes:
        return self.sealer().open(path.read_bytes(), f"photos/{path.parent.name}/{path.name}")

    def _sets(self) -> list[tuple[Path, dict]]:
        """Every set, after clearing the ones that are too old or cannot be opened."""
        if not self.root.is_dir():
            return []
        self.sealer()  # locked: raise before anything is judged unreadable
        out = []
        for d in self.root.iterdir():
            try:
                meta = json.loads(self._open(d / "set.json"))
            except Locked:
                raise
            except (OSError, ValueError):
                meta = None
            if meta is None or time.time() - meta["changed"] > MAX_AGE:
                shutil.rmtree(d, ignore_errors=True)
            else:
                out.append((d, meta))
        return out

    def _find(self, person: str) -> tuple[Path | None, dict]:
        return next(((d, m) for d, m in self._sets() if m["profile_id"] == person), (None, {"profile_id": person, "pages": []}))

    def _save(self, d: Path, meta: dict) -> None:
        if not meta["pages"]:
            shutil.rmtree(d, ignore_errors=True)
            return
        meta["changed"] = time.time()
        self._write(d / "set.json", json.dumps(meta).encode("utf-8"))

    # --- what the pages use

    def pages(self, person: str) -> list[dict]:
        """In order: id, turn (quarter turns), crop, found (were the paper's edges found)."""
        with self._lock:
            return self._find(person)[1]["pages"]

    def add(self, person: str, photo: bytes) -> int:
        """Clean and keep one photo; returns how many pages there are now. ValueError says what is wrong with it."""
        with self._lock:
            d, meta = self._find(person)
            if len(meta["pages"]) >= MAX_PAGES:
                raise ValueError(f"There can be at most {MAX_PAGES} pages. Read these first, or remove one.")
            cleaned, found = clean(photo)
            if d is None:
                d = self.root / uuid.uuid4().hex
                d.mkdir(parents=True)
                os.chmod(self.root, 0o700)
                os.chmod(d, 0o700)
            page = {"id": uuid.uuid4().hex, "turn": 0, "crop": True, "found": found}
            self._write(d / f"{page['id']}.photo", photo)
            self._write(d / f"{page['id']}.jpg", cleaned)
            meta["pages"].append(page)
            self._save(d, meta)
            return len(meta["pages"])

    def picture(self, person: str, page_id: str) -> bytes | None:
        with self._lock:
            d, meta = self._find(person)
            return self._open(d / f"{page_id}.jpg") if any(p["id"] == page_id for p in meta["pages"]) else None

    def change(self, person: str, page_id: str, action: str) -> bool:
        with self._lock:
            d, meta = self._find(person)
            pages = meta["pages"]
            i = next((n for n, p in enumerate(pages) if p["id"] == page_id), None)
            if i is None or action not in ACTIONS:
                return False
            page = pages[i]
            if action == "remove":
                pages.pop(i)
                for suffix in (".photo", ".jpg"):
                    (d / f"{page_id}{suffix}").unlink(missing_ok=True)
            elif action == "earlier":
                pages.insert(max(0, i - 1), pages.pop(i))
            else:
                if action == "turn":
                    page["turn"] = (page["turn"] + 1) % 4
                else:
                    page["crop"] = not page["crop"]
                cleaned, _ = clean(self._open(d / f"{page_id}.photo"), crop=page["crop"], turn=page["turn"])
                self._write(d / f"{page_id}.jpg", cleaned)
            self._save(d, meta)
            return True

    def cleaned(self, person: str) -> list[bytes]:
        with self._lock:
            d, meta = self._find(person)
            return [self._open(d / f"{p['id']}.jpg") for p in meta["pages"]]

    def discard(self, person: str) -> None:
        with self._lock:
            d, _ = self._find(person)
            if d:
                shutil.rmtree(d, ignore_errors=True)
