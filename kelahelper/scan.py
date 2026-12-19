"""Read personal details out of an older application (PDF or photo) to suggest profile values.

Nothing is stored from here: callers show the candidates and only save what the user confirms.
"""
from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

from pypdf import PdfReader
from pdfminer.high_level import extract_text

from kelahelper.autolabel import guess_fields

PID_CHARS = "0123456789ABCDEFHJKLMNPRSTUVWXY"
PID_RE = re.compile(r"\b(\d{6})([-+A-FU-Y])(\d{3})([0-9A-Y])\b", re.I)
IBAN_RE = re.compile(r"\b([A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?)\b")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE_RE = re.compile(r"(?<![\w-])(\+?\d[\d ()-]{6,16}\d)(?![\w-])")


def valid_pid(pid: str) -> bool:
    m = PID_RE.fullmatch((pid or "").strip())
    if not m:
        return False
    n = int(m.group(1) + m.group(3))
    return PID_CHARS[n % 31] == m.group(4).upper()


def valid_iban(iban: str) -> bool:
    s = re.sub(r"\s+", "", iban or "").upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", s):
        return False
    moved = s[4:] + s[:4]
    return int("".join(str(int(c, 36)) for c in moved)) % 97 == 1


def find_candidates(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in PID_RE.finditer(text):
        if valid_pid(m.group(0)):
            out["personal_id"] = m.group(0).upper()
            break
    for m in IBAN_RE.finditer(text):
        if valid_iban(m.group(1)):
            out["iban"] = re.sub(r"\s+", "", m.group(1)).upper()
            break
    m = EMAIL_RE.search(text)
    if m:
        out["email"] = m.group(0)
    for m in PHONE_RE.finditer(text):
        digits = re.sub(r"\D", "", m.group(1))
        if 7 <= len(digits) <= 15 and not valid_pid(m.group(1)) and not (set(digits) <= {"0"}):
            out["phone"] = m.group(1).strip()
            break
    return out


def default_ocr(path: Path) -> str:
    """OCR a photo or image-only PDF with tesseract (Finnish + English). Empty if unavailable."""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            images = [str(path)]
            if Path(path).read_bytes()[:4] == b"%PDF":
                subprocess.run(["pdftoppm", "-r", "200", "-png", "-l", "4", str(path), f"{tmp}/p"], check=True, timeout=60)
                images = sorted(str(p) for p in Path(tmp).glob("p*.png"))
            parts = []
            for img in images:
                r = subprocess.run(["tesseract", img, "-", "-l", "fin+eng"], capture_output=True, text=True, timeout=90)
                parts.append(r.stdout)
            return "\n".join(parts)
    except (OSError, subprocess.SubprocessError):
        return ""


def _form_values(pdf: Path) -> dict[str, str]:
    """Values typed into the PDF's own fields, assigned by the printed label next to each field."""
    try:
        fields = PdfReader(str(pdf)).get_fields() or {}
        out: dict[str, str] = {}
        for g in guess_fields(pdf):
            v = str((fields.get(g.field) or {}).get("/V") or "").strip()
            if g.attr and v:
                out[g.attr] = v
        return out
    except Exception:  # unreadable or oddly built PDF: fall back to text
        return {}


def scan_pdf(path: Path, ocr: Callable[[Path], str] = default_ocr) -> dict[str, str]:
    path = Path(path)
    found: dict[str, str] = {}
    is_pdf = path.read_bytes()[:4] == b"%PDF"
    if is_pdf:
        found.update(_form_values(path))
        try:
            text = extract_text(str(path))
        except Exception:
            text = ""
    else:
        text = ""
    if len(text.strip()) < 20:
        text = text + "\n" + ocr(path)
    for k, v in find_candidates(text).items():
        found.setdefault(k, v)
    if "personal_id" in found and not valid_pid(found["personal_id"]):
        del found["personal_id"]
    if "iban" in found and not valid_iban(found["iban"]):
        del found["iban"]
    return found
