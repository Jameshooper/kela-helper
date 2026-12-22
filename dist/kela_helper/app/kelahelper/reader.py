"""Read an older Kela application (photo, scan or PDF) field by field.

Photos are lined up with the blank form they were made from, so every text field and tick box
is read at the place the blank form says it is, and keeps the form's own label.
Everything runs on this machine; nothing is sent anywhere.
"""
from __future__ import annotations

import os
import re
import resource
import struct
import subprocess
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import Callable

os.environ.setdefault("OPENCV_IO_MAX_IMAGE_PIXELS", str(50_000_000))  # before cv2 loads
import cv2  # noqa: E402
import numpy as np  # noqa: E402

from kelahelper.applications import Field
from kelahelper.autolabel import Widget, form_widgets
from kelahelper.formindex import FormIndex, normalize_code
from kelahelper.scan import find_candidates
from kelahelper.vault import ram_tmpdir

DPI = 200
SCALE = DPI / 72
MAX_PIXELS = 40_000_000      # an upright A4 photo at 600 dpi is about 35 million pixels
MAX_PAGES = 12
MAX_PAGE_POINTS = 1700       # A3 is 842 x 1191 pt; a page bigger than this is not a form
TOOL_MEMORY = 1 << 30        # pdftoppm and tesseract may use at most 1 GiB each
TOOL_CPU_SECONDS = 120
CODE_RE = re.compile(r"\b([A-Z]{1,3}) ?-? ?(\d{1,3})(e?)\b(?:\s+(\d{2}\.\d{2})\b)?")
DATE_RE = re.compile(r"(\d{1,2})\s*\.\s*(\d{1,2})\s*\.\s*(\d{4}|\d{2})\b")
SIGNATURE_DATE_LABELS = ("paikka ja aika", "paivays", "place and date", "date and place")
DATE_LABELS = ("paivamaara", "date", "pvm")
TICK_ON, UNSURE_LOW, UNSURE_HIGH = 0.12, 0.06, 0.20
INK_MIN_SHARE, INK_MIN_PIXELS = 0.004, 25
OCR_SURE = 60.0
SPECK_PX = 12     # marks smaller than this are dust, not writing
FLAT_SHARE = 0.25  # a 'word' under a quarter of the line's height is a scrap of line
TALL_PX = 220     # a prepared field picture taller than this holds more than one line
STRAY = re.compile(r"^[|_\-—–=~:;,.'\"`]+$")
FIT_MIN = 0.6  # share of the blank's printed ink that must reappear in a lined-up photo


class TooLarge(ValueError):
    """An upload too big to read safely (huge picture or page)."""


def _tool_limits() -> None:  # runs in the child process before pdftoppm or tesseract starts
    resource.setrlimit(resource.RLIMIT_AS, (TOOL_MEMORY, TOOL_MEMORY))
    resource.setrlimit(resource.RLIMIT_CPU, (TOOL_CPU_SECONDS, TOOL_CPU_SECONDS))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def run_tool(cmd: list[str], timeout: int, **kw) -> subprocess.CompletedProcess:
    """pdftoppm or tesseract on an untrusted file: no shell, memory, CPU and time capped, no core dump."""
    return subprocess.run(cmd, timeout=timeout, preexec_fn=_tool_limits, **kw)  # noqa: S603,PLW1510


def image_size(source: Path | bytes) -> tuple[int, int] | None:
    """(width, height) from a PNG or JPEG header (a file, or its bytes), without decoding the picture."""
    with BytesIO(source) if isinstance(source, bytes) else open(source, "rb") as f:
        head = f.read(32)
        if head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
            return struct.unpack(">II", head[16:24])
        if head[:2] != b"\xff\xd8":
            return None
        f.seek(2)
        while True:
            marker = f.read(2)
            if len(marker) < 2 or marker[0] != 0xFF:
                return None
            if marker[1] in (0xD8, 0x01) or 0xD0 <= marker[1] <= 0xD7:
                continue
            size = struct.unpack(">H", f.read(2))[0]
            if 0xC0 <= marker[1] <= 0xCF and marker[1] not in (0xC4, 0xC8, 0xCC):
                h, w = struct.unpack(">xHH", f.read(5))
                return w, h
            f.seek(size - 2, 1)


