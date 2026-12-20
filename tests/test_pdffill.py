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


def _annots(path):
    out = {}
    for a in PdfReader(path).pages[0]["/Annots"]:
        a = a.get_object()
        out[a.get("/T")] = a
    return out


def test_fill_form_sets_extra_text_and_ticks_checkbox(tmp_path: Path):
    from formfixtures import blank_pdf
    blank = blank_pdf(tmp_path / "b.pdf")
    out = tmp_path / "o.pdf"
    fill_form(blank, {}, Profile(), out, extra={"TX 103": "3.3.2026", "CB 101": "/Yes", "NOPE": "x"})
    v = values(out)
    assert v["TX 103"] == "3.3.2026" and v["CB 101"] == "/Yes"
    a = _annots(out)
    assert a["CB 101"]["/AS"] == "/Yes" and a["CB 102"].get("/AS", "/Off") == "/Off"


def test_fill_form_ticks_one_box_of_a_kela_group(tmp_path: Path):
    """Kela puts several boxes under one field; only the box whose 'on' name matches is ticked."""
    from pypdf import PdfWriter
    from pypdf.generic import ArrayObject, DictionaryObject, NameObject, TextStringObject
    from formfixtures import blank_pdf
    w = PdfWriter(clone_from=PdfReader(str(blank_pdf(tmp_path / "b.pdf"))))
    annots = [a.get_object() for a in w.pages[0]["/Annots"]]
    boxes = [a for a in annots if a.get("/T") in ("CB 101", "CB 102")]
    parent = DictionaryObject({NameObject("/FT"): NameObject("/Btn"), NameObject("/T"): TextStringObject("CB 9"),
                               NameObject("/Kids"): ArrayObject()})
    pref = w._add_object(parent)
    fields = w._root_object["/AcroForm"]["/Fields"]
    for n, b in zip(("/A", "/B"), boxes):
        ap = b["/AP"]["/N"]
        ap[NameObject(n)] = ap.pop("/Yes")
        fields.remove(b.indirect_reference)
        del b["/T"], b["/FT"]
        b[NameObject("/Parent")] = pref
        parent["/Kids"].append(b.indirect_reference)
    fields.append(pref)
    src = tmp_path / "group.pdf"
    w.write(str(src))
    out = tmp_path / "o.pdf"
    fill_form(src, {}, Profile(), out, extra={"CB 9": "/B"})
    kids = [a.get_object() for a in PdfReader(out).pages[0]["/Annots"] if "/Parent" in a.get_object()]
    assert [k.get("/AS") for k in kids] == ["/Off", "/B"]
    assert kids[0]["/Parent"]["/V"] == "/B"


def test_profile_value_wins_over_extra(blank_form: Path, tmp_path: Path):
    out = tmp_path / "o.pdf"
    fill_form(blank_form, {"first_name": "first_name", "email": "email"}, Profile(first_name="Matti"), out,
              extra={"first_name": "Old", "email": "old@x.fi"})
    v = values(out)
    assert v["first_name"] == "Matti" and v["email"] == "old@x.fi"
