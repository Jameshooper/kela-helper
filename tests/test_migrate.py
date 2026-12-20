"""Pre-0.3 data (plaintext JSON, old sqlite schemas) is sealed on the first unlock."""
import json
import sqlite3
from types import SimpleNamespace

import pytest

from kelahelper.applications import ApplicationStore
from kelahelper.migrate import encrypt_existing, sealed_data_exists
from kelahelper.profiles import ProfileStore
from kelahelper.tracker import Tracker
from kelahelper.vault import Sealer

SEALER = Sealer(bytes(32))
NOT_SEALED = {"pin.json", "secret_key", "keys.json", "mcp_token.sha256"}

OLD_APPS = """
CREATE TABLE applications (
    id INTEGER PRIMARY KEY, profile_id TEXT NOT NULL, form_code TEXT NOT NULL, form_version TEXT NOT NULL,
    language TEXT NOT NULL, form_date TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE application_fields (
    application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    position INTEGER NOT NULL, name TEXT NOT NULL, label TEXT NOT NULL, kind TEXT NOT NULL,
    page INTEGER NOT NULL, value TEXT NOT NULL, unsure INTEGER NOT NULL,
    PRIMARY KEY (application_id, position));
"""


def make_old_data(d):
    """A data folder as Kela helper 0.2 left it."""
    (d / "profiles").mkdir(parents=True)
    (d / "profiles" / "index.json").write_text(json.dumps({"me": "Me", "anna": "Anna Virtanen"}))
    (d / "profiles" / "me.json").write_text(json.dumps({"first_name": "Anna", "iban": "FI2112345600000785"}))
    (d / "originals" / "7").mkdir(parents=True)
    (d / "originals" / "7" / "page-1.jpg").write_bytes(b"\xff\xd8Anna photo")
    (d / "jobs" / ("a" * 32)).mkdir(parents=True)
    (d / "jobs" / ("a" * 32) / "in-1.jpg").write_bytes(b"\xff\xd8Anna upload")
    (d / "jobs" / ("a" * 32) / "job.json").write_text(json.dumps({"profile_id": "me", "note": "Anna"}))
    (d / "filled").mkdir()
    (d / "filled" / "SV4-1.pdf").write_bytes(b"%PDF Anna 010190-123A")
    (d / "forms").mkdir()
    (d / "forms" / "SV4.pdf").write_bytes(b"%PDF blank")
    (d / "pin.json").write_text("{}")
    with sqlite3.connect(d / "applications.db") as db:
        db.executescript(OLD_APPS)
        db.execute("INSERT INTO applications VALUES (7, 'me', 'SV4', '02.23', 'fi', '2026-03-03', '2026-12-19T10:00:00')")
        db.execute("INSERT INTO application_fields VALUES (7, 0, 'TX 1', 'Henkilötunnus', 'text', 1, '010190-123A', 0)")
        db.execute("INSERT INTO application_fields VALUES (7, 1, 'CB 1|1', 'Anna ticks', 'check', 2, 'on', 1)")
    with sqlite3.connect(d / "tracker.db") as db:
        db.execute("CREATE TABLE submissions (id INTEGER PRIMARY KEY AUTOINCREMENT, benefit_id TEXT NOT NULL,"
                   "submitted_on TEXT NOT NULL, deadline TEXT)")
        db.execute("INSERT INTO submissions VALUES (3, 'sv4', '2026-12-01', '2027-01-02')")
    return SimpleNamespace(app_id=7)


@pytest.fixture
def old_data(tmp_path):
    return make_old_data(tmp_path)


def test_migration_seals_everything_and_keeps_data(tmp_path, old_data):
    assert encrypt_existing(tmp_path, SEALER) > 0
    for f in tmp_path.rglob("*"):
        if f.is_file() and f.name not in NOT_SEALED and "forms" not in f.parts:
            raw = f.read_bytes()
            assert b"010190-123A" not in raw and b"Anna" not in raw and b"FI21" not in raw, f
    assert (tmp_path / "forms" / "SV4.pdf").read_bytes() == b"%PDF blank"
    store = ApplicationStore(tmp_path / "applications.db", tmp_path / "originals", lambda: SEALER)
    a = store.get(old_data.app_id)
    assert a.fields[0].value == "010190-123A" and a.fields[1].unsure and a.originals == ["page-1.jpg"]
    assert store.original_bytes(7, "page-1.jpg") == b"\xff\xd8Anna photo"
    profiles = ProfileStore(tmp_path, lambda: SEALER)
    assert profiles.load("me").first_name == "Anna" and "Anna Virtanen" in dict(profiles.list()).values()
    from datetime import date
    assert Tracker(tmp_path / "tracker.db", lambda: SEALER).due_soon(date(2026, 12, 20))[0].benefit_id == "sv4"
    assert SEALER.open((tmp_path / "filled" / "SV4-1.pdf").read_bytes(), "filled/SV4-1.pdf").startswith(b"%PDF")
    assert encrypt_existing(tmp_path, SEALER) == 0


