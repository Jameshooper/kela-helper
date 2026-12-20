"""Fixes from the 0.4 security review: CSRF, headers, cookie scope, lock, PIN change, Claude's access,
deadlines, filled-form clean-up, untrusted input limits."""
import json
import os
import time
from datetime import date, datetime

import pytest
from reportlab.pdfgen import canvas

from conftest import PIN, app_store, kela, make_client, sealer_for

NEW_PIN = "9753108642"


def raw(client):
    """The same browser session, but posting without the page's CSRF token."""
    client.csrf = False
    return client


# --- CSRF and headers --------------------------------------------------------------------------

def test_post_without_csrf_token_changes_nothing(tmp_path):
    client, app = make_client(tmp_path)
    r = raw(client).post("profile", data={"first_name": "Mallory"})
    assert r.status_code == 403
    client.csrf = True
    assert 'value="Mallory"' not in client.get("profile").get_data(as_text=True)


def test_cross_site_post_is_refused_even_with_token(tmp_path):
    client, _ = make_client(tmp_path)
    r = client.post("profile", data={"first_name": "Mallory"}, headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403


def test_every_post_form_carries_the_token(tmp_path):
    import re
    client, _ = make_client(tmp_path)
    for page in ("/", "profile", "scan", "mcp-token", "travel", "change-pin"):
        html = client.get(page).get_data(as_text=True)
        for form in re.findall(r'<form method="post"[^>]*>.{0,120}', html, re.S):
            assert 'name="csrf"' in form, (page, form)


def test_unlock_needs_the_token_too(tmp_path):
    client, _ = make_client(tmp_path, unlocked=False)
    assert raw(client).post("unlock", data={"pin": PIN}).status_code == 403


def test_security_headers(tmp_path):
    client, _ = make_client(tmp_path)
    r = client.get("profile")
    assert r.headers["Cache-Control"] == "no-store"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Referrer-Policy"] == "no-referrer"
    csp = r.headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'self'" in csp and "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]


def test_cookie_is_named_for_the_app_and_scoped_to_the_ingress_path(tmp_path):
    _, app = make_client(tmp_path, unlocked=False)
    c = app.test_client()
    c.environ_base["REMOTE_ADDR"] = "172.30.32.2"
    r = c.get("unlock", headers={"X-Ingress-Path": "/api/hassio_ingress/abc123", "X-Forwarded-Proto": "https"})
    cookie = r.headers["Set-Cookie"]
    assert cookie.startswith("kela_helper_session=")
    assert "Path=/api/hassio_ingress/abc123/" in cookie and "Secure" in cookie and "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie


def test_ingress_path_from_anyone_else_is_ignored(tmp_path):
    _, app = make_client(tmp_path, unlocked=False)
    r = app.test_client().get("unlock", headers={"X-Ingress-Path": "/evil"})
    assert "Path=/;" in r.headers["Set-Cookie"] or r.headers["Set-Cookie"].endswith("Path=/")


def test_unknown_method_is_405_not_a_redirect(tmp_path):
    client, _ = make_client(tmp_path, unlocked=False)
    assert client.get("mcp").status_code == 405


# --- setup, lock, change PIN -------------------------------------------------------------------

def test_setup_over_the_direct_port_can_be_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("KELA_REQUIRE_INGRESS_SETUP", "1")
    client, app = make_client(tmp_path, unlocked=False, pin_set=False)
    r = client.post("setup-pin", data={"pin": NEW_PIN, "pin2": NEW_PIN})
    assert r.status_code == 403 and not (tmp_path / "data" / "pin.json").exists()
    c = app.test_client()
    c.environ_base["REMOTE_ADDR"] = "172.30.32.2"
    assert c.post("setup-pin", data={"pin": NEW_PIN, "pin2": NEW_PIN}).status_code == 200


def test_lock_button_locks_every_session(tmp_path):
    a, app = make_client(tmp_path)
    b = app.test_client()
    b.post("unlock", data={"pin": PIN})
    assert 'action="lock"' in a.get("/").get_data(as_text=True)
    r = a.post("lock")
    assert r.status_code == 302 and r.headers["Location"] == "unlock"
    assert a.get("profile").status_code == 302 and b.get("profile").status_code == 302


