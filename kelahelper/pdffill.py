"""Fill an official Kela AcroForm PDF from the local profile. Always writes a fresh copy."""
from __future__ import annotations

import io
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import BooleanObject, NameObject

from kelahelper.fsutil import write_private
from kelahelper.profile import Profile


def fill_form(blank: Path, mapping: dict[str, str], profile: Profile, out: Path) -> list[str]:
    """Return the PDF field names left unfilled (field absent, or the profile value is empty)."""
    reader = PdfReader(blank)
    pdf_fields = set((reader.get_fields() or {}).keys())

    to_write: dict[str, str] = {}
    unfilled: list[str] = []
    for pdf_field, attr in mapping.items():
        value = getattr(profile, attr, "")
        if pdf_field not in pdf_fields or not value:
            unfilled.append(pdf_field)
        else:
            to_write[pdf_field] = value

    writer = PdfWriter(clone_from=reader)
    for page in writer.pages:
        writer.update_page_form_field_values(page, to_write, auto_regenerate=False)
    writer._root_object["/AcroForm"][NameObject("/NeedAppearances")] = BooleanObject(True)
    buf = io.BytesIO()
    writer.write(buf)
    write_private(Path(out), buf.getvalue())
    return unfilled
