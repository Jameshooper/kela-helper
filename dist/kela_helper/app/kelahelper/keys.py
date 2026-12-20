"""keys.json: the data key, stored only wrapped (AES-256-GCM) by keys derived from the PIN,
a recovery code and the Claude token. Nothing here can open the data without one of those.

The PIN is the weak link if keys.json is copied (it sits in Home Assistant backups), so the PIN
and recovery wraps use a memory-hard scrypt (128 MiB, about a second on a Raspberry Pi 4), and
only one derivation runs at a time. Each entry records its own parameters and purpose, so older
entries still open and are rewrapped with the current ones when next used.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from kelahelper.fsutil import write_private

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
LEGACY_AAD = b"kela-key-wrap"
LEGACY_LOG2N = 15
# Tests lower this through the environment; the add-on never sets it.
LOG2N = int(os.environ.get("KELA_KDF_LOG2N", "17"))
_KDF_SLOTS = threading.BoundedSemaphore(1)  # one memory-hard derivation at a time


class KeysUnreadable(ValueError):
    """keys.json exists but is not valid."""


def _file(data_dir: Path) -> Path:
    return Path(data_dir) / "keys.json"


def keys_exist(data_dir: Path) -> bool:
    return _file(data_dir).exists()


def _read(data_dir: Path) -> dict:
    f = _file(data_dir)
    if not f.exists():
        return {}
    try:
        state = json.loads(f.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise KeysUnreadable("keys.json cannot be read") from exc
    if not isinstance(state, dict):
        raise KeysUnreadable("keys.json cannot be read")
    return state


def _write(data_dir: Path, state: dict) -> None:
    state["version"] = 2
    write_private(_file(data_dir), json.dumps(state).encode("utf-8"))


def _scrypt(secret: str, salt: bytes, log2n: int) -> bytes:
    with _KDF_SLOTS:
        return hashlib.scrypt(secret.encode(), salt=salt, n=2**log2n, r=8, p=1,
                              maxmem=256 * 1024 * 1024, dklen=32)


def _hkdf(token: str, salt: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=b"kela-token-wrap").derive(token.encode())


def _derive(purpose: str, secret: str, salt: bytes, entry: dict) -> bytes:
    if purpose == "token":
        return _hkdf(secret, salt)
    return _scrypt(secret, salt, int(entry.get("log2n", LEGACY_LOG2N)))


def _aad(purpose: str, entry: dict) -> bytes:
    return LEGACY_AAD + b"|" + purpose.encode() if entry.get("v") == 2 else LEGACY_AAD


def _wrap(key: bytes, secret: str, purpose: str) -> dict:
    entry = {"v": 2, "salt": secrets.token_hex(16), "nonce": secrets.token_hex(12)}
    if purpose != "token":
        entry["log2n"] = LOG2N
    kek = _derive(purpose, secret, bytes.fromhex(entry["salt"]), entry)
    entry["ct"] = AESGCM(kek).encrypt(bytes.fromhex(entry["nonce"]), key, _aad(purpose, entry)).hex()
    return entry


def _unwrap(entry, secret: str, purpose: str) -> bytes | None:
    if not isinstance(entry, dict) or not secret:
        return None
    try:
        kek = _derive(purpose, secret, bytes.fromhex(entry["salt"]), entry)
        return AESGCM(kek).decrypt(bytes.fromhex(entry["nonce"]), bytes.fromhex(entry["ct"]), _aad(purpose, entry))
    except (InvalidTag, KeyError, ValueError, TypeError):
        return None


def _outdated(entry: dict, purpose: str) -> bool:
    return entry.get("v") != 2 or (purpose != "token" and int(entry.get("log2n", 0)) < LOG2N)


def _open(data_dir: Path, purpose: str, secret: str) -> bytes | None:
    """Unwrap one entry; an entry made with older settings is rewrapped with the current ones."""
    entry = _read(data_dir).get(purpose)
    key = _unwrap(entry, secret, purpose)
    if key is not None and _outdated(entry, purpose):
        state = _read(data_dir)
        state[purpose] = _wrap(key, secret, purpose)
        _write(data_dir, state)
    return key


def normalise_code(text: str) -> str:
    return "".join(c for c in (text or "").upper() if c not in " -\t")


def format_code(raw24: str) -> str:
    return "-".join(raw24[i:i + 4] for i in range(0, 24, 4))


def _new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(24))


def create_keys(data_dir: Path, pin: str) -> tuple[bytes, str]:
    key, code = secrets.token_bytes(32), _new_code()
    _write(data_dir, {"pin": _wrap(key, pin, "pin"), "recovery": _wrap(key, code, "recovery"),
                      "recovery_pending": True})
    return key, format_code(code)


def recovery_pending(data_dir: Path) -> bool:
    """True until a recovery code has been shown to the person (a first unlock can be cut short)."""
    return bool(_read(data_dir).get("recovery_pending"))


def mark_recovery_shown(data_dir: Path) -> None:
    state = _read(data_dir)
    state["recovery_pending"] = False
    _write(data_dir, state)


def unwrap_pin(data_dir: Path, pin: str) -> bytes | None:
    return _open(data_dir, "pin", pin)


def unwrap_recovery(data_dir: Path, code: str) -> bytes | None:
    return _open(data_dir, "recovery", normalise_code(code))


def unwrap_token(data_dir: Path, token: str) -> bytes | None:
    return _open(data_dir, "token", token)


def wrap_pin(data_dir: Path, key: bytes, pin: str) -> None:
    state = _read(data_dir)
    state["pin"] = _wrap(key, pin, "pin")
    _write(data_dir, state)


def new_recovery(data_dir: Path, key: bytes) -> str:
    code = _new_code()
    state = _read(data_dir)
    state["recovery"] = _wrap(key, code, "recovery")
    _write(data_dir, state)
    return format_code(code)


def wrap_token(data_dir: Path, key: bytes, token: str) -> None:
    state = _read(data_dir)
    state["token"] = _wrap(key, token, "token")
    _write(data_dir, state)


def drop_token(data_dir: Path) -> None:
    state = _read(data_dir)
    if state.pop("token", None) is not None:
        _write(data_dir, state)

