"""Conversation history in SQLite, so threads survive restarts and redeploys.

The live conversation sits in memory inside the CrewAI Agent and is replaced on
every start and daily (see ``Session`` in ``__main__``). This module keeps what
crossed the boundary, so a new conversation can pick up where the last one
stopped:

- what you said (terminal or iMessage), with the channel it came in on
- what the bot answered, and the reports it sent on its own

It records at the edges, never the internal prompts (heartbeat checklists,
trigger payloads, tool output): those are rebuilt each time and would only
crowd the restored context.

The database is ``DATA_DIR/state/history.db``: on the server that is the
``/data`` volume, which survives container restarts and redeploys. Snapshots of
the disk cover losing the server itself. Rows older than ``retention_days``
(bot.json → ``history``, default 90) are pruned at startup.
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timedelta
from typing import Literal

from bot.core.config import STATE_DIR

log = logging.getLogger(__name__)

Role = Literal["user", "assistant"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      TEXT NOT NULL,   -- local time, ISO 8601
    thread  TEXT NOT NULL,   -- terminal | imessage | proactive
    role    TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    kind    TEXT NOT NULL,   -- chat, imessage, command, approval, heartbeat, event
    text    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_ts ON messages (ts);
CREATE INDEX IF NOT EXISTS messages_thread ON messages (thread, id);
"""

MAX_TEXT = 8_000  # per message; a reply longer than this is cut when stored

_lock = threading.Lock()
_ready = False


def _db_path():
    return STATE_DIR / "history.db"


def _connect() -> sqlite3.Connection:
    global _ready
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(_db_path(), timeout=10)
    if not _ready:
        conn.execute("PRAGMA journal_mode=WAL")  # readers never block the writer
        conn.executescript(_SCHEMA)
        conn.commit()
        # Owner-only, including files created before the bot set its umask.
        for suffix in ("", "-wal", "-shm"):
            path = f"{_db_path()}{suffix}"
            if os.path.exists(path):
                os.chmod(path, 0o600)
        _ready = True
    return conn


def record(thread: str, role: Role, text: str, *, kind: str) -> None:
    """Append one message. Never raises: losing a history row must not lose a turn."""
    text = (text or "").strip()
    if not text:
        return
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + " …"
    try:
        with _lock, closing(_connect()) as conn:
            conn.execute(
                "INSERT INTO messages (ts, thread, role, kind, text) VALUES (?, ?, ?, ?, ?)",
                (
                    datetime.now().isoformat(timespec="seconds"),
                    thread,
                    role,
                    kind,
                    text,
                ),
            )
            conn.commit()
    except sqlite3.Error:
        log.exception("could not record a %s message", thread)


def recent(*, limit: int = 40, hours: int = 36) -> list[dict[str, str]]:
    """The latest messages across all threads, oldest first."""
    since = (datetime.now() - timedelta(hours=hours)).isoformat(timespec="seconds")
    try:
        with _lock, closing(_connect()) as conn:
            rows = conn.execute(
                "SELECT ts, thread, role, kind, text FROM messages"
                " WHERE ts >= ? ORDER BY id DESC LIMIT ?",
                (since, limit),
            ).fetchall()
    except sqlite3.Error:
        log.exception("could not read history")
        return []
    keys = ("ts", "thread", "role", "kind", "text")
    return [dict(zip(keys, row)) for row in reversed(rows)]


def transcript(*, limit: int = 40, hours: int = 36, chars: int = 12_000) -> str:
    """Recent messages as plain text for a new conversation to start from.

    Keeps the newest messages that fit in ``chars``, so the end of the thread
    (what was just being discussed) is never the part that gets cut.
    """
    lines: list[str] = []
    used = 0
    for msg in reversed(recent(limit=limit, hours=hours)):
        who = "User" if msg["role"] == "user" else "You"
        text = msg["text"] if len(msg["text"]) <= 1_500 else msg["text"][:1_500] + " …"
        # The record is wrapped in <conversation_record> tags; quoted text must
        # not be able to close them.
        text = re.sub(
            r"</?\s*conversation_record",
            "[conversation_record",
            text,
            flags=re.IGNORECASE,
        )
        line = f"[{msg['ts'][5:16].replace('T', ' ')} · {msg['thread']}] {who}: {text}"
        if used + len(line) > chars:
            break
        lines.append(line)
        used += len(line)
    return "\n".join(reversed(lines))


def prune(retention_days: int = 90) -> int:
    """Delete messages older than ``retention_days``. Returns how many."""
    cutoff = (datetime.now() - timedelta(days=retention_days)).isoformat(
        timespec="seconds"
    )
    try:
        with _lock, closing(_connect()) as conn:
            deleted = conn.execute(
                "DELETE FROM messages WHERE ts < ?", (cutoff,)
            ).rowcount
            conn.commit()
        return deleted
    except sqlite3.Error:
        log.exception("could not prune history")
        return 0
