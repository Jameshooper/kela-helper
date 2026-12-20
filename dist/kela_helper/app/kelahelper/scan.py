"""Recognise and check personal details (personal identity code, IBAN, e-mail, phone) in text.

Nothing is stored from here: callers show the candidates and only save what the user confirms.
"""
from __future__ import annotations

import re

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
