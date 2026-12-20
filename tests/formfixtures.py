"""Synthetic Kela-like forms and 'photos' of them filled in, for reader tests."""
from __future__ import annotations

import subprocess
from pathlib import Path

import cv2
import numpy as np
from reportlab.pdfgen import canvas

LABELS = [
    "Kela XY 1 Hakemus esimerkkietuudesta", "1. Hakijan tiedot", "Henkilötunnus",
    "Sukunimi ja etunimet", "2. Mitä haet", "Haen ensimmäistä kertaa", "Haen jatkoa",
    "3. Allekirjoitus", "Päiväys", "Lisätietoja hakemukseen liittyen tähän kohtaan",
    "Kela käsittelee henkilötietoja tietosuojaselosteen mukaisesti.",
]


def _page(c, fields: bool, filled: dict | None, page_no: int = 1):
    c.setFont("Helvetica-Bold", 14)
    c.drawString(50, 800, f"XY 1  01.24   Sivu {page_no}" if page_no == 1 else f"Sivu {page_no}")
    c.setFont("Helvetica", 10)
    y = 770
    labels = LABELS if page_no == 1 else [f"Liite {page_no}: {t[::-1]}" for t in reversed(LABELS)]
    for i, text in enumerate(labels):
        c.drawString(60 + (i % 3) * 7, y, text * (1 if i % 2 else 2))
        y -= 18
    c.drawString(50, 560, "Henkilötunnus")
    c.rect(50, 530, 200, 24)
    c.drawString(300, 560, "Sukunimi ja etunimet")
    c.rect(300, 530, 220, 24)
    c.rect(50, 480, 14, 14)
    c.drawString(70, 483, "Haen ensimmäistä kertaa")
    c.rect(300, 480, 14, 14)
    c.drawString(320, 483, "Haen jatkoa")
    c.drawString(50, 440, "Päiväys")
    c.rect(50, 410, 120, 24)
    if page_no == 1:
        for k in range(12):
            c.line(50, 380 - k * 22, 545, 380 - k * 22)
            c.drawString(55, 384 - k * 22, f"Rivi {k + 1}: selvitys {'x' * (k % 5 + 3)} {k * 7}")
    else:
        for k in range(8):
            c.rect(60 + (k % 4) * 120, 120 + (k // 4) * 120, 100, 90)
            c.drawString(65 + (k % 4) * 120, 215 + (k // 4) * 120, f"Taulukko {page_no}.{k}")
    if fields:
        f = c.acroForm
        f.textfield(name=f"TX {page_no}01", x=50, y=530, width=200, height=24, borderWidth=0)
        f.textfield(name=f"TX {page_no}02", x=300, y=530, width=220, height=24, borderWidth=0)
        f.checkbox(name=f"CB {page_no}01", x=50, y=480, size=14, buttonStyle="cross", borderWidth=0)
        f.checkbox(name=f"CB {page_no}02", x=300, y=480, size=14, buttonStyle="cross", borderWidth=0)
        f.textfield(name=f"TX {page_no}03", x=50, y=410, width=120, height=24, borderWidth=0)
    if filled:
        c.setFont("Helvetica", 13)
        if filled.get("id"):
            c.drawString(56, 537, filled["id"])
        if filled.get("date"):
            c.drawString(56, 417, filled["date"])
        if filled.get("tick"):
            c.setLineWidth(1.6)
            c.line(51, 481, 63, 493)
            c.line(51, 493, 63, 481)
            c.setLineWidth(1)


def blank_pdf(path: Path, pages: int = 1) -> Path:
    c = canvas.Canvas(str(path))
    for n in range(1, pages + 1):
        _page(c, True, None, n)
        c.showPage()
    c.save()
    return path


def filled_pdf(path: Path, filled: dict, pages: int = 1) -> Path:
    """A flat (no form fields) page that looks like the blank with handwriting on it."""
    c = canvas.Canvas(str(path))
    for n in range(1, pages + 1):
        _page(c, False, filled if n == 1 else None, n)
        c.showPage()
    c.save()
    return path


def render(pdf: Path, out_dir: Path, dpi: int = 150) -> list[Path]:
    subprocess.run(["pdftoppm", "-r", str(dpi), "-gray", "-png", str(pdf), str(out_dir / "r")], check=True)
    return sorted(out_dir.glob("r*.png"))


def photo(png: Path, out: Path, angle: float = 3.0, scale: float = 0.95) -> Path:
    """Rotate, scale and blur a rendered page a little, like a phone photo of paper."""
    img = cv2.imread(str(png), cv2.IMREAD_GRAYSCALE)
    h, w = img.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, scale)
    warped = cv2.warpAffine(img, m, (w, h), borderValue=235)
    cv2.imwrite(str(out), cv2.GaussianBlur(warped, (3, 3), 0))
    return out


def dim_photo(png: Path, out: Path) -> Path:
    """A phone photo in room light: grey paper getting darker to one side, slightly tilted, soft."""
    img = cv2.imread(str(png), cv2.IMREAD_GRAYSCALE)
    h, w = img.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), 1.5, 0.97)
    img = cv2.warpAffine(img, m, (w, h), borderValue=120).astype(np.float32)
    img = img * np.tile(np.linspace(0.62, 0.78, w), (h, 1))
    img = cv2.GaussianBlur(img, (3, 3), 0.8)
    noise = np.random.default_rng(7).normal(0, 4, img.shape)
    cv2.imwrite(str(out), np.clip(img + noise, 0, 255).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 80])
    return out
