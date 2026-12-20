import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from kelahelper.auth import attempt_succeeded, begin_attempt, locked_out, set_pin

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
    r = client.post("setup-pin", data={"pin": "6543210987", "pin2": "6543210987"})
    assert r.status_code == 200 and "recovery code" in r.get_data(as_text=True)
    assert client.get("travel").status_code == 200


def test_setup_pin_rejects_mismatch(tmp_path: Path):
    client, _ = make_client(tmp_path, unlocked=False, pin_set=False)
    assert client.post("setup-pin", data={"pin": "6543210987", "pin2": "6543210986"}).status_code == 400


def test_correct_pin_unlocks_session(tmp_path: Path):
    client, app = make_client(tmp_path, unlocked=False)
    assert client.post("unlock", data={"pin": PIN}).status_code == 302
    assert client.get("travel").status_code == 200
    assert app.test_client().post("unlock", data={"pin": PIN}).status_code == 302  # later unlocks go home
    assert client.get("travel").status_code == 200


def test_wrong_pin_stays_locked(tmp_path: Path):
    client, _ = make_client(tmp_path, unlocked=False)
    assert client.post("unlock", data={"pin": "0000000000"}).status_code == 401
    assert client.get("travel").status_code == 302


def test_setup_pin_unavailable_once_pin_exists(tmp_path: Path):
    client, _ = make_client(tmp_path, unlocked=False)
    assert client.get("setup-pin").status_code == 403
    assert client.post("setup-pin", data={"pin": "1111111111", "pin2": "1111111111"}).status_code == 403


def wrong(tmp_path, client="ip:1", direct=True, at=T0):
    """One wrong try, counted the way the app counts it."""
    return begin_attempt(tmp_path, client, direct, at)


def test_five_wrong_pins_lock_out_this_client_for_15_minutes(tmp_path: Path):
    set_pin(tmp_path, PIN)
    for _ in range(5):
        assert wrong(tmp_path)
    assert not begin_attempt(tmp_path, "ip:1", True, T0 + timedelta(minutes=14, seconds=59))
    assert begin_attempt(tmp_path, "ip:1", True, T0 + timedelta(minutes=15, seconds=1))


def test_lockout_is_per_client(tmp_path: Path):
    set_pin(tmp_path, PIN)
    for _ in range(5):
        wrong(tmp_path, "ip:attacker")
    assert locked_out(tmp_path, "ip:attacker", True, T0)
    assert not locked_out(tmp_path, "ip:other", True, T0)
    assert not locked_out(tmp_path, "ingress:admin", False, T0)


def test_direct_port_closes_after_20_failures_but_ingress_stays_open(tmp_path: Path):
    set_pin(tmp_path, PIN)
    for i in range(20):
        wrong(tmp_path, f"ip:10.0.0.{i}")
    assert locked_out(tmp_path, "ip:10.0.0.99", True, T0)
    assert not locked_out(tmp_path, "ingress:admin", False, T0)


def test_right_pin_resets_the_count(tmp_path: Path):
    set_pin(tmp_path, PIN)
    for _ in range(4):
        wrong(tmp_path)
    assert wrong(tmp_path)  # the 5th try is counted first ...
    attempt_succeeded(tmp_path, "ip:1", True, T0)  # ... and forgiven when it was right
    assert not locked_out(tmp_path, "ip:1", True, T0)
    for _ in range(4):
        assert wrong(tmp_path)


def test_parallel_tries_cannot_exceed_the_limit(tmp_path: Path):
    from concurrent.futures import ThreadPoolExecutor
    set_pin(tmp_path, PIN)
    with ThreadPoolExecutor(16) as pool:
        allowed = sum(pool.map(lambda _: wrong(tmp_path), range(40)))
    assert allowed == 5


def test_pin_file_holds_no_hash(tmp_path: Path):
    set_pin(tmp_path, PIN)
    for f in tmp_path.iterdir():
        assert PIN not in f.read_text(encoding="utf-8", errors="ignore")
    state = json.loads((tmp_path / "pin.json").read_text())
    assert "hash" not in state and "salt" not in state


@pytest.mark.parametrize("bad", ["123", "12345a", "", "123456", "123456789", "１２３４５６７８９０"])
def test_pin_must_be_at_least_10_ascii_digits(tmp_path: Path, bad: str):
    with pytest.raises(ValueError):
        set_pin(tmp_path, bad)


def test_unlock_locks_out_after_five_wrong_pins_even_with_right_pin(tmp_path: Path):
    client, _ = make_client(tmp_path, unlocked=False)
    for _ in range(5):
        assert client.post("unlock", data={"pin": "0000000000"}).status_code == 401
    assert client.post("unlock", data={"pin": PIN}).status_code == 401


def test_legacy_pin_hash_is_used_once_then_removed(tmp_path: Path):
    import hashlib
    client, _ = make_client(tmp_path, unlocked=False, pin_set=False)
    data = tmp_path / "data"
    salt = b"s" * 16
    old = {"salt": salt.hex(), "hash": hashlib.scrypt(b"123456", salt=salt, n=2**14, r=8, p=1, dklen=32).hex(),
           "failures": 0, "locked_until": None}
    (data / "pin.json").write_text(json.dumps(old))
    r = client.post("unlock", data={"pin": "123456"})
    assert r.status_code == 200 and "recovery code" in r.get_data(as_text=True)
    assert "hash" not in json.loads((data / "pin.json").read_text())
    assert "shorter than" in client.get("/").get_data(as_text=True)  # asked to pick a longer PIN


def test_manifest_served_without_unlock_and_has_standalone_display(tmp_path: Path):
    client, _ = make_client(tmp_path, unlocked=False)
    r = client.get("manifest.webmanifest")
    assert r.status_code == 200
    m = json.loads(r.get_data(as_text=True))
    assert m["display"] == "standalone" and not m["start_url"].startswith("/")


def test_gate_redirect_from_nested_path_is_relative(tmp_path: Path):
    client, _ = make_client(tmp_path, unlocked=False)
    assert client.get("download/x.pdf").headers["Location"] == "../unlock"
