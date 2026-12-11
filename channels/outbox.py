"""Outbox: an append-only log of everything the bot told you. Always on."""

from __future__ import annotations

import time

from bot.core.config import DATA_DIR


class OutboxChannel:
    """Append-only log of everything the bot told you. Always on."""

    name = "outbox"

    def __init__(self, path: str) -> None:
        self.path = DATA_DIR / path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def notify(self, text: str, *, title: str) -> None:
        stamp = time.strftime("%Y-%m-%d %H:%M")
        with self.path.open("a") as fh:
            fh.write(f"\n## {stamp} · {title}\n\n{text}\n")
