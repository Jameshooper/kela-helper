"""The PIN unlocks the data key; the recovery code replaces a forgotten PIN; idle and restart lock it."""
import json
import re
from unittest.mock import patch
from datetime import datetime, timedelta

from conftest import PIN, kela, make_client
from test_migrate import make_old_data

CODE_RE = r"(?:[A-HJ-NP-Z2-9]{4}-){5}[A-HJ-NP-Z2-9]{4}"
NOT_SEALED = {"pin.json", "secret_key", "keys.json", "mcp_token.sha256"}


def code_in(html):
    m = re.search(CODE_RE, html)
    assert m, "recovery code not shown"
    return m.group(0)


def test_setup_shows_recovery_code_and_unlocks(tmp_path):
    client, _ = make_client(tmp_path, unlocked=False, pin_set=False)
    r = client.post("setup-pin", data={"pin": "6543210987", "pin2": "6543210987"})
    assert r.status_code == 200 and "keep it somewhere safe" in r.get_data(as_text=True)
    code_in(r.get_data(as_text=True))
    assert (tmp_path / "data" / "keys.json").exists()
    assert client.get("profile").status_code == 200


def test_first_unlock_after_update_migrates_and_shows_code(tmp_path):
    data = tmp_path / "data"
    make_old_data(data)
    (data / "pin.json").unlink()
    client, _ = make_client(tmp_path, unlocked=False, legacy=True)
    r = client.post("unlock", data={"pin": PIN})
    assert r.status_code == 200
    code_in(r.get_data(as_text=True))
    assert (data / "profiles" / "me.json").read_bytes().startswith(b"KH2")
    assert 'value="Anna"' in client.get("profile").get_data(as_text=True)


def test_missing_keys_with_sealed_data_refuses(tmp_path):
    client, app = make_client(tmp_path)
    client.post("profile", data={"first_name": "Anna"})
    (tmp_path / "data" / "keys.json").unlink()
    before = (tmp_path / "data" / "profiles" / "me.json").read_bytes()
    kela(app)["vault"].lock()
    r = app.test_client().post("unlock", data={"pin": PIN})
    assert r.status_code == 500 and "keys.json" in r.get_data(as_text=True)
    assert not (tmp_path / "data" / "keys.json").exists()
    assert (tmp_path / "data" / "profiles" / "me.json").read_bytes() == before


def test_idle_lock_needs_pin_again(tmp_path):
    t = [1000.0]
    client, _ = make_client(tmp_path, clock=lambda: t[0])
    assert client.get("profile").status_code == 200
    t[0] += 901
    r = client.get("profile")
    assert r.status_code == 302 and r.headers["Location"].endswith("unlock")


def test_old_cookie_refused_after_relock(tmp_path):
    a, app = make_client(tmp_path)
    kela(app)["vault"].lock()
    b = app.test_client()
    b.post("unlock", data={"pin": PIN})
    assert b.get("profile").status_code == 200
    r = a.get("profile")
    assert r.status_code == 302 and r.headers["Location"].endswith("unlock")


def setup_with_code(tmp_path, **kw):
    client, app = make_client(tmp_path, unlocked=False, pin_set=False, **kw)
    code = code_in(client.post("setup-pin", data={"pin": PIN, "pin2": PIN}).get_data(as_text=True))
    client.post("profile", data={"first_name": "Anna"})
    kela(app)["vault"].lock()
    return app, code


def test_unlock_page_links_to_forgot_pin(tmp_path):
    client, _ = make_client(tmp_path, unlocked=False)
    assert 'href="forgot-pin"' in client.get("unlock").get_data(as_text=True)
    assert client.get("forgot-pin").status_code == 200


def test_forgot_pin_with_recovery_code(tmp_path):
    app, code = setup_with_code(tmp_path)
    c = app.test_client()
    r = c.post("forgot-pin", data={"code": code.lower(), "pin": "7777777777", "pin2": "7777777777"})
    assert r.status_code == 302
    assert 'value="Anna"' in c.get("profile").get_data(as_text=True)
    kela(app)["vault"].lock()
    assert app.test_client().post("unlock", data={"pin": PIN}).status_code == 401
    c2 = app.test_client()
    assert c2.post("unlock", data={"pin": "7777777777"}).status_code == 302
    assert 'value="Anna"' in c2.get("profile").get_data(as_text=True)


def test_forgot_pin_mismatch_keeps_old_pin(tmp_path):
    app, code = setup_with_code(tmp_path)
    r = app.test_client().post("forgot-pin", data={"code": code, "pin": "7777777777", "pin2": "7777777778"})
    assert r.status_code == 400
    assert app.test_client().post("unlock", data={"pin": PIN}).status_code == 302


