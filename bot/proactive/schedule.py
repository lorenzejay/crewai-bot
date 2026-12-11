"""Daily brief timing: fixed times that run once a day, survive restarts, and
catch up once if missed; plus quiet hours."""

from __future__ import annotations

import json
from datetime import datetime

from bot.core.config import STATE_DIR

SLOTS_FILE = STATE_DIR / "heartbeat_slots.json"


def _read_slots() -> dict[str, str]:
    try:
        return json.loads(SLOTS_FILE.read_text())
    except (OSError, ValueError):
        return {}


def _write_slots(data: dict[str, str]) -> None:
    tmp = SLOTS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(SLOTS_FILE)


def init_slots(slots: list[str], now: datetime) -> None:
    """First start with a schedule: slots already past today wait until tomorrow,
    so turning on a daily schedule (or deploying) doesn't fire one immediately."""
    if SLOTS_FILE.exists():
        return
    today, hhmm = now.date().isoformat(), now.strftime("%H:%M")
    _write_slots({s: today for s in slots if s <= hhmm})


def due_slot(slots: list[str], now: datetime) -> str | None:
    """The latest slot that has passed today and hasn't run today."""
    today, hhmm, done = now.date().isoformat(), now.strftime("%H:%M"), _read_slots()
    passed = [s for s in slots if s <= hhmm]
    if passed and done.get(passed[-1]) != today:
        return passed[-1]
    return None


def mark_slot(slot: str, now: datetime) -> None:
    data = _read_slots()
    today = now.date().isoformat()
    for s in list(data) + [slot]:
        if s <= slot:
            data[s] = today  # earlier slots missed today are covered by this run
    _write_slots(data)


def in_quiet_hours(now: datetime, window: list[str] | None) -> bool:
    if not window:
        return False
    start, end = window
    hhmm = now.strftime("%H:%M")
    return start <= hhmm < end if start < end else hhmm >= start or hhmm < end
