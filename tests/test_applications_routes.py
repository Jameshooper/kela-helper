import re

from conftest import app_store, make_client, profile_store, sealer_for
from kelahelper.applications import ApplicationStore, Field


def store(tmp_path):
    d = tmp_path / "data"
    return app_store(tmp_path)


def add(tmp_path, pid="me", originals=None):
    return store(tmp_path).add(pid, "SV4", "02.23", "fi", "2026-03-03", [
        Field("TX 1", "Henkilötunnus", "text", 1, "131052-308T"),
        Field("TX 2", "Puhelinnumero", "text", 1, "", True),
        Field("CB 1|/Yes", "Haen ensimmäistä kertaa", "check", 2, ""),
    ], "2026-12-19T10:00:00", originals=originals)


def test_profile_lists_only_this_persons_applications(tmp_path):
    client, _ = make_client(tmp_path)
    mine = add(tmp_path)
    client.post("profiles/new", data={"label": "Anna"})
    other = add(tmp_path, "anna")
    client.post("profiles/select", data={"id": "me"})
    html = client.get("profile").get_data(as_text=True)
    assert f'href="applications/{mine}"' in html and f'href="applications/{other}"' not in html
    assert "SV 4" in html and "3 Mar 2026" in html


def test_profile_without_applications_points_to_scan(tmp_path):
    client, _ = make_client(tmp_path)
    html = client.get("profile").get_data(as_text=True)
    assert "No saved applications yet" in html and 'href="scan"' in html


def test_application_page_shows_all_fields_and_ticks(tmp_path):
    client, _ = make_client(tmp_path)
    i = add(tmp_path)
    html = client.get(f"applications/{i}").get_data(as_text=True)
    assert 'value="131052-308T"' in html and "Puhelinnumero" in html and "Haen ensimmäistä kertaa" in html
    assert 'name="c2"' in html and "check this" in html and 'value="2026-03-03"' in html


def test_edit_fills_missing_value_and_ticks_box(tmp_path):
    client, _ = make_client(tmp_path)
    i = add(tmp_path)
    r = client.post(f"applications/{i}", data={"profile": "me", "form_code": "SV 4", "form_date": "2026-03-04",
                                              "v0": "131052-308T", "v1": "040 123 4567", "c2": "on"})
    assert r.status_code == 302 and r.headers["Location"] == f"{i}?saved=1"
    a = store(tmp_path).get(i)
    assert [f.value for f in a.fields] == ["131052-308T", "040 123 4567", "on"] and a.form_date == "2026-03-04"


def test_delete_application(tmp_path):
    client, _ = make_client(tmp_path)
    i = add(tmp_path)
    r = client.post(f"applications/{i}/delete")
    assert r.headers["Location"] == "../../profile" and store(tmp_path).get(i) is None


def test_download_original(tmp_path):
    client, _ = make_client(tmp_path)
    photo = tmp_path / "in-1.jpg"
    photo.write_bytes(sealer_for(tmp_path).seal(b"\xff\xd8photo", "jobs/j1/in-1.jpg"))  # pending uploads are sealed
    i = add(tmp_path, originals=[("jobs/j1/in-1.jpg", photo)])
    html = client.get(f"applications/{i}").get_data(as_text=True)
    assert f'href="{i}/original/page-1.jpg"' in html
    r = client.get(f"applications/{i}/original/page-1.jpg")
    assert r.data == b"\xff\xd8photo" and "attachment" in r.headers["Content-Disposition"]


def test_original_rejects_traversal(tmp_path):
    client, _ = make_client(tmp_path)
    i = add(tmp_path)
    assert client.get(f"applications/{i}/original/..%2Fapplications.db").status_code == 404
    assert client.get(f"applications/{i}/original/page-1.jpg").status_code == 404


def test_missing_application_404(tmp_path):
    client, _ = make_client(tmp_path)
    assert client.get("applications/99").status_code == 404
    assert client.post("applications/99", data={"profile": "me"}).status_code == 404
