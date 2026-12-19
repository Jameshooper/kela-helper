"""Guess which profile value belongs in each text field of an unknown Kela PDF.

Kela's field names are opaque ("TX 1000"), so we read the printed label nearest to each
text widget (left of it on the same row, or just above it) and match it against synonyms.
Only text fields are touched, never checkboxes or radio buttons.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from pdfminer.high_level import extract_pages
from pdfminer.layout import LTTextContainer, LTTextLine
from pypdf import PdfReader

# profile attribute -> label phrases (folded: lowercase, no accents)
SYNONYMS: dict[str, list[str]] = {
    "personal_id": ["henkilotunnus", "personal identity code", "personal identification number", "personal id"],
    "kela_name": ["sukunimi ja etunimet", "sukunimi ja etunimi", "family name and given name", "surname and first name", "nimi", "name"],
    "phone": ["puhelinnumero", "puhelin", "telephone", "phone"],
    "email": ["sahkopostiosoite", "sahkoposti", "e-mail", "email"],
    "iban": ["tilinumero", "bank account", "iban"],
    "address": ["lahiosoite", "osoite", "street address", "address"],
}
# phrases that make a label something else (e.g. a child's or employer's name)
EXCLUDE = ["lapsen", "child", "tyonantaja", "employer", "puolison", "spouse", "yrityksen", "company", "laakari", "doctor", "avopuoliso", "attendant", "saattaja"]


def fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", text.lower())
    return re.sub(r"\s+", " ", "".join(c for c in t if not unicodedata.combining(c))).strip()


@dataclass
class Guess:
    field: str
    label: str
    attr: str | None


def _lines(pdf: Path) -> dict[int, list[tuple[float, float, float, float, str]]]:
    out: dict[int, list] = {}
    for i, page in enumerate(extract_pages(str(pdf))):
        rows = []
        for el in page:
            if isinstance(el, LTTextContainer):
                for ln in el:
                    if isinstance(ln, LTTextLine) and ln.get_text().strip():
                        x0, y0, x1, y1 = ln.bbox
                        rows.append((x0, y0, x1, y1, ln.get_text().strip()))
        out[i] = rows
    return out


def _text_widgets(pdf: Path):
    reader = PdfReader(str(pdf))
    for i, page in enumerate(reader.pages):
        for a in page.get("/Annots") or []:
            a = a.get_object()
            if a.get("/Subtype") != "/Widget":
                continue
            name, node = a.get("/T"), a
            ft = a.get("/FT")
            while ft is None and node.get("/Parent") is not None:
                node = node["/Parent"].get_object()
                ft = node.get("/FT")
                name = name or node.get("/T")
            if ft != "/Tx" or not name:
                continue
            ff = int(node.get("/Ff", 0))
            if ff & (1 << 24):  # comb/other? keep; bit 25 = file select etc. skip pushbutton-like
                pass
            r = [float(v) for v in a["/Rect"]]
            yield i, str(name), (min(r[0], r[2]), min(r[1], r[3]), max(r[0], r[2]), max(r[1], r[3]))


def nearby_labels(rect, rows, limit: int = 3) -> list[str]:
    """Printed lines left of / above the widget, nearest first."""
    x0, y0, x1, y1 = rect
    ymid = (y0 + y1) / 2
    found = []
    for lx0, ly0, lx1, ly1, text in rows:
        left_same_row = lx1 <= x0 + 2 and ly0 - 3 <= ymid <= ly1 + 3 and x0 - lx1 < 150
        above = ly0 >= y1 - 2 and ly0 - y1 < 22 and lx0 < x1 and lx1 > x0 - 5
        if not (left_same_row or above):
            continue
        d = (x0 - lx1) if left_same_row else (ly0 - y1) * 1.5
        found.append((d, text))
    return [t for _, t in sorted(found)[:limit]]


def match_attr(label: str) -> str | None:
    f = fold(label)
    if not f or len(f.split()) > 6 or "," in f or any(e in f for e in EXCLUDE):
        return None
    best, best_len = None, 0
    for attr, phrases in SYNONYMS.items():
        for p in phrases:
            if re.search(rf"(?<![a-z]){re.escape(p)}(?![a-z])", f) and len(p) > best_len:
                best, best_len = attr, len(p)
    return best


def guess_fields(pdf: Path) -> list[Guess]:
    rows = _lines(pdf)
    guesses, used = [], set()
    for page, name, rect in _text_widgets(pdf):
        labels = nearby_labels(rect, rows.get(page, []))
        label = labels[0] if labels else ""
        attr = None
        for cand in labels:
            attr = match_attr(cand)
            if attr:
                label = cand
                break
        if attr in used:  # first (top-most reading order) widget for an attribute wins
            attr = None
        if attr:
            used.add(attr)
        guesses.append(Guess(name, label, attr))
    return guesses
