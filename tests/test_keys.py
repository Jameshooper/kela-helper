import re
import stat

from kelahelper.keys import (create_keys, keys_exist, new_recovery, normalise_code, unwrap_pin, unwrap_recovery,
                             unwrap_token, wrap_pin, wrap_token)

CODE_RE = r"([A-HJ-NP-Z2-9]{4}-){5}[A-HJ-NP-Z2-9]{4}"


def test_create_and_unwrap_each_way(tmp_path):
    assert not keys_exist(tmp_path)
    key, code = create_keys(tmp_path, "123456")
    assert keys_exist(tmp_path)
    assert len(key) == 32 and re.fullmatch(CODE_RE, code)
    assert unwrap_pin(tmp_path, "123456") == key and unwrap_pin(tmp_path, "654321") is None
    assert unwrap_recovery(tmp_path, code.lower().replace("-", " ")) == key
    assert unwrap_recovery(tmp_path, "A" * 24) is None
    wrap_token(tmp_path, key, "kh_abc")
    assert unwrap_token(tmp_path, "kh_abc") == key
    assert unwrap_token(tmp_path, "kh_other") is None


def test_keys_file_holds_no_key_or_secret(tmp_path):
    key, code = create_keys(tmp_path, "123456")
    raw = (tmp_path / "keys.json").read_bytes()
    for s in (key, key.hex().encode(), b"123456", normalise_code(code).encode()):
        assert s not in raw
    assert stat.S_IMODE((tmp_path / "keys.json").stat().st_mode) == 0o600


def test_rewrap_pin_and_new_recovery(tmp_path):
    key, old = create_keys(tmp_path, "123456")
    wrap_pin(tmp_path, key, "999999")
    assert unwrap_pin(tmp_path, "123456") is None and unwrap_pin(tmp_path, "999999") == key
    new = new_recovery(tmp_path, key)
    assert unwrap_recovery(tmp_path, old) is None
    assert unwrap_recovery(tmp_path, new) == key


def test_unwrap_without_keys_or_token_entry(tmp_path):
    assert unwrap_pin(tmp_path, "123456") is None
    create_keys(tmp_path, "123456")
    assert unwrap_token(tmp_path, "kh_x") is None
