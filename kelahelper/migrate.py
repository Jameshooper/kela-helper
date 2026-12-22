"""Bring saved data up to date on every unlock. Safe to run again and again: what is already done
is skipped, each database is converted in one transaction, and a run cut short is finished by
the next one.

- 0.2 left data in plaintext: seal it.
- 0.3 sealed it as KH1 with one fixed associated data: reseal it as KH2, bound to its place.
- 0.2 named profiles after the person: give them opaque ids.
- Databases that held plaintext are vacuumed with secure_delete on, so no old page survives.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from kelahelper.applications import Application, ApplicationStore, Field
from kelahelper.fsutil import write_private
from kelahelper.profiles import ProfileStore
from kelahelper.tracker import Tracker
from kelahelper.vault import Sealer, is_legacy, is_sealed

FOLDERS = ("profiles", "originals", "jobs", "filled", "photos")
TABLES = {"applications.db": "records", "tracker.db": "entries"}


def context_for(data_dir: Path, path: Path) -> str:
    """Where a sealed file lives, as vault.Sealer binds it: its path under the data folder."""
    return path.relative_to(data_dir).as_posix()


def _files(data_dir: Path):
    for name in FOLDERS:
        root = Path(data_dir) / name
        if root.is_dir():
            yield from (p for p in root.rglob("*") if p.is_file() and not p.name.startswith("."))


def _connect(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.execute("PRAGMA secure_delete=ON")
    db.execute("PRAGMA journal_mode=MEMORY")  # no rollback journal with old pages on /data
    return db


def _tables(db_path: Path) -> set[str]:
    if not db_path.exists() or db_path.stat().st_size == 0:
        return set()
    with closing(sqlite3.connect(db_path)) as db:
        return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _has_rows(db_path: Path, table: str) -> bool:
    if table not in TABLES.values():
        raise ValueError(table)
    if table not in _tables(db_path):
        return False
    with closing(sqlite3.connect(db_path)) as db:
        return db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is not None  # noqa: S608  # nosec B608 - fixed table names


def sealed_data_exists(data_dir: Path) -> bool:
    data_dir = Path(data_dir)
    if any(is_sealed(p.read_bytes()[:3]) for p in _files(data_dir)):
        return True
    return any(_has_rows(data_dir / db, table) for db, table in TABLES.items())


def _seal_files(data_dir: Path, sealer: Sealer) -> int:
    n = 0
    for p in _files(data_dir):
        raw = p.read_bytes()
        ctx = context_for(data_dir, p)
        if not is_sealed(raw):
            write_private(p, sealer.seal(raw, ctx))
        elif is_legacy(raw):
            write_private(p, sealer.seal(sealer.open(raw, ctx, legacy=True), ctx))
        else:
            continue
        n += 1
    return n


def _reseal_rows(db_path: Path, table: str, sealer: Sealer) -> int:
    """KH1 rows (0.3) become KH2 rows bound to their id."""
    if table not in TABLES.values() or table not in _tables(db_path):
        return 0
    n = 0
    with closing(_connect(db_path)) as db:
        with db:
            for rid, blob in db.execute(f"SELECT id, blob FROM {table}").fetchall():  # noqa: S608  # nosec B608 - fixed table names
                if blob and is_legacy(blob):
                    plain = sealer.open(blob, "", legacy=True)
                    db.execute(f"UPDATE {table} SET blob=? WHERE id=?", (sealer.seal(plain, f"{table}/{rid}"), rid))  # noqa: S608  # nosec B608
                    n += 1
    return n


def _vacuum_if_dirty(db_path: Path) -> None:
    """VACUUM a database with free pages (they may hold old plaintext), with secure_delete on."""
    if not db_path.exists() or db_path.stat().st_size == 0:
        return
    with closing(_connect(db_path)) as db:
        if db.execute("PRAGMA freelist_count").fetchone()[0]:
            db.execute("VACUUM")


def _applications(data_dir: Path, sealer: Sealer) -> int:
    path = data_dir / "applications.db"
    if "applications" not in _tables(path):
        return 0
    store = ApplicationStore(path, data_dir / "originals", lambda: sealer)  # makes the records table
    with closing(_connect(path)) as db:
        with db:
            heads = db.execute("SELECT id, profile_id, form_code, form_version, language, form_date, created_at"
                               " FROM applications").fetchall()
            for head in heads:
                app = Application(*head)
                app.fields = [Field(n, l, k, p, v, bool(u)) for n, l, k, p, v, u in db.execute(  # noqa: E741
                    "SELECT name, label, kind, page, value, unsure FROM application_fields"
                    " WHERE application_id=? ORDER BY position", (app.id,))]
                db.execute("INSERT INTO records (id, blob) VALUES (?, ?)", (app.id, store.blob_for(app)))
            db.execute("DROP TABLE application_fields")
            db.execute("DROP TABLE applications")
    return len(heads)


def _tracker(data_dir: Path, sealer: Sealer) -> int:
    path = data_dir / "tracker.db"
    if "submissions" not in _tables(path):
        return 0
    tracker = Tracker(path, lambda: sealer)  # makes the entries table
    with closing(_connect(path)) as db:
        with db:
            rows = db.execute("SELECT id, benefit_id, submitted_on, deadline FROM submissions").fetchall()
            for rid, benefit, submitted, deadline in rows:
                db.execute("INSERT INTO entries (id, blob) VALUES (?, ?)",
                           (rid, tracker.blob_for(benefit, submitted, deadline, rid)))
            db.execute("DROP TABLE submissions")
    return len(rows)


def encrypt_existing(data_dir: Path, sealer: Sealer) -> int:
    """Seal every plaintext file and row and reseal 0.3's; returns how many items changed."""
    data_dir = Path(data_dir)
    n = 0
    legacy = data_dir / "profile.json"
    me = data_dir / "profiles" / "me.json"
    if legacy.exists():
        if not me.exists():
            me.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(me.parent, 0o700)
            write_private(me, sealer.seal(legacy.read_bytes(), "profiles/me.json"))
        legacy.unlink()  # also when an earlier run stopped right after sealing me.json
        n += 1
    n += _seal_files(data_dir, sealer)
    n += _applications(data_dir, sealer)
    n += _tracker(data_dir, sealer)
    for db, table in TABLES.items():
        n += _reseal_rows(data_dir / db, table, sealer)
        _vacuum_if_dirty(data_dir / db)  # also finishes a run cut short after its DROP TABLE
    n += _opaque_profile_ids(data_dir, sealer)
    return n


