"""Benefit playbooks: rules and sources as data, so adding a benefit means adding a YAML file."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import yaml


class PlaybookError(ValueError):
    pass


@dataclass
class Playbook:
    id: str
    title: str
    source_urls: list[str]
    last_checked: date
    routes: dict
    forms: list[str]


_REQUIRED = ("id", "title", "source_urls", "last_checked", "routes", "forms")


def load_playbook(path: Path) -> Playbook:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    missing = [k for k in _REQUIRED if k not in data]
    if missing:
        raise PlaybookError(f"{path}: missing {', '.join(missing)}")
    checked = data["last_checked"]
    if isinstance(checked, datetime):
        checked = checked.date()
    if not isinstance(checked, date):
        raise PlaybookError(f"{path}: last_checked must be a date")
    return Playbook(
        id=str(data["id"]),
        title=str(data["title"]),
        source_urls=list(data["source_urls"]),
        last_checked=checked,
        routes=dict(data["routes"]),
        forms=list(data["forms"]),
    )


def is_stale(pb: Playbook, today: date, max_age_days: int = 90) -> bool:
    return (today - pb.last_checked).days > max_age_days
