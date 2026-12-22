"""Photographing a paper form page by page on a phone, and carrying on from a computer."""
import io
import re

import cv2
import numpy as np
import pytest

from conftest import PIN, app_store, make_client
from kelahelper.applications import Field
from kelahelper.reader import ReadResult

JSON = {"Accept": "application/json"}


def shot(shade=235):
    """A small 'photo': a light sheet on a dark table, with one dark block of print near its top left."""
    img = np.full((800, 600, 3), 50, np.uint8)
    img[60:740, 60:541] = shade
    img[100:140, 100:200] = 10
    return cv2.imencode(".jpg", img)[1].tobytes()


def seen(data):
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)


def start(tmp_path, seen_files=None, **kw):
    def reader(files, hint):
        if seen_files is not None:
            seen_files.append(([f.read_bytes() for f in files], hint))
        return ReadResult("SV4", "02.23", "fi", "", [Field("TX 1", "Nimi", "text", 1, "Anna")])
    return make_client(tmp_path, reader=reader, **kw)


def add(client, *photos, **data):
    return client.post("photos/add", data={"file": [(io.BytesIO(p), f"{n}.jpg") for n, p in enumerate(photos)], **data},
                       content_type="multipart/form-data", headers=JSON)


def ids(client):
    return re.findall(r'src="photos/([0-9a-f]{32})\.jpg', client.get("photos").get_data(as_text=True))


def test_photos_are_added_one_after_another_and_shown_cleaned(tmp_path):
    client, _ = start(tmp_path)
    assert ids(client) == []
    for n in range(3):
        r = add(client, shot())
        assert r.get_json() == {"ok": True, "pages": n + 1}
    got = ids(client)
    assert len(got) == 3
    r = client.get(f"photos/{got[0]}.jpg")
    img = seen(r.data)
    assert r.mimetype == "image/jpeg" and r.headers["Cache-Control"] == "no-store"
    assert img.shape[0] / img.shape[1] == pytest.approx(1.414, abs=.02) and np.median(img[:, :20]) > 250  # no table left


def test_the_phone_can_open_its_camera_or_choose_several(tmp_path):
    client, _ = start(tmp_path)
    html = client.get("photos").get_data(as_text=True)
    camera, library = re.findall(r'<input type="file"[^>]*>', html)
    assert 'capture="environment"' in camera and "multiple" not in camera
    assert "multiple" in library and "capture" not in library


def test_nothing_is_read_until_asked(tmp_path):
    files = []
    client, _ = start(tmp_path, files)
    add(client, shot(), shot())
    assert files == []
    r = client.post("photos/read", data={"keep": "on", "form": "SV 4", "lang": "en"})
    assert re.fullmatch(r"\.\./scan/job/[0-9a-f]{32}", r.headers["Location"])
    (pages, hint), = files
    assert len(pages) == 2 and hint == ("SV4", "en")
    assert np.median(seen(pages[0])[:, :20]) > 250  # the cleaned pages are what is read
    assert ids(client) == []  # they moved on to the upload being checked
    assert not list((tmp_path / "data/photos").glob("*"))


def test_reading_without_photos_or_with_an_unknown_form(tmp_path):
    client, _ = start(tmp_path)
    assert client.post("photos/read", data={}).status_code == 400
    add(client, shot())
    r = client.post("photos/read", data={"form": "nonsense"})
    assert r.status_code == 400 and "Unknown form" in r.get_data(as_text=True)
    assert len(ids(client)) == 1


def test_pages_can_be_turned_moved_and_removed(tmp_path):
    client, _ = start(tmp_path)
    add(client, shot(), shot())
    a, b = ids(client)
    upright = seen(client.get(f"photos/{a}.jpg").data)
    assert client.post(f"photos/{a}/turn").headers["Location"] == f"../../photos#p-{a}"
    turned = seen(client.get(f"photos/{a}.jpg").data)
    assert turned.shape == upright.shape[::-1]
    client.post(f"photos/{b}/earlier")
    assert ids(client) == [b, a]
    client.post(f"photos/{b}/earlier")  # already first
    assert ids(client) == [b, a]
    client.post(f"photos/{b}/remove")
    assert ids(client) == [a]
    assert client.get(f"photos/{b}.jpg").status_code == 404
    assert client.post(f"photos/{b}/turn").status_code == 404
    assert client.post(f"photos/{a}/explode").status_code == 404


def test_the_whole_photo_can_be_kept_instead_of_the_crop(tmp_path):
    client, _ = start(tmp_path)
    add(client, shot())
    p, = ids(client)
    assert "Show the whole photo" in client.get("photos").get_data(as_text=True)
    client.post(f"photos/{p}/crop")
    img = seen(client.get(f"photos/{p}.jpg").data)
    assert img.shape == (800, 600)
    assert "Crop to the paper" in client.get("photos").get_data(as_text=True)


def test_a_page_whose_edges_were_not_found_says_so(tmp_path):
    client, _ = start(tmp_path)
    add(client, cv2.imencode(".jpg", np.full((800, 600, 3), 220, np.uint8))[1].tobytes())
    assert "edges of the paper were not found" in client.get("photos").get_data(as_text=True)


