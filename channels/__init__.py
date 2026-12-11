"""Channels: where the bot reaches you (terminal, outbox, GitHub issue, iMessage).

One file per channel. ``build()`` turns on the ones enabled in
``config/bot.json``; ``get()`` returns them for tools and the scheduler.
"""

from channels.base import Channel, Channels, build, get

__all__ = ["Channel", "Channels", "build", "get"]