OPAQUE_RE = re.compile(r"^[0-9a-f]{12}$")


def _opaque_profile_ids(data_dir: Path, sealer: Sealer) -> int:
    """0.2 named profiles after the person (anna-virtanen.json). Give them ids that say nothing.
    The new id is derived from the old one with the data key, so a run cut short is simply redone."""
    profiles = ProfileStore(data_dir, lambda: sealer)
    index = profiles._read()
    renames = {old: sealer.opaque_id(old) for old in index if old != "me" and not OPAQUE_RE.match(old)}
    if not renames:
        return 0
    store = ApplicationStore(data_dir / "applications.db", data_dir / "originals", lambda: sealer)
    for app in store._all():  # 1. what points at the profile
        if app.profile_id in renames:
            app.profile_id = renames[app.profile_id]
            store.replace(app)
    for meta_path in (data_dir / "jobs").glob("*/job.json"):
        ctx = context_for(data_dir, meta_path)
        try:
            meta = json.loads(sealer.open(meta_path.read_bytes(), ctx))
        except ValueError:
            continue
        if meta.get("profile_id") in renames:
            meta["profile_id"] = renames[meta["profile_id"]]
            write_private(meta_path, sealer.seal(json.dumps(meta, ensure_ascii=False).encode("utf-8"), ctx))
    for old, new in renames.items():  # 2. the profile file, resealed for its new name
        src, dst = profiles.dir / f"{old}.json", profiles.dir / f"{new}.json"
        if src.exists():
            plain = sealer.open(src.read_bytes(), f"profiles/{old}.json")
            write_private(dst, sealer.seal(plain, f"profiles/{new}.json"))
            src.unlink()
    profiles._write({renames.get(pid, pid): label for pid, label in index.items()})  # 3. the index, last
    return len(renames)
