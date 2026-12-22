import io
import os
import re
import stat
import threading

from conftest import app_store, make_client, pid_of, profile_store, sealer_for
from kelahelper.applications import ApplicationStore, Field
from kelahelper.reader import ReadResult

JPG = b"\xff\xd8\xff\xe0" + b"0" * 100


def result(code="SV4"):
    return ReadResult(code, "02.23", "fi", "", [
        Field("TX 1", "Henkilötunnus", "text", 1, "131052-308T"),
        Field("TX 2", "Puhelinnumero", "text", 1, "", True),
        Field("CB 1|/Yes", "Haen ensimmäistä kertaa", "check", 2, "on"),
    ] if code else [], {"personal_id": "131052-308T", "email": "old@example.fi"},
        [] if code else ["Could not recognise the form"])


def client_with(tmp_path, res=None, seen=None, **kw):
    def reader(files, hint):
        if seen is not None:
            seen["hint"] = hint
        return res or result()
    return make_client(tmp_path, reader=reader, **kw)


def upload(client, files=None, **data):
    files = files if files is not None else [(io.BytesIO(JPG), "p1.jpg")]
    return client.post("scan", data={"file": files, "keep": "on", **data}, content_type="multipart/form-data")


def store(tmp_path):
    d = tmp_path / "data"
    return app_store(tmp_path)


def job_url(r):
    loc = r.headers["Location"]
    assert re.fullmatch(r"scan/job/[0-9a-f]{32}", loc), loc
    return loc


def test_scan_page_says_who_and_what_is_kept(tmp_path):
    client, _ = client_with(tmp_path)
    client.post("profiles/new", data={"label": "Anna"})
    html = client.get("scan").get_data(as_text=True)
    assert "Saving to" in html and "<strong>Anna</strong>" in html
    assert "keep the original file" in html and "nothing is kept" not in html
    assert '<input type="checkbox" name="keep">' in html  # off unless the person asks
    assert 'name="form"' in html and "Recognise it for me" in html
    assert 'multiple' in html


def test_upload_redirects_to_job_and_shows_review(tmp_path):
    client, _ = client_with(tmp_path)
    url = job_url(upload(client))
    html = client.get(url).get_data(as_text=True)
    assert 'value="131052-308T"' in html and "Henkilötunnus" in html
    assert re.search(r'<input type="checkbox" name="c2"[^>]*checked', html)
    assert "check this" in html
    assert store(tmp_path).list_for("me") == []


def test_waiting_page_refreshes_while_reading(tmp_path):
    gate = threading.Event()

    def slow(files, hint):
        gate.wait(5)
        return result()

    client, _ = make_client(tmp_path, reader=slow, background=True)
    url = job_url(upload(client))
    html = client.get(url).get_data(as_text=True)
    gate.set()
    assert 'http-equiv="refresh"' in html and "Reading your file" in html


def save(client, url, **data):
    form = {"profile": "me", "form_code": "SV 4", "form_date": "2026-03-03", "v0": "131052-308T", "v1": "040 123 4567"}
    form.update(data)
    return client.post(url + "/save", data=form)


def test_save_stores_edited_values_and_ticks(tmp_path):
    client, _ = client_with(tmp_path)
    url = job_url(upload(client))
    r = save(client, url)  # c2 not sent: unticked
    apps = store(tmp_path).list_for("me")
    assert len(apps) == 1
    a = apps[0]
    assert (a.form_code, a.form_date) == ("SV4", "2026-03-03")
    assert [f.value for f in a.fields] == ["131052-308T", "040 123 4567", ""]
    assert r.headers["Location"] == f"../../../applications/{a.id}?saved=1"
    assert client.get(url).status_code == 404  # job gone


def test_save_goes_to_person_on_review_page_not_session(tmp_path):
    client, _ = client_with(tmp_path)
    client.post("profiles/new", data={"label": "Anna"})  # Anna is now active
    url = job_url(upload(client))
    anna = pid_of(tmp_path, "Anna")
    assert f'value="{anna}" selected' in client.get(url).get_data(as_text=True)
    client.post("profiles/select", data={"id": "me"})  # switched in another tab
    save(client, url, profile=anna)
    assert len(store(tmp_path).list_for(anna)) == 1 and store(tmp_path).list_for("me") == []


def test_save_applies_only_opted_in_profile_values(tmp_path):
    client, _ = client_with(tmp_path)
    url = job_url(upload(client))
    html = client.get(url).get_data(as_text=True)
    assert "old@example.fi" in html
    save(client, url, use_personal_id="on", personal_id="131052-308T", email="old@example.fi")
    p = profile_store(tmp_path).load("me")
    assert p.personal_id == "131052-308T" and p.email == ""


def test_save_rejects_invalid_profile_values(tmp_path):
    client, _ = client_with(tmp_path)
    url = job_url(upload(client))
    save(client, url, use_personal_id="on", personal_id="010190-123A")
    assert profile_store(tmp_path).load("me").personal_id == ""