def check_pdf_pages(pdf: Path) -> None:
    """Refuse PDFs with too many pages or pages far bigger than a form."""
    from pypdf import PdfReader
    try:
        reader = PdfReader(str(pdf))
        pages = reader.pages
        if len(pages) > 50:
            raise TooLarge("This PDF has too many pages. Upload only the application's pages.")
        for page in list(pages)[:MAX_PAGES]:
            box = page.mediabox
            if float(box.width) > MAX_PAGE_POINTS or float(box.height) > MAX_PAGE_POINTS:
                raise TooLarge("This PDF's pages are far bigger than a form. Please upload the form itself.")
    except TooLarge:
        raise
    except Exception:  # noqa: BLE001 - unreadable here; pdftoppm decides
        return


@dataclass
class ReadResult:
    form_code: str | None
    form_version: str
    language: str
    form_date: str
    fields: list[Field] = field(default_factory=list)
    candidates: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    date_unsure: bool = False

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
    with ram_tmpdir() as tmp:
        cmd = ["pdftoppm", "-r", str(dpi), "-gray", "-png"]
        if first:
            cmd += ["-f", str(first)]
        cmd += ["-l", str(min(last or MAX_PAGES, MAX_PAGES))]
        check_pdf_pages(pdf)
        run_tool(cmd + ["--", str(pdf), f"{tmp}/p"], timeout=120, check=True, capture_output=True)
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
            pages += render_pdf(f, dpi, last=MAX_PAGES)
        else:
            size = image_size(f)
            if size is None:
                raise ValueError("Could not open the image.")
            if size[0] * size[1] > MAX_PIXELS:
                raise TooLarge("This picture is too large to read. Please upload a smaller photo (under 40 megapixels).")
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


