import shutil

import cv2
import numpy as np
import pytest
from PIL import Image

from formfixtures import blank_pdf, filled_pdf, photo, render
from kelahelper.applications import Field
from kelahelper.formindex import FormEntry, FormIndex
from kelahelper.reader import (align, guess_language, identify, load_pages, read_application,
                               render_pdf, tick_state)

XY = FormIndex([FormEntry("XY1", "Esimerkkietuus", "Example", False, 5), FormEntry("XY2", "Toinen", None, False, 5)])
NO_OCR_TEXT = lambda img: ""


def fake_field(img):
    return ("131052-308T", 90.0)


def setup(tmp_path, filled, pages=1, photo_pages=None):
    blank = blank_pdf(tmp_path / "blank.pdf", pages)
    flat = filled_pdf(tmp_path / "flat.pdf", filled, pages)
    rd = tmp_path / "r"
    rd.mkdir()
    pngs = render(flat, rd)
    photos = [photo(p, tmp_path / f"photo{i}.jpg") for i, p in enumerate(pngs[: photo_pages or pages])]
    return blank, photos


def blank_for(path):
    def get(code, lang):
        assert code == "XY1"
        return path
    return get


def test_identify_finds_code_and_version():
    assert identify("SV 4  02.23 www.kela.fi", FormIndex.load()) == ("SV4", "02.23")
    assert identify("Kela SV4 hakemus", FormIndex.load()) == ("SV4", "")
    assert identify("ZZ 99 01.20", FormIndex.load()) == (None, "")


def test_guess_language():
    assert guess_language("Application for the reimbursement and date") == "en"
    assert guess_language("Hakemus ja päiväys tai muu") == "fi"
    assert guess_language("") == "fi"


def test_align_recovers_rotated_scaled_page(tmp_path):
    blank, photos = setup(tmp_path, {})
    b = render_pdf(blank)[0]
    a = align(load_pages(photos)[0], b)
    assert a is not None and a.shape == b.shape
    assert np.mean(np.abs(a.astype(int) - b.astype(int))) < 25


def test_align_gives_none_for_unrelated_image(tmp_path):
    blank = blank_pdf(tmp_path / "blank.pdf")
    noise = np.random.default_rng(1).integers(0, 255, (800, 600), dtype=np.uint8)
    assert align(noise, render_pdf(blank)[0]) is None


def test_tick_state_detects_tick_and_ignores_empty_box(tmp_path):
    blank, photos = setup(tmp_path, {"tick": True})
    b = render_pdf(blank)[0]
    a = align(load_pages(photos)[0], b)
    s = 200 / 72
    h = b.shape[0]
    box = lambda x, y: (int(x * s), int(h - (y + 14) * s), int((x + 14) * s), int(h - y * s))
    assert tick_state(a, b, box(50, 480))[0] is True
    assert tick_state(a, b, box(300, 480)) == (False, False)


def test_read_application_end_to_end_with_fake_ocr(tmp_path):
    blank, photos = setup(tmp_path, {"id": "131052-308T", "tick": True, "date": "3.3.2026"})
    calls = []

    def field(img):
        calls.append(img.shape)
        return ("3.3.2026", 92.0) if img.shape[1] < 900 else ("131052-308T", 90.0)

    r = read_application(photos, XY, blank_for(blank), ocr_text=lambda img: "XY 1  01.24 Hakemus", ocr_field=field)
    assert (r.form_code, r.form_version, r.language) == ("XY1", "01.24", "fi")
    by = {f.name: f for f in r.fields}
    assert by["TX 101"].value == "131052-308T" and by["TX 101"].label == "Henkilötunnus"
    assert by["TX 102"].value == "" and not by["TX 102"].unsure  # empty box, nothing written
    assert by["CB 101|/Yes"].value == "on" and by["CB 101|/Yes"].kind == "check"
    assert by["CB 102|/Yes"].value == ""
    assert r.form_date == "2026-03-03"
    assert r.candidates["personal_id"] == "131052-308T"
    assert len(calls) == 2  # empty fields are not sent to OCR


def test_unreadable_writing_is_marked_unsure(tmp_path):
    blank, photos = setup(tmp_path, {"id": "131052-308T"})
    r = read_application(photos, XY, blank_for(blank), ocr_text=lambda img: "XY 1 01.24", ocr_field=lambda img: ("", 0.0))
    f = next(f for f in r.fields if f.name == "TX 101")
    assert f.value == "" and f.unsure


