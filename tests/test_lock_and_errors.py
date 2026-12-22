"""What is typed survives the idle lock, the way back afterwards, and pages for when something goes wrong."""
import io

import pytest

from conftest import PIN, kela, make_client, profile_store
from test_scan_routes import JPG, client_with, job_url, upload

JSON = {"Accept": "application/json"}


def clocked(tmp_path, **kw):
    t = [0.0]
    client, app = make_client(tmp_path, clock=lambda: t[0], **kw)
    return client, app, t


# --- staying open while somebody types, and unlocking without leaving the page

def test_session_check_keeps_the_app_open(tmp_path):
    client, _, t = clocked(tmp_path)
    for _ in range(4):
        t[0] += 600
        r = client.get("session").get_json()
        assert r["open"] is True and r["csrf"]
    assert client.get("profile").status_code == 200


def test_session_check_says_locked_and_does_not_open(tmp_path):
    client, app, t = clocked(tmp_path)
    t[0] += 1000
    assert client.get("session").get_json()["open"] is False
    assert not kela(app)["vault"].unlocked()
    assert client.get("profile").status_code == 302


def test_unlock_from_within_a_page(tmp_path):
    client, _, t = clocked(tmp_path)
    t[0] += 1000
    client.get("session")
    r = client.post("unlock", data={"pin": "0000000000"}, headers=JSON)
    assert r.status_code == 401 and "Wrong PIN" in r.get_json()["error"]
    r = client.post("unlock", data={"pin": PIN}, headers=JSON)
    assert r.status_code == 200
    with client.session_transaction() as s:
        assert r.get_json() == {"open": True, "csrf": s["csrf"]}
    assert client.get("profile").status_code == 200


def test_unlock_from_within_a_page_needs_the_token(tmp_path):
    client, _, t = clocked(tmp_path)
    t[0] += 1000
    assert client.post("unlock", data={"pin": PIN, "csrf": "wrong"}, headers=JSON).status_code == 403


def test_recovery_code_not_yet_shown_is_not_lost_by_an_in_page_unlock(tmp_path):
    from kelahelper.keys import create_keys, recovery_pending
    client, _ = make_client(tmp_path, unlocked=False)
    create_keys(tmp_path / "data", PIN)  # a new key whose code nobody has seen
    client.post("unlock", data={"pin": PIN}, headers=JSON)
    assert recovery_pending(tmp_path / "data")


@pytest.mark.parametrize("path", ["profile", "scan"])
def test_pages_with_typing_offer_to_unlock_in_place(tmp_path, path):
    client, _ = make_client(tmp_path)
    html = client.get(path).get_data(as_text=True)
    assert "data-keep" in html and '<dialog id="unlock-box"' in html


def test_unlock_page_has_no_second_pin_box(tmp_path):
    client, _ = make_client(tmp_path, unlocked=False)
    assert "<dialog" not in client.get("unlock").get_data(as_text=True)


# --- the right person after a lock

def two_people(client):
    client.post("profiles/new", data={"label": "Anna"})
    with client.session_transaction() as s:
        return s["profile"]


def test_the_chosen_person_is_kept_over_an_idle_lock(tmp_path):
    client, _, t = clocked(tmp_path)
    anna = two_people(client)
    t[0] += 1000
    client.get("profile")
    client.post("unlock", data={"pin": PIN})
    with client.session_transaction() as s:
        assert s["profile"] == anna


def test_profile_is_saved_for_the_person_on_the_page(tmp_path):
    client, _ = make_client(tmp_path)
    anna = two_people(client)
    html = client.get("profile").get_data(as_text=True)
    assert f'<input type="hidden" name="profile" value="{anna}">' in html
    client.post("lock")
    client.post("unlock", data={"pin": PIN})  # "Lock now" forgets the person
    client.post("profile", data={"profile": anna, "first_name": "Anna"})
    assert profile_store(tmp_path).load(anna).first_name == "Anna"
    assert profile_store(tmp_path).load("me").first_name == ""
    assert client.post("profile", data={"profile": "nobody", "first_name": "X"}).status_code == 400


