"""Process-wide turn state shared by the runner and the tools.

One Agent owns one conversation, and overlapping ``handle_turn`` calls on it
raise. Every turn (chat, heartbeat, trigger, approval follow-up) therefore runs
under ``TURN_LOCK``, and ``mode`` says who is there for it: ``attended`` (you, at
the terminal, can answer y/N), ``remote`` (you, texting from your phone: present
but no y/N prompt) or ``unattended`` (nobody).
Tools read ``mode`` to decide whether a write may ask for approval or must be
queued: a bot that starts itself acts while nobody is watching.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Iterator, Literal

Mode = Literal["attended", "remote", "unattended"]

TURN_LOCK = threading.RLock()
_mode: Mode = "unattended"  # safe default: anything outside a chat turn is unattended


def current_mode() -> Mode:
    return _mode


@contextmanager
def turn(mode: Mode) -> Iterator[None]:
    """Hold the turn lock and set the run mode for the duration of one turn."""
    global _mode
    with TURN_LOCK:
        previous, _mode = _mode, mode
        try:
            yield
        finally:
            _mode = previous
