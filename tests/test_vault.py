from pathlib import Path

import pytest

from kelahelper.vault import Sealer, Vault, is_sealed, ram_tmpdir


def test_seal_round_trip_and_format():
    s = Sealer(bytes(32))
    blob = s.seal(b"hello", "profiles/a.json")
    assert blob[:3] == b"KH2" and b"hello" not in blob and s.open(blob, "profiles/a.json") == b"hello"
    assert is_sealed(blob) and not is_sealed(b"hello")
    assert s.seal(b"hello", "profiles/a.json") != blob  # random nonce


def test_blob_cannot_be_moved_to_another_file():
    s = Sealer(bytes(32))
    blob = s.seal(b"anna", "profiles/a.json")
    with pytest.raises(ValueError):
        s.open(blob, "profiles/b.json")  # a swapped file is refused


def test_legacy_blobs_open_only_when_asked():
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = bytes(12)
    old = b"KH1" + nonce + AESGCM(bytes(32)).encrypt(nonce, b"old", b"KH1")
    s = Sealer(bytes(32))
    assert s.open(old, "x", legacy=True) == b"old"
    with pytest.raises(ValueError):
        s.open(old, "x")


def test_open_rejects_tamper_and_wrong_key():
    blob = bytearray(Sealer(bytes(32)).seal(b"x", "c"))
    blob[-1] ^= 1
    with pytest.raises(ValueError):
        Sealer(bytes(32)).open(bytes(blob), "c")
    with pytest.raises(ValueError):
        Sealer(b"\1" * 32).open(Sealer(bytes(32)).seal(b"x", "c"), "c")
    with pytest.raises(ValueError):
        Sealer(bytes(32)).open(b"plain", "c")


def test_vault_idle_lock_and_epoch():
    t = [0.0]
    v = Vault(idle=900, clock=lambda: t[0])
    e = v.open(bytes(32))
    assert v.sealer(e) is not None and v.sealer("other") is None
    t[0] = 899
    assert v.sealer(e) is not None  # touched at 899
    t[0] = 899 + 901
    assert v.sealer(e) is None and not v.unlocked() and v.key() is None


def test_second_unlock_keeps_epoch_until_locked():
    v = Vault()
    e1 = v.open(bytes(32))
    assert v.open(bytes(32)) == e1  # a second device unlocking does not sign out the first
    assert v.key() == bytes(32) and v.current() is not None
    v.lock()
    assert v.current() is None and v.sealer(e1) is None
    e2 = v.open(bytes(32))
    assert e2 != e1 and v.sealer(e1) is None and v.sealer(e2) is not None


def test_ram_tmpdir_falls_back_without_dev_shm(monkeypatch):
    monkeypatch.setattr("kelahelper.vault.RAM_DIR", "/nonexistent")
    with ram_tmpdir() as d:
        assert Path(d).is_dir()
