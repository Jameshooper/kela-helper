"""Filling a new application: nothing lost, and the PDF can always be made and found again."""
import re

from pypdf import PdfReader

from conftest import app_store, make_client, profile_store
from kelahelper.applications import Field
from test_forms_routes import _filled, _fixture_fetch, _store_previous, save_id
from test_mcp import call


def start(tmp_path, **kw):
    client, app = make_client(tmp_path, fetch=_fixture_fetch(tmp_path), **kw)
    save_id(client)
    return client


def fill(client, **data):
    r = client.post("forms/SV4/fill", data={"lang": "fi", "profile": "me", **data})
    return int(re.search(r"applications/(\d+)", r.headers["Location"]).group(1))


def values(client, tmp_path, html):
    out = tmp_path / "v.pdf"
    out.write_bytes(client.get("download/" + re.search(r'download/([^"]+)"', html).group(1)).data)
    return {k: v.get("/V") for k, v in PdfReader(out).get_fields().items()}


def edit(client, tmp_path, app_id, then="", **changed):
    a = app_store(tmp_path).get(app_id)
    data = {"profile": a.profile_id, "form_code": "SV 4", "form_date": a.form_date, "then": then}
    for i, f in enumerate(a.fields):
        v = changed.get(f.name.split("|")[0].replace(" ", ""), f.value)
        data[f"{'c' if f.kind == 'check' else 'v'}{i}"] = v
    return client.post(f"applications/{app_id}", data=data)


def test_clearing_a_detail_leaves_the_box_blank_but_keeps_the_profile(tmp_path):
    client = start(tmp_path)
    _store_previous(tmp_path)
    v = _filled(client, tmp_path, p_personal_id="", use_previous="on")
    assert not v.get("TX 101")
    assert profile_store(tmp_path).load("me").personal_id == "010190-123M"


def test_a_fill_with_only_profile_details_does_not_hide_older_answers(tmp_path):
    client = start(tmp_path)
    _store_previous(tmp_path)
    fill(client)
    html = client.get("forms/SV4").get_data(as_text=True)
    assert "Also using your SV 4 of 3 Mar 2026" in html


def test_profile_page_refuses_an_invalid_id_and_keeps_what_was_typed(tmp_path):
    client = start(tmp_path)
    r = client.post("profile", data={"personal_id": "010190-1234", "first_name": "Uusi"})
    html = r.get_data(as_text=True)
    assert r.status_code == 400 and "Please check: Personal identity code" in html
    assert 'value="010190-1234"' in html and 'value="Uusi"' in html
    assert profile_store(tmp_path).load("me").first_name == "A"


def test_an_unknown_form_code_is_refused_and_edits_are_shown_again(tmp_path):
    client = start(tmp_path)
    i = fill(client)
    r = client.post(f"applications/{i}", data={"profile": "me", "form_code": "SV4 travel", "v0": "typed"})
    html = r.get_data(as_text=True)
    assert r.status_code == 400 and "form code" in html and 'value="SV4 travel"' in html and 'value="typed"' in html
    assert app_store(tmp_path).get(i).form_code == "SV4"


def test_filled_form_is_a_draft_and_its_pdf_stays_reachable(tmp_path):
    client = start(tmp_path)
    i = fill(client)
    assert app_store(tmp_path).get(i).status == "draft"
    assert values(client, tmp_path, client.get(f"applications/{i}").get_data(as_text=True))["TX 101"] == "010190-123M"


def test_answers_typed_in_the_app_reach_the_pdf(tmp_path):
    client = start(tmp_path)
    i = fill(client)
    r = edit(client, tmp_path, i, then="pdf", TX102="Virtanen Anna", TX103="19.12.2026", CB102="on")
    assert r.status_code == 302 and r.headers["Location"] == f"{i}?saved=pdf"
    v = values(client, tmp_path, client.get(f"applications/{i}?saved=pdf").get_data(as_text=True))
    assert v["TX 102"] == "Virtanen Anna" and v["TX 103"] == "19.12.2026" and v["CB 102"] == "/Yes"


def test_an_outdated_pdf_is_no_longer_offered_after_an_edit(tmp_path):
    client = start(tmp_path)
    i = fill(client)
    edit(client, tmp_path, i, TX102="Virtanen Anna")
    html = client.get(f"applications/{i}").get_data(as_text=True)
    assert "download/" not in html and "Save and make the PDF" in html


