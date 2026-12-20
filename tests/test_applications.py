import stat
from pathlib import Path

from kelahelper.applications import ApplicationStore, Field
from kelahelper.vault import Sealer

SEALER = Sealer(bytes(32))


def store(tmp_path):
    return ApplicationStore(tmp_path / "applications.db", tmp_path / "originals", lambda: SEALER)


def sealed_photo(tmp_path):
    photo = tmp_path / "in-1.jpg"
    photo.write_bytes(SEALER.seal(b"\xff\xd8photo", "jobs/j1/in-1.jpg"))
    return [("jobs/j1/in-1.jpg", photo)]


def fields():
    return [
        Field("TX 1", "Henkilötunnus", "text", 1, "131052-308T"),
        Field("TX 2", "Puhelin", "text", 1, "", True),
        Field("CB 1", "Haen ensimmäistä kertaa", "check", 2, "on"),
    ]


def add(s, pid="me", code="SV4", date="2026-03-03", created="2026-12-19T10:00:00", originals=None):
    return s.add(pid, code, "02.23", "fi", date, fields(), created, originals=originals)


def test_add_and_get_roundtrip(tmp_path):
    s = store(tmp_path)
    a = s.get(add(s))
    assert (a.profile_id, a.form_code, a.form_version, a.language, a.form_date) == ("me", "SV4", "02.23", "fi", "2026-03-03")
    assert a.fields == fields()
    assert a.originals == []


def test_list_for_only_that_person_newest_first(tmp_path):
    s = store(tmp_path)
    old = add(s, date="2025-01-01")
    new = add(s, date="2026-05-01")
    add(s, pid="anna")
    assert [a.id for a in s.list_for("me")] == [new, old]


def test_update_changes_values_code_date_and_person(tmp_path):
    s = store(tmp_path)
    i = add(s)
    s.update(i, profile_id="anna", form_code="SV5", form_date="2026-04-04", values=["131052-308T", "0401234567", ""])
    a = s.get(i)
    assert (a.profile_id, a.form_code, a.form_date) == ("anna", "SV5", "2026-04-04")
    assert [f.value for f in a.fields] == ["131052-308T", "0401234567", ""]
    assert a.fields[1].unsure is False  # edited by the person, no longer a guess


def test_delete_removes_row_fields_and_originals(tmp_path):
    s = store(tmp_path)
    photo = sealed_photo(tmp_path)
    i = add(s, originals=photo)
    assert (tmp_path / "originals" / str(i)).is_dir()
    s.delete(i)
    assert s.get(i) is None
    assert not (tmp_path / "originals" / str(i)).exists()


def test_delete_for_profile(tmp_path):
    s = store(tmp_path)
    add(s)
    keep = add(s, pid="anna")
    s.delete_for_profile("me")
    assert s.list_for("me") == [] and s.get(keep) is not None


def test_latest_for_picks_newest_of_that_code(tmp_path):
    s = store(tmp_path)
    add(s, date="2025-01-01")
    new = add(s, date="2026-01-01")
    add(s, code="SV5", date="2026-12-01")
    assert s.latest_for("me", "SV4").id == new
    assert s.latest_for("anna", "SV4") is None


def test_original_bytes_rejects_unknown_names(tmp_path):
    s = store(tmp_path)
    photo = sealed_photo(tmp_path)
    i = add(s, originals=photo)
    name = s.get(i).originals[0]
    assert (tmp_path / "originals" / str(i) / name).read_bytes().startswith(b"KH2")
    assert s.original_bytes(i, name) == b"\xff\xd8photo"
    assert s.original_bytes(i, "../applications.db") is None
    assert s.original_bytes(999, name) is None


def test_db_holds_no_plaintext(tmp_path):
    s = store(tmp_path)
    add(s)
    raw = (tmp_path / "applications.db").read_bytes()
    for secret in (b"131052-308T", b"SV4", b"Henkil", b"2026-03-03", b"02.23"):
        assert secret not in raw


def test_files_are_private(tmp_path):
    s = store(tmp_path)
    photo = sealed_photo(tmp_path)
    i = add(s, originals=photo)
    assert stat.S_IMODE((tmp_path / "applications.db").stat().st_mode) == 0o600
    assert stat.S_IMODE((tmp_path / "originals" / str(i) / s.get(i).originals[0]).stat().st_mode) == 0o600
    assert stat.S_IMODE((tmp_path / "originals" / str(i)).stat().st_mode) == 0o700
