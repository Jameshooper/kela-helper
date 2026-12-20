import shutil

from pypdf import PdfReader
from reportlab.pdfgen import canvas

from conftest import make_client


def make_pdf(path):
    c = canvas.Canvas(str(path))
    c.drawString(50, 730, "Henkilötunnus")
    c.acroForm.textfield(name="TX 1", x=50, y=700, width=200, height=22)
    c.drawString(50, 650, "Matkapäivä")
    c.acroForm.textfield(name="TX 2", x=50, y=620, width=200, height=22)
    c.showPage()
    c.save()


def fetcher(calls):
    def fetch(url, dest):
        calls.append(url)
        dest.parent.mkdir(parents=True, exist_ok=True)
        make_pdf(dest)
    return fetch


def save_id(client):
    client.post("profile", data={"personal_id": "010190-123A", "first_name": "A", "last_name": "B"})


def test_search_finds_form_by_name_and_defaults_to_finnish(tmp_path):
    client, _ = make_client(tmp_path)
    html = client.get("forms?q=matkakorvaus").get_data(as_text=True)
    assert "SV4" in html and "/SV4.pdf" not in html
    assert 'value="fi"' in html


def test_search_in_english(tmp_path):
    client, _ = make_client(tmp_path)
    html = client.get("forms?q=travel+expenses&lang=en").get_data(as_text=True)
    assert "SV4" in html


def test_preview_downloads_finnish_form_by_default_and_lists_matches(tmp_path):
    calls = []
    client, _ = make_client(tmp_path, fetch=fetcher(calls))
    save_id(client)
    html = client.get("forms/SV4").get_data(as_text=True)
    assert calls == ["https://www.kela.fi/api/benefit-forms/SV4.pdf"]
    assert "Henkilötunnus" in html and "Matkapäivä" not in html and "1 other field" in html
    assert "will fill" in html and "010190-123A" not in html  # values are never echoed


def test_preview_english_uses_english_url(tmp_path):
    calls = []
    client, _ = make_client(tmp_path, fetch=fetcher(calls))
    client.get("forms/SV4?lang=en")
    assert calls == ["https://www.kela.fi/api/benefit-forms/SV4e.pdf"]


def test_fill_writes_matched_fields_only(tmp_path):
    client, app = make_client(tmp_path, fetch=fetcher([]))
    save_id(client)
    r = client.post("forms/SV4/fill", data={"lang": "fi"})
    assert r.status_code == 302
    assert r.headers["Location"].startswith("../../download/")
    pdf = client.get(r.headers["Location"].replace("../..", ""))
    out = tmp_path / "o.pdf"
    out.write_bytes(pdf.data)
    f = PdfReader(out).get_fields()
    assert f["TX 1"].get("/V") == "010190-123A" and not f["TX 2"].get("/V")


def test_unknown_but_well_formed_code_is_tried_on_kela(tmp_path):
    calls = []
    client, _ = make_client(tmp_path, fetch=fetcher(calls))
    assert client.get("forms/SV999").status_code == 200
    assert calls == ["https://www.kela.fi/api/benefit-forms/SV999.pdf"]


def test_garbage_code_is_404_and_nothing_fetched(tmp_path):
    calls = []
    client, _ = make_client(tmp_path, fetch=fetcher(calls))
    assert client.get("forms/..%2Fetc").status_code == 404
    assert client.get("forms/hello").status_code == 404
    assert calls == []


def test_download_failure_shows_message_not_500(tmp_path):
    def bad(url, dest):
        raise ValueError("nope")
    client, _ = make_client(tmp_path, fetch=bad)
    r = client.get("forms/SV4")
    assert r.status_code == 502 and "Could not download" in r.get_data(as_text=True)


def test_no_match_on_words_points_to_kela_list_not_a_broken_link(tmp_path):
    client, _ = make_client(tmp_path)
    html = client.get("forms?q=taxi&lang=en").get_data(as_text=True)
    assert 'href="forms/taxi' not in html
    assert "https://www.kela.fi/forms" in html
    html = client.get("forms?q=seepra").get_data(as_text=True)
    assert "https://www.kela.fi/lomakkeet" in html


def test_no_match_on_a_code_offers_the_code_on_kela(tmp_path):
    client, _ = make_client(tmp_path)
    html = client.get("forms?q=ZZ+99").get_data(as_text=True)
    assert 'href="forms/ZZ99?lang=fi"' in html


