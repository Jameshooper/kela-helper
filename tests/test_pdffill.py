from pathlib import Path

from pypdf import PdfReader

from kelahelper.pdffill import fill_form
from kelahelper.profile import Profile

MAPPING = {"first_name": "first_name", "last_name": "last_name", "email": "email"}


def values(path: Path) -> dict:
    return {k: v.get("/V") for k, v in (PdfReader(path).get_fields() or {}).items()}


def test_fills_mapped_fields(blank_form: Path, tmp_path: Path):
    out = tmp_path / "out.pdf"
    unfilled = fill_form(blank_form, MAPPING, Profile("Matti", "Meikäläinen", email="m@x.fi"), out)
    assert unfilled == []
    v = values(out)
    assert v["first_name"] == "Matti" and v["email"] == "m@x.fi"


def test_empty_profile_value_reported_not_written(blank_form: Path, tmp_path: Path):
    out = tmp_path / "out.pdf"
    unfilled = fill_form(blank_form, MAPPING, Profile(first_name="Matti"), out)
    assert set(unfilled) == {"last_name", "email"}
    assert values(out).get("last_name") in (None, "")


def test_unknown_pdf_field_reported(blank_form: Path, tmp_path: Path):
    out = tmp_path / "out.pdf"
    unfilled = fill_form(blank_form, {"no_such_field": "first_name"}, Profile(first_name="Matti"), out)
    assert unfilled == ["no_such_field"]


def test_nordic_chars_roundtrip(blank_form: Path, tmp_path: Path):
    out = tmp_path / "out.pdf"
    fill_form(blank_form, MAPPING, Profile("Äijä", "Öberg-Åström", email="a@x.fi"), out)
    v = values(out)
    assert v["first_name"] == "Äijä" and v["last_name"] == "Öberg-Åström"


def test_blank_form_is_never_modified(blank_form: Path, tmp_path: Path):
    before = blank_form.read_bytes()
    fill_form(blank_form, MAPPING, Profile("A", "B", email="c@d.fi"), tmp_path / "out.pdf")
    assert blank_form.read_bytes() == before


def test_partial_name_is_reported_unfilled(blank_form: Path, tmp_path: Path):
    unfilled = fill_form(blank_form, {"first_name": "kela_name"}, Profile(last_name="Virtanen"), tmp_path / "o.pdf")
    assert unfilled == ["first_name"]


def test_output_pdf_is_owner_only(blank_form: Path, tmp_path: Path):
    import stat
    out = tmp_path / "o.pdf"
    fill_form(blank_form, MAPPING, Profile("A", "B", email="c@d.fi"), out)
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
