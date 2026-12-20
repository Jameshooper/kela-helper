"""Read an older Kela application (photo, scan or PDF) field by field.

Photos are lined up with the blank form they were made from, so every text field and tick box
is read at the place the blank form says it is, and keeps the form's own label.
Everything runs on this machine; nothing is sent anywhere.
"""
from __future__ import annotations

import re
import subprocess
import tempfile
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from kelahelper.applications import Field
from kelahelper.autolabel import Widget, form_widgets
from kelahelper.formindex import FormIndex, normalize_code
from kelahelper.scan import find_candidates

DPI = 200
SCALE = DPI / 72
CODE_RE = re.compile(r"\b([A-Z]{1,3}) ?-? ?(\d{1,3})(e?)\b(?:\s+(\d{2}\.\d{2})\b)?")
DATE_RE = re.compile(r"(\d{1,2})\s*\.\s*(\d{1,2})\s*\.\s*(\d{4}|\d{2})\b")
DATE_LABELS = ("paivays", "paivamaara", "date")
TICK_ON, UNSURE_LOW, UNSURE_HIGH = 0.12, 0.06, 0.20
INK_MIN_SHARE, INK_MIN_PIXELS = 0.004, 25
OCR_SURE = 60.0


@dataclass
class ReadResult:
    form_code: str | None
    form_version: str
    language: str
    form_date: str
    fields: list[Field] = field(default_factory=list)
    candidates: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ReadResult":
        return cls(**{**d, "fields": [Field(**f) for f in d.get("fields", [])]})


def display_code(code: str) -> str:
    """'SV4' -> 'SV 4', as Kela prints it."""
    m = re.match(r"([A-Z]+)(\d+)$", code or "")
    return f"{m.group(1)} {m.group(2)}" if m else code


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


# ---------- pages ----------

def render_pdf(pdf: Path, dpi: int = DPI, first: int | None = None, last: int | None = None) -> list[np.ndarray]:
    with tempfile.TemporaryDirectory() as tmp:
        cmd = ["pdftoppm", "-r", str(dpi), "-gray", "-png"]
        if first:
            cmd += ["-f", str(first)]
        if last:
            cmd += ["-l", str(last)]
        subprocess.run(cmd + [str(pdf), f"{tmp}/p"], check=True, timeout=120, capture_output=True)
        return [cv2.imread(str(p), cv2.IMREAD_GRAYSCALE) for p in sorted(Path(tmp).glob("p*.png"),
                                                                       key=lambda p: int(re.sub(r"\D", "", p.stem)))]


def is_pdf(path: Path) -> bool:
    with open(path, "rb") as f:
        return f.read(4) == b"%PDF"


def load_pages(files: list[Path], dpi: int = DPI) -> list[np.ndarray]:
    """Every page of every upload, in order, as upright grayscale images."""
    pages: list[np.ndarray] = []
    for f in files:
        if is_pdf(f):
            pages += render_pdf(f, dpi, last=12)
        else:
            img = cv2.imread(str(f), cv2.IMREAD_GRAYSCALE)  # applies the EXIF orientation
            if img is None:
                raise ValueError("Could not open the image.")
            pages.append(img)
    return pages


# ---------- recognising the form ----------

def _codes(text: str, index: FormIndex):
    for m in CODE_RE.finditer(text or ""):
        code = normalize_code(f"{m.group(1)}{m.group(2)}")
        if code and index.get(code):
            yield code, m.group(4) or "", bool(m.group(3))


def identify(text: str, index: FormIndex) -> tuple[str | None, str]:
    """(code, version 'MM.YY' or '') of the first indexed form code printed in the text."""
    found = list(_codes(text, index))
    for code, version, _ in found:
        if version:
            return code, version
    return (found[0][0], "") if found else (None, "")


def guess_language(text: str) -> str:
    words = re.findall(r"\w+", (text or "").lower())
    en = sum(w in {"the", "and", "application", "date"} for w in words)
    fi = sum(w in {"ja", "tai", "hakemus", "päiväys"} for w in words)
    return "en" if en > fi else "fi"


# ---------- lining up and reading ----------

