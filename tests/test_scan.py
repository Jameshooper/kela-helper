import pytest
from reportlab.pdfgen import canvas

from kelahelper.scan import valid_iban, valid_pid, find_candidates, scan_pdf


@pytest.mark.parametrize("pid,ok", [
    ("131052-308T", True), ("010190-123A", False), ("131052-308t", True),
    ("131052A308T", True), ("", False), ("131052-308", False),
])
def test_personal_id_checksum(pid, ok):
    assert valid_pid(pid) is ok


@pytest.mark.parametrize("iban,ok", [
    ("FI21 1234 5600 0007 85", True), ("FI2112345600000785", True),
    ("FI21 1234 5600 0007 86", False), ("hello", False), ("", False),
])
def test_iban_checksum(iban, ok):
    assert valid_iban(iban) is ok


def test_find_candidates_from_free_text_validates_values():
    text = ("Henkilötunnus 131052-308T\nPuhelin +358 40 123 4567\n"
            "Sähköposti: jim.o@example.fi\nTilinumero FI21 1234 5600 0007 85\n"
            "Toinen tunnus 010190-123A")
    c = find_candidates(text)
    assert c["personal_id"] == "131052-308T"  # the invalid one is ignored
    assert c["email"] == "jim.o@example.fi"
    assert c["iban"] == "FI2112345600000785"
    assert c["phone"].replace(" ", "") == "+358401234567"


def test_find_candidates_empty_text():
    assert find_candidates("nothing useful here") == {}


def test_scan_pdf_reads_acroform_values_by_label(tmp_path):
    p = tmp_path / "old.pdf"
    c = canvas.Canvas(str(p))
    c.drawString(50, 730, "Henkilötunnus")
    c.acroForm.textfield(name="TX 1", x=50, y=700, width=200, height=22, value="131052-308T")
    c.drawString(50, 650, "Sähköpostiosoite")
    c.acroForm.textfield(name="TX 2", x=50, y=620, width=200, height=22, value="a@b.fi")
    c.showPage()
    c.save()
    got = scan_pdf(p, ocr=lambda path: "")
    assert got["personal_id"] == "131052-308T" and got["email"] == "a@b.fi"


def test_scan_pdf_falls_back_to_ocr_when_no_text(tmp_path):
    p = tmp_path / "img.pdf"
    c = canvas.Canvas(str(p))
    c.showPage()
    c.save()
    got = scan_pdf(p, ocr=lambda path: "Sähköposti x.y@z.fi")
    assert got == {"email": "x.y@z.fi"}


def test_scan_pdf_ignores_acroform_values_that_fail_validation(tmp_path):
    p = tmp_path / "bad.pdf"
    c = canvas.Canvas(str(p))
    c.drawString(50, 730, "Henkilötunnus")
    c.acroForm.textfield(name="TX 1", x=50, y=700, width=200, height=22, value="010190-123A")
    c.showPage()
    c.save()
    assert "personal_id" not in scan_pdf(p, ocr=lambda path: "")
