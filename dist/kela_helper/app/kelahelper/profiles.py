"""Several named applicant profiles (e.g. me, a child) stored under data/profiles/."""
from __future__ import annotations

import json
import os
import re
import unicodedata
from pathlib import Path

from kelahelper.fsutil import write_private

ID_RE = re.compile(r"^[a-z0-9-]{1,40}$")


def _slug(label: str) -> str:
    t = unicodedata.normalize("NFKD", label.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:30] or "profile"


class ProfileStore:
    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "profiles"
        self.dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)
        self._index_path = self.dir / "index.json"
        old = Path(data_dir) / "profile.json"
        if not self._index_path.exists():
            self._write({"me": "Me"})
            if old.exists():
                old.replace(self.dir / "me.json")
                os.chmod(self.dir / "me.json", 0o600)

    def _read(self) -> dict[str, str]:
        return json.loads(self._index_path.read_text(encoding="utf-8"))

    def _write(self, index: dict[str, str]) -> None:
        write_private(self._index_path, json.dumps(index, ensure_ascii=False, indent=1).encode("utf-8"))

    def list(self) -> list[tuple[str, str]]:
        return list(self._read().items())

    def default_id(self) -> str:
        return next(iter(self._read()))

    def has(self, pid: str) -> bool:
        return bool(ID_RE.match(pid or "")) and pid in self._read()

    def path(self, pid: str) -> Path:
        if not self.has(pid):
            raise KeyError(pid)
        return self.dir / f"{pid}.json"

    def create(self, label: str) -> str:
        label = (label or "").strip()[:60]
        if not label:
            raise ValueError("A profile needs a name.")
        index = self._read()
        base, pid, n = _slug(label), None, 1
        pid = base
        while pid in index:
            n += 1
            pid = f"{base}-{n}"
        index[pid] = label
        self._write(index)
        return pid

    def delete(self, pid: str) -> None:
        index = self._read()
        if pid not in index:
            raise KeyError(pid)
        if len(index) == 1:
            raise ValueError("You cannot delete the last profile.")
        del index[pid]
        self._write(index)
        (self.dir / f"{pid}.json").unlink(missing_ok=True)