def test_read_application_missing_second_page_is_partial(tmp_path):
    blank, photos = setup(tmp_path, {"id": "131052-308T"}, pages=2, photo_pages=1)
    r = read_application(photos, XY, blank_for(blank), ocr_text=lambda img: "XY 1 01.24", ocr_field=fake_field)
    p2 = [f for f in r.fields if f.page == 2]
    assert p2 and all(f.value == "" and f.unsure for f in p2)
    assert "Page 2 could not be lined up" in r.notes
    assert next(f for f in r.fields if f.name == "TX 101").value == "131052-308T"


def test_read_application_unknown_form_falls_back(tmp_path):
    _, photos = setup(tmp_path, {})
    r = read_application(photos, XY, blank_for(None), ocr_text=lambda img: "Henkilötunnus 131052-308T", ocr_field=fake_field)
    assert r.form_code is None and r.fields == []
    assert "Could not recognise the form" in r.notes
    assert r.candidates["personal_id"] == "131052-308T"


def test_read_application_blank_download_fails_falls_back(tmp_path):
    _, photos = setup(tmp_path, {})

    def fail(code, lang):
        raise OSError("offline")

    r = read_application(photos, XY, fail, ocr_text=lambda img: "XY 1 01.24", ocr_field=fake_field)
    assert r.fields == [] and any("Could not download" in n for n in r.notes)


def test_form_hint_skips_recognition(tmp_path):
    blank, photos = setup(tmp_path, {"id": "131052-308T"})
    r = read_application(photos, XY, blank_for(blank), ocr_text=NO_OCR_TEXT, ocr_field=fake_field, form_hint=("XY1", "fi"))
    assert r.form_code == "XY1" and r.fields and not r.notes


def test_form_hint_mismatch_is_noted(tmp_path):
    blank, photos = setup(tmp_path, {})
    r = read_application(photos, XY, blank_for(blank), ocr_text=lambda img: "XY 2 01.24", ocr_field=fake_field, form_hint=("XY1", "fi"))
    assert r.form_code == "XY1"
    assert "The photo looks like XY 2, you chose XY 1" in r.notes


def test_filled_pdf_with_form_fields_is_read_exactly(tmp_path):
    from pypdf import PdfReader, PdfWriter
    blank = blank_pdf(tmp_path / "blank.pdf")
    w = PdfWriter(clone_from=PdfReader(str(blank)))
    w.update_page_form_field_values(w.pages[0], {"TX 101": "131052-308T", "CB 101": "/Yes"}, auto_regenerate=False)
    out = tmp_path / "digital.pdf"
    w.write(str(out))
    r = read_application([out], XY, blank_for(blank), ocr_text=NO_OCR_TEXT, ocr_field=fake_field)
    by = {f.name: f for f in r.fields}
    assert r.form_code == "XY1"
    assert by["TX 101"].value == "131052-308T" and not by["TX 101"].unsure
    assert by["CB 101|/Yes"].value == "on" and by["CB 102|/Yes"].value == ""


def test_load_pages_applies_exif_rotation(tmp_path):
    img = Image.new("L", (100, 50), 255)
    exif = Image.Exif()
    exif[0x0112] = 6
    p = tmp_path / "side.jpg"
    img.save(p, exif=exif.tobytes())
    assert load_pages([p])[0].shape == (100, 50)


def test_load_pages_renders_every_pdf_page(tmp_path):
    pages = load_pages([filled_pdf(tmp_path / "f.pdf", {}, pages=2)])
    assert len(pages) == 2 and pages[0].ndim == 2


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")
def test_real_tesseract_reads_printed_code(tmp_path):
    from kelahelper.reader import default_ocr_field, default_ocr_text
    page = load_pages([filled_pdf(tmp_path / "f.pdf", {"id": "131052-308T"})])[0]
    assert identify(default_ocr_text(page), XY) == ("XY1", "01.24")
    s = 200 / 72
    h = page.shape[0]
    text, conf = default_ocr_field(page[int(h - 554 * s):int(h - 530 * s), int(50 * s):int(250 * s)])
    assert text.replace(" ", "") == "131052-308T" and conf > 60


