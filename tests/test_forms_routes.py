import shutil

from pypdf import PdfReader
from reportlab.pdfgen import canvas

from conftest import app_store, filled_download, make_client, profile_store, sealer_for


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
    client.post("profile", data={"personal_id": "010190-123M", "first_name": "A", "last_name": "B"})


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
    assert "will fill" in html and 'name="p_personal_id" value="010190-123M"' in html  # editable before filling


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
    out = tmp_path / "o.pdf"
    out.write_bytes(filled_download(client, r))
    f = PdfReader(out).get_fields()
    assert f["TX 1"].get("/V") == "010190-123M" and not f["TX 2"].get("/V")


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
    assert 'class="btn btn-primary"' in html and "Fill in and save" in html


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
    app_store(tmp_path).add(pid, "SV4", "01.24", "fi", "2026-03-03", [
        Field("TX 101", "Henkilötunnus", "text", 1, "131052-308T"),
        Field("TX 103", "Päiväys", "text", 1, "3.3.2026"),
        Field("CB 101|/Yes", "Haen ensimmäistä kertaa", "check", 1, "on"),
        Field("CB 102|/Yes", "Haen jatkoa", "check", 1, ""),
    ], "2026-12-19T10:00:00")


def _filled(client, tmp_path, **data):
    r = client.post("forms/SV4/fill", data={"lang": "fi", **data})
    out = tmp_path / "o.pdf"
    out.write_bytes(filled_download(client, r))
    return {k: v.get("/V") for k, v in (PdfReader(out).get_fields() or {}).items()}


def test_preview_mentions_previous_application(tmp_path):
    client, _ = make_client(tmp_path, fetch=_fixture_fetch(tmp_path))
    _store_previous(tmp_path)
    html = client.get("forms/SV4").get_data(as_text=True)
    assert "Also using your SV 4 of 3 Mar 2026 (1 answer, 1 tick;" in html
    assert 'name="use_previous"' in html and 'form="fill"' in html and 'id="fill"' in html


def test_fill_uses_previous_answers_when_ticked(tmp_path):
    client, _ = make_client(tmp_path, fetch=_fixture_fetch(tmp_path))
    save_id(client)
    _store_previous(tmp_path)
    v = _filled(client, tmp_path, use_previous="on")
    assert v["CB 101"] == "/Yes" and v.get("CB 102") in (None, "/Off")
    assert not v.get("TX 103")  # the old signature date is not carried into a new form
    assert v["TX 101"] == "010190-123M"  # the profile wins over the old answer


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
    app_store(tmp_path).add("me", "SV4", "", "fi", "", [
        Field("TX 101", "Henkilötunnus", "text", 1, "13105?-3O8T", True),
        Field("TX 102", "Sukunimi ja etunimet", "text", 1, "Virtanen Anna"),
        Field("TX 103", "Päiväys", "text", 1, "3.3.2026"),
        Field("CB 101|/Yes", "Haen ensimmäistä kertaa", "check", 1, "on", True),
    ], "2026-12-19T10:00:00")
    v = _filled(client, tmp_path, use_previous="on")
    assert v["TX 102"] == "Virtanen Anna"
    assert not v.get("TX 101") and not v.get("TX 103") and v.get("CB 101") in (None, "/Off")


def _two_people(client, tmp_path):
    from conftest import pid_of
    save_id(client)  # "Me"
    client.post("profiles/new", data={"label": "Anna"})
    anna = pid_of(tmp_path, "Anna")
    client.post("profile", data={"personal_id": "020202A934J", "first_name": "Anna"})
    client.post("profiles/select", data={"id": "me"})
    return anna


def test_preview_asks_who_the_form_is_for(tmp_path):
    client, _ = make_client(tmp_path, fetch=_fixture_fetch(tmp_path))
    anna = _two_people(client, tmp_path)
    html = client.get("forms/SV4").get_data(as_text=True)
    assert "Fill in for" in html and 'name="profile"' in html and "Anna" in html
    assert '<option value="me" selected>' in html  # the current person by default
    html = client.get(f"forms/SV4?profile={anna}").get_data(as_text=True)
    assert f'<option value="{anna}" selected>' in html
    assert f'<input type="hidden" name="profile" value="{anna}">' in html  # Fill uses the chosen person


def test_fill_uses_the_chosen_person_not_the_current_one(tmp_path):
    client, _ = make_client(tmp_path, fetch=_fixture_fetch(tmp_path))
    anna = _two_people(client, tmp_path)
    assert _filled(client, tmp_path, profile=anna)["TX 101"] == "020202A934J"
    assert _filled(client, tmp_path, profile="me")["TX 101"] == "010190-123M"


def test_previous_answers_follow_the_chosen_person(tmp_path):
    client, _ = make_client(tmp_path, fetch=_fixture_fetch(tmp_path))
    anna = _two_people(client, tmp_path)
    _store_previous(tmp_path, pid=anna)
    assert "Also using" not in client.get("forms/SV4?profile=me").get_data(as_text=True)
    assert "Also using" in client.get(f"forms/SV4?profile={anna}").get_data(as_text=True)
    assert _filled(client, tmp_path, profile=anna, use_previous="on")["CB 101"] == "/Yes"


