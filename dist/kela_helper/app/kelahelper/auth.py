"""PIN gate. A direct link skips Home Assistant's login, so the app asks for its own PIN."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime, timedelta
from pathlib import Path

from kelahelper.fsutil import write_private

MAX_FAILURES = 5
LOCKOUT = timedelta(minutes=15)


def _pin_file(data_dir: Path) -> Path:
    return Path(data_dir) / "pin.json"


def _hash(pin: str, salt: bytes) -> bytes:
    return hashlib.scrypt(pin.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)


def _write(data_dir: Path, state: dict) -> None:
    write_private(_pin_file(data_dir), json.dumps(state).encode("utf-8"))


def _read(data_dir: Path) -> dict | None:
    path = _pin_file(data_dir)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def pin_is_set(data_dir: Path) -> bool:
    return _pin_file(data_dir).exists()


def set_pin(data_dir: Path, pin: str) -> None:
    if len(pin) < 6 or not pin.isascii() or not pin.isdigit():
        raise ValueError("PIN must be at least 6 digits")
    salt = secrets.token_bytes(16)
    _write(data_dir, {"salt": salt.hex(), "hash": _hash(pin, salt).hex(), "failures": 0, "locked_until": None})


def locked_out(data_dir: Path, now: datetime) -> bool:
    state = _read(data_dir)
    return bool(state and state["locked_until"] and now < datetime.fromisoformat(state["locked_until"]))


def record_failure(data_dir: Path, now: datetime) -> None:
    """A wrong PIN or recovery code; 5 in a row lock both out for 15 minutes."""
    state = _read(data_dir)
    if state is None:
        return
    state["failures"] += 1
    if state["failures"] >= MAX_FAILURES:
        state.update(failures=0, locked_until=(now + LOCKOUT).isoformat())
    _write(data_dir, state)


def clear_failures(data_dir: Path) -> None:
    state = _read(data_dir)
    if state is not None:
        state.update(failures=0, locked_until=None)
        _write(data_dir, state)


def verify_pin(data_dir: Path, pin: str, now: datetime) -> bool:
    state = _read(data_dir)
    if state is None or locked_out(data_dir, now):
        return False
    ok = hmac.compare_digest(_hash(pin, bytes.fromhex(state["salt"])), bytes.fromhex(state["hash"]))
    if ok:
        clear_failures(data_dir)
    else:
        record_failure(data_dir, now)
    return ok


def session_secret(data_dir: Path) -> bytes:
    path = Path(data_dir) / "secret_key"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(secrets.token_bytes(32))
    return path.read_bytes()
