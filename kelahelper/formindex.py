"""Catalogue of Kela's benefit forms, in Finnish (default) and English."""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

INDEX_PATH = Path(__file__).parent / "data" / "forms_index.json"
BASE = "https://www.kela.fi/api/benefit-forms"
CODE_RE = re.compile(r"^([A-Z]{1,3})\s*-?\s*(\d{1,3})\s*e?$", re.I)


def normalize_code(raw: str) -> str | None:
    """'sv 4', 'SV4e', 'sv-127' -> 'SV4', 'SV127'. Anything else -> None."""
    m = CODE_RE.match((raw or "").strip())
    return f"{m.group(1).upper()}{int(m.group(2))}" if m else None


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


@dataclass(frozen=True)
class FormEntry:
    code: str
    title_fi: str
    title_en: str | None
    has_en: bool
    fields: int

    def language_for(self, lang: str = "fi") -> str:
        return "en" if lang == "en" and self.has_en else "fi"

    def title(self, lang: str = "fi") -> str:
        return (self.title_en or self.title_fi) if self.language_for(lang) == "en" else self.title_fi

    def url(self, lang: str = "fi") -> str:
        suffix = "e" if self.language_for(lang) == "en" else ""
        return f"{BASE}/{self.code}{suffix}.pdf"


class FormIndex:
    def __init__(self, forms: list[FormEntry]):
        self.forms = forms
        self._by_code = {f.code: f for f in forms}

    @classmethod
    def load(cls, path: Path = INDEX_PATH) -> "FormIndex":
        rows = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls([FormEntry(r["code"], r["title_fi"], r.get("title_en"), bool(r["has_en"]), r.get("fields", 0)) for r in rows])

    def get(self, code: str) -> FormEntry | None:
        c = normalize_code(code)
        return self._by_code.get(c) if c else None

    def search(self, query: str, lang: str = "fi", limit: int = 8) -> list[FormEntry]:
        """Match by code, else by words in either language (Finnish first when lang='fi')."""
        q = (query or "").strip()
        if not q:
            return []
        exact = self.get(q)
        if exact:
            return [exact]
        words = [w for w in re.split(r"\W+", _fold(q)) if len(w) > 1]
        if not words:
            return []
        scored = []
        for f in self.forms:
            primary = _fold(f.title(lang))
            other = _fold(f"{f.title_fi} {f.title_en or ''} {f.code}")
            hits = [w for w in words if w in other]
            if len(hits) < len(words):
                continue
            bonus = sum(1 for w in words if w in primary)
            scored.append((-bonus, f.code, f))
        scored.sort(key=lambda t: t[:2])
        return [f for *_, f in scored[:limit]]
