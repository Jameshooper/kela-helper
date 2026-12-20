"""Older applications read from uploads, stored per person in a private sqlite database."""
from __future__ import annotations

import os
import shutil
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from kelahelper.fsutil import write_private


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


SCHEMA = """
CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY, profile_id TEXT NOT NULL, form_code TEXT NOT NULL, form_version TEXT NOT NULL,
    language TEXT NOT NULL, form_date TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS application_fields (
    application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    position INTEGER NOT NULL, name TEXT NOT NULL, label TEXT NOT NULL, kind TEXT NOT NULL,
    page INTEGER NOT NULL, value TEXT NOT NULL, unsure INTEGER NOT NULL,
    PRIMARY KEY (application_id, position));
"""


class ApplicationStore:
    def __init__(self, db_path: Path, originals_dir: Path):
        self._path = Path(db_path)
        self._originals = Path(originals_dir)
        if not self._path.exists():
            write_private(self._path, b"")
        with closing(self._db()) as db, db:
            db.executescript(SCHEMA)

    def _db(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._path)
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def _dir(self, app_id: int) -> Path:
        return self._originals / str(int(app_id))

    def add(self, profile_id: str, form_code: str, form_version: str, language: str, form_date: str,
            fields: list[Field], created_at: str, originals: list[Path] | None = None) -> int:
        with closing(self._db()) as db, db:
            cur = db.execute(
                "INSERT INTO applications (profile_id, form_code, form_version, language, form_date, created_at)"
                " VALUES (?,?,?,?,?,?)", (profile_id, form_code, form_version, language, form_date, created_at))
            app_id = cur.lastrowid
            db.executemany(
                "INSERT INTO application_fields VALUES (?,?,?,?,?,?,?,?)",
                [(app_id, i, f.name, f.label, f.kind, f.page, f.value, int(f.unsure)) for i, f in enumerate(fields)])
        if originals:
            self._originals.mkdir(parents=True, exist_ok=True)
            os.chmod(self._originals, 0o700)
            d = self._dir(app_id)
            d.mkdir(exist_ok=True)
            os.chmod(d, 0o700)
            for n, src in enumerate(originals, 1):
                write_private(d / f"page-{n}{Path(src).suffix.lower()}", Path(src).read_bytes())
        return app_id

    def _load(self, db: sqlite3.Connection, row) -> Application:
        app = Application(*row)
        d = self._dir(app.id)
        app.originals = sorted(p.name for p in d.iterdir()) if d.is_dir() else []
        app.fields = [Field(n, l, k, p, v, bool(u)) for n, l, k, p, v, u in db.execute(
            "SELECT name, label, kind, page, value, unsure FROM application_fields"
            " WHERE application_id=? ORDER BY position", (app.id,))]
        return app

    COLS = "id, profile_id, form_code, form_version, language, form_date, created_at"

    def get(self, app_id: int) -> Application | None:
        with closing(self._db()) as db:
            row = db.execute(f"SELECT {self.COLS} FROM applications WHERE id=?", (app_id,)).fetchone()
            return self._load(db, row) if row else None

    def list_for(self, profile_id: str) -> list[Application]:
        with closing(self._db()) as db:
            rows = db.execute(f"SELECT {self.COLS} FROM applications WHERE profile_id=?"
                              " ORDER BY form_date DESC, created_at DESC, id DESC", (profile_id,)).fetchall()
            return [self._load(db, r) for r in rows]

    def latest_for(self, profile_id: str, form_code: str) -> Application | None:
        return next((a for a in self.list_for(profile_id) if a.form_code == form_code), None)

    def update(self, app_id: int, *, profile_id: str, form_code: str, form_date: str, values: list[str]) -> None:
        with closing(self._db()) as db, db:
            db.execute("UPDATE applications SET profile_id=?, form_code=?, form_date=? WHERE id=?",
                       (profile_id, form_code, form_date, app_id))
            old = dict(db.execute("SELECT position, value FROM application_fields WHERE application_id=?", (app_id,)))
            for pos, value in enumerate(values):
                if pos in old and old[pos] != value:
                    db.execute("UPDATE application_fields SET value=?, unsure=0 WHERE application_id=? AND position=?",
                               (value, app_id, pos))
                elif pos in old:
                    db.execute("UPDATE application_fields SET unsure=0 WHERE application_id=? AND position=?",
                               (app_id, pos))

    def delete(self, app_id: int) -> None:
        with closing(self._db()) as db, db:
            db.execute("DELETE FROM applications WHERE id=?", (app_id,))
        shutil.rmtree(self._dir(app_id), ignore_errors=True)

    def delete_for_profile(self, profile_id: str) -> None:
        for app in self.list_for(profile_id):
            self.delete(app.id)

    def original_path(self, app_id: int, name: str) -> Path | None:
        app = self.get(app_id)
        if not app or name not in app.originals:
            return None
        return self._dir(app_id) / name
