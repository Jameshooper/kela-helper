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
from pdfminer.layout import LTChar, LTTextContainer, LTTextLine
from pypdf import PdfReader

# profile attribute -> label phrases (folded: lowercase, no accents)
SYNONYMS: dict[str, list[str]] = {
    "personal_id": ["henkilotunnus", "personal identity code", "personal identification number", "personal id"],
    "kela_name": ["sukunimi ja etunimet", "sukunimi ja etunimi", "family name and given names", "family name and given name",
                  "surname and first name", "nimi", "name"],
    "phone": ["puhelinnumero", "puhelin", "telephone number", "phone number", "telephone", "phone"],
    "email": ["sahkopostiosoite", "sahkoposti", "e-mail address", "email address", "e-mail", "email"],
    "iban": ["iban-tilinumero", "tilinumero", "bank account number", "bank account details", "bank account", "iban"],
    "address": ["lahiosoite", "osoite", "street address", "address"],
}
# words that may stand beside a phrase without changing whose detail it is. Any other word ("landlord",
# "työpaikan", "uusi") means the box is for something else, and a blank box is better than a wrong one.
HARMLESS = frozenset("""
    ja tai and or of the s hakijan applicant applicants asiakkaan customer customers client clients
    suomessa in finland suomalainen finnish international tilitiedot maksuosoite syntymaaika date birth
    personbeteckning telefonnummer e postadress""".split())
# words that mark a whole row of boxes as someone else's (e.g. a child's or employer's name)
EXCLUDE = ["lapsen", "child", "tyonantaja", "employer", "puolison", "spouse", "yrityksen", "company", "laakari", "doctor", "avopuoliso", "attendant", "saattaja",
           "vuokranantaja", "landlord"]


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
                        chars = tuple((c.x0, c.x1, c.get_text()) for c in ln if isinstance(c, LTChar))
                        rows.append((x0, y0, x1, y1, ln.get_text().strip(), chars))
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


def _clip(text: str, chars, x0: float, x1: float) -> str:
    """The part of a printed line that sits over the widget's width.

    One printed line often labels two boxes side by side ("Henkilötunnus  Sukunimi ja etunimi");
    each box takes only the words above it."""
    if not chars:
        return text
    kept, last = [], None
    for cx0, cx1, ch in chars:
        inside = x0 - 4 <= (cx0 + cx1) / 2 <= x1 + 4
        if inside:
            if last is not None and cx0 - last > 3 and kept and kept[-1] != " ":
                kept.append(" ")
            kept.append(ch)
            last = cx1
    clipped = re.sub(r"\s+", " ", "".join(kept)).strip()
    return clipped or text


def nearby_labels(rect, rows, limit: int = 3) -> list[str]:
    """Printed lines left of / above the widget, nearest first."""
    x0, y0, x1, y1 = rect
    ymid = (y0 + y1) / 2
    found = []
    for lx0, ly0, lx1, ly1, text, *rest in rows:
        left_same_row = lx1 <= x0 + 2 and ly0 - 3 <= ymid <= ly1 + 3 and x0 - lx1 < 150
        above = ly0 >= y1 - 2 and ly0 - y1 < 22 and lx0 < x1 and lx1 > x0 - 5
        if not (left_same_row or above):
            continue
        d = (x0 - lx1) if left_same_row else (ly0 - y1) * 1.5
        found.append((d, text if left_same_row else _clip(text, rest[0] if rest else (), x0, x1)))
    return [t for _, t in sorted(found)[:limit]]


_PHRASES = sorted(((p, attr) for attr, ps in SYNONYMS.items() for p in ps), key=lambda t: -len(t[0]))


def _details_in(label: str) -> tuple[set[str], str]:
    """(the profile details a label mentions, what is left of the label without them)."""
    rest, attrs = fold(label), set()
    for phrase, attr in _PHRASES:  # longest first, so "e-mail address" is not an address
        rest, n = re.subn(rf"(?<![a-z-]){re.escape(phrase)}(?![a-z-])", " ", rest)
        if n:
            attrs.add(attr)
    return attrs, rest


def _is_hint(text: str) -> bool:
    """An instruction printed between a label and its box, such as "Jos olet muuttamassa, ilmoita uusi osoite."."""
    return text.startswith("i ") or (text.endswith(".") and len(text.split()) > 3)


def match_attr(label: str) -> str | None:
    """The one profile detail a label asks for, or None if it asks for more, or for someone else's."""
    attrs, rest = _details_in(label)
    if len(attrs) != 1 or not set(re.findall(r"[^\W\d_]+", rest)) <= HARMLESS:
        return None
    return attrs.pop()


