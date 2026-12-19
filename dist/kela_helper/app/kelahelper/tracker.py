"""Tiny sqlite record of what was submitted and by when the next step is due."""
from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path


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
    def __init__(self, db_path: Path):
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.execute(
                "CREATE TABLE IF NOT EXISTS submissions ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, benefit_id TEXT NOT NULL,"
                "submitted_on TEXT NOT NULL, deadline TEXT)"
            )

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path)

    def add(self, benefit_id: str, submitted_on: date, deadline: date | None) -> int:
        with self._conn() as c:
            cur = c.execute(
                "INSERT INTO submissions (benefit_id, submitted_on, deadline) VALUES (?, ?, ?)",
                (benefit_id, submitted_on.isoformat(), deadline.isoformat() if deadline else None),
            )
            return int(cur.lastrowid)

    def due_soon(self, today: date, within_days: int = 14) -> list[Row]:
        end = today + timedelta(days=within_days)
        with self._conn() as c:
            rows = c.execute(
                "SELECT id, benefit_id, submitted_on, deadline FROM submissions "
                "WHERE deadline IS NOT NULL AND deadline >= ? AND deadline <= ? ORDER BY deadline",
                (today.isoformat(), end.isoformat()),
            ).fetchall()
        return [Row(r[0], r[1], date.fromisoformat(r[2]), date.fromisoformat(r[3])) for r in rows]
