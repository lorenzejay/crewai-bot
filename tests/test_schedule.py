from datetime import datetime

import pytest

from crewai_bot import proactive


@pytest.fixture(autouse=True)
def slots_file(tmp_path, monkeypatch):
    monkeypatch.setattr(proactive, "_HEARTBEAT_SLOTS", tmp_path / "slots.json")


SLOTS = ["08:30"]


def test_deploy_after_the_slot_does_not_fire_today():
    now = datetime(2026, 12, 11, 14, 10)
    proactive._init_heartbeat_slots(SLOTS, now)
    assert proactive._due_heartbeat_slot(SLOTS, now) is None


def test_fires_once_at_the_slot():
    proactive._init_heartbeat_slots(SLOTS, datetime(2026, 12, 11, 14, 10))
    assert proactive._due_heartbeat_slot(SLOTS, datetime(2026, 12, 12, 8, 29)) is None
    due = proactive._due_heartbeat_slot(SLOTS, datetime(2026, 12, 12, 8, 30))
    assert due == "08:30"
    proactive._mark_heartbeat_slot(due, datetime(2026, 12, 12, 8, 30))
    assert proactive._due_heartbeat_slot(SLOTS, datetime(2026, 12, 12, 9, 0)) is None


def test_a_missed_slot_runs_once_when_back():
    proactive._init_heartbeat_slots(SLOTS, datetime(2026, 12, 11, 14, 10))
    assert (
        proactive._due_heartbeat_slot(SLOTS, datetime(2026, 12, 13, 11, 0)) == "08:30"
    )


def test_several_slots_catch_up_with_one_run():
    slots = ["08:30", "16:00"]
    proactive._init_heartbeat_slots(slots, datetime(2026, 12, 11, 7, 0))
    now = datetime(2026, 12, 11, 17, 0)
    due = proactive._due_heartbeat_slot(slots, now)
    assert due == "16:00"
    proactive._mark_heartbeat_slot(due, now)
    assert proactive._due_heartbeat_slot(slots, now) is None


@pytest.mark.parametrize(
    ("hhmm", "quiet"),
    [
        ("23:30", True),
        ("02:00", True),
        ("06:59", True),
        ("07:00", False),
        ("12:00", False),
    ],
)
def test_quiet_hours_wrap_midnight(hhmm, quiet):
    h, m = map(int, hhmm.split(":"))
    assert (
        proactive._in_quiet_hours(datetime(2026, 12, 11, h, m), ["23:00", "07:00"])
        is quiet
    )
