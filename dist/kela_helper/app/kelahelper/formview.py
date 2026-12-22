"""A blank form's pages as pictures, and where each saved answer's box is on them."""
from __future__ import annotations

import threading
from pathlib import Path

import cv2
from pypdf import PdfReader

from kelahelper.applications import Field
from kelahelper.autolabel import Widget
from kelahelper.fsutil import write_private
from kelahelper.reader import render_pdf

DPI = 150  # sharp enough to read when the tapped part is enlarged on a phone
_RENDERING = threading.Lock()  # a page view asks for all its pictures at once: draw them one at a time


def page_sizes(blank: Path) -> list[tuple[float, float]]:
    """(width, height) of each page in PDF points."""
    return [(float(p.mediabox.width), float(p.mediabox.height)) for p in PdfReader(str(blank)).pages]


def page_png(blank: Path, number: int) -> Path | None:
    """Page `number` (from 1) of the blank as a PNG kept next to it, or None if there is no such page.
    It is only ever the blank, so it holds nothing personal."""
    out = blank.with_name(f"{blank.stem}-p{number}.png")
    with _RENDERING:
        if not out.exists() or out.stat().st_mtime < blank.stat().st_mtime:
            if not 1 <= number <= len(page_sizes(blank)):
                return None
            pages = render_pdf(blank, DPI, number, number)
            if not pages or pages[0] is None:
                return None
            write_private(out, cv2.imencode(".png", pages[0])[1].tobytes())
    return out


def view_pages(fields: list[Field], placed: list[Widget | None], sizes: list[tuple[float, float]]) -> list[dict]:
    """What the page template needs: each page's size and its boxes, placed in percent of the page."""
    names = {f.name for f in fields}
    pages = [{"number": n, "width": w, "height": h, "boxes": []} for n, (w, h) in enumerate(sizes, 1)]
    for i, (f, w) in enumerate(zip(fields, placed, strict=True)):
        if w is None or w.page >= len(pages):
            continue
        page = pages[w.page]
        x0, y0, x1, y1 = w.rect
        base = f.name.removesuffix("copy")
        page["boxes"].append({
            "i": i, "f": f, "max_len": w.max_len, "multiline": w.multiline,
            "group": f.name.rpartition("|")[0] if f.kind == "check" else "",
            "copy_of": base if base != f.name and base in names else "",
            "left": round(100 * x0 / page["width"], 3), "top": round(100 * (1 - y1 / page["height"]), 3),
            "w": round(100 * (x1 - x0) / page["width"], 3), "h": round(100 * (y1 - y0) / page["height"], 3)})
    return pages