def test_change_pin(tmp_path):
    client, app = make_client(tmp_path)
    client.post("profile", data={"first_name": "Anna"})
    assert client.post("change-pin", data={"current": "1111111111", "pin": NEW_PIN, "pin2": NEW_PIN}).status_code == 401
    assert client.post("change-pin", data={"current": PIN, "pin": "123", "pin2": "123"}).status_code == 400
    assert client.post("change-pin", data={"current": PIN, "pin": NEW_PIN, "pin2": NEW_PIN}).status_code == 200
    kela(app)["vault"].lock()
    assert app.test_client().post("unlock", data={"pin": PIN}).status_code == 401
    c = app.test_client()
    assert c.post("unlock", data={"pin": NEW_PIN}).status_code == 302
    assert 'value="Anna"' in c.get("profile").get_data(as_text=True)


def test_corrupt_key_file_gives_a_message_not_a_500_trace(tmp_path):
    client, app = make_client(tmp_path, unlocked=False)
    (tmp_path / "data" / "keys.json").write_text("{not json")
    r = client.post("unlock", data={"pin": PIN})
    assert r.status_code == 500 and "damaged" in r.get_data(as_text=True)


def test_wrapped_keys_are_slow_to_guess(tmp_path):
    from kelahelper import keys
    make_client(tmp_path)
    state = json.loads((tmp_path / "data" / "keys.json").read_text())
    assert state["pin"]["v"] == 2 and state["pin"]["log2n"] == keys.LOG2N
    assert keys.LOG2N == int(os.environ["KELA_KDF_LOG2N"])  # tests run fast; the app default is 17


# --- Claude (MCP) ------------------------------------------------------------------------------

def _token(client):
    import re
    return re.search(r"kh_[A-Za-z0-9_-]{20,}", client.post("mcp-token", data={"pin": PIN}).get_data(as_text=True)).group(0)


def _rpc(client, token, body):
    return client.post("mcp", data=body if isinstance(body, str) else json.dumps(body),
                       content_type="application/json", headers={"Authorization": f"Bearer {token}"})


def test_making_a_token_needs_the_pin(tmp_path):
    client, _ = make_client(tmp_path)
    r = client.post("mcp-token", data={"pin": "0000000000"})
    assert r.status_code == 401 and "kh_" not in r.get_data(as_text=True)


def test_disconnect_claude_stops_the_token(tmp_path):
    client, app = make_client(tmp_path)
    token = _token(client)
    anon = app.test_client()
    assert _rpc(anon, token, {"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 200
    client.post("mcp-token/delete")
    assert _rpc(anon, token, {"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401
    assert "token" not in json.loads((tmp_path / "data" / "keys.json").read_text())


@pytest.mark.parametrize("body", [
    {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": "x"},
    {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "find_forms", "arguments": [1]}},
    {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "pending_deadlines", "arguments": {"within_days": 10**12}}},
    {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "advise_travel", "arguments": {"mode": "own_car", "provider": "public", "one_way_km": -5}}},
    {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "find_forms", "arguments": {"query": "x", "extra": 1}}},
    {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "no_such_tool", "arguments": {}}},
])
def test_malformed_mcp_calls_are_errors_not_500s(tmp_path, body):
    client, app = make_client(tmp_path)
    r = _rpc(app.test_client(), _token(client), body)
    assert r.status_code == 200
    out = r.get_json()
    assert "error" in out or out["result"]["isError"] is True


