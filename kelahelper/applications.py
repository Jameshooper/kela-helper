"""Older applications read from uploads, stored per person in a private sqlite database."""
from __future__ import annotations

import functools
import json
import os
import shutil
import sqlite3
import threading
from contextlib import closing
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from kelahelper.fsutil import write_private
from kelahelper.vault import Sealer


@dataclass
class Field:
    name: str
    label: str
    kind: str  # "text" | "check"
    page: int
    value: str  # check: "on" or ""
    unsure: bool = False


@dataclass
class Application:
    id: int
    profile_id: str
    form_code: str
    form_version: str
    language: str
    form_date: str  # ISO "YYYY-MM-DD" or ""
    created_at: str
    originals: list[str] = field(default_factory=list)
    fields: list[Field] = field(default_factory=list)
    status: str = ""  # "draft", "sent", or "" for one read from an upload (or saved before 0.5)
    pdf: str = ""  # the filled PDF made from the answers as they are now (kept for a day), or ""


STATUSES = ("draft", "sent")
SCHEMA = "CREATE TABLE IF NOT EXISTS records (id INTEGER PRIMARY KEY AUTOINCREMENT, blob BLOB NOT NULL)"
HEAD = ("profile_id", "form_code", "form_version", "language", "form_date", "created_at")


def _one_at_a_time(change):
    @functools.wraps(change)
    def locked(self, *args, **kwargs):
        with self._changing:
            return change(self, *args, **kwargs)
    return locked


class ApplicationStore:
    """Each application is one row: its id and a sealed JSON blob holding everything else."""

    def __init__(self, db_path: Path, originals_dir: Path, sealer: Callable[[], Sealer]):
        self._path = Path(db_path)
        self._originals = Path(originals_dir)
        self.sealer = sealer
        self._changing = threading.RLock()  # one change at a time: each reads the whole row and writes it back
        if not self._path.exists():
            write_private(self._path, b"")
        with closing(self._db()) as db, db:
            db.execute(SCHEMA)

    def _db(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._path)
        db.execute("PRAGMA secure_delete=ON")
        return db

    def _dir(self, app_id: int) -> Path:
        return self._originals / str(int(app_id))

    def blob_for(self, app: Application, app_id: int | None = None) -> bytes:
        data = {k: getattr(app, k) for k in HEAD}
        data.update(status=app.status, pdf=app.pdf, fields=[asdict(f) for f in app.fields])
        return self.sealer().seal(json.dumps(data, ensure_ascii=False).encode("utf-8"),
                                  f"records/{int(app.id if app_id is None else app_id)}")

    def _unblob(self, app_id: int, blob: bytes) -> Application:
        data = json.loads(self.sealer().open(blob, f"records/{int(app_id)}"))
        app = Application(app_id, *(data[k] for k in HEAD))
        app.fields = [Field(**f) for f in data["fields"]]
        app.status, app.pdf = data.get("status", ""), data.get("pdf", "")
        d = self._dir(app_id)
        app.originals = sorted(p.name for p in d.iterdir()) if d.is_dir() else []
        return app

    def add(self, profile_id: str, form_code: str, form_version: str, language: str, form_date: str,
            fields: list[Field], created_at: str, originals: list[Path] | None = None,
            status: str = "", pdf: str = "") -> int:
        """`originals` are (context, sealed file) pairs from a pending upload; they are resealed for their new place."""
        app = Application(0, profile_id, form_code, form_version, language, form_date, created_at, fields=list(fields),
                          status=status, pdf=pdf)
        with closing(self._db()) as db, db:
            app_id = db.execute("INSERT INTO records (blob) VALUES (?)", (b"",)).lastrowid
            app.id = app_id
            db.execute("UPDATE records SET blob=? WHERE id=?", (self.blob_for(app), app_id))
        if originals:
            self._originals.mkdir(parents=True, exist_ok=True)
            os.chmod(self._originals, 0o700)
            d = self._dir(app_id)
            d.mkdir(exist_ok=True)
            os.chmod(d, 0o700)
            for n, (ctx, src) in enumerate(originals, 1):
                name = f"page-{n}{Path(src).suffix.lower()}"
                plain = self.sealer().open(Path(src).read_bytes(), ctx)
                write_private(d / name, self.sealer().seal(plain, f"originals/{int(app_id)}/{name}"))
        return app_id

    def get(self, app_id: int) -> Application | None:
        with closing(self._db()) as db:
            row = db.execute("SELECT id, blob FROM records WHERE id=?", (app_id,)).fetchone()
        return self._unblob(*row) if row else None

    def _all(self) -> list[Application]:
        with closing(self._db()) as db:
            rows = db.execute("SELECT id, blob FROM records").fetchall()
        return [self._unblob(*r) for r in rows]

    def list_for(self, profile_id: str) -> list[Application]:
        apps = [a for a in self._all() if a.profile_id == profile_id]
        return sorted(apps, key=lambda a: (a.form_date, a.created_at, a.id), reverse=True)

    def latest_for(self, profile_id: str, form_code: str) -> Application | None:
        return next((a for a in self.list_for(profile_id) if a.form_code == form_code), None)

    @_one_at_a_time
    def update(self, app_id: int, *, profile_id: str, form_code: str, form_date: str, values: list[str]) -> None:
        app = self.get(app_id)
        if app is None:
            return
        before = self._content(app)
        app.profile_id, app.form_code, app.form_date = profile_id, form_code, form_date
        for f, value in zip(app.fields, values, strict=False):
            f.value, f.unsure = value, False
        if self._content(app) != before:
            app.pdf = ""  # that PDF no longer says what is saved
        self.replace(app)

    @_one_at_a_time
    def set_answers(self, app_id: int, answers: dict[int, str]) -> None:
        """Save some answers by position; the others, and their "check this" marks, stay as they are."""
        app = self.get(app_id)
        if app is None:
            raise KeyError(app_id)
        before = self._content(app)
        for i, value in answers.items():
            app.fields[i].value, app.fields[i].unsure = value, False
        if self._content(app) != before:
            app.pdf = ""  # that PDF no longer says what is saved
        self.replace(app)

    @staticmethod
    def _content(app: Application) -> tuple:
        return app.form_code, [f.value for f in app.fields]

    @_one_at_a_time
    def set_status(self, app_id: int, status: str) -> None:
        if status not in STATUSES:
            raise ValueError(status)
        app = self.get(app_id)
        if app is None:
            raise KeyError(app_id)
        app.status = status
        self.replace(app)

    @_one_at_a_time
    def set_pdf(self, app_id: int, name: str) -> None:
        app = self.get(app_id)
        if app is not None:
            app.pdf = name
            self.replace(app)

    def replace(self, app: Application) -> None:
        """Write back a whole application."""
        with closing(self._db()) as db, db:
            db.execute("UPDATE records SET blob=? WHERE id=?", (self.blob_for(app), app.id))

    def delete(self, app_id: int) -> None:
        with closing(self._db()) as db, db:
            db.execute("DELETE FROM records WHERE id=?", (app_id,))
        shutil.rmtree(self._dir(app_id), ignore_errors=True)

    def delete_for_profile(self, profile_id: str) -> None:
        for app in self.list_for(profile_id):
            self.delete(app.id)

    def original_bytes(self, app_id: int, name: str) -> bytes | None:
        app = self.get(app_id)
        if not app or name not in app.originals:
            return None
        return self.sealer().open((self._dir(app_id) / name).read_bytes(), f"originals/{int(app_id)}/{name}")
