"""Encryption of saved data: one data key, held only in memory while the app is unlocked.

Sealed data is b"KH2" + 12-byte nonce + AES-256-GCM ciphertext (tag included). The associated
data names where the blob lives (e.g. "profiles/3f2a9c01be44.json" or "records/7"), so a sealed
file or row moved somewhere else no longer opens. 0.3 wrote b"KH1" blobs with a fixed
associated data; only the migration reads those (and reseals them as KH2).
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import tempfile
import threading
import time
from typing import Callable

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"KH2"
LEGACY_MAGIC = b"KH1"
RAM_DIR = "/dev/shm"  # nosec B108 - a RAM-backed folder on purpose


class Locked(ValueError):
    """The data key is not available (the app is locked)."""


def is_sealed(blob: bytes) -> bool:
    return blob[:3] in (MAGIC, LEGACY_MAGIC)


def is_legacy(blob: bytes) -> bool:
    return blob[:3] == LEGACY_MAGIC


def _aad(context: str) -> bytes:
    return MAGIC + b"|" + context.encode("utf-8")


class Sealer:
    def __init__(self, key: bytes):
        self._aes = AESGCM(key)
        self._id_key = hashlib.sha256(b"kela-opaque-id" + key).digest()
        self.key = key

    def opaque_id(self, text: str) -> str:
        """A stable id that says nothing about `text` without the key (used to rename name-based ids)."""
        return hmac.new(self._id_key, text.encode(), hashlib.sha256).hexdigest()[:12]

    def seal(self, data: bytes, context: str) -> bytes:
        nonce = secrets.token_bytes(12)
        return MAGIC + nonce + self._aes.encrypt(nonce, data, _aad(context))

    def open(self, blob: bytes, context: str, legacy: bool = False) -> bytes:
        """Open a blob sealed for `context`. `legacy` also accepts 0.3's KH1 blobs (migration only)."""
        if len(blob) < 3 + 12 + 16 or not (blob[:3] == MAGIC or (legacy and blob[:3] == LEGACY_MAGIC)):
            raise ValueError("not a sealed file")
        aad = LEGACY_MAGIC if blob[:3] == LEGACY_MAGIC else _aad(context)
        try:
            return self._aes.decrypt(blob[3:15], blob[15:], aad)
        except InvalidTag:
            raise ValueError("cannot open sealed data") from None


def ram_available() -> bool:
    return os.path.isdir(RAM_DIR) and os.access(RAM_DIR, os.W_OK)


def ram_tmpdir() -> tempfile.TemporaryDirectory:
    """A temp folder in RAM, so plaintext never reaches the disk.

    With KELA_REQUIRE_RAM_TMP=1 (set in the add-on) there is no fallback to a disk folder."""
    if ram_available():
        return tempfile.TemporaryDirectory(dir=RAM_DIR)
    if os.environ.get("KELA_REQUIRE_RAM_TMP") == "1":
        raise OSError(f"{RAM_DIR} is not available, so files cannot be opened without writing them to disk")
    return tempfile.TemporaryDirectory()


class Vault:
    """Holds the data key in this worker's memory; drops it after `idle` seconds without use."""

    def __init__(self, idle: float = 900, clock: Callable[[], float] = time.monotonic):
        self.idle = idle
        self.clock = clock
        self._lock = threading.Lock()
        self._key: bytes | None = None
        self._sealer: Sealer | None = None
        self._epoch: str | None = None
        self._last = 0.0

    def _expire(self) -> None:
        if self._key is not None and self.clock() - self._last > self.idle:
            self._key = self._sealer = self._epoch = None

    def open(self, key: bytes) -> str:
        """Unlock; returns the epoch sessions must hold. It changes only after a lock, so another
        device unlocking does not sign this one out, but a cookie from before a lock never works again."""
        with self._lock:
            self._expire()
            if self._key is None or not hmac.compare_digest(self._key, key):
                self._key, self._sealer = key, Sealer(key)
                self._epoch = secrets.token_hex(16)
            self._last = self.clock()
            return self._epoch

    def sealer(self, epoch: str | None) -> Sealer | None:
        with self._lock:
            self._expire()
            if self._sealer is None or not epoch or not secrets.compare_digest(epoch, self._epoch):
                return None
            self._last = self.clock()
            return self._sealer

    def current(self) -> Sealer | None:
        with self._lock:
            self._expire()
            return self._sealer

    def key(self) -> bytes | None:
        with self._lock:
            self._expire()
            return self._key

    def unlocked(self) -> bool:
        return self.current() is not None

    def lock(self) -> None:
        with self._lock:
            self._key = self._sealer = self._epoch = None