def align(photo: np.ndarray, blank: np.ndarray) -> np.ndarray | None:
    """The photo warped onto the blank page, or None if it does not match."""
    h, w = blank.shape
    if photo.shape[0] > h * 1.2:
        f = h * 1.2 / photo.shape[0]
        photo = cv2.resize(photo, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    orb = cv2.ORB_create(5000)
    kp1, d1 = orb.detectAndCompute(photo, None)
    kp2, d2 = orb.detectAndCompute(blank, None)
    if d1 is None or d2 is None or len(kp1) < 25 or len(kp2) < 25:
        return None
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(d1, d2, k=2)
    good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < 0.75 * p[1].distance]
    if len(good) < 25:
        return None
    src = np.float32([kp1[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    dst = np.float32([kp2[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    hom, mask = cv2.findHomography(src, dst, cv2.RANSAC, 5.0)
    if hom is None or int(mask.sum()) < 25:
        return None
    return cv2.warpPerspective(photo, hom, (w, h), borderValue=255)


def _ink(img: np.ndarray) -> np.ndarray:
    return cv2.adaptiveThreshold(img, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 31, 15) > 0


def _extra_ink(photo: np.ndarray, blank: np.ndarray, box: tuple[int, int, int, int], margin: int = 20):
    """Ink in the photo that the blank form does not have, inside box: (mask, blank-ink mask)."""
    x0, y0, x1, y1 = box
    H, W = blank.shape
    X0, Y0, X1, Y1 = max(0, x0 - margin), max(0, y0 - margin), min(W, x1 + margin), min(H, y1 + margin)
    p = _ink(photo[Y0:Y1, X0:X1])
    b = cv2.dilate(_ink(blank[Y0:Y1, X0:X1]).astype(np.uint8), np.ones((3, 3), np.uint8), iterations=2) > 0
    sl = (slice(y0 - Y0, y1 - Y0), slice(x0 - X0, x1 - X0))
    return (p & ~b)[sl], b[sl]


def tick_state(photo: np.ndarray, blank: np.ndarray, box: tuple[int, int, int, int]) -> tuple[bool, bool]:
    """(ticked, unsure) for one tick box, from the share of new ink inside it."""
    x0, y0, x1, y1 = box
    dx, dy = int((x1 - x0) * 0.15), int((y1 - y0) * 0.15)
    extra, _ = _extra_ink(photo, blank, (x0 + dx, y0 + dy, x1 - dx, y1 - dy))
    share = float(extra.mean()) if extra.size else 0.0
    return share > TICK_ON, UNSURE_LOW <= share <= UNSURE_HIGH


def _box(w: Widget, page_height_px: int) -> tuple[int, int, int, int]:
    x0, y0, x1, y1 = w.rect
    return int(x0 * SCALE), int(page_height_px - y1 * SCALE), int(x1 * SCALE), int(page_height_px - y0 * SCALE)


def _field_name(w: Widget) -> str:
    return w.name if w.kind == "text" else f"{w.name}|{w.on_value}"


# ---------- tesseract ----------

def _tesseract(img: np.ndarray, *args: str) -> str:
    try:
        with tempfile.TemporaryDirectory() as tmp:
            p = f"{tmp}/i.png"
            cv2.imwrite(p, img)
            r = subprocess.run(["tesseract", p, "-", "-l", "fin+eng", *args], capture_output=True, text=True, timeout=90)
            return r.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def default_ocr_text(img: np.ndarray) -> str:
    return _tesseract(img, "--psm", "6")


def default_ocr_field(img: np.ndarray) -> tuple[str, float]:
    """Text in one field and tesseract's mean word confidence (0-100)."""
    words, confs = [], []
    for line in _tesseract(img, "--psm", "7", "tsv").splitlines()[1:]:
        cols = line.split("\t")
        if len(cols) == 12 and cols[11].strip() and float(cols[10]) >= 0:
            words.append(cols[11].strip())
            confs.append(float(cols[10]))
    return " ".join(words), (sum(confs) / len(confs) if confs else 0.0)


# ---------- the whole application ----------

def _parse_date(value: str) -> str:
    m = DATE_RE.search(value or "")
    if not m:
        return ""
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    y = y + 2000 if y < 100 else y
    try:
        return date(y, mo, d).isoformat()
    except ValueError:
        return ""


def _form_date(fields: list[Field]) -> str:
    for f in fields:
        if f.kind == "text" and any(k in _fold(f.label) for k in DATE_LABELS):
            iso = _parse_date(f.value)
            if iso:
                return iso
    return ""


def _finish(code, version, lang, fields, text, notes) -> ReadResult:
    joined = "\n".join(f.value for f in fields if f.kind == "text") + "\n" + text
    return ReadResult(code, version, lang, _form_date(fields), fields, find_candidates(joined), notes)


def _read_digital(pdf: Path, index: FormIndex, form_hint) -> ReadResult | None:
    """A PDF filled in on a computer: its own fields hold the exact values."""
    from pdfminer.high_level import extract_text
    from pypdf import PdfReader
    try:
        values = {k: v.get("/V") for k, v in (PdfReader(str(pdf)).get_fields() or {}).items()}
        if not any(str(v or "").strip("/ ") and str(v) != "/Off" for v in values.values()):
            return None
        widgets = form_widgets(pdf)
        text = extract_text(str(pdf), maxpages=1)
    except Exception:  # oddly built PDF: read it as pictures instead
        return None
    code, version = identify(text, index)
    lang = guess_language(text)
    if form_hint:
        code, lang = form_hint
    fields = []
    for w in widgets:
        v = values.get(w.name)
        if w.kind == "text":
            value = str(v or "").strip()
        else:
            value = "on" if str(v) == w.on_value else ""
        fields.append(Field(_field_name(w), w.label, w.kind, w.page + 1, value))
    return _finish(code, version, lang, fields, text, [])


def read_application(files: list[Path], index: FormIndex,
                     blank_for: Callable[[str, str], Path],
                     ocr_text: Callable[[np.ndarray], str] = default_ocr_text,
                     ocr_field: Callable[[np.ndarray], tuple[str, float]] = default_ocr_field,
                     form_hint: tuple[str, str] | None = None,
                     ) -> ReadResult:
    files = [Path(f) for f in files]
    if len(files) == 1 and is_pdf(files[0]):
        digital = _read_digital(files[0], index, form_hint)
        if digital:
            return digital

    photos = load_pages(files)
    top = photos[0][: max(1, photos[0].shape[0] // 8)] if photos else np.zeros((1, 1), np.uint8)
    head = ocr_text(top)
    found, version = identify(head, index)
    lang = "en" if any(e for c, _, e in _codes(head, index) if c == found) else guess_language(head)
    notes: list[str] = []
    code = found
    if form_hint:
        code, lang = form_hint
        if found and found != code:
            notes.append(f"The photo looks like {display_code(found)}, you chose {display_code(code)}")
        if found != code:
            version = ""

    def fallback(note: str) -> ReadResult:
        text = "\n".join(ocr_text(p) for p in photos)
        return ReadResult(None if note.startswith("Could not recognise") else code, version, lang, "", [],
                          find_candidates(text), notes + [note])

    if not code:
        return fallback("Could not recognise the form")
    try:
        blank = blank_for(code, lang)
        blank_pages = render_pdf(blank)
        widgets = form_widgets(blank)
    except (OSError, ValueError, subprocess.SubprocessError):
        return fallback(f"Could not download the blank {display_code(code)} form to read the photo against")

    fields: list[Field] = []
    for i, b in enumerate(blank_pages):
        page_widgets = [w for w in widgets if w.page == i]
        aligned = align(photos[i], b) if i < len(photos) else None
        if aligned is None:
            if page_widgets:
                notes.append(f"Page {i + 1} could not be lined up")
            fields += [Field(_field_name(w), w.label, w.kind, i + 1, "", True) for w in page_widgets]
            continue
        for w in page_widgets:
            box = _box(w, b.shape[0])
            if w.kind == "check":
                ticked, unsure = tick_state(aligned, b, box)
                fields.append(Field(_field_name(w), w.label, "check", i + 1, "on" if ticked else "", unsure))
                continue
            extra, blank_ink = _extra_ink(aligned, b, box)
            if extra.size == 0 or extra.sum() < INK_MIN_PIXELS or extra.mean() < INK_MIN_SHARE:
                fields.append(Field(_field_name(w), w.label, "text", i + 1, ""))
                continue
            x0, y0, x1, y1 = box
            crop = aligned[y0:y1, x0:x1].copy()
            crop[blank_ink] = 255  # drop the form's own printed lines
            crop = cv2.copyMakeBorder(crop, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=255)
            value, conf = ocr_field(crop)
            value = value.strip()
            fields.append(Field(_field_name(w), w.label, "text", i + 1, value, not value or conf < OCR_SURE))
    return _finish(code, version, lang, fields, head, notes)