def test_migration_resumes_after_partial_run(tmp_path, old_data):
    me = tmp_path / "profiles" / "me.json"
    me.write_bytes(SEALER.seal(me.read_bytes(), "profiles/me.json"))  # this one was done before the add-on stopped
    encrypt_existing(tmp_path, SEALER)
    assert ProfileStore(tmp_path, lambda: SEALER).load("me").first_name == "Anna"  # not sealed twice
    assert ApplicationStore(tmp_path / "applications.db", tmp_path / "originals", lambda: SEALER).get(7) is not None


def test_legacy_profile_json_moves_to_me(tmp_path):
    (tmp_path / "profile.json").write_text('{"first_name": "Jim"}', encoding="utf-8")
    encrypt_existing(tmp_path, SEALER)
    assert not (tmp_path / "profile.json").exists()
    assert ProfileStore(tmp_path, lambda: SEALER).load("me").first_name == "Jim"


def test_sealed_data_exists(tmp_path, old_data):
    assert not sealed_data_exists(tmp_path)
    encrypt_existing(tmp_path, SEALER)
    assert sealed_data_exists(tmp_path)


def test_fresh_install_has_no_sealed_data(tmp_path):
    assert not sealed_data_exists(tmp_path) and encrypt_existing(tmp_path, SEALER) == 0


def test_legacy_profile_json_removed_even_if_me_exists(tmp_path):
    (tmp_path / "profile.json").write_text('{"first_name": "Jim"}', encoding="utf-8")
    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles" / "me.json").write_bytes(SEALER.seal(b'{"first_name": "Jim"}', "profiles/me.json"))  # stopped before unlink
    encrypt_existing(tmp_path, SEALER)
    assert not (tmp_path / "profile.json").exists()


def test_name_based_profile_ids_become_opaque(tmp_path, old_data):
    (tmp_path / "profiles" / "anna.json").write_text(json.dumps({"first_name": "Anna"}))
    with sqlite3.connect(tmp_path / "applications.db") as db:
        db.execute("INSERT INTO applications VALUES (8, 'anna', 'SV4', '02.23', 'fi', '', 't')")
    (tmp_path / "jobs" / ("a" * 32) / "job.json").write_text(json.dumps({"profile_id": "anna", "created": 1}))
    encrypt_existing(tmp_path, SEALER)
    names = [p.name for p in tmp_path.rglob("*")]
    assert not any("anna" in n.lower() for n in names), names
    profiles = ProfileStore(tmp_path, lambda: SEALER)
    new = next(i for i, label in profiles.list() if label == "Anna Virtanen")
    assert new != "anna" and profiles.load(new).first_name == "Anna" and profiles.load("me").first_name == "Anna"
    store = ApplicationStore(tmp_path / "applications.db", tmp_path / "originals", lambda: SEALER)
    assert store.get(8).profile_id == new and store.get(7).profile_id == "me"
    job = json.loads(SEALER.open((tmp_path / "jobs" / ("a" * 32) / "job.json").read_bytes(), f"jobs/{'a' * 32}/job.json"))
    assert job["profile_id"] == new
    encrypt_existing(tmp_path, SEALER)  # running again changes nothing
    assert next(i for i, label in profiles.list() if label == "Anna Virtanen") == new


def kh1(data: bytes) -> bytes:
    """A blob as Kela helper 0.3 sealed it (no file context)."""
    import os
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(12)
    return b"KH1" + nonce + AESGCM(bytes(32)).encrypt(nonce, data, b"KH1")


def test_0_3_blobs_are_resealed_bound_to_their_file(tmp_path):
    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles" / "index.json").write_bytes(kh1(b'{"me": "Me"}'))
    (tmp_path / "profiles" / "me.json").write_bytes(kh1(b'{"first_name": "Jim"}'))
    t = Tracker(tmp_path / "tracker.db", lambda: SEALER)
    with sqlite3.connect(tmp_path / "tracker.db") as db:
        db.execute("INSERT INTO entries (id, blob) VALUES (1, ?)",
                   (kh1(b'{"benefit_id": "sv4", "submitted_on": "2026-12-01", "deadline": "2027-06-01"}'),))
    assert encrypt_existing(tmp_path, SEALER) > 0
    for f in (tmp_path / "profiles").iterdir():
        assert f.read_bytes().startswith(b"KH2")
    assert ProfileStore(tmp_path, lambda: SEALER).load("me").first_name == "Jim"
    assert t.all()[0].benefit_id == "sv4"
    assert encrypt_existing(tmp_path, SEALER) == 0


def test_interrupted_migration_still_vacuums_old_plaintext(tmp_path, old_data):
    from unittest.mock import patch
    import kelahelper.migrate as m
    with patch.object(m, "_vacuum_if_dirty", side_effect=OSError("stopped")):
        with pytest.raises(OSError):
            encrypt_existing(tmp_path, SEALER)
    encrypt_existing(tmp_path, SEALER)  # the next unlock finishes the job
    for name in ("applications.db", "tracker.db"):
        raw = (tmp_path / name).read_bytes()
        assert b"010190-123A" not in raw and b"Henkil" not in raw and b"2027-01-02" not in raw, name
