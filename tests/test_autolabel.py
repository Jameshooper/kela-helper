import os
from pathlib import Path

import pytest
from reportlab.pdfgen import canvas

from kelahelper.autolabel import guess_fields, match_attr
from kelahelper.forms.sv4 import SV4_MAPPING


@pytest.mark.parametrize("label,attr", [
    ("Henkilötunnus", "personal_id"), ("Personal identity code", "personal_id"),
    ("Sukunimi ja etunimi", "kela_name"), ("Family name and given name", "kela_name"),
    ("Puhelinnumero", "phone"), ("Telephone", "phone"),
    ("Sähköpostiosoite", "email"), ("E-mail", "email"),
    ("2.  Tilinumero", "iban"), ("Bank account number", "iban"),
    ("Osoite", "address"),
])
def test_labels_match_profile_attributes_in_both_languages(label, attr):
    assert match_attr(label) == attr


@pytest.mark.parametrize("label", [
    "Lapsen nimi", "Name of the child", "Saattajan nimi ja puhelinnumero",
    "Name and telephone number of personal attendant", "", "Matkapäivä",
    "sairaanhoitokustannuksistasi, ilmoita valtuutetun tilinumero kohdassa 6.",
])
def test_labels_for_other_people_or_sentences_do_not_match(label):
    assert match_attr(label) is None


def _pdf(tmp_path: Path) -> Path:
    p = tmp_path / "f.pdf"
    c = canvas.Canvas(str(p))
    f = c.acroForm
    c.drawString(50, 730, "Henkilötunnus")
    f.textfield(name="TX 1", x=50, y=700, width=200, height=22)
    c.drawString(50, 650, "Puhelinnumero")
    f.textfield(name="TX 2", x=200, y=646, width=150, height=22)
    c.drawString(50, 600, "Sähköposti")
    f.checkbox(name="CB 3", x=200, y=596, size=14)
    c.showPage()
    c.save()
    return p


def test_guesses_label_above_and_left_of_widget(tmp_path):
    g = {x.field: x.attr for x in guess_fields(_pdf(tmp_path))}
    assert g["TX 1"] == "personal_id" and g["TX 2"] == "phone"


def test_checkboxes_are_never_guessed(tmp_path):
    assert "CB 3" not in {x.field for x in guess_fields(_pdf(tmp_path))}


def test_each_attribute_is_used_once(tmp_path):
    p = tmp_path / "d.pdf"
    c = canvas.Canvas(str(p))
    for i in range(2):
        c.drawString(50, 730 - i * 60, "Puhelinnumero")
        c.acroForm.textfield(name=f"TX {i}", x=50, y=700 - i * 60, width=150, height=22)
    c.showPage()
    c.save()
    attrs = [x.attr for x in guess_fields(p)]
    assert attrs.count("phone") == 1


SV4_REAL = [Path(os.environ.get("KELA_PROBE_DIR", "/nonexistent")) / n for n in ("SV4.pdf", "SV4e.pdf")]


@pytest.mark.skipif(not all(p.exists() for p in SV4_REAL), reason="real SV4 PDFs not available")
@pytest.mark.parametrize("pdf", SV4_REAL)
def test_autolabel_reproduces_hand_made_sv4_mapping(pdf):
    got = {g.field: g.attr for g in guess_fields(pdf) if g.attr}
    assert got == SV4_MAPPING


def test_form_widgets_lists_text_and_checkboxes_with_labels(tmp_path):
    from formfixtures import blank_pdf
    from kelahelper.autolabel import form_widgets
    ws = form_widgets(blank_pdf(tmp_path / "b.pdf"))
    by = {w.name: w for w in ws}
    assert by["TX 101"].kind == "text" and by["TX 101"].label == "Henkilötunnus"
    cb = by["CB 101"]
    assert cb.kind == "check" and cb.label == "Haen ensimmäistä kertaa" and cb.on_value.startswith("/")
    assert by["CB 102"].label == "Haen jatkoa"
    assert [w.name for w in ws][:2] == ["TX 101", "TX 102"]  # top to bottom, left to right


def test_form_widgets_uses_kela_style_on_value_as_label(tmp_path):
    """Kela groups tick boxes under one field; each box's 'on' name is its printed text."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import NameObject, DictionaryObject
    from formfixtures import blank_pdf
    from kelahelper.autolabel import form_widgets
    src = blank_pdf(tmp_path / "b.pdf")
    w = PdfWriter(clone_from=PdfReader(str(src)))
    for a in w.pages[0]["/Annots"]:
        a = a.get_object()
        if a.get("/T") == "CB 101":
            n = a["/AP"]["/N"]
            n[NameObject("/Sairaus, raskaus tai synnytys.")] = n.pop("/Yes")
    out = tmp_path / "k.pdf"
    w.write(str(out))
    cb = next(x for x in form_widgets(out) if x.name == "CB 101")
    assert cb.on_value == "/Sairaus, raskaus tai synnytys." and cb.label == "Sairaus, raskaus tai synnytys."


def test_on_value_label_decodes_windows_dash():
    from kelahelper.autolabel import clean_label
    assert clean_label("Todistus \x96 Matkakorvausta varten") == "Todistus – Matkakorvausta varten"
