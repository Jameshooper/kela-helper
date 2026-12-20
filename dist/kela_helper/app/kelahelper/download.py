"""Download a blank official Kela form. Only https URLs on kela.fi, only real PDFs.

Redirects are followed only while they stay on https and kela.fi."""
from __future__ import annotations

import urllib.request
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from kelahelper.fsutil import write_private

MAX_BYTES = 10 * 1024 * 1024


def allowed_url(url: str) -> bool:
    u = urlparse(url)
    host = (u.hostname or "").lower()
    return u.scheme == "https" and (host == "kela.fi" or host.endswith(".kela.fi"))


class _KelaOnlyRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed_url(newurl):
            raise ValueError(f"refusing a redirect away from kela.fi ({urlparse(newurl).hostname or newurl})")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_KelaOnlyRedirects)


def fetch_blank(url: str, dest: Path, opener: Callable | None = None) -> Path:
    if not allowed_url(url):
        raise ValueError(f"refusing to download from {url}")
    with (opener or _OPENER.open)(url, timeout=30) as resp:
        final = resp.geturl() if hasattr(resp, "geturl") else url
        if not allowed_url(final):
            raise ValueError("refusing a download that ended outside kela.fi")
        data = resp.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES or not data.startswith(b"%PDF"):
        raise ValueError("download is not a PDF of a sensible size")
    dest = Path(dest)
    write_private(dest, data)
    return dest
