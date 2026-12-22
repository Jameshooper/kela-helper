"""Answering a form on a picture of its own pages."""
import html as htmllib
import re

import pytest

from conftest import app_store, make_client
from kelahelper.applications import Field
from kelahelper.autolabel import Widget, form_widgets
from kelahelper.carry import place
from test_drafts import fill, start, values
from test_forms_routes import _fixture_fetch


def boxes(page):
    """The tappable boxes on the page: list of attribute dicts, by field name and on value."""
    out = {}
    for tag in re.findall(r'<button type="button" class="box[^>]*>', page):
        a = {k: htmllib.unescape(v) for k, v in re.findall(r'([\w-]+)="([^"]*)"', tag)}
        out[a["data-field"]] = a
    return out


def view(client, i):
    r = client.get(f"applications/{i}/form")
    assert r.status_code == 200
    return r.get_data(as_text=True)


def test_place_finds_each_saved_answers_box():
    w = [Widget(0, "TX 1", "text", (0, 0, 1, 1), "Nimi", ""), Widget(1, "CB 1", "check", (0, 0, 1, 1), "Ei", "/Ei")]
    fields = [Field("CB 1|/Ei", "Ei", "check", 2, ""), Field("TX 1", "Osoite", "text", 1, ""), Field("TX 1", "nimi", "text", 1, "")]
    assert place(fields, w) == [w[1], None, w[0]]


def test_place_gives_each_copy_of_a_repeated_box_its_own_place():
    w = [Widget(p, "TX 1copy", "text", (0, 0, 1, 1), "", "") for p in (1, 2)]
    assert place([Field("TX 1copy", "", "text", p, "") for p in (2, 3)], w) == w


def test_form_view_shows_each_box_at_its_place_with_its_answer(tmp_path):
    client = start(tmp_path)
    i = fill(client)
    page = view(client, i)
    b = boxes(page)
    a = app_store(tmp_path).get(i)
    assert {f.name for f in a.fields} == set(b)
    idx = [f.name for f in a.fields].index("TX 101")
    box = b["TX 101"]
    assert box["data-i"] == str(idx) and box["aria-label"].startswith("Henkilötunnus")
    # x=50, y=530, width=200, height=24 on an A4 page
    left, top, width, height = (float(re.search(rf"{k}:([\d.]+)%", box["style"]).group(1)) for k in ("left", "top", "width", "height"))
    assert left == pytest.approx(8.4, abs=.3) and width == pytest.approx(33.6, abs=.5)
    assert top == pytest.approx(34.2, abs=.4) and height == pytest.approx(2.85, abs=.3)
    assert "010190-123M" in page and 'src="../../forms/SV4/pages/1.png?lang=fi&amp;v=' in page


def test_page_picture_is_a_png_of_the_blank_and_is_kept(tmp_path):
    client = start(tmp_path)
    fill(client)
    r = client.get("forms/SV4/pages/1.png?lang=fi")
    assert r.status_code == 200 and r.mimetype == "image/png" and r.data.startswith(b"\x89PNG")
    assert "max-age" in r.headers["Cache-Control"] and "private" in r.headers["Cache-Control"]
    assert (tmp_path / "data/forms/SV4-p1.png").exists()
    assert client.get("forms/SV4/pages/2.png?lang=fi").status_code == 404
    assert client.get("forms/SV4/pages/0.png?lang=fi").status_code == 404


def test_page_picture_needs_the_app_unlocked(tmp_path):
    client, _ = make_client(tmp_path, unlocked=False)
    assert client.get("forms/SV4/pages/1.png").status_code == 302


def test_answers_are_saved_one_by_one(tmp_path):
    client = start(tmp_path)
    s = app_store(tmp_path)
    i = s.add("me", "SV4", "", "fi", "", [Field("TX 101", "Henkilötunnus", "text", 1, "a", True), Field("TX 102", "Nimi", "text", 1, "b", True),
                                          Field("CB 101|/Yes", "Haen", "check", 1, "")], "2026-12-19T10:00:00")
    r = client.post(f"applications/{i}/answers", data={"v1": "Two\r\nlines", "c2": "on"})
    assert r.get_json() == {"ok": True}
    f = s.get(i).fields
    assert [x.value for x in f] == ["a", "Two\nlines", "on"]
    assert [x.unsure for x in f] == [True, False, False]  # what was not touched still needs a check
    client.post(f"applications/{i}/answers", data={"c2": ""})
    assert s.get(i).fields[2].value == ""