def test_discard_stores_nothing_and_removes_job(tmp_path):
    client, _ = client_with(tmp_path)
    url = job_url(upload(client))
    r = client.post(url + "/discard")
    assert r.headers["Location"] == "../../../scan"
    assert store(tmp_path).list_for("me") == [] and client.get(url).status_code == 404
    assert not list((tmp_path / "data" / "jobs").iterdir())


def test_keep_off_stores_no_original(tmp_path):
    client, _ = client_with(tmp_path)
    url = job_url(client.post("scan", data={"file": [(io.BytesIO(JPG), "p.jpg")]}, content_type="multipart/form-data"))
    save(client, url)
    assert store(tmp_path).list_for("me")[0].originals == []
    assert [p for p in (tmp_path / "data").rglob("*.jpg")] == []


def test_keep_on_stores_original_private(tmp_path):
    client, _ = client_with(tmp_path)
    save(client, job_url(upload(client)))
    a = store(tmp_path).list_for("me")[0]
    assert store(tmp_path).original_bytes(a.id, a.originals[0]) == JPG
    p = tmp_path / "data" / "originals" / str(a.id) / a.originals[0]
    assert p.read_bytes().startswith(b"KH2") and stat.S_IMODE(p.stat().st_mode) == 0o600


def test_several_large_photos_accepted(tmp_path):
    client, _ = client_with(tmp_path)
    big = JPG + b"0" * (5 * 1024 * 1024)
    r = upload(client, [(io.BytesIO(big), f"p{i}.jpg") for i in range(3)])
    assert r.status_code == 302


def test_seven_files_rejected(tmp_path):
    client, _ = client_with(tmp_path)
    r = upload(client, [(io.BytesIO(JPG), f"p{i}.jpg") for i in range(7)])
    assert r.status_code == 400 and "up to 6" in r.get_data(as_text=True)


def test_no_file_or_wrong_type_is_a_400(tmp_path):
    client, _ = client_with(tmp_path)
    assert client.post("scan", data={}, content_type="multipart/form-data").status_code == 400
    assert upload(client, [(io.BytesIO(b"just text"), "a.txt")]).status_code == 400


def test_oversized_upload_is_rejected(tmp_path):
    client, _ = client_with(tmp_path)
    r = upload(client, [(io.BytesIO(b"%PDF" + b"0" * (41 * 1024 * 1024)), "big.pdf")])
    assert r.status_code == 413


def test_chosen_form_is_passed_to_reader(tmp_path):
    seen = {}
    client, _ = client_with(tmp_path, seen=seen)
    upload(client, form="SV 4 – Matkakorvaus", lang="fi")
    assert seen["hint"] == ("SV4", "fi")


def test_no_chosen_form_passes_no_hint(tmp_path):
    seen = {}
    client, _ = client_with(tmp_path, seen=seen)
    upload(client, form="")
    assert seen["hint"] is None


def test_unknown_chosen_form_rejected(tmp_path):
    client, _ = client_with(tmp_path)
    r = upload(client, form="ZZ 99")
    assert r.status_code == 400 and "Unknown form" in r.get_data(as_text=True)


def test_scan_page_prefills_form_from_query(tmp_path):
    client, _ = client_with(tmp_path)
    html = client.get("scan?form=SV4&lang=en").get_data(as_text=True)
    assert re.search(r'name="form"[^>]*value="SV 4 – ', html)
    assert re.search(r'value="en"\s+checked', html)


def test_unrecognised_form_review_asks_for_form(tmp_path):
    client, _ = client_with(tmp_path, res=result(code=None))
    html = client.get(job_url(upload(client))).get_data(as_text=True)
    assert "Could not recognise the form" in html
    assert re.search(r'name="form_code"[^>]*value=""', html)


def test_unknown_job_404(tmp_path):
    client, _ = client_with(tmp_path)
    assert client.get("scan/job/" + "0" * 32).status_code == 404
    assert client.post("scan/job/" + "0" * 32 + "/save", data={}).status_code == 404


def test_old_jobs_are_cleaned_when_the_app_starts(tmp_path):
    import json
    import time
    client, _ = client_with(tmp_path)
    url = job_url(upload(client))
    meta = tmp_path / "data" / "jobs" / url.rsplit("/", 1)[1] / "job.json"
    old = time.time() - 90000
    os.utime(meta.parent, (old, old))  # the app starts locked, so it judges age by the folder's time
    client_with(tmp_path, unlocked=False)  # restart
    assert not meta.parent.exists()


def test_deleting_person_discards_their_pending_upload(tmp_path):
    client, _ = client_with(tmp_path)
    client.post("profiles/new", data={"label": "Anna"})
    url = job_url(upload(client))
    client.post(f"profiles/{pid_of(tmp_path, 'Anna')}/delete")
    assert client.get(url).status_code == 404


def test_unknown_form_code_on_review_keeps_the_upload_and_what_was_typed(tmp_path):
    client, _ = client_with(tmp_path)
    url = job_url(upload(client))
    r = save(client, url, form_code="hmm", v1="typed", use_email="on")
    html = r.get_data(as_text=True)
    assert r.status_code == 400 and 'value="typed"' in html and re.search(r'name="use_email" checked', html)
    assert f'action="../../../{url}/save"' in html and store(tmp_path).list_for("me") == []
    assert client.get(url).status_code == 200
