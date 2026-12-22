"""Put saved answers into the boxes of a blank form.

Two uses: reusing an earlier application's answers on a new copy (`carried_over`, `fit`), and making the PDF
of a saved application from what is saved (`fit_same_form`).
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Iterable

from kelahelper.applications import Field
from kelahelper.autolabel import Widget, fold

# per-claim answers that never carry over to a new copy of a form: dates, places and times, signatures, sums.
# Matched on whole words (Finnish endings included), so "seuraava" is not "eur" and "päivähoito" is not a date.
NOT_CARRIED = re.compile(
    r"paivays|paivamaara|paikka ja aika|allekirjoitu|signature|euromaara|€"
    r"|\w*paiva(?:n|t|na|sta|an|ksi)?\b|\bpvm\b|\bdates?\b"
    r"|\beuro(?:a|s|ina|in)?\b|\beur\b|summa(?:n|t|a)?\b|\bamounts?\b")
DATE_VALUE = re.compile(r"\d{1,2}\.\d{1,2}\.\d{2,4}")


def carried_over(f: Field) -> bool:
    """Answers worth reusing on a new copy: not guesses, not dates, sums or signatures of that one claim."""
    if not f.value or f.unsure or f.name.startswith("DT ") or NOT_CARRIED.search(fold(f.label)):
        return False
    return not DATE_VALUE.fullmatch(f.value.strip())


def _split(f: Field) -> tuple[str, str]:
    """A tick box is saved as "<field>|<on value>"."""
    name, _, on = f.name.rpartition("|")
    return name, on


def _tick_places(fields: Iterable[Field], widgets: Iterable[Widget]) -> dict[str, tuple[str, str]]:
    """Saved tick box -> (field, on value) on the blank.

    Kela's Finnish and English copies share field names but name the "on" values in their own language
    ("/Kyllä." and "/Yes."). Both lists are in reading order, so when a field has the same number of boxes
    in both, the boxes pair up by their order."""
    old, new = defaultdict(list), defaultdict(list)
    for f in fields:
        if f.kind == "check":
            old[_split(f)[0]].append(_split(f)[1])
    for w in widgets:
        if w.kind == "check":
            new[w.name].append(w.on_value)
    out = {}
    for name, ons in old.items():
        there = new.get(name, [])
        if all(on in there for on in ons):
            pairs = zip(ons, ons, strict=True)
        elif len(ons) == len(there):
            pairs = zip(ons, there, strict=True)
        else:
            continue
        out.update({f"{name}|{a}": (name, b) for a, b in pairs})
    return out


def fit(fields: list[Field], widgets: list[Widget], keep=lambda f: bool(f.value)) -> dict[str, str]:
    """Values for pdffill's `extra`: text by field name, ticks as the blank's own "on" value."""
    texts = {w.name for w in widgets if w.kind == "text"}
    places = _tick_places(fields, widgets)
    out: dict[str, str] = {}
    for f in fields:
        if not keep(f):
            continue
        if f.kind == "check":
            if f.name in places:
                name, on = places[f.name]
                out[name] = on
        elif f.name in texts:
            out[f.name] = f.value
    return out


def fit_same_form(fields: list[Field], widgets: list[Widget]) -> tuple[dict[str, str], list[str]] | None:
    """(values, labels of answers left out) for the PDF of a saved application, or None if it is another form.

    Kela reuses names like "TX 1000" on every form, so an answer goes in only where the question printed
    by the box is still the one it was given to."""
    on_blank = {(w.name if w.kind == "text" else f"{w.name}|{w.on_value}", fold(w.label)) for w in widgets}
    here = [f for f in fields if (f.name, fold(f.label)) in on_blank]
    labelled = [f for f in fields if f.label]
    if not here or sum(1 for f in here if f.label) < len(labelled) / 2:
        return None
    values = fit(here, widgets)
    names = {w.name for w in widgets if w.kind == "text"}
    for f in here:  # Kela repeats some boxes on later pages as "<name>copy": they follow the first one
        copy = f"{f.name}copy"
        if f.kind == "text" and copy in names:
            if f.value:
                values[copy] = f.value
            else:
                values.pop(copy, None)
    known = {id(f) for f in here}
    return values, [f.label or f.name for f in fields if f.value and id(f) not in known]
