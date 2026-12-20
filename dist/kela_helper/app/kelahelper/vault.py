"""Encryption of saved data: one data key, held only in memory while the app is unlocked.

Sealed files are b"KH1" + 12-byte nonce + AES-256-GCM ciphertext (tag included).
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

MAGIC = b"KH1"
RAM_DIR = "/dev/shm"


class Locked(ValueError):
    """The data key is not available (the app is locked)."""


def is_sealed(blob: bytes) -> bool:
    return blob[:3] == MAGIC


class Sealer:
    def __init__(self, key: bytes):
        self._aes = AESGCM(key)
        self._id_key = hashlib.sha256(b"kela-opaque-id" + key).digest()

    def opaque_id(self, text: str) -> str:
        """A stable id that says nothing about `text` without the key (used to rename name-based ids)."""
        return hmac.new(self._id_key, text.encode(), hashlib.sha256).hexdigest()[:12]

    def seal(self, data: bytes) -> bytes:
        nonce = secrets.token_bytes(12)
        return MAGIC + nonce + self._aes.encrypt(nonce, data, MAGIC)

    def open(self, blob: bytes) -> bytes:
        if not is_sealed(blob) or len(blob) < 3 + 12 + 16:
            raise ValueError("not a sealed file")
        try:
            return self._aes.decrypt(blob[3:15], blob[15:], MAGIC)
        except InvalidTag:
            raise ValueError("cannot open sealed data") from None


def ram_tmpdir() -> tempfile.TemporaryDirectory:
    """A temp folder in RAM when possible, so plaintext never reaches the disk."""
    ram = os.path.isdir(RAM_DIR) and os.access(RAM_DIR, os.W_OK)
    return tempfile.TemporaryDirectory(dir=RAM_DIR if ram else None)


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
            if self._key != key:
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