def test_pages_out_of_order_are_matched_to_the_right_page(tmp_path):
    blank, photos = setup(tmp_path, {"id": "131052-308T", "tick": True}, pages=2)
    r = read_application(list(reversed(photos)), XY, blank_for(blank), ocr_text=NO_OCR_TEXT, ocr_field=fake_field,
                         form_hint=("XY1", "fi"))
    by = {f.name: f for f in r.fields}
    assert by["TX 101"].value == "131052-308T" and by["CB 101|/Yes"].value == "on"
    assert r.notes == []


def test_wrong_page_is_not_lined_up(tmp_path):
    blank = blank_pdf(tmp_path / "blank.pdf", 1)
    flat = filled_pdf(tmp_path / "flat.pdf", {}, 2)
    rd = tmp_path / "r"
    rd.mkdir()
    other = photo(render(flat, rd)[1], tmp_path / "other.jpg")  # page 2 of the form, not page 1
    r = read_application([other], XY, blank_for(blank), ocr_text=NO_OCR_TEXT, ocr_field=fake_field, form_hint=("XY1", "fi"))
    assert "Page 1 could not be lined up" in r.notes
    assert all(f.value == "" and f.unsure for f in r.fields)


def test_signature_date_preferred_over_other_dates():
    from kelahelper.reader import form_date
    fields = [Field("TX 1", "Hoitopäivämäärä", "text", 1, "1.1.2025"),
              Field("TX 2", "Paikka ja aika", "text", 3, "Tampere 3.3.2026")]
    assert form_date(fields) == ("2026-03-03", False)


def test_date_from_other_label_is_unsure():
    from kelahelper.reader import form_date
    assert form_date([Field("TX 1", "Matkan päivämäärä", "text", 1, "5.6.2025")]) == ("2025-06-05", True)
    assert form_date([Field("TX 1", "Puhelin", "text", 1, "040 1234")]) == ("", False)


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")
def test_upside_down_photo_without_exif_is_recognised(tmp_path):
    blank, photos = setup(tmp_path, {"id": "131052-308T"})
    img = cv2.imread(str(photos[0]))
    cv2.imwrite(str(photos[0]), cv2.rotate(img, cv2.ROTATE_180))
    r = read_application(photos, XY, blank_for(blank), ocr_field=fake_field)
    assert r.form_code == "XY1"
    assert next(f for f in r.fields if f.name == "TX 101").value == "131052-308T"


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")
def test_code_is_found_when_first_photo_is_not_page_one(tmp_path):
    blank, photos = setup(tmp_path, {"id": "131052-308T"}, pages=2)
    r = read_application(list(reversed(photos)), XY, blank_for(blank), ocr_field=fake_field)
    assert r.form_code == "XY1" and next(f for f in r.fields if f.name == "TX 101").value == "131052-308T"


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")
def test_real_tesseract_reads_typed_boxes_in_a_dim_photo(tmp_path):
    # Typed details on grey, unevenly lit paper: the form's own box lines must not end up in the text.
    from formfixtures import dim_photo
    blank = blank_pdf(tmp_path / "blank.pdf")
    rd = tmp_path / "r"
    rd.mkdir()
    flat = filled_pdf(tmp_path / "flat.pdf", {"id": "131052-308T", "date": "22.10.2026"})
    shot = dim_photo(render(flat, rd)[0], tmp_path / "dim.jpg")
    r = read_application([shot], XY, blank_for(blank), form_hint=("XY1", "fi"))
    by = {f.name: f for f in r.fields}
    assert by["TX 101"].value.replace(" ", "") == "131052-308T"
    assert by["TX 103"].value == "22.10.2026"
    assert by["TX 102"].value == "" and not by["TX 102"].unsure


def test_flat_scraps_of_line_are_not_words():
    from kelahelper.reader import words_from_tsv
    head = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
    rows = ["5\t1\t1\t1\t1\t1\t58\t84\t342\t70\t93.0\tEsimerkkikatu", "5\t1\t1\t1\t1\t2\t385\t80\t27\t78\t47.0\t1",
            "5\t1\t1\t1\t1\t3\t426\t84\t64\t50\t92.0\tB9", "5\t1\t1\t1\t1\t4\t1072\t152\t30\t2\t93.0\tN",
            "5\t1\t1\t1\t1\t5\t1200\t80\t8\t36\t83.0\t|"]
    text, conf = words_from_tsv(head + "\n".join(rows))
    assert text == "Esimerkkikatu 1 B9" and round(conf) == 77
