"""keys.json: the data key, stored only wrapped (AES-256-GCM) by keys derived from the PIN,
a recovery code and the Claude token. Nothing here can open the data without one of those."""
from __future__ import annotations

import hashlib
import json
import secrets
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from kelahelper.fsutil import write_private

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
AAD = b"kela-key-wrap"


def _file(data_dir: Path) -> Path:
    return Path(data_dir) / "keys.json"


def keys_exist(data_dir: Path) -> bool:
    return _file(data_dir).exists()


def _read(data_dir: Path) -> dict:
    f = _file(data_dir)
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def _write(data_dir: Path, state: dict) -> None:
    state["version"] = 1
    write_private(_file(data_dir), json.dumps(state).encode("utf-8"))


def _scrypt(secret: str, salt: bytes) -> bytes:
    return hashlib.scrypt(secret.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=32)


def _hkdf(token: str, salt: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=b"kela-token-wrap").derive(token.encode())


def _wrap(key: bytes, secret: str, derive) -> dict:
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    ct = AESGCM(derive(secret, salt)).encrypt(nonce, key, AAD)
    return {"salt": salt.hex(), "nonce": nonce.hex(), "ct": ct.hex()}


def _unwrap(entry: dict | None, secret: str, derive) -> bytes | None:
    if not entry:
        return None
    try:
        return AESGCM(derive(secret, bytes.fromhex(entry["salt"]))).decrypt(
            bytes.fromhex(entry["nonce"]), bytes.fromhex(entry["ct"]), AAD)
    except (InvalidTag, KeyError, ValueError):
        return None


def normalise_code(text: str) -> str:
    return "".join(c for c in (text or "").upper() if c not in " -\t")


def format_code(raw24: str) -> str:
    return "-".join(raw24[i:i + 4] for i in range(0, 24, 4))


def _new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(24))


def create_keys(data_dir: Path, pin: str) -> tuple[bytes, str]:
    key, code = secrets.token_bytes(32), _new_code()
    _write(data_dir, {"pin": _wrap(key, pin, _scrypt), "recovery": _wrap(key, code, _scrypt), "recovery_pending": True})
    return key, format_code(code)


def recovery_pending(data_dir: Path) -> bool:
    """True until a recovery code has been shown to the person (a first unlock can be cut short)."""
    return bool(_read(data_dir).get("recovery_pending"))


def mark_recovery_shown(data_dir: Path) -> None:
    state = _read(data_dir)
    state["recovery_pending"] = False
    _write(data_dir, state)


def unwrap_pin(data_dir: Path, pin: str) -> bytes | None:
    return _unwrap(_read(data_dir).get("pin"), pin, _scrypt)


def unwrap_recovery(data_dir: Path, code: str) -> bytes | None:
    return _unwrap(_read(data_dir).get("recovery"), normalise_code(code), _scrypt)


def unwrap_token(data_dir: Path, token: str) -> bytes | None:
    return _unwrap(_read(data_dir).get("token"), token, _hkdf)


def wrap_pin(data_dir: Path, key: bytes, pin: str) -> None:
    state = _read(data_dir)
    state["pin"] = _wrap(key, pin, _scrypt)
    _write(data_dir, state)


def new_recovery(data_dir: Path, key: bytes) -> str:
    code = _new_code()
    state = _read(data_dir)
    state["recovery"] = _wrap(key, code, _scrypt)
    _write(data_dir, state)
    return format_code(code)


def wrap_token(data_dir: Path, key: bytes, token: str) -> None:
    state = _read(data_dir)
    state["token"] = _wrap(key, token, _hkdf)
    _write(data_dir, state)
