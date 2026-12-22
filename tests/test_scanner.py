"""Cleaning up a phone photo of a paper form like a document scanner."""
import shutil

import cv2
import numpy as np
import pytest

from formfixtures import filled_pdf, render
from kelahelper.scanner import clean, find_page

VALUES = {"id": "131052-308T", "date": "3.3.2026", "tick": True}


def page(tmp_path):
    return cv2.imread(str(render(filled_pdf(tmp_path / "f.pdf", VALUES), tmp_path, 150)[0]))


def on_table(sheet, table=(60, 80, 110), corners=((260, 210), (1480, 300), (1560, 1960), (150, 1880)), size=(2200, 1700), shadow=True):
    """The sheet as photographed at an angle on a table, with a shadow over part of it."""
    H, W = size
    rng = np.random.default_rng(1)
    photo = np.clip(np.full((H, W, 3), table, np.float32) + cv2.resize(rng.normal(0, 14, (H // 40, W, 3)), (W, H)), 0, 255)
    h, w = sheet.shape[:2]
    m = cv2.getPerspectiveTransform(np.float32([(0, 0), (w, 0), (w, h), (0, h)]), np.float32(corners))
    mask = cv2.warpPerspective(np.full((h, w), 255, np.uint8), m, (W, H))
    photo[mask > 0] = cv2.warpPerspective(sheet, m, (W, H))[mask > 0] * .86
    if shadow:
        photo *= np.linspace(1, .5, W, dtype=np.float32)[None, :, None]
    photo += rng.normal(0, 3, photo.shape)
    return np.clip(photo, 0, 255).astype(np.uint8)


def jpg(img):
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()


def opened(data):
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)


def test_the_paper_is_found_at_an_angle(tmp_path):
    corners = ((260, 210), (1480, 300), (1560, 1960), (150, 1880))
    got = find_page(on_table(page(tmp_path), corners=corners))
    assert got is not None and np.abs(got - np.float32(corners)).max() < 10


@pytest.mark.parametrize("table", [(60, 80, 110), (25, 25, 25), (150, 165, 180), (120, 60, 30)])
def test_the_paper_is_found_on_different_tables(tmp_path, table):
    assert find_page(on_table(page(tmp_path), table=table)) is not None


def test_a_box_printed_on_the_form_is_not_taken_for_the_paper():
    sheet = np.full((2200, 1600, 3), 225, np.uint8)
    cv2.rectangle(sheet, (200, 500), (1400, 1700), (20, 20, 20), 6)
    assert find_page(sheet) is None


def test_cleaned_page_is_straight_white_and_a4(tmp_path):
    data, found = clean(jpg(on_table(page(tmp_path))))
    img = opened(data)
    assert found and data.startswith(b"\xff\xd8")
    assert img.shape[0] / img.shape[1] == pytest.approx(1.414, abs=.02)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    for part in (gray[:, 20:w // 4], gray[:, -w // 4:-20]):  # as white in the shadow as in the light
        assert np.median(part) >= 250
    assert gray.min() < 60  # and the print is dark


def test_blue_ink_stays_blue(tmp_path):
    sheet = page(tmp_path)
    cv2.putText(sheet, "Anna", (300, 1300), cv2.FONT_HERSHEY_SCRIPT_SIMPLEX, 4, (170, 60, 30), 8)
    img = opened(clean(jpg(on_table(sheet)))[0]).astype(int)
    assert ((img[..., 0] - img[..., 2]) > 60).sum() > 500


def test_without_a_visible_edge_the_whole_photo_is_kept():
    sheet = np.full((2000, 1500, 3), 200, np.uint8)
    cv2.putText(sheet, "Kela", (100, 200), cv2.FONT_HERSHEY_SIMPLEX, 4, (0, 0, 0), 8)
    data, found = clean(jpg(sheet))
    assert not found and opened(data).shape[:2] == (2000, 1500)


def test_crop_can_be_turned_off_and_the_page_turned(tmp_path):
    photo = on_table(page(tmp_path))
    whole = opened(clean(jpg(photo), crop=False)[0])
    assert whole.shape[0] / whole.shape[1] == pytest.approx(2200 / 1700, abs=.01)
    turned = opened(clean(jpg(photo), turn=1)[0])
    assert turned.shape[1] > turned.shape[0]


def test_big_photos_are_made_smaller_and_junk_is_refused():
    big = np.full((5000, 3600, 3), 210, np.uint8)
    assert max(opened(clean(jpg(big))[0]).shape) <= 2600
    for junk in (b"", b"%PDF-1.4", b"\xff\xd8\xff\xe0" + b"0" * 50):
        with pytest.raises(ValueError):
            clean(junk)


@pytest.mark.skipif(not shutil.which("tesseract"), reason="tesseract is not installed")
def test_a_cleaned_photo_can_be_read(tmp_path):
    from formfixtures import blank_pdf
    from kelahelper.reader import read_application
    from test_reader import XY
    blank = blank_pdf(tmp_path / "b.pdf")
    p = tmp_path / "p.jpg"
    p.write_bytes(clean(jpg(on_table(page(tmp_path))))[0])
    r = read_application([p], XY, lambda c, l: blank, ocr_text=lambda i: "XY 1  01.24 Hakemus")
    by = {f.name: f.value for f in r.fields}
    assert not r.notes, r.notes
    assert by["TX 101"] == "131052-308T" and by["TX 103"] == "3.3.2026"  # read by the real Tesseract
    assert by["CB 101|/Yes"] == "on" and by["CB 102|/Yes"] == ""


def test_no_line_of_table_is_left_around_the_page(tmp_path):
    gray = cv2.cvtColor(opened(clean(jpg(on_table(page(tmp_path), size=(2200, 1700))))[0]), cv2.COLOR_BGR2GRAY)
    for edge in (gray[2], gray[-3], gray[:, 2], gray[:, -3]):
        assert (edge < 150).mean() < .02
