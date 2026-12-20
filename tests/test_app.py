import re
import shutil
from datetime import date
from pathlib import Path


from conftest import app_store, make_client, pid_of, profile_store, sealer_for

TAXI = {"mode": "taxi", "provider": "public", "one_way_km": "30", "treatment_kela_reimbursable": "on"}
CAR250 = {"mode": "own_car", "provider": "public", "one_way_km": "250", "treatment_kela_reimbursable": "on"}


def test_profile_post_saves_and_redirects(tmp_path: Path):
    client, app = make_client(tmp_path)
    r = client.post("profile", data={"first_name": "Äijä", "last_name": "Öberg", "email": "a@x.fi"})
    assert r.status_code == 302
    p = profile_store(tmp_path).load("me")
    assert p.first_name == "Äijä" and p.email == "a@x.fi"


def test_travel_post_taxi_shows_book_taxi_and_no_form_download(tmp_path: Path):
    client, _ = make_client(tmp_path)
    page = client.post("travel", data=TAXI).get_data(as_text=True)
    assert "Kela taxi number" in page
    assert 'href="download/' not in page


def test_travel_post_own_car_offers_filled_sv4_when_fetched(tmp_path: Path, blank_form: Path):
    def fetch(url, dest):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(blank_form, dest)
        return Path(dest)

    client, _ = make_client(tmp_path, fetch=fetch)
    page = client.post("travel", data=CAR250).get_data(as_text=True)
    assert 'href="download/' in page and "SV 67" in page and "Tee hakemus" in page


def test_travel_still_gives_checklist_when_form_download_fails(tmp_path: Path):
    def fetch(url, dest):
        raise ValueError("no network")

    client, _ = make_client(tmp_path, fetch=fetch)
    page = client.post("travel", data=CAR250).get_data(as_text=True)
    assert "Tee hakemus" in page and "could not download" in page.lower()


def test_stale_playbook_shows_verify_warning(tmp_path: Path):
    client, _ = make_client(tmp_path, today=date(2027, 6, 1))
    assert "verify against kela.fi" in client.post("travel", data=TAXI).get_data(as_text=True).lower()


def test_fresh_playbook_has_no_warning(tmp_path: Path):
    client, _ = make_client(tmp_path)
    assert "verify against kela.fi" not in client.post("travel", data=TAXI).get_data(as_text=True).lower()


def test_pages_use_relative_links_only(tmp_path: Path):
    client, _ = make_client(tmp_path)
    pages = [client.get("/").get_data(as_text=True), client.get("profile").get_data(as_text=True),
             client.get("travel").get_data(as_text=True), client.post("travel", data=TAXI).get_data(as_text=True)]
    for html in pages:
        for value in re.findall(r'(?:href|action|src)="([^"]*)"', html):
            assert not value.startswith("/"), value
            assert not value.startswith("http") or value.startswith("https://www.kela.fi"), value


def test_download_rejects_path_traversal(tmp_path: Path):
    client, _ = make_client(tmp_path)
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data" / "profiles" / "me.json").write_text("{}", encoding="utf-8")
    assert client.get("download/..%2Fprofile.json").status_code == 404


def test_track_records_deadline_and_home_lists_it(tmp_path: Path):
    client, _ = make_client(tmp_path, today=date(2027, 2, 20))
    client.post("track", data={"benefit_id": "sv4", "paid_on": "2026-08-31"})
    home = client.get("/").get_data(as_text=True)
    assert "2027-02-28" in home


def test_create_app_from_env_uses_data_dir(tmp_path: Path, monkeypatch):
    from kelahelper.app import create_app_from_env

    monkeypatch.setenv("KELA_DATA_DIR", str(tmp_path / "d"))
    app = create_app_from_env()
    assert (tmp_path / "d" / "tracker.db").exists()
    assert app.test_client().get("/").status_code == 302


import os
import time

import pytest


@pytest.mark.parametrize("km", ["", "0", "-5", "nan", "inf", "abc"])
def test_own_car_rejects_missing_or_invalid_distance(tmp_path: Path, km: str):
    client, _ = make_client(tmp_path)
    r = client.post("travel", data={**CAR250, "one_way_km": km})
    assert r.status_code == 400 and "distance" in r.get_data(as_text=True).lower()