@pytest.mark.parametrize("data", [{"v9": "x"}, {"c0": "on"}, {"v1x": "x"}, {}])
def test_answers_for_boxes_that_do_not_exist_are_refused(tmp_path, data):
    client = start(tmp_path)
    i = app_store(tmp_path).add("me", "SV4", "", "fi", "", [Field("TX 101", "Nimi", "text", 1, "a")], "2026-12-19T10:00:00")
    assert client.post(f"applications/{i}/answers", data=data).status_code == 400
    assert client.post("applications/99/answers", data={"v0": "x"}).status_code == 404


def test_saving_an_answer_retires_the_old_pdf(tmp_path):
    client = start(tmp_path)
    i = fill(client)
    assert app_store(tmp_path).get(i).pdf
    client.post(f"applications/{i}/answers", data={"v1": "Anna"})
    assert app_store(tmp_path).get(i).pdf == ""


def test_pdf_is_made_from_the_form_view(tmp_path):
    client = start(tmp_path)
    i = fill(client)
    client.post(f"applications/{i}/answers", data={"v1": "Virtanen Anna"})
    r = client.post(f"applications/{i}/pdf")
    assert r.headers["Location"] == f"../{i}?saved=pdf"
    assert values(client, tmp_path, client.get(f"applications/{i}?saved=pdf").get_data(as_text=True))["TX 102"] == "Virtanen Anna"


def test_application_page_leads_to_the_form_view(tmp_path):
    client = start(tmp_path)
    i = fill(client)
    assert f'href="{i}/form"' in client.get(f"applications/{i}").get_data(as_text=True)


def test_form_view_says_when_the_form_cannot_be_shown(tmp_path):
    client = start(tmp_path)
    s = app_store(tmp_path)
    other = s.add("me", "SV4", "", "fi", "", [Field("TX 101", "Työnantaja", "text", 1, "Oy")], "2026-12-19T10:00:00")
    none = s.add("me", "", "", "fi", "", [], "2026-12-19T10:00:00")
    for i in (other, none):
        r = client.get(f"applications/{i}/form")
        assert r.status_code == 302 and r.headers["Location"] == f"../{i}?saved=noview"
    assert "cannot be shown" in client.get(f"applications/{other}?saved=noview").get_data(as_text=True)
    assert client.get("applications/99/form").status_code == 404


def test_form_view_counts_answers_whose_box_is_gone(tmp_path):
    client = start(tmp_path)
    i = fill(client)
    s = app_store(tmp_path)
    a = s.get(i)
    a.fields.append(Field("TX 999", "Vanha kysymys", "text", 1, "x"))
    s.replace(a)
    assert "1 saved answer" in view(client, i)


def test_boxes_say_how_long_and_whether_several_lines(tmp_path):
    from reportlab.pdfgen import canvas
    p = tmp_path / "m.pdf"
    c = canvas.Canvas(str(p))
    c.acroForm.textfield(name="A", x=50, y=700, width=100, height=20, maxlen=11)
    c.acroForm.textfield(name="B", x=50, y=600, width=100, height=60, fieldFlags="multiline", maxlen=None)
    c.showPage()
    c.save()
    w = {x.name: x for x in form_widgets(p)}
    assert w["A"].max_len == 11 and not w["A"].multiline
    assert w["B"].multiline and w["B"].max_len == 0


def test_list_page_keeps_several_lines(tmp_path):
    client = start(tmp_path)
    i = app_store(tmp_path).add("me", "SV4", "", "fi", "", [Field("TX 101", "Selitys", "text", 1, "one\ntwo")], "2026-12-19T10:00:00")
    assert re.search(r'<textarea[^>]*name="v0"[^>]*>one\ntwo</textarea>', client.get(f"applications/{i}").get_data(as_text=True))
    client.post(f"applications/{i}", data={"profile": "me", "form_code": "SV 4", "v0": "one\r\ntwo"})
    assert app_store(tmp_path).get(i).fields[0].value == "one\ntwo"


def test_two_saves_at_once_keep_both_answers(tmp_path, monkeypatch):
    import threading
    import time
    start(tmp_path)
    s = app_store(tmp_path)
    i = s.add("me", "SV4", "", "fi", "", [Field(f"TX {n}", "Nimi", "text", 1, "") for n in range(2)], "2026-12-19T10:00:00")
    real = s.get
    monkeypatch.setattr(s, "get", lambda x: (real(x), time.sleep(.05))[0])  # widen the gap between reading and writing
    ts = [threading.Thread(target=s.set_answers, args=(i, {n: f"a{n}"})) for n in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert [f.value for f in real(i).fields] == ["a0", "a1"]


def test_save_message_and_pdf_button_stay_in_view(tmp_path):
    client = start(tmp_path)
    page = view(client, fill(client))
    bar = page[page.index('<div class="sticky-actions'):]
    assert 'id="status"' in bar and 'id="pdf"' in bar  # not inside the form: a sticky bar only sticks within its parent
