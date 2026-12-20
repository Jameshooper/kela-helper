from datetime import date, timedelta
from pathlib import Path

import pytest

from kelahelper.playbooks import Playbook, PlaybookError, is_stale, load_playbook

VALID = """\
id: demo
title: Demo
source_urls: [https://www.kela.fi/travel-costs]
last_checked: 2026-12-19
routes: {taxi: book by phone}
forms: [SV 4]
"""


def test_loads_valid_playbook(tmp_path: Path):
    f = tmp_path / "demo.yaml"
    f.write_text(VALID, encoding="utf-8")
    pb = load_playbook(f)
    assert pb.id == "demo"
    assert pb.source_urls == ["https://www.kela.fi/travel-costs"]
    assert pb.last_checked == date(2026, 12, 19)
    assert pb.forms == ["SV 4"]


def test_missing_source_urls_raises_playbook_error(tmp_path: Path):
    f = tmp_path / "bad.yaml"
    f.write_text(VALID.replace("source_urls: [https://www.kela.fi/travel-costs]\n", ""), encoding="utf-8")
    with pytest.raises(PlaybookError):
        load_playbook(f)


def test_is_stale_true_at_91_days_false_at_90():
    pb = Playbook("d", "D", ["u"], date(2026, 1, 1), {}, [])
    assert is_stale(pb, date(2026, 1, 1) + timedelta(days=90)) is False
    assert is_stale(pb, date(2026, 1, 1) + timedelta(days=91)) is True


def test_seed_playbook_loads():
    pb = load_playbook(Path(__file__).resolve().parent.parent / "kelahelper" / "data" / "playbooks" / "travel_taxi.yaml")
    assert pb.id == "travel_taxi"
    assert any("transport-by-taxi" in u for u in pb.source_urls)