def test_mcp_wrong_tokens_are_rate_limited(tmp_path):
    client, app = make_client(tmp_path)
    token = _token(client)
    anon = app.test_client()
    for _ in range(20):
        assert _rpc(anon, "kh_wrong", {"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401
    assert _rpc(anon, token, {"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 429


# --- deadlines ---------------------------------------------------------------------------------

def test_tracked_claim_is_listed_on_home_until_its_deadline_and_can_be_removed(tmp_path):
    client, _ = make_client(tmp_path, today=date(2026, 12, 19))
    r = client.post("track", data={"benefit_id": "sv4", "paid_on": "2026-11-03"})
    assert r.headers["Location"] == "./?tracked=1"
    html = client.get("/?tracked=1").get_data(as_text=True)
    assert "claim by <strong>2027-05-03</strong>" in html and "Saved" in html  # months away, still shown
    from kelahelper.tracker import Tracker
    rid = Tracker(tmp_path / "data" / "tracker.db", lambda: sealer_for(tmp_path)).all()[0].id
    client.post(f"track/{rid}/delete")
    assert "2027-05-03" not in client.get("/").get_data(as_text=True)


def test_today_is_helsinki_time():
    from kelahelper.app import HELSINKI, helsinki_now
    assert abs((helsinki_now() - datetime.now(HELSINKI).replace(tzinfo=None)).total_seconds()) < 5


# --- filled forms ------------------------------------------------------------------------------

def _form(url, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(dest))
    c.drawString(50, 730, "Henkilötunnus")
    c.acroForm.textfield(name="TX 1", x=50, y=700, width=200, height=22)
    c.showPage()
    c.drawString(50, 730, "Henkilötunnus")
    c.acroForm.textfield(name="TX 1copy", x=50, y=700, width=200, height=22)
    c.drawString(50, 650, "Matkan päivämäärä")
    c.acroForm.textfield(name="DT 2", x=50, y=620, width=200, height=22)
    c.drawString(50, 570, "Matkakulut euroa")
    c.acroForm.textfield(name="NR 3", x=50, y=540, width=200, height=22)
    c.drawString(50, 490, "Kulkuneuvo")
    c.acroForm.textfield(name="TX 4", x=50, y=460, width=200, height=22)
    c.showPage()
    c.save()


def test_old_filled_forms_of_every_code_are_deleted(tmp_path):
    client, _ = make_client(tmp_path, fetch=_form)
    filled = tmp_path / "data" / "filled"
    filled.mkdir(parents=True)
    old = filled / ("Y77-" + "0" * 32 + ".pdf")
    old.write_bytes(b"KH2 old")
    os.utime(old, (time.time() - 2 * 86400,) * 2)
    client.post("forms/Y77/fill", data={"lang": "fi"})
    assert not old.exists() and len(list(filled.iterdir())) == 1


def test_repeated_id_box_is_filled_and_claim_details_are_not_carried_over(tmp_path):
    from pypdf import PdfReader
    from kelahelper.applications import Field
    client, _ = make_client(tmp_path, fetch=_form)
    client.post("profile", data={"personal_id": "010190-123A"})
    app_store(tmp_path).add("me", "Y77", "", "fi", "2026-03-03", [
        Field("DT 2", "Matkan päivämäärä", "text", 2, "03.11.2026"),
        Field("NR 3", "Matkakulut euroa", "text", 2, "13,86"),
        Field("TX 4", "Kulkuneuvo", "text", 2, "Oma auto"),
    ], "2026-12-19T10:00:00")
    r = client.post("forms/Y77/fill", data={"lang": "fi", "use_previous": "on"})
    out = tmp_path / "o.pdf"
    out.write_bytes(client.get(r.headers["Location"].replace("../..", "")).data)
    values = {k: v.get("/V") for k, v in PdfReader(out).get_fields().items()}
    assert values["TX 1"] == values["TX 1copy"] == "010190-123A"
    assert values["TX 4"] == "Oma auto"
    assert not values.get("DT 2") and not values.get("NR 3")


def test_download_name_must_be_one_of_ours(tmp_path):
    client, _ = make_client(tmp_path)
    for name in ("x.pdf", "..%2Fkeys.json", "SV4-abc.pdf", "secret_key"):
        assert client.get(f"download/{name}").status_code == 404


# --- untrusted files ---------------------------------------------------------------------------

def test_huge_image_is_refused_before_decoding(tmp_path):
    import struct
    import zlib
    from kelahelper.reader import TooLarge, load_pages
    png = tmp_path / "bomb.png"
    ihdr = struct.pack(">IIBBBBB", 30000, 30000, 8, 0, 0, 0, 0)
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))  # noqa: E731
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"")) + chunk(b"IEND", b""))
    with pytest.raises(TooLarge):
        load_pages([png])


