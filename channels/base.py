"""Where the bot reaches you: the Channel interface and the fan-out.

``notify`` fans out to every enabled channel. ``confirm`` asks a human
directly (terminal only) and returns None when nobody can answer, in which case
the caller queues the action instead.

Add a channel: create ``channels/<name>.py`` with a class that has ``name`` and
``notify(text, *, title)``, then enable it in ``build()`` from
``config/bot.json`` → ``channels``. See channels/README.md.
"""

from __future__ import annotations

import logging
from typing import Any, Protocol

from bot.core.config import BotConfig
from channels.github_issue import GitHubIssueChannel
from channels.outbox import OutboxChannel
from channels.terminal import TerminalChannel

log = logging.getLogger(__name__)


class Channel(Protocol):
    name: str

    def notify(self, text: str, *, title: str) -> None: ...


class Channels:
    def __init__(
        self,
        channels: list[Any],
        terminal: TerminalChannel | None,
        imessage: Any = None,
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
        from channels.imessage import IMessageChannel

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
