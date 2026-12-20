from datetime import date, timedelta
from pathlib import Path

from kelahelper.tracker import Tracker, claim_deadline
from kelahelper.vault import Sealer

SEALER = Sealer(bytes(32))


def test_claim_deadline_six_months():
    assert claim_deadline(date(2026, 3, 15)) == date(2026, 9, 15)


def test_claim_deadline_clamps_31_aug_to_28_feb_in_non_leap_year():
    assert claim_deadline(date(2026, 8, 31)) == date(2027, 2, 28)


def test_claim_deadline_leap_year_feb_29():
    assert claim_deadline(date(2027, 8, 31)) == date(2028, 2, 29)


def test_claim_deadline_rolls_into_next_year():
    assert claim_deadline(date(2026, 12, 19)) == date(2027, 6, 19)


def test_due_soon_includes_boundary_day(tmp_path: Path):
    t = Tracker(tmp_path / "t.db", lambda: SEALER)
    today = date(2026, 12, 19)
    t.add("sv4", today, today + timedelta(days=14))
    t.add("sv4", today, today + timedelta(days=15))
    assert [r.deadline for r in t.due_soon(today)] == [today + timedelta(days=14)]


def test_due_soon_skips_past_and_no_deadline(tmp_path: Path):
    t = Tracker(tmp_path / "t.db", lambda: SEALER)
    today = date(2026, 12, 19)
    t.add("sv4", today, today - timedelta(days=1))
    t.add("sv4", today, None)
    assert t.due_soon(today) == []


def test_rows_survive_reopen(tmp_path: Path):
    db = tmp_path / "t.db"
    rid = Tracker(db, lambda: SEALER).add("sv127", date(2026, 12, 1), date(2027, 6, 1))
    assert rid == 1
    assert Tracker(db, lambda: SEALER).due_soon(date(2027, 5, 25))[0].benefit_id == "sv127"


def test_tracker_rows_are_sealed(tmp_path: Path):
    t = Tracker(tmp_path / "t.db", lambda: SEALER)
    today = date(2026, 12, 19)
    t.add("sv4", today, date(2027, 1, 2))
    raw = (tmp_path / "t.db").read_bytes()
    assert b"sv4" not in raw and b"2026-12-19" not in raw and b"2027-01-02" not in raw
    assert [r.benefit_id for r in t.due_soon(today)] == ["sv4"]