@pytest.mark.parametrize("mode", ["taxi", "public", "own_car"])
@pytest.mark.parametrize("km", ["-5", "5001", "1e9"])
def test_no_mode_accepts_negative_or_huge_distance(tmp_path: Path, mode: str, km: str):
    client, _ = make_client(tmp_path)
    r = client.post("travel", data={**CAR250, "mode": mode, "one_way_km": km})
    assert r.status_code == 400


def test_unknown_mode_or_provider_is_refused(tmp_path: Path):
    client, _ = make_client(tmp_path)
    assert client.post("travel", data={**CAR250, "mode": "rocket"}).status_code == 400
    assert client.post("travel", data={**CAR250, "provider": "x"}).status_code == 400


def test_taxi_does_not_need_a_distance(tmp_path: Path):
    client, _ = make_client(tmp_path)
    assert client.post("travel", data={**TAXI, "one_way_km": ""}).status_code == 200


def test_corrupt_cached_form_is_replaced_not_a_500(tmp_path: Path, blank_form: Path):
    forms = tmp_path / "data" / "forms"
    forms.mkdir(parents=True)
    (forms / "SV4e.pdf").write_bytes(b"%PDF-1.7 truncated garbage")

    def fetch(url, dest):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(blank_form, dest)
        return Path(dest)

    client, _ = make_client(tmp_path, fetch=fetch)
    r = client.post("travel", data=CAR250)
    assert r.status_code == 200 and 'href="download/' in r.get_data(as_text=True)


def test_old_cached_form_is_refetched_but_fresh_one_is_not(tmp_path: Path, blank_form: Path):
    calls = []

    def fetch(url, dest):
        calls.append(url)
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(blank_form, dest)
        return Path(dest)

    client, _ = make_client(tmp_path, fetch=fetch)
    client.post("travel", data=CAR250)
    client.post("travel", data=CAR250)
    assert len(calls) == 1
    cached = tmp_path / "data" / "forms" / "SV4e.pdf"
    old = time.time() - 3 * 86400
    os.utime(cached, (old, old))
    client.post("travel", data=CAR250)
    assert len(calls) == 2


def test_filled_pdfs_are_private_and_old_ones_removed(tmp_path: Path, blank_form: Path):
    def fetch(url, dest):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(blank_form, dest)
        return Path(dest)

    client, _ = make_client(tmp_path, fetch=fetch)
    filled = tmp_path / "data" / "filled"
    filled.mkdir(parents=True, exist_ok=True)
    stale = filled / "SV4-old.pdf"
    stale.write_bytes(b"%PDF old")
    old = time.time() - 2 * 86400
    os.utime(stale, (old, old))
    client.post("travel", data=CAR250)
    assert not stale.exists()
    import stat
    files = list(filled.glob("SV4-*.pdf"))
    assert len(files) == 1 and stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert stat.S_IMODE(filled.stat().st_mode) == 0o700
    assert files[0].read_bytes().startswith(b"KH2")  # sealed on disk
    r = client.get(f"download/{files[0].name}")
    assert r.data.startswith(b"%PDF") and "attachment" in r.headers["Content-Disposition"]


def test_travel_and_taxi_not_linked_and_profile_named_profile(tmp_path):
    client, _ = make_client(tmp_path)
    home = client.get("/").get_data(as_text=True)
    assert 'href="travel"' not in home and "Travel and taxi" not in home
    assert "Your details" not in home and '<span class="tile-title">Profile</span>' in home
    profile = client.get("profile").get_data(as_text=True)
    assert "<h1>Profile</h1>" in profile and "Your details" not in profile


def test_deleting_person_deletes_their_applications(tmp_path):
    from kelahelper.applications import ApplicationStore, Field
    client, _ = make_client(tmp_path)
    client.post("profiles/new", data={"label": "Anna"})
    d = tmp_path / "data"
    s = app_store(tmp_path)
    anna = pid_of(tmp_path, "Anna")
    s.add(anna, "SV4", "", "fi", "", [Field("TX 1", "x", "text", 1, "v")], "2026-12-19T10:00:00")
    client.post(f"profiles/{anna}/delete")
    assert s.list_for(anna) == []