def fit_score(aligned: np.ndarray, blank: np.ndarray) -> float:
    """Share of the blank page's printed ink that is also inked in the lined-up photo (1.0 = perfect)."""
    a = cv2.resize(aligned, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    b = cv2.resize(blank, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    bi = _ink(b)
    if not bi.any():
        return 0.0
    ai = cv2.dilate(_ink(a).astype(np.uint8), np.ones((3, 3), np.uint8), iterations=2) > 0
    return float((bi & ai).sum() / bi.sum())


def match_pages(photos: list[np.ndarray], blanks: list[np.ndarray]) -> dict[int, np.ndarray]:
    """Blank page index -> the photo lined up on it, each photo used once, best fits first."""
    tries = []
    for j, ph in enumerate(photos):
        for i, b in enumerate(blanks):
            a = align(ph, b)
            if a is not None:
                score = fit_score(a, b)
                if score >= FIT_MIN:
                    tries.append((score, i, j, a))
    out: dict[int, np.ndarray] = {}
    used: set[int] = set()
    for score, i, j, a in sorted(tries, key=lambda t: -t[0]):
        if i not in out and j not in used:
            out[i] = a
            used.add(j)
    return out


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


def field_image(photo: np.ndarray, blank: np.ndarray, box: tuple[int, int, int, int],
                margin: int = 20) -> tuple[np.ndarray, int]:
    """The writing in one field, black on white at twice the size, without the paper's shade or
    the form's own print: (picture, ink pixels). Looks a little past the box so a first letter
    on its edge is whole, then keeps only marks centred in the box."""
    x0, y0, x1, y1 = box
    H, W = blank.shape
    X0, Y0, X1, Y1 = max(0, x0 - margin), max(0, y0 - margin), min(W, x1 + margin), min(H, y1 + margin)
    ink = _ink(photo[Y0:Y1, X0:X1]).astype(np.uint8)
    printed = cv2.dilate(_ink(blank[Y0:Y1, X0:X1]).astype(np.uint8), np.ones((3, 3), np.uint8), iterations=2)
    ink[printed > 0] = 0
    for size in ((60, 1), (1, 40)):  # form lines a photo moved a pixel or two off the blank's
        lines = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, size))
        ink[cv2.dilate(lines, np.ones((3, 3), np.uint8)) > 0] = 0
    n, labels, stats, centres = cv2.connectedComponentsWithStats(ink, connectivity=8)
    keep = np.zeros_like(ink)
    for i in range(1, n):
        cx, cy = centres[i]
        if (stats[i, cv2.CC_STAT_AREA] >= SPECK_PX and x0 - X0 - 4 <= cx <= x1 - X0 + 4
                and y0 - Y0 - 4 <= cy <= y1 - Y0 + 4):
            keep[labels == i] = 1
    img = np.where(keep > 0, 0, 255).astype(np.uint8)
    img = cv2.resize(img, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    return cv2.copyMakeBorder(img, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255), int(keep.sum())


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
        with ram_tmpdir() as tmp:
            p = f"{tmp}/i.png"
            cv2.imwrite(p, img)
            r = run_tool(["tesseract", p, "-", "-l", "fin+eng", *args], timeout=90, capture_output=True, text=True)
            return r.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def default_ocr_text(img: np.ndarray) -> str:
    return _tesseract(img, "--psm", "6")


def words_from_tsv(tsv: str) -> tuple[str, float]:
    """The words in tesseract's TSV output and their mean confidence (0-100), leaving out bits
    of leftover line: lone dashes and bars, and "words" far flatter than the rest."""
    words = []
    for line in tsv.splitlines()[1:]:
        cols = line.split("\t")
        if len(cols) == 12 and cols[11].strip() and float(cols[10]) >= 0 and not STRAY.match(cols[11].strip()):
            words.append((cols[11].strip(), float(cols[10]), int(cols[9])))
    tallest = max((h for _, _, h in words), default=0)
    words = [w for w in words if w[2] >= FLAT_SHARE * tallest]
    return " ".join(w for w, _, _ in words), (sum(c for _, c, _ in words) / len(words) if words else 0.0)


def default_ocr_field(img: np.ndarray) -> tuple[str, float]:
    """Text in one field and tesseract's mean word confidence (0-100)."""
    psm = "6" if img.shape[0] > TALL_PX else "7"
    return words_from_tsv(_tesseract(img, "--psm", psm, "tsv"))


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


def form_date(fields: list[Field]) -> tuple[str, bool]:
    """(ISO date, unsure): the last signature date on the form; any other date only as a guess."""
    texts = [f for f in fields if f.kind == "text"]
    for f in reversed(texts):
        if any(k in _fold(f.label) for k in SIGNATURE_DATE_LABELS) and _parse_date(f.value):
            return _parse_date(f.value), f.unsure
    for f in texts:
        if any(k in _fold(f.label) for k in DATE_LABELS) and _parse_date(f.value):
            return _parse_date(f.value), True
    return "", False


def _finish(code, version, lang, fields, text, notes) -> ReadResult:
    joined = "\n".join(f.value for f in fields if f.kind == "text") + "\n" + text
    iso, unsure = form_date(fields)
    return ReadResult(code, version, lang, iso, fields, find_candidates(joined), notes, unsure)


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


TURNS = (cv2.ROTATE_180, cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_90_COUNTERCLOCKWISE)


def _recognise(photos, index, ocr_text, try_harder: bool):
    """(OCR text, code, version, rotation to apply) from the top of page 1, turning it if needed."""
    if not photos:
        return "", None, "", None
    attempts = [(None, p[: max(1, p.shape[0] // 8)]) for p in photos]
    if try_harder:
        attempts += [(None, p[: max(1, p.shape[0] // 3)]) for p in photos]
        first = photos[0]
        for turn in TURNS:
            r = cv2.rotate(first, turn)
            attempts.append((turn, r[: max(1, r.shape[0] // 3)]))
    head = ""
    for turn, img in attempts:
        text = ocr_text(img)
        head = head or text
        code, version = identify(text, index)
        if code:
            return text, code, version, turn
    return head, None, "", None


def read_application(files: list[Path], index: FormIndex,
                     blank_for: Callable[[str, str], Path],
                     ocr_text: Callable[[np.ndarray], str] = default_ocr_text,
                     ocr_field: Callable[[np.ndarray], tuple[str, float]] = default_ocr_field,
                     form_hint: tuple[str, str] | None = None,
                     ) -> ReadResult:
    files = [Path(f) for f in files]
    if len(files) == 1 and is_pdf(files[0]):
        check_pdf_pages(files[0])
        digital = _read_digital(files[0], index, form_hint)
        if digital:
            return digital

    photos = load_pages(files)
    head, found, version, turn = _recognise(photos, index, ocr_text, try_harder=not form_hint)
    if turn is not None:
        photos = [cv2.rotate(p, turn) for p in photos]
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
    lined_up = match_pages(photos, blank_pages)
    for i, b in enumerate(blank_pages):
        page_widgets = [w for w in widgets if w.page == i]
        aligned = lined_up.get(i)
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
            img, ink = field_image(aligned, b, box)
            x0, y0, x1, y1 = box
            if ink < INK_MIN_PIXELS or ink < INK_MIN_SHARE * max(1, (x1 - x0) * (y1 - y0)):
                fields.append(Field(_field_name(w), w.label, "text", i + 1, ""))
                continue
            value, conf = ocr_field(img)
            value = value.strip()
            fields.append(Field(_field_name(w), w.label, "text", i + 1, value, not value or conf < OCR_SURE))
    return _finish(code, version, lang, fields, head, notes)
