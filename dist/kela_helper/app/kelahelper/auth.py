"""PIN gate and lockout. A direct link skips Home Assistant's login, so the app asks for its own PIN.

pin.json says a PIN has been chosen and holds the lockout state. It holds no PIN hash: the PIN is
checked by unwrapping the data key in keys.json, so a copied pin.json gives no cheaper way to
guess the PIN. (0.2 stored a scrypt hash; it is read once, on the first unlock after updating,
and then removed.)

Lockout is per client: 5 wrong tries lock that client out for 15 minutes. A try is counted
before the slow check runs, under a lock, so parallel requests cannot get more tries in. On top
of that, 20 wrong tries over the direct port within 15 minutes close the direct port for
15 minutes; requests through Home Assistant (ingress) are never locked out by the direct port.
"""
from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import os
import secrets
import threading
from datetime import datetime, timedelta
from pathlib import Path

from kelahelper.fsutil import write_private

MIN_PIN = 10
MAX_FAILURES = 5
DIRECT_MAX_FAILURES = 20
LOCKOUT = timedelta(minutes=15)
_THREAD_LOCK = threading.Lock()


def _pin_file(data_dir: Path) -> Path:
    return Path(data_dir) / "pin.json"


def _write(data_dir: Path, state: dict) -> None:
    write_private(_pin_file(data_dir), json.dumps(state).encode("utf-8"))


def _read(data_dir: Path) -> dict | None:
    path = _pin_file(data_dir)
    if not path.exists():
        return None
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        state = {}
    return state if isinstance(state, dict) else {}


class _Guard:
    """Serialises lockout updates across threads (and processes, should workers ever be raised)."""

    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / ".pin.lock"

    def __enter__(self):
        _THREAD_LOCK.acquire()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.fh = open(os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600), "r+b")  # noqa: SIM115
            fcntl.flock(self.fh, fcntl.LOCK_EX)
        except BaseException:
            _THREAD_LOCK.release()
            raise
        return self

    def __exit__(self, *exc):
        fcntl.flock(self.fh, fcntl.LOCK_UN)
        self.fh.close()
        _THREAD_LOCK.release()


def pin_is_set(data_dir: Path) -> bool:
    return _pin_file(data_dir).exists()


def check_new_pin(pin: str) -> None:
    if len(pin) < MIN_PIN or not pin.isascii() or not pin.isdigit():
        raise ValueError(f"The PIN must be at least {MIN_PIN} digits.")


def set_pin(data_dir: Path, pin: str) -> None:
    """Record that a PIN is chosen (the PIN itself only ever wraps the key, see keys.py)."""
    check_new_pin(pin)
    with _Guard(data_dir):
        state = _read(data_dir) or {}
        _write(data_dir, {"version": 2, "clients": state.get("clients", {}), "direct_failures": []})


def legacy_verify(data_dir: Path, pin: str) -> bool:
    """0.2's stored PIN hash, used only until keys.json exists."""
    state = _read(data_dir) or {}
    if "hash" not in state or "salt" not in state:
        return False
    got = hashlib.scrypt(pin.encode(), salt=bytes.fromhex(state["salt"]), n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(got, bytes.fromhex(state["hash"]))


def drop_legacy_hash(data_dir: Path) -> None:
    with _Guard(data_dir):
        state = _read(data_dir)
        if state is not None and ("hash" in state or "salt" in state):
            for k in ("hash", "salt", "failures", "locked_until"):
                state.pop(k, None)
            state["version"] = 2
            _write(data_dir, state)


def _client_state(state: dict, client: str) -> dict:
    return state.setdefault("clients", {}).setdefault(client, {"failures": 0, "locked_until": None})


def _recent(stamps: list, now: datetime) -> list:
    return [s for s in stamps if now - datetime.fromisoformat(s) < LOCKOUT]


def _locked(state: dict, client: str, direct: bool, now: datetime) -> bool:
    c = state.get("clients", {}).get(client) or {}
    if c.get("locked_until") and now < datetime.fromisoformat(c["locked_until"]):
        return True
    return direct and len(_recent(state.get("direct_failures", []), now)) >= DIRECT_MAX_FAILURES


def locked_out(data_dir: Path, client: str, direct: bool, now: datetime) -> bool:
    state = _read(data_dir)
    return bool(state) and _locked(state, client, direct, now)


def begin_attempt(data_dir: Path, client: str, direct: bool, now: datetime) -> bool:
    """Count one try *before* the slow check. False when this client may not try now."""
    with _Guard(data_dir):
        state = _read(data_dir)
        if state is None:
            state = {"version": 2, "clients": {}, "direct_failures": [], "_unset": True}
        if _locked(state, client, direct, now):
            return False
        c = _client_state(state, client)
        c["failures"] += 1
        if c["failures"] >= MAX_FAILURES:
            c.update(failures=0, locked_until=(now + LOCKOUT).isoformat())
        if direct:
            state["direct_failures"] = _recent(state.get("direct_failures", []), now) + [now.isoformat()]
        # forget clients that are neither counting nor locked any more
        state["clients"] = {k: v for k, v in state["clients"].items()
                            if v["failures"] or (v["locked_until"] and now < datetime.fromisoformat(v["locked_until"]))}
        if not state.pop("_unset", False):
            _write(data_dir, state)
        return True


def attempt_succeeded(data_dir: Path, client: str, direct: bool, now: datetime) -> None:
    """The try was right: it does not count, and this client starts afresh."""
    with _Guard(data_dir):
        state = _read(data_dir)
        if state is None:
            return
        state.get("clients", {}).pop(client, None)
        if direct:
            stamps = _recent(state.get("direct_failures", []), now)
            state["direct_failures"] = stamps[:-1]
        _write(data_dir, state)


def session_secret(data_dir: Path) -> bytes:
    path = Path(data_dir) / "secret_key"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(secrets.token_bytes(32))
    return path.read_bytes()
