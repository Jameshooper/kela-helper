import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from kelahelper.auth import set_pin, verify_pin

from conftest import PIN, make_client

T0 = datetime(2026, 12, 19, 12, 0)


def test_all_pages_redirect_to_unlock_without_session(tmp_path: Path):
    client, _ = make_client(tmp_path, unlocked=False)
    for path in ("/", "travel", "profile"):
        r = client.get(path)
        assert r.status_code == 302 and r.headers["Location"].endswith("unlock"), path


def test_no_pin_set_redirects_to_setup(tmp_path: Path):
    client, _ = make_client(tmp_path, unlocked=False, pin_set=False)
    assert client.get("/").headers["Location"].endswith("setup-pin")


def test_setup_pin_creates_pin_and_unlocks(tmp_path: Path):
    client, _ = make_client(tmp_path, unlocked=False, pin_set=False)
    r = client.post("setup-pin", data={"pin": "654321", "pin2": "654321"})
    assert r.status_code == 200 and "recovery code" in r.get_data(as_text=True)
    assert client.get("travel").status_code == 200


def test_setup_pin_rejects_mismatch(tmp_path: Path):
    client, _ = make_client(tmp_path, unlocked=False, pin_set=False)
    assert client.post("setup-pin", data={"pin": "654321", "pin2": "654320"}).status_code == 400


def test_correct_pin_unlocks_session(tmp_path: Path):
    client, app = make_client(tmp_path, unlocked=False)
    assert client.post("unlock", data={"pin": PIN}).status_code == 200  # first unlock: recovery code page
    assert client.get("travel").status_code == 200
    assert app.test_client().post("unlock", data={"pin": PIN}).status_code == 302  # later unlocks go home
    assert client.get("travel").status_code == 200


def test_wrong_pin_stays_locked(tmp_path: Path):
    client, _ = make_client(tmp_path, unlocked=False)
    assert client.post("unlock", data={"pin": "000000"}).status_code == 401
    assert client.get("travel").status_code == 302


def test_setup_pin_unavailable_once_pin_exists(tmp_path: Path):
    client, _ = make_client(tmp_path, unlocked=False)
    assert client.get("setup-pin").status_code == 403
    assert client.post("setup-pin", data={"pin": "111111", "pin2": "111111"}).status_code == 403


def test_five_wrong_pins_lock_out_even_correct_pin_for_15_minutes(tmp_path: Path):
    set_pin(tmp_path, PIN)
    for _ in range(5):
        assert verify_pin(tmp_path, "000000", T0) is False
    assert verify_pin(tmp_path, PIN, T0 + timedelta(minutes=14, seconds=59)) is False


def test_lockout_ends_after_15_minutes(tmp_path: Path):
    set_pin(tmp_path, PIN)
    for _ in range(5):
        verify_pin(tmp_path, "000000", T0)
    assert verify_pin(tmp_path, PIN, T0 + timedelta(minutes=15, seconds=1)) is True


def test_correct_pin_resets_failure_count(tmp_path: Path):
    set_pin(tmp_path, PIN)
    for _ in range(4):
        verify_pin(tmp_path, "000000", T0)
    assert verify_pin(tmp_path, PIN, T0) is True
    for _ in range(4):
        verify_pin(tmp_path, "000000", T0)
    assert verify_pin(tmp_path, PIN, T0) is True


def test_pin_never_stored_in_plain_text(tmp_path: Path):
    set_pin(tmp_path, PIN)
    for f in tmp_path.iterdir():
        assert PIN not in f.read_text(encoding="utf-8", errors="ignore")
    assert json.loads((tmp_path / "pin.json").read_text())["hash"]


@pytest.mark.parametrize("bad", ["123", "12345a", "", "12345"])
def test_pin_must_be_at_least_6_digits(tmp_path: Path, bad: str):
    with pytest.raises(ValueError):
        set_pin(tmp_path, bad)


def test_manifest_served_without_unlock_and_has_standalone_display(tmp_path: Path):
    client, _ = make_client(tmp_path, unlocked=False)
    r = client.get("manifest.webmanifest")
    assert r.status_code == 200
    m = json.loads(r.get_data(as_text=True))
    assert m["display"] == "standalone" and not m["start_url"].startswith("/")


def test_gate_redirect_from_nested_path_is_relative(tmp_path: Path):
    client, _ = make_client(tmp_path, unlocked=False)
    assert client.get("download/x.pdf").headers["Location"] == "../unlock"


def test_record_failure_shares_pin_lockout(tmp_path: Path):
    from kelahelper.auth import locked_out, record_failure
    set_pin(tmp_path, PIN)
    for _ in range(5):
        assert not locked_out(tmp_path, T0)
        record_failure(tmp_path, T0)
    assert locked_out(tmp_path, T0)
    assert not verify_pin(tmp_path, PIN, T0 + timedelta(minutes=14))
    assert verify_pin(tmp_path, PIN, T0 + timedelta(minutes=16))