def test_wrong_recovery_codes_lock_out(tmp_path):
    now = [datetime(2026, 12, 19, 12, 0)]
    app, code = setup_with_code(tmp_path, now=lambda: now[0])
    c = app.test_client()
    for _ in range(5):
        r = c.post("forgot-pin", data={"code": "A" * 24, "pin": "7777777777", "pin2": "7777777777"})
        assert r.status_code == 401
    r = c.post("forgot-pin", data={"code": code, "pin": "7777777777", "pin2": "7777777777"})
    assert r.status_code == 401
    assert c.post("unlock", data={"pin": PIN}).status_code == 401  # the PIN shares the lockout
    now[0] += timedelta(minutes=16)
    assert c.post("forgot-pin", data={"code": code, "pin": "7777777777", "pin2": "7777777777"}).status_code == 302


def test_new_recovery_code_replaces_old(tmp_path):
    app, old = setup_with_code(tmp_path)
    c = app.test_client()
    c.post("unlock", data={"pin": PIN})
    assert "recovery code" in c.get("mcp-token").get_data(as_text=True).lower()
    assert "Wrong PIN" in c.post("recovery-code", data={"pin": "0000000000"}).get_data(as_text=True)
    new = code_in(c.post("recovery-code", data={"pin": PIN}).get_data(as_text=True))
    assert new != old
    assert app.test_client().post("forgot-pin", data={"code": old, "pin": "7777777777", "pin2": "7777777777"}).status_code == 401
    assert app.test_client().post("forgot-pin", data={"code": new, "pin": "7777777777", "pin2": "7777777777"}).status_code == 302


def test_recovery_code_needs_unlock(tmp_path):
    client, _ = make_client(tmp_path, unlocked=False)
    assert client.post("recovery-code").status_code == 302


def test_no_plaintext_after_using_the_app(tmp_path):
    client, app = make_client(tmp_path)
    client.post("profiles/new", data={"label": "Tristan Virtanen"})
    client.post("profile", data={"first_name": "Tristan", "iban": "FI2112345600000785", "personal_id": "010190-123A"})
    client.post("track", data={"paid_on": "2026-12-01", "benefit_id": "sv4"})
    data = tmp_path / "data"
    for f in data.rglob("*"):
        assert "tristan" not in f.name.lower(), f
        if f.is_file() and f.name not in NOT_SEALED and "forms" not in f.parts:
            raw = f.read_bytes()
            for secret in (b"Tristan", b"FI2112345600000785", b"010190-123A", b"sv4"):
                assert secret not in raw, (f, secret)
    from flask.sessions import SecureCookieSessionInterface
    cookie = client.get_cookie("kela_helper_session").value
    session = SecureCookieSessionInterface().get_signing_serializer(app).loads(cookie)
    assert "tristan" not in json.dumps(session).lower()


def test_connect_page_shows_recovery_section_once(tmp_path):
    client, _ = make_client(tmp_path)
    html = client.get("mcp-token").get_data(as_text=True)
    assert html.count("Make a new recovery code") == 1
    assert html.index("Make a token") < html.index("Make a new recovery code")


def test_failed_first_migration_stays_locked_and_code_is_offered_later(tmp_path):
    data = tmp_path / "data"
    make_old_data(data)
    (data / "pin.json").unlink()
    client, app = make_client(tmp_path, unlocked=False, legacy=True)
    with patch("kelahelper.app.encrypt_existing", side_effect=OSError("disk")):
        r = client.post("unlock", data={"pin": PIN})
    assert r.status_code == 500
    assert client.get("profile").status_code == 302  # not left unlocked on a half-migrated store
    r = client.post("unlock", data={"pin": PIN})  # next try: migration finishes, the code is shown
    assert r.status_code == 200
    code = code_in(r.get_data(as_text=True))
    assert 'value="Anna"' in client.get("profile").get_data(as_text=True)
    kela(app)["vault"].lock()
    assert app.test_client().post("unlock", data={"pin": PIN}).status_code == 302  # shown once, then home
    assert app.test_client().post("forgot-pin", data={"code": code, "pin": "7777777777", "pin2": "7777777777"}).status_code == 302


def test_forgot_pin_signs_out_other_devices(tmp_path):
    a, app = make_client(tmp_path)
    code = code_in(a.post("recovery-code", data={"pin": PIN}).get_data(as_text=True))
    b = app.test_client()
    assert b.post("forgot-pin", data={"code": code, "pin": "7777777777", "pin2": "7777777777"}).status_code == 302
    assert b.get("profile").status_code == 200
    r = a.get("profile")
    assert r.status_code == 302 and r.headers["Location"].endswith("unlock")