def test_pdf_with_too_many_pages_is_refused(tmp_path):
    from kelahelper.reader import TooLarge, check_pdf_pages
    pdf = tmp_path / "many.pdf"
    c = canvas.Canvas(str(pdf))
    for _ in range(60):
        c.drawString(50, 700, "x")
        c.showPage()
    c.save()
    with pytest.raises(TooLarge):
        check_pdf_pages(pdf)


class _Resp:
    def __init__(self, url, data=b"%PDF-1.7"):
        self.url, self.data = url, data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def geturl(self):
        return self.url

    def read(self, n):
        return self.data[:n]


def test_download_refuses_to_end_up_outside_kela(tmp_path):
    from kelahelper.download import _KelaOnlyRedirects, fetch_blank
    with pytest.raises(ValueError):
        fetch_blank("https://www.kela.fi/x.pdf", tmp_path / "x.pdf", opener=lambda u, timeout: _Resp("https://evil.example/x.pdf"))
    assert not (tmp_path / "x.pdf").exists()
    with pytest.raises(ValueError):
        _KelaOnlyRedirects().redirect_request(None, None, 302, "Found", {}, "http://www.kela.fi/x.pdf")
    fetch_blank("https://www.kela.fi/x.pdf", tmp_path / "y.pdf", opener=lambda u, timeout: _Resp("https://www.kela.fi/y.pdf"))
    assert (tmp_path / "y.pdf").read_bytes().startswith(b"%PDF")


def test_data_files_are_owner_only(tmp_path):
    import stat
    client, _ = make_client(tmp_path)
    client.post("track", data={"benefit_id": "sv4", "paid_on": "2026-11-03"})
    for f in (tmp_path / "data").rglob("*"):
        mode = stat.S_IMODE(f.stat().st_mode)
        assert mode & 0o077 == 0, (f, oct(mode))


def test_original_upload_is_not_kept_unless_asked(tmp_path):
    from kelahelper.applications import Field
    from kelahelper.reader import ReadResult
    reader = lambda files, hint: ReadResult("SV4", "", "fi", "", [Field("TX 1", "Henkilötunnus", "text", 1, "")], {}, [])  # noqa: E731
    client, _ = make_client(tmp_path, reader=reader)
    r = client.post("scan", data={"file": (__import__("io").BytesIO(b"%PDF-1.4 x"), "a.pdf")}, content_type="multipart/form-data")
    r = client.post(r.headers["Location"] + "/save", data={"profile": "me", "form_code": "SV 4", "v0": ""})
    assert not (tmp_path / "data" / "originals").exists() or not any((tmp_path / "data" / "originals").rglob("*.pdf"))


def test_travel_sv4_fills_the_repeated_id_box(tmp_path):
    from pypdf import PdfReader

    def sv4(url, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        c = canvas.Canvas(str(dest))
        c.acroForm.textfield(name="TX 1000", x=50, y=700, width=200, height=22)
        c.showPage()
        c.acroForm.textfield(name="TX 1000copy", x=50, y=700, width=200, height=22)
        c.showPage()
        c.save()

    client, _ = make_client(tmp_path, fetch=sv4)
    client.post("profile", data={"personal_id": "010190-123A"})
    html = client.post("travel", data={"mode": "own_car", "provider": "public", "one_way_km": "42",
                                       "treatment_kela_reimbursable": "on"}).get_data(as_text=True)
    import re
    name = re.search(r'href="download/([^"]+)"', html).group(1)
    out = tmp_path / "t.pdf"
    out.write_bytes(client.get(f"download/{name}").data)
    values = {k: v.get("/V") for k, v in PdfReader(out).get_fields().items()}
    assert values["TX 1000"] == values["TX 1000copy"] == "010190-123A"


def test_broken_cached_form_on_the_forms_page_is_a_message_not_a_500(tmp_path):
    def broken(url, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"%PDF-1.7 truncated")

    client, _ = make_client(tmp_path, fetch=broken)
    assert client.get("forms/Y77").status_code == 502
    assert client.post("forms/Y77/fill", data={"lang": "fi"}).status_code == 502
