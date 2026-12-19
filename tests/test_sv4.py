import io
import os
from pathlib import Path

import pytest
from pypdf import PdfReader

from kelahelper.download import fetch_blank
from kelahelper.forms.sv4 import SV4_MAPPING, SV4_URL
from kelahelper.pdffill import fill_form
from kelahelper.profile import Profile

REAL = os.environ.get("KELA_SV4_PDF")
real_only = pytest.mark.skipif(not REAL, reason="set KELA_SV4_PDF to the downloaded SV4e.pdf")


def test_kela_name_is_family_name_first():
    assert Profile(first_name="Matti", last_name="Meikäläinen").kela_name == "Meikäläinen Matti"


def test_sv4_url_is_on_kela_https():
    assert SV4_URL.startswith("https://www.kela.fi/")


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_fetch_blank_writes_pdf(tmp_path: Path):
    out = fetch_blank("https://www.kela.fi/x.pdf", tmp_path / "a.pdf", opener=lambda u, timeout: FakeResponse(b"%PDF-1.7 data"))
    assert out.read_bytes().startswith(b"%PDF")


def test_fetch_blank_rejects_non_pdf_content(tmp_path: Path):
    with pytest.raises(ValueError):
        fetch_blank("https://www.kela.fi/x.pdf", tmp_path / "a.pdf", opener=lambda u, timeout: FakeResponse(b"<html>"))
    assert not (tmp_path / "a.pdf").exists()


@pytest.mark.parametrize("url", ["http://www.kela.fi/x.pdf", "file:///etc/passwd", "https://evil.example/x.pdf"])
def test_fetch_blank_rejects_non_kela_https_urls(tmp_path: Path, url: str):
    with pytest.raises(ValueError):
        fetch_blank(url, tmp_path / "a.pdf", opener=lambda u, timeout: FakeResponse(b"%PDF"))


@real_only
def test_sv4_mapping_names_exist_in_real_form():
    fields = set(PdfReader(REAL).get_fields())
    assert set(SV4_MAPPING) <= fields


@real_only
def test_sv4_fill_roundtrip_on_real_form(tmp_path: Path):
    p = Profile("Äijä", "Öberg-Åström", personal_id="010190-123A", phone="+358401234567", email="a@x.fi", iban="FI2112345600000785")
    out = tmp_path / "filled.pdf"
    assert fill_form(Path(REAL), SV4_MAPPING, p, out) == []
    v = {k: f.get("/V") for k, f in PdfReader(out).get_fields().items()}
    assert v["TX 1001"] == "Öberg-Åström Äijä"
    assert v["TX 1000"] == "010190-123A"