def test_no_pdf_when_the_answers_belong_to_another_form(tmp_path):
    client = start(tmp_path)
    i = app_store(tmp_path).add("me", "SV4", "", "fi", "", [Field("TX 101", "Työnantaja", "text", 1, "Oy"),
                                                            Field("TX 102", "Palkka", "text", 1, "1")], "2026-12-19T10:00:00")
    r = edit(client, tmp_path, i, then="pdf")
    html = client.get("applications/" + r.headers["Location"]).get_data(as_text=True)
    assert "do not match" in html and "download/" not in html


def test_no_pdf_when_kela_cannot_be_reached_but_the_answers_are_saved(tmp_path):
    def down(url, dest):
        raise OSError("down")
    client, _ = make_client(tmp_path, fetch=down)
    i = app_store(tmp_path).add("me", "SV4", "", "fi", "", [Field("TX 101", "Nimi", "text", 1, "")], "2026-12-19T10:00:00")
    r = edit(client, tmp_path, i, then="pdf", TX101="Anna")
    html = client.get("applications/" + r.headers["Location"]).get_data(as_text=True)
    assert "Your answers are saved" in html and app_store(tmp_path).get(i).fields[0].value == "Anna"


def test_mark_as_sent_and_back(tmp_path):
    client = start(tmp_path)
    i = fill(client)
    assert "Mark as sent" in client.get(f"applications/{i}").get_data(as_text=True)
    r = client.post(f"applications/{i}/status", data={"status": "sent"})
    assert r.headers["Location"] == f"../{i}" and app_store(tmp_path).get(i).status == "sent"
    assert '<span class="badge">Sent</span>' in client.get("profile").get_data(as_text=True)
    client.post(f"applications/{i}/status", data={"status": "draft"})
    assert app_store(tmp_path).get(i).status == "draft"
    assert client.post(f"applications/{i}/status", data={"status": "x"}).status_code == 400
    assert client.post("applications/99/status", data={"status": "sent"}).status_code == 404


def test_home_and_form_page_lead_back_to_a_draft(tmp_path):
    client = start(tmp_path)
    i = fill(client)
    assert f'href="applications/{i}"' in client.get("/").get_data(as_text=True)
    assert f'href="../applications/{i}"' in client.get("forms/SV4").get_data(as_text=True)
    client.post(f"applications/{i}/status", data={"status": "sent"})
    assert f"applications/{i}" not in client.get("/").get_data(as_text=True)
    assert f"applications/{i}" not in client.get("forms/SV4").get_data(as_text=True)


def test_a_form_claude_prepares_is_a_draft_in_the_app(tmp_path):
    client = start(tmp_path)
    token = re.search(r"kh_[\w-]+", client.post("mcp-token", data={"pin": "1234567890"}).get_data(as_text=True)).group(0)
    r = call(client.application.test_client(), token, "prepare_form", {"form_code": "SV4", "profile_id": "me"})
    a = app_store(tmp_path).list_for("me")[0]
    assert a.status == "draft" and "010190" not in str(r) and "Home" in r["where"]
    assert values(client, tmp_path, client.get(f"applications/{a.id}").get_data(as_text=True))["TX 101"] == "010190-123M"


def test_applications_saved_before_statuses_still_open(tmp_path):
    client = start(tmp_path)
    s = app_store(tmp_path)
    _store_previous(tmp_path)
    a = s.list_for("me")[0]
    assert a.status == "" and a.pdf == ""
    assert client.get(f"applications/{a.id}").status_code == 200


def test_deleting_a_profile_warns_about_its_applications(tmp_path):
    client = start(tmp_path)
    client.post("profiles/new", data={"label": "Anna"})
    assert "saved applications" in re.search(r'data-confirm="(Delete this profile[^"]*)"', client.get("profile").get_data(as_text=True)).group(1)


def test_a_filled_form_starts_at_page_1(tmp_path):
    client = start(tmp_path)
    html = client.get(f"applications/{fill(client)}").get_data(as_text=True)
    assert "Page 1<" in html and "Page 0<" not in html


def test_a_draft_saved_by_an_older_version_still_makes_a_pdf(tmp_path):
    client = start(tmp_path)  # 0.4 counted a filled form's pages from 0
    i = app_store(tmp_path).add("me", "SV4", "", "fi", "", [Field("TX 101", "Henkilötunnus", "text", 0, "131052-308T")], "2026-12-19T10:00:00")
    assert edit(client, tmp_path, i, then="pdf").headers["Location"] == f"{i}?saved=pdf"