def test_unknown_person_is_refused(tmp_path):
    client, _ = make_client(tmp_path, fetch=_fixture_fetch(tmp_path))
    assert client.get("forms/SV4?profile=nobody").status_code == 400
    assert client.post("forms/SV4/fill", data={"lang": "fi", "profile": "nobody"}).status_code == 400


def test_travel_asks_who_the_trip_is_for(tmp_path):
    import re
    fetch = _fixture_fetch(tmp_path)

    def sv4(url, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        c = canvas.Canvas(str(dest))
        c.acroForm.textfield(name="TX 1000", x=50, y=700, width=200, height=22)
        c.showPage()
        c.save()

    client, _ = make_client(tmp_path, fetch=sv4)
    anna = _two_people(client, tmp_path)
    assert 'name="profile"' in client.get("travel").get_data(as_text=True)
    html = client.post("travel", data={"profile": anna, "mode": "own_car", "provider": "public", "one_way_km": "42",
                                       "treatment_kela_reimbursable": "on"}).get_data(as_text=True)
    assert "pre-filled for Anna" in html
    out = tmp_path / "t.pdf"
    out.write_bytes(client.get("download/" + re.search(r'href="download/([^"]+)"', html).group(1)).data)
    assert PdfReader(out).get_fields()["TX 1000"].get("/V") == "020202A934J"


def test_details_typed_on_the_form_page_are_saved_to_the_profile(tmp_path):
    client, _ = make_client(tmp_path, fetch=_fixture_fetch(tmp_path))
    html = client.get("forms/SV4").get_data(as_text=True)
    assert 'name="p_personal_id"' in html and "Details for Me" in html
    r = client.post("forms/SV4/fill", data={"lang": "fi", "profile": "me", "p_personal_id": "010190-9123"})
    assert "profile=1" in r.headers["Location"]
    assert profile_store(tmp_path).load("me").personal_id == "010190-9123"
    out = tmp_path / "o.pdf"
    out.write_bytes(filled_download(client, r))
    assert PdfReader(out).get_fields()["TX 101"].get("/V") == "010190-9123"


def test_invalid_detail_is_refused_and_nothing_is_saved(tmp_path):
    client, _ = make_client(tmp_path, fetch=_fixture_fetch(tmp_path))
    r = client.post("forms/SV4/fill", data={"lang": "fi", "profile": "me", "p_personal_id": "010190-1234"})
    html = r.get_data(as_text=True)
    assert r.status_code == 400 and "Please check: Personal identity code" in html
    assert 'value="010190-1234"' in html  # what was typed is shown again
    assert profile_store(tmp_path).load("me").personal_id == ""
    assert app_store(tmp_path).list_for("me") == []


def test_filled_form_is_saved_as_an_application_of_that_person(tmp_path):
    client, _ = make_client(tmp_path, fetch=_fixture_fetch(tmp_path))
    anna = _two_people(client, tmp_path)
    r = client.post("forms/SV4/fill", data={"lang": "fi", "profile": anna})
    apps = app_store(tmp_path).list_for(anna)
    assert len(apps) == 1 and apps[0].form_code == "SV4" and app_store(tmp_path).list_for("me") == []
    assert next(f for f in apps[0].fields if f.name == "TX 101").value == "020202A934J"
    page = client.get(r.headers["Location"].replace("../../", "")).get_data(as_text=True)
    assert "saved to Anna's applications" in page and "Open the filled form" in page
    assert "SV 4" in client.get("profile").get_data(as_text=True)  # listed on Anna's Profile page


def test_saved_fill_is_offered_as_previous_answers_next_time(tmp_path):
    client, _ = make_client(tmp_path, fetch=_fixture_fetch(tmp_path))
    save_id(client)
    _store_previous(tmp_path)
    client.post("forms/SV4/fill", data={"lang": "fi", "profile": "me", "use_previous": "on"})
    latest = app_store(tmp_path).latest_for("me", "SV4")
    assert next(f for f in latest.fields if f.name == "CB 101|/Yes").value == "on"


def test_travel_sv4_is_saved_as_an_application(tmp_path):
    def sv4(url, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        c = canvas.Canvas(str(dest))
        c.acroForm.textfield(name="TX 1000", x=50, y=700, width=200, height=22)
        c.showPage()
        c.save()

    client, _ = make_client(tmp_path, fetch=sv4)
    save_id(client)
    client.post("travel", data={"profile": "me", "mode": "own_car", "provider": "public", "one_way_km": "42",
                                "treatment_kela_reimbursable": "on"})
    apps = app_store(tmp_path).list_for("me")
    assert len(apps) == 1 and apps[0].form_code == "SV4"


def test_after_a_typing_error_the_page_still_points_at_the_right_addresses(tmp_path):
    client, _ = make_client(tmp_path, fetch=_fixture_fetch(tmp_path))
    html = client.post("forms/SV4/fill", data={"lang": "fi", "profile": "me", "p_personal_id": "bad"}).get_data(as_text=True)
    assert 'action="../../forms/SV4/fill"' in html and 'action="../../forms/SV4"' in html
    html = client.get("forms/SV4").get_data(as_text=True)
    assert 'action="../forms/SV4/fill"' in html
