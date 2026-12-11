"""Terminal: prints reports, and asks you y/N for writes in chat."""

from __future__ import annotations

import sys
import threading


class TerminalChannel:
    name = "terminal"

    def __init__(self, interactive: bool) -> None:
        self.interactive = interactive
        self._io = threading.Lock()

    def notify(self, text: str, *, title: str) -> None:
        with self._io:
            print(f"\n\033[1;35m◆ {title}\033[0m\n{text}\n", flush=True)

    def confirm(self, question: str) -> bool | None:
        if not (self.interactive and sys.stdin.isatty()):
            return None
        with self._io:
            print(f"\n\033[1;33m⚠ Approval needed\033[0m\n{question}", flush=True)
            answer = input("Approve? [y/N] ").strip().lower()
        return answer in {"y", "yes"}
