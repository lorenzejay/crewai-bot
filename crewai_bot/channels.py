"""Where the bot reaches you.

``notify`` fans out to every enabled channel. ``confirm`` asks a human
directly (terminal only) and returns None when nobody can answer, in which case
the caller queues the action instead.

Add a channel by implementing ``Channel`` and registering it in ``build()``.
iMessage (Linq) lives in ``crewai_bot/imessage.py``; Slack or email slot in the
same way, e.g. connect the toolkit in Composio and post through
``composio_client.execute``.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from typing import Any, Protocol

from crewai_bot.config import DATA_DIR, BotConfig

log = logging.getLogger(__name__)


class Channel(Protocol):
    name: str

    def notify(self, text: str, *, title: str) -> None: ...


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


class GitHubIssueChannel:
    """Comment on one issue you watch, e.g. a pinned "bot inbox" issue.

    Uses your connected GitHub account through Composio, so GitHub notifications
    (email, mobile app) reach you with no extra integration.
    """

    name = "github_issue"

    def __init__(self, target: str) -> None:
        repo, number = target.split("#", 1)
        self.owner, self.repo = repo.split("/", 1)
        self.issue_number = int(number)

    def notify(self, text: str, *, title: str) -> None:
        from crewai_bot import composio_client

        result = composio_client.execute(
            "GITHUB_CREATE_AN_ISSUE_COMMENT",
            {
                "owner": self.owner,
                "repo": self.repo,
                "issue_number": self.issue_number,
                "body": f"**{title}**\n\n{text}",
            },
        )
        if result.get("result_type") != "completed":
            log.warning("GitHub issue channel failed: %s", result.get("error"))


class Channels:
    def __init__(
        self, channels: list[Any], terminal: TerminalChannel | None, imessage: Any = None
    ) -> None:
        self._channels = channels
        self._terminal = terminal
        self.imessage = imessage  # IMessageChannel, for replying to inbound texts

    def notify(self, text: str, *, title: str = "crewai-bot") -> None:
        for channel in self._channels:
            try:
                channel.notify(text, title=title)
            except Exception:
                log.exception("channel %s failed", channel.name)

    def confirm(self, question: str) -> bool | None:
        return self._terminal.confirm(question) if self._terminal else None


_channels: Channels | None = None


def build(cfg: BotConfig, *, interactive: bool) -> Channels:
    global _channels
    conf = cfg.channels
    items: list[Any] = [OutboxChannel(conf.get("outbox_file", "state/outbox.md"))]
    terminal = None
    if conf.get("terminal", True):
        terminal = TerminalChannel(interactive=interactive)
        items.append(terminal)
    if conf.get("github_issue"):
        items.append(GitHubIssueChannel(conf["github_issue"]))
    imessage = None
    if cfg.imessage["enabled"]:
        from crewai_bot.imessage import IMessageChannel

        imessage = IMessageChannel(cfg.imessage)
        items.append(imessage)
    _channels = Channels(items, terminal, imessage)
    return _channels


def get() -> Channels:
    """Channels for tools. Before ``build()`` runs (e.g. under ``crewai run``),
    nothing is interactive, so writes are queued rather than confirmed."""
    global _channels
    if _channels is None:
        _channels = Channels([], None)
    return _channels