def test_upload_is_read_for_the_person_on_the_page(tmp_path):
    client, _ = client_with(tmp_path)
    anna = two_people(client)
    client.post("lock")
    client.post("unlock", data={"pin": PIN})
    url = job_url(upload(client, profile=anna))
    client.post("profiles/select", data={"id": "me", "next": ""})
    assert url not in client.get("/").get_data(as_text=True)
    client.post("profiles/select", data={"id": anna, "next": ""})
    assert url in client.get("/").get_data(as_text=True)


# --- the way back after unlocking

@pytest.mark.parametrize("path", ["profile", "forms", "applications/1", "forms/SV4?lang=en", "scan"])
def test_unlocking_returns_to_the_page_asked_for(tmp_path, path):
    client, _ = make_client(tmp_path, unlocked=False)
    client.get(path)
    assert client.post("unlock", data={"pin": PIN}).headers["Location"] == "./" + path


def test_unlocking_returns_home_after_home_or_other_things(tmp_path):
    client, _ = make_client(tmp_path, unlocked=False)
    client.get("profile")
    client.get("forms/SV4/pages/1.png")  # a picture is not a page to return to
    client.get("/")  # the last page asked for wins
    assert client.post("unlock", data={"pin": PIN}).headers["Location"] == "./"


def test_return_address_is_used_once(tmp_path):
    client, _ = make_client(tmp_path, unlocked=False)
    client.get("profile")
    client.post("unlock", data={"pin": PIN})
    client.post("lock")
    assert client.post("unlock", data={"pin": PIN}).headers["Location"] == "./"


def test_home_and_scan_link_to_an_upload_waiting_for_review(tmp_path):
    client, _ = client_with(tmp_path)
    assert "Waiting for your check" not in client.get("/").get_data(as_text=True)
    url = job_url(upload(client))
    for page in ("/", "scan"):
        html = client.get(page).get_data(as_text=True)
        assert "Waiting for your check" in html and f'href="{url}"' in html, page
    assert "SV 4" in client.get("/").get_data(as_text=True)
    two_people(client)
    assert url not in client.get("/").get_data(as_text=True)  # somebody else's upload


# --- error pages

@pytest.mark.parametrize("path,back", [("nothing-here", "./"), ("applications/99", "../"), ("scan/job/x", "../../")])
def test_missing_page_has_a_way_back(tmp_path, path, back):
    client, _ = make_client(tmp_path)
    r = client.get(path)
    html = r.get_data(as_text=True)
    assert r.status_code == 404
    assert "Not found" in html and f'<a class="btn btn-primary" href="{back}">' in html and 'class="nav"' in html


def test_too_large_upload_is_explained(tmp_path):
    client, app = client_with(tmp_path)
    app.config["MAX_CONTENT_LENGTH"] = 1000
    r = upload(client, files=[(io.BytesIO(JPG * 50), "p.jpg")])
    assert r.status_code == 413
    html = r.get_data(as_text=True)
    assert "too large" in html and "40 MB" in html and 'class="nav"' in html


def test_unexpected_error_is_explained_without_details(tmp_path, monkeypatch):
    client, app = make_client(tmp_path)
    app.config["TESTING"] = False
    monkeypatch.setattr(kela(app)["store"], "get", lambda i: 1 / 0)
    r = client.get("applications/1")
    html = r.get_data(as_text=True)
    assert r.status_code == 500 and "Something went wrong" in html and "division" not in html and 'class="nav"' in html


def test_claude_connection_errors_stay_plain(tmp_path):
    client, _ = make_client(tmp_path)
    r = client.get("mcp")
    assert r.status_code == 405 and "<nav" not in r.get_data(as_text=True)


def test_impossible_payment_date_is_refused(tmp_path):
    client, _ = make_client(tmp_path)
    assert client.post("track", data={"paid_on": "9999-12-31"}).status_code == 400


# --- the form view

def test_form_view_unlocks_in_place(tmp_path):
    js = (__import__("pathlib").Path("kelahelper/static/formview.js")).read_text()
    assert "typing again" not in js and "kelaUnlock" in js
