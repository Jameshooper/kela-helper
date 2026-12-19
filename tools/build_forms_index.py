"""Rebuild kelahelper/data/forms_index.json from kela.fi.

Usage: python tools/build_forms_index.py [--workers 4]

1. Reads the site navigation from kela.fi/lomakkeet to get every page path.
2. Fetches each page and collects the form codes it links to
   (www.kela.fi/api/benefit-forms/<CODE>.pdf).
3. Downloads each form in Finnish and English, and takes the title and
   the number of fillable fields from the PDF itself.
Forms already in the index are kept even if no page links to them now.
"""
from __future__ import annotations

import argparse
import http.client
import io
import json
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "kelahelper" / "data" / "forms_index.json"
SITE = "https://www.kela.fi"
FORM_URL = SITE + "/api/benefit-forms/{}.pdf"
UA = "kelahelper-index-builder"
LINK_RE = re.compile(r"benefit-forms/([A-Z]{1,3})\s?(\d{1,3})(e|r)?\.pdf", re.I)
CODE_RE = re.compile(r"^([A-Z]{1,3})(\d{1,3})$")
# Some PDFs carry only "KV 2 01.17" (code and version) as their title.
VERSION_ONLY_RE = re.compile(r"^[A-Z]{1,3}\s?\d{1,3}[er]?(\s+\d{2}\.\d{2})?$", re.I)


def usable(title: str | None) -> str | None:
    return None if not title or VERSION_ONLY_RE.match(title) else title


def get(url: str, tries: int = 3) -> bytes | None:
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(2 * (i + 1))
        except (urllib.error.URLError, http.client.HTTPException, OSError):
            time.sleep(2 * (i + 1))
    return None


def page_paths() -> list[str]:
    html = get(SITE + "/lomakkeet").decode("utf-8")
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    paths = set(re.findall(r'"url":\s*"(/[a-z0-9\-/]+)"', m.group(1)))
    paths.add("/lomakkeet")
    return sorted(paths)


def codes_on(path: str) -> set[str]:
    body = get(SITE + path)
    if not body:
        return set()
    return {f"{a.upper()}{int(n)}" for a, n, _ in LINK_RE.findall(body.decode("utf-8", "replace"))}


def read_pdf(code: str) -> tuple[str | None, int] | None:
    data = get(FORM_URL.format(code))
    if not data or not data.startswith(b"%PDF"):
        return None
    reader = PdfReader(io.BytesIO(data))
    title = (reader.metadata or {}).get("/Title")
    title = " ".join(str(title).split()) if title else None
    return title, len(reader.get_fields() or {})


def describe(code: str, old: dict | None = None) -> dict | None:
    """Title from the PDF; an earlier index title wins over a code-only one."""
    fi = read_pdf(code)
    if not fi:
        return None
    en = read_pdf(code + "e")
    old = old or {}
    title_fi = usable(fi[0]) or old.get("title_fi") or code
    title_en = (usable(en[0]) or old.get("title_en")) if en else None
    return {"code": code, "title_fi": title_fi, "title_en": title_en, "has_en": bool(en), "fields": fi[1]}


def sort_key(code: str):
    m = CODE_RE.match(code)
    return (m.group(1), int(m.group(2))) if m else (code, 0)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()

    old = {r["code"]: r for r in json.loads(INDEX.read_text(encoding="utf-8"))}
    paths = page_paths()
    print(f"{len(paths)} pages", file=sys.stderr)
    with ThreadPoolExecutor(args.workers) as pool:
        found = set().union(*pool.map(codes_on, paths))
    codes = sorted(found | set(old), key=sort_key)
    print(f"{len(found)} linked codes, {len(codes)} with the old index", file=sys.stderr)
    with ThreadPoolExecutor(args.workers) as pool:
        rows = list(pool.map(lambda c: describe(c, old.get(c)), codes))
    out = []
    for code, row in zip(codes, rows):
        if row:
            out.append(row)
        elif code in old:
            print(f"keeping {code} from the old index (download failed)", file=sys.stderr)
            out.append(old[code])
        else:
            print(f"skipping {code}: no PDF", file=sys.stderr)
    INDEX.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {len(out)} forms to {INDEX.relative_to(ROOT)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