def test_bad_files_and_too_many_pages_are_refused(tmp_path, monkeypatch):
    client, _ = start(tmp_path)
    for junk in (b"%PDF-1.4 x", b"\xff\xd8\xff\xe0" + b"0" * 50):
        r = add(client, junk)
        assert r.status_code == 400 and r.get_json()["error"]
    assert add(client).status_code == 400
    monkeypatch.setattr("kelahelper.photos.MAX_PAGES", 2)
    assert add(client, shot(), shot()).status_code == 200
    r = add(client, shot())
    assert r.status_code == 400 and "at most 2" in r.get_json()["error"]


def test_without_a_script_the_page_still_works(tmp_path):
    client, _ = start(tmp_path)
    r = client.post("photos/add", data={"file": [(io.BytesIO(shot()), "a.jpg")]}, content_type="multipart/form-data")
    assert r.status_code == 302 and r.headers["Location"] == "../photos"
    r = client.post("photos/add", data={"file": [(io.BytesIO(b"no"), "a.jpg")]}, content_type="multipart/form-data")
    assert r.status_code == 400 and "Could not open the picture" in r.get_data(as_text=True)


def test_another_device_finds_the_photos_and_then_the_reading_on_home(tmp_path):
    phone, app = start(tmp_path)
    add(phone, shot(), shot())
    computer = app.test_client()
    computer.post("unlock", data={"pin": PIN})
    html = computer.get("/").get_data(as_text=True)
    assert "2 photos, not read yet" in html and 'href="photos"' in html
    assert len(ids(computer)) == 2
    add(computer, shot())  # both devices add to the same form
    assert len(ids(phone)) == 3
    job = phone.post("photos/read").headers["Location"].removeprefix("../")
    html = computer.get("/").get_data(as_text=True)
    assert job in html and "not read yet" not in html


def test_photos_belong_to_one_person(tmp_path):
    client, _ = start(tmp_path)
    add(client, shot())
    p, = ids(client)
    client.post("profiles/new", data={"label": "Anna"})
    assert ids(client) == [] and client.get(f"photos/{p}.jpg").status_code == 404
    add(client, shot(), profile="me")  # a page still showing the first person
    assert len(ids(client)) == 2
    client.post("profiles/select", data={"id": "me", "next": "photos"})
    client.post("profiles/me/delete")
    assert not list((tmp_path / "data/photos").glob("*"))


def test_photos_are_sealed_and_cleared_after_a_week(tmp_path, monkeypatch):
    import time
    client, _ = start(tmp_path)
    add(client, shot())
    files = [f for f in (tmp_path / "data/photos").rglob("*") if f.is_file()]
    assert files and all(f.read_bytes().startswith(b"KH2") for f in files)
    real = time.time
    monkeypatch.setattr("kelahelper.photos.time.time", lambda: real() + 6 * 86400)
    assert len(ids(client)) == 1
    monkeypatch.setattr("kelahelper.photos.time.time", lambda: real() + 8 * 86400)
    assert ids(client) == [] and not list((tmp_path / "data/photos").glob("*"))


def test_all_photos_can_be_discarded(tmp_path):
    client, _ = start(tmp_path)
    add(client, shot())
    client.post("photos/discard")
    assert ids(client) == []


def test_photos_need_the_app_unlocked(tmp_path):
    client, _ = start(tmp_path, unlocked=False)
    assert client.get("photos").status_code == 302 and add(client, shot()).status_code == 302
    assert client.post("unlock", data={"pin": PIN}).headers["Location"] in ("./photos", "./")


def test_the_pictures_are_beside_the_answers_while_checking_and_after(tmp_path):
    client, _ = start(tmp_path)
    add(client, shot(), shot())
    url = client.post("photos/read", data={"keep": "on"}).headers["Location"].removeprefix("../")
    html = client.get(url).get_data(as_text=True)
    pics = re.findall(r'<img src="../../(scan/job/[^"]+)"', html)
    assert len(pics) == 2
    r = client.get(pics[0])
    assert r.mimetype == "image/jpeg" and r.data.startswith(b"\xff\xd8")
    for wrong in ("9", "0"):
        assert client.get(re.sub(r"/\d+$", "/" + wrong, pics[0])).status_code == 404
    saved = client.post(f"{url}/save", data={"profile": "me", "form_code": "SV 4", "v0": "Anna"}).headers["Location"]
    a = app_store(tmp_path).list_for("me")[0]
    html = client.get(f"applications/{a.id}").get_data(as_text=True)
    assert len(re.findall(r'<img src="../applications/\d+/original/[^"]+\.jpg"', html)) == 2, saved


def test_an_uploaded_pdf_has_no_picture_beside_it(tmp_path):
    client, _ = start(tmp_path)
    r = client.post("scan", data={"file": [(io.BytesIO(b"%PDF-1.4 x"), "a.pdf")]}, content_type="multipart/form-data")
    html = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "<img" not in html
    assert client.get(r.headers["Location"] + "/page/1").status_code == 404


def test_photos_count_as_sealed_data(tmp_path):
    from kelahelper.migrate import sealed_data_exists
    client, _ = start(tmp_path)
    add(client, shot())
    (tmp_path / "only").mkdir()
    (tmp_path / "data/photos").rename(tmp_path / "only/photos")
    assert sealed_data_exists(tmp_path / "only")