def test_preview_marks_filled_and_empty_rows(tmp_path):
    client, _ = make_client(tmp_path, fetch=fetcher([]))
    save_id(client)
    html = client.get("forms/SV4").get_data(as_text=True)
    assert 'class="ok"' in html and "will fill" in html
    assert 'class="btn btn-primary"' in html and "Fill and download" in html


def test_form_page_links_to_upload_filled_copy(tmp_path, blank_form):
    import shutil

    def fetch(url, dest):
        shutil.copy(blank_form, dest)

    client, _ = make_client(tmp_path, fetch=fetch)
    html = client.get("forms/SV4?lang=fi").get_data(as_text=True)
    assert 'href="../scan?form=SV4&amp;lang=fi"' in html and "Upload a filled copy of this form" in html


def _fixture_fetch(tmp_path):
    from formfixtures import blank_pdf
    src = blank_pdf(tmp_path / "fixture.pdf")

    def fetch(url, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, dest)
    return fetch


def _store_previous(tmp_path, pid="me"):
    from kelahelper.applications import ApplicationStore, Field
    d = tmp_path / "data"
    ApplicationStore(d / "applications.db", d / "originals").add(pid, "SV4", "01.24", "fi", "2026-03-03", [
        Field("TX 101", "Henkilötunnus", "text", 1, "131052-308T"),
        Field("TX 103", "Päiväys", "text", 1, "3.3.2026"),
        Field("CB 101|/Yes", "Haen ensimmäistä kertaa", "check", 1, "on"),
        Field("CB 102|/Yes", "Haen jatkoa", "check", 1, ""),
    ], "2026-12-19T10:00:00")


def _filled(client, tmp_path, **data):
    r = client.post("forms/SV4/fill", data={"lang": "fi", **data})
    out = tmp_path / "o.pdf"
    out.write_bytes(client.get(r.headers["Location"].replace("../..", "")).data)
    return {k: v.get("/V") for k, v in (PdfReader(out).get_fields() or {}).items()}


def test_preview_mentions_previous_application(tmp_path):
    client, _ = make_client(tmp_path, fetch=_fixture_fetch(tmp_path))
    _store_previous(tmp_path)
    html = client.get("forms/SV4").get_data(as_text=True)
    assert "Also using your SV 4 of 3 Mar 2026 (2 answers, 1 ticks)" in html
    assert 'name="use_previous"' in html and 'form="fill"' in html and 'id="fill"' in html


def test_fill_uses_previous_answers_when_ticked(tmp_path):
    client, _ = make_client(tmp_path, fetch=_fixture_fetch(tmp_path))
    save_id(client)
    _store_previous(tmp_path)
    v = _filled(client, tmp_path, use_previous="on")
    assert v["CB 101"] == "/Yes" and v.get("CB 102") in (None, "/Off")
    assert not v.get("TX 103")  # the old signature date is not carried into a new form
    assert v["TX 101"] == "010190-123A"  # the profile wins over the old answer


def test_fill_ignores_previous_when_unticked(tmp_path):
    client, _ = make_client(tmp_path, fetch=_fixture_fetch(tmp_path))
    _store_previous(tmp_path)
    v = _filled(client, tmp_path)
    assert not v.get("TX 103") and v.get("CB 101") in (None, "/Off")


def test_previous_of_other_person_not_used(tmp_path):
    client, _ = make_client(tmp_path, fetch=_fixture_fetch(tmp_path))
    _store_previous(tmp_path, pid="anna")
    assert "Also using" not in client.get("forms/SV4").get_data(as_text=True)
    v = _filled(client, tmp_path, use_previous="on")
    assert not v.get("TX 103")


def test_previous_skips_dates_signatures_and_unsure_values(tmp_path):
    from kelahelper.applications import ApplicationStore, Field
    client, _ = make_client(tmp_path, fetch=_fixture_fetch(tmp_path))
    d = tmp_path / "data"
    ApplicationStore(d / "applications.db", d / "originals").add("me", "SV4", "", "fi", "", [
        Field("TX 101", "Henkilötunnus", "text", 1, "13105?-3O8T", True),
        Field("TX 102", "Sukunimi ja etunimet", "text", 1, "Virtanen Anna"),
        Field("TX 103", "Päiväys", "text", 1, "3.3.2026"),
        Field("CB 101|/Yes", "Haen ensimmäistä kertaa", "check", 1, "on", True),
    ], "2026-12-19T10:00:00")
    v = _filled(client, tmp_path, use_previous="on")
    assert v["TX 102"] == "Virtanen Anna"
    assert not v.get("TX 101") and not v.get("TX 103") and v.get("CB 101") in (None, "/Off")
