"""Fill an official Kela AcroForm PDF from the local profile. Always writes a fresh copy."""
from __future__ import annotations

import io
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import BooleanObject, NameObject

from kelahelper.fsutil import write_private
from kelahelper.profile import Profile


def fill_form(blank: Path, mapping: dict[str, str], profile: Profile, out: Path,
              extra: dict[str, str] | None = None) -> list[str]:
    """Return the PDF field names left unfilled (field absent, or the profile value is empty).

    extra maps PDF field names to values from an earlier application: text, or a tick box's
    "on" name such as "/1". Profile values win where both have one.
    """
    reader = PdfReader(blank)
    all_fields = reader.get_fields() or {}
    pdf_fields = set(all_fields.keys())

    to_write: dict[str, str] = {}
    unfilled: list[str] = []
    for pdf_field, attr in mapping.items():
        value = getattr(profile, attr, "")
        if pdf_field not in pdf_fields or not value:
            unfilled.append(pdf_field)
        else:
            to_write[pdf_field] = value

    ticks: dict[str, str] = {}
    for name, value in (extra or {}).items():
        if name not in pdf_fields or not value or name in to_write:
            continue
        if all_fields[name].get("/FT") == "/Btn":
            ticks[name] = value
        else:
            to_write[name] = value

    writer = PdfWriter(clone_from=reader)
    for page in writer.pages:
        writer.update_page_form_field_values(page, to_write, auto_regenerate=False)
        if ticks:
            _tick(page, ticks)
    writer._root_object["/AcroForm"][NameObject("/NeedAppearances")] = BooleanObject(True)
    buf = io.BytesIO()
    writer.write(buf)
    write_private(Path(out), buf.getvalue())
    return unfilled


def _tick(page, ticks: dict[str, str]) -> None:
    """Switch on the tick box whose "on" name matches; its siblings in the same field go off."""
    for ref in page.get("/Annots") or []:
        a = ref.get_object()
        node = a if a.get("/T") is not None else a.get("/Parent")
        node = node.get_object() if node is not None else None
        if node is None or str(node.get("/T")) not in ticks:
            continue
        on = ticks[str(node["/T"])]
        states = [str(k) for k in ((a.get("/AP") or {}).get("/N") or {}).keys()]
        a[NameObject("/AS")] = NameObject(on if on in states else "/Off")
        node[NameObject("/V")] = NameObject(on)