def _row_excluded(rect, widgets, rows) -> bool:
    """A box on the same row as one labelled for someone else (e.g. "Puolison sukunimi") is theirs too."""
    x0, y0, x1, y1 = rect
    for ox0, oy0, ox1, oy1 in widgets:
        if (ox0, oy0, ox1, oy1) == rect or abs((oy0 + oy1) / 2 - (y0 + y1) / 2) > 4:
            continue
        for lab in nearby_labels((ox0, oy0, ox1, oy1), rows, limit=1):
            if any(e in fold(lab) for e in EXCLUDE):
                return True
    return False


def guess_fields(pdf: Path) -> list[Guess]:
    rows = _lines(pdf)
    widgets = list(_text_widgets(pdf))
    on_page: dict[int, list] = {}
    for page, _, rect in widgets:
        on_page.setdefault(page, []).append(rect)
    guesses, used, own_page = [], set(), None  # the applicant's details are all on one page
    for page, name, rect in widgets:
        labels = nearby_labels(rect, rows.get(page, []))
        label = labels[0] if labels else ""
        attr = None
        for cand in labels:
            attr = match_attr(cand)
            if attr:
                label = cand
                break
            if _details_in(cand)[0] and not _is_hint(cand):  # a detail, but not this person's: a label further away is not this box's
                break
        if attr and _row_excluded(rect, on_page[page], rows.get(page, [])):
            attr = None
        if own_page not in (None, page):  # an employer's, a bank's or a contact person's
            attr = None
        if attr in used:  # first (top-most reading order) widget for an attribute wins
            attr = None
        if attr:
            used.add(attr)
            own_page = page
        guesses.append(Guess(name, label, attr))
    return guesses


@dataclass(frozen=True)
class Widget:
    page: int
    name: str
    kind: str  # "text" | "check"
    rect: tuple[float, float, float, float]  # PDF points: x0, y0, x1, y1
    label: str
    on_value: str  # check: its "on" appearance name, e.g. "/1"; text: ""
    max_len: int = 0  # text: the most characters the box takes; 0 for no limit
    multiline: bool = False


GENERIC_ON = {"/yes", "/on", "/kylla", "/true", "/x"}
PUSHBUTTON, RADIO, MULTILINE = 1 << 16, 1 << 15, 1 << 12


def _all_widgets(pdf: Path):
    """(page, field name, field type, flags, rect, widget) for every form widget."""
    reader = PdfReader(str(pdf))
    for i, page in enumerate(reader.pages):
        for a in page.get("/Annots") or []:
            a = a.get_object()
            if a.get("/Subtype") != "/Widget":
                continue
            name, node, ft, ff = a.get("/T"), a, a.get("/FT"), a.get("/Ff")
            while (ft is None or name is None or ff is None) and node.get("/Parent") is not None:
                node = node["/Parent"].get_object()
                ft = ft or node.get("/FT")
                name = name or node.get("/T")
                ff = ff if ff is not None else node.get("/Ff")
            if not name or ft not in ("/Tx", "/Btn"):
                continue
            r = [float(v) for v in a["/Rect"]]
            rect = (min(r[0], r[2]), min(r[1], r[3]), max(r[0], r[2]), max(r[1], r[3]))
            yield i, str(name), str(ft), int(ff or 0), rect, a


def clean_label(text: str) -> str:
    """PDF names carry Windows-1252 bytes (e.g. 0x96 for an en dash); show them as the characters meant."""
    return "".join(bytes([ord(c)]).decode("cp1252", "ignore") if 0x80 <= ord(c) <= 0x9F else c for c in text).strip()


def right_label(rect, rows) -> str:
    """The printed line just right of a tick box on the same row."""
    x0, y0, x1, y1 = rect
    ymid = (y0 + y1) / 2
    best = [(lx0 - x1, text) for lx0, ly0, lx1, ly1, text, *_ in rows
            if lx0 >= x1 - 2 and lx0 - x1 < 250 and ly0 - 3 <= ymid <= ly1 + 3]
    return min(best)[1] if best else ""


def form_widgets(pdf: Path) -> list[Widget]:
    """Every text field and tick box with its printed label, in reading order."""
    rows = _lines(pdf)
    out = []
    for page, name, ft, ff, rect, annot in _all_widgets(pdf):
        if ft == "/Tx":
            labels = nearby_labels(rect, rows.get(page, []))
            out.append(Widget(page, name, "text", rect, labels[0] if labels else "", "",
                              int(annot.get("/MaxLen") or 0), bool(ff & MULTILINE)))
            continue
        if ff & (PUSHBUTTON | RADIO):
            continue
        ap = (annot.get("/AP") or {}).get("/N") or {}
        on = next((str(k) for k in ap.keys() if str(k) != "/Off"), "/Yes")
        label = clean_label(on[1:]) if on.lower() not in GENERIC_ON and len(on) > 4 else ""
        if not label:
            label = right_label(rect, rows.get(page, [])) or (nearby_labels(rect, rows.get(page, [])) or [""])[0]
        out.append(Widget(page, name, "check", rect, label, on))
    out.sort(key=lambda w: (w.page, -round(w.rect[3] / 6), w.rect[0]))
    return out
