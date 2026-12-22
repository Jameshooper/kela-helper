import json

from reportlab.pdfgen import canvas

from conftest import PIN, make_client, pid_of, token_in
from kelahelper.mcpserver import new_token


def rpc(client, token, method, params=None, id=1):
    h = {"Authorization": f"Bearer {token}"} if token else {}
    return client.post("mcp", data=json.dumps({"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}}),
                       content_type="application/json", headers=h)


def call(client, token, name, args=None):
    r = rpc(client, token, "tools/call", {"name": name, "arguments": args or {}})
    return json.loads(r.get_json()["result"]["content"][0]["text"])


def fake_fetch(url, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(dest))
    c.drawString(50, 730, "Henkilötunnus")
    c.acroForm.textfield(name="TX 1", x=50, y=700, width=200, height=22)
    c.drawString(50, 650, "Puhelinnumero")
    c.acroForm.textfield(name="TX 2", x=50, y=620, width=200, height=22)
    c.showPage()
    c.save()


def make_token(client):
    return token_in(client.post("mcp-token", data={"pin": PIN}).get_data(as_text=True))


def setup(tmp_path, fetch=None):
    client, _ = make_client(tmp_path, fetch=fetch)
    token = make_token(client)
    anon = client.application.test_client()  # no PIN session: MCP uses its own token
    return client, anon, token


def test_mcp_needs_a_token_not_the_pin_session(tmp_path):
    client, anon, token = setup(tmp_path)
    assert rpc(anon, None, "ping").status_code == 401
    assert rpc(anon, "wrong", "ping").status_code == 401
    assert rpc(anon, token, "ping").status_code == 200


def test_no_token_issued_means_mcp_is_off(tmp_path):
    client, _ = make_client(tmp_path)
    assert rpc(client, "anything", "ping").status_code == 401


def test_token_page_shows_token_once_and_new_token_replaces_old(tmp_path):
    client, _ = make_client(tmp_path)
    html = client.post("mcp-token", data={"pin": PIN}).get_data(as_text=True)
    t1 = token_in(html)
    assert t1 not in client.get("mcp-token").get_data(as_text=True)
    anon = client.application.test_client()
    assert rpc(anon, t1, "ping").status_code == 200
    t2 = token_in(client.post("mcp-token", data={"pin": PIN}).get_data(as_text=True))
    assert rpc(anon, t1, "ping").status_code == 401 and rpc(anon, t2, "ping").status_code == 200


def test_initialize_and_tools_list(tmp_path):
    _, anon, token = setup(tmp_path)
    init = rpc(anon, token, "initialize", {"protocolVersion": "2025-03-26"}).get_json()["result"]
    assert init["capabilities"]["tools"] is not None and init["serverInfo"]["name"]
    names = {t["name"] for t in rpc(anon, token, "tools/list").get_json()["result"]["tools"]}
    assert names == {"find_forms", "advise_travel", "list_profiles", "prepare_form", "pending_deadlines"}


def test_notifications_get_no_body_and_unknown_method_errors(tmp_path):
    _, anon, token = setup(tmp_path)
    r = anon.post("mcp", data=json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                  content_type="application/json", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 202
    assert rpc(anon, token, "nope").get_json()["error"]["code"] == -32601


def test_find_forms_finnish_default_and_english(tmp_path):
    _, anon, token = setup(tmp_path)
    fi = call(anon, token, "find_forms", {"query": "matkakorvaus"})
    assert fi[0]["code"] == "SV4" and fi[0]["language"] == "fi"
    en = call(anon, token, "find_forms", {"query": "travel expenses", "language": "en"})
    assert en[0]["language"] == "en"


def test_advise_travel_returns_route(tmp_path):
    _, anon, token = setup(tmp_path)
    r = call(anon, token, "advise_travel", {"mode": "taxi", "provider": "public", "one_way_km": 30,
                                            "treatment_kela_reimbursable": True, "provider_orders_single_trip": False,
                                            "after_the_fact": False})
    assert r["route"] == "book_taxi" and r["needs_sv67"] is True


def test_list_profiles_gives_labels_only(tmp_path):
    client, anon, token = setup(tmp_path)
    client.post("profile", data={"personal_id": "131052-308T", "first_name": "Jim"})
    text = json.dumps(call(anon, token, "list_profiles"))
    assert "Profile 1" in text and "Me" not in text and "131052" not in text and "Jim" not in text


def test_profile_names_reach_claude_only_when_shared(tmp_path):
    client, anon, token = setup(tmp_path)
    client.post("mcp-token/share", data={"share": "on"})
    assert call(anon, token, "list_profiles") == [{"id": "me", "name": "Me"}]
    client.post("mcp-token/share", data={})
    assert call(anon, token, "list_profiles") == [{"id": "me", "name": "Profile 1"}]


def test_prepare_form_never_returns_profile_values(tmp_path):
    client, anon, token = setup(tmp_path, fetch=fake_fetch)
    client.post("profile", data={"personal_id": "131052-308T"})
    r = call(anon, token, "prepare_form", {"form_code": "SV4", "profile_id": "me"})
    text = json.dumps(r, ensure_ascii=False)
    assert "131052" not in text
    assert "Henkilötunnus" in r["filled"] and "Puhelinnumero" in r["needs_input"]
    assert r["download"].startswith("download/SV4-")


def test_prepare_form_bad_inputs_are_tool_errors(tmp_path):
    _, anon, token = setup(tmp_path, fetch=fake_fetch)
    r = rpc(anon, token, "tools/call", {"name": "prepare_form", "arguments": {"form_code": "../x", "profile_id": "me"}}).get_json()
    assert r["result"]["isError"] is True
    r = rpc(anon, token, "tools/call", {"name": "prepare_form", "arguments": {"form_code": "SV4", "profile_id": "nope"}}).get_json()
    assert r["result"]["isError"] is True


def test_pending_deadlines(tmp_path):
    client, anon, token = setup(tmp_path)
    client.post("track", data={"benefit_id": "sv4", "paid_on": "2026-06-25"})
    r = call(anon, token, "pending_deadlines")
    assert r and r[0]["benefit"] == "sv4" and r[0]["claim_by"] == "2026-12-25"


def test_prepare_form_says_matching_is_a_guess(tmp_path):
    _, anon, token = setup(tmp_path, fetch=fake_fetch)
    r = call(anon, token, "prepare_form", {"form_code": "SV4", "profile_id": "me"})
    assert "check" in r["note"].lower()


def test_mcp_tools_work_with_new_token_while_app_is_locked(tmp_path):
    client, anon, token = setup(tmp_path)
    client.post("profiles/new", data={"label": "Anna"})
    anna = pid_of(tmp_path, "Anna")
    client.application.extensions["kela"]["vault"].lock()
    assert {"id": anna, "name": "Profile 2"} in call(anon, token, "list_profiles")
    assert client.get("profile").status_code == 302  # the browser session is still locked


def test_old_token_without_wrap_gets_clear_error(tmp_path):
    client, _ = make_client(tmp_path)
    client.post("profiles/new", data={"label": "Anna"})
    token = new_token(tmp_path / "data")  # made by 0.2: only its hash exists, no key wrap
    anon = client.application.test_client()
    assert isinstance(call(anon, token, "find_forms", {"query": "SV4"}), list)
    r = rpc(anon, token, "tools/call", {"name": "list_profiles", "arguments": {}}).get_json()["result"]
    assert r["isError"] and "Make a new token on the Connect page" in r["content"][0]["text"]


def test_reading_the_token_ignores_a_lookalike_in_the_page(tmp_path):
    """The page's random CSRF token can contain "kh_" too; the tests must not take it for the Claude token."""
    client, _ = make_client(tmp_path)
    with client.session_transaction() as s:
        s["csrf"] = "AAkh_" + "b" * 38
    token = make_token(client)
    assert rpc(client.application.test_client(), token, "ping").status_code == 200
