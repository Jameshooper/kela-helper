"""Download a blank official Kela form. Only https URLs on kela.fi, only real PDFs."""
from __future__ import annotations

import urllib.request
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from kelahelper.fsutil import write_private

MAX_BYTES = 10 * 1024 * 1024


def fetch_blank(url: str, dest: Path, opener: Callable = urllib.request.urlopen) -> Path:
    u = urlparse(url)
    host = u.hostname or ""
    if u.scheme != "https" or not (host == "kela.fi" or host.endswith(".kela.fi")):
        raise ValueError(f"refusing to download from {url}")
    with opener(url, timeout=30) as resp:
        data = resp.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES or not data.startswith(b"%PDF"):
        raise ValueError("download is not a PDF of a sensible size")
    dest = Path(dest)
    write_private(dest, data)
    return dest
