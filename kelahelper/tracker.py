"""Tiny sqlite record of what was submitted and by when the next step is due."""
from __future__ import annotations

import calendar
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

from kelahelper.vault import Sealer


@dataclass
class Row:
    id: int
    benefit_id: str
    submitted_on: date
    deadline: date | None


def claim_deadline(paid_on: date) -> date:
    """Six months after the payment date, clamped to the end of the target month."""
    month_index = paid_on.month - 1 + 6
    year = paid_on.year + month_index // 12
    month = month_index % 12 + 1
    day = min(paid_on.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


class Tracker:
    """Each submission is one row: its id and a sealed JSON blob."""

    def __init__(self, db_path: Path, sealer: Callable[[], Sealer]):
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self.sealer = sealer
        with closing(self._conn()) as c, c:
            c.execute("CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY AUTOINCREMENT, blob BLOB NOT NULL)")

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self._path)
        c.execute("PRAGMA secure_delete=ON")
        return c

    def _blob(self, benefit_id: str, submitted_on: str, deadline: str | None) -> bytes:
        data = {"benefit_id": benefit_id, "submitted_on": submitted_on, "deadline": deadline}
        return self.sealer().seal(json.dumps(data).encode("utf-8"))

    def add(self, benefit_id: str, submitted_on: date, deadline: date | None) -> int:
        blob = self._blob(benefit_id, submitted_on.isoformat(), deadline.isoformat() if deadline else None)
        with closing(self._conn()) as c, c:
            return int(c.execute("INSERT INTO entries (blob) VALUES (?)", (blob,)).lastrowid)

    def insert_with_id(self, row_id: int, benefit_id: str, submitted_on: str, deadline: str | None) -> None:
        with closing(self._conn()) as c, c:
            c.execute("INSERT INTO entries (id, blob) VALUES (?, ?)", (row_id, self._blob(benefit_id, submitted_on, deadline)))

    def due_soon(self, today: date, within_days: int = 14) -> list[Row]:
        end = today + timedelta(days=within_days)
        with closing(self._conn()) as c:
            raw = c.execute("SELECT id, blob FROM entries").fetchall()
        rows = []
        for rid, blob in raw:
            d = json.loads(self.sealer().open(blob))
            if d["deadline"] and today.isoformat() <= d["deadline"] <= end.isoformat():
                rows.append(Row(rid, d["benefit_id"], date.fromisoformat(d["submitted_on"]), date.fromisoformat(d["deadline"])))
        return sorted(rows, key=lambda r: (r.deadline, r.id))
