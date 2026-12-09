"""Bot settings from ``bot.json`` at the project root, and where data lives.

Code and templates live in ROOT (the repo, or the image). Everything the bot
writes lives in DATA_DIR (``CREWAI_BOT_DATA``; defaults to ROOT for local runs,
``/data`` in the container, a mounted volume):

- ``DATA_DIR/memory``: identity files, MEMORY.md, daily notes. Seeded from the
  templates in ``ROOT/memory`` on first start, then never overwritten.
- ``DATA_DIR/state``: conversation history (history.db), Composio session,
  approvals, outbox, iMessage chat id.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("CREWAI_BOT_HOME") or Path(__file__).resolve().parents[1])
DATA_DIR = Path(os.environ.get("CREWAI_BOT_DATA") or ROOT)
STATE_DIR = DATA_DIR / "state"
MEMORY_DIR = DATA_DIR / "memory"


def ensure_data_dirs() -> None:
    """Create the data dirs and copy memory templates in, without overwriting."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    (MEMORY_DIR / "daily").mkdir(parents=True, exist_ok=True)
    templates = ROOT / "memory"
    if templates.resolve() == MEMORY_DIR.resolve():
        return
    for src in templates.glob("*.md"):
        dst = MEMORY_DIR / src.name
        if not dst.exists():
            shutil.copyfile(src, dst)


@dataclass
class BotConfig:
    raw: dict[str, Any] = field(default_factory=dict)

    # --- composio -----------------------------------------------------------
    @property
    def user_id(self) -> str:
        return os.environ.get("COMPOSIO_USER_ID") or self.raw["composio"].get(
            "user_id", "default"
        )

    @property
    def composio(self) -> dict[str, Any]:
        return self.raw.get("composio", {})

    # --- proactivity ----------------------------------------------------------
    @property
    def heartbeat(self) -> dict[str, Any]:
        return self.raw.get("proactive", {}).get("heartbeat", {})

    @property
    def dream(self) -> dict[str, Any]:
        return self.raw.get("proactive", {}).get("dream", {})

    @property
    def triggers(self) -> dict[str, Any]:
        return self.raw.get("proactive", {}).get("triggers", {})

    # --- channels / policy -----------------------------------------------------
    @property
    def channels(self) -> dict[str, Any]:
        return self.raw.get("channels", {})

    @property
    def imessage(self) -> dict[str, Any]:
        """iMessage settings. On only when enabled in bot.json AND a Linq key is
        set; the owner's number comes from the environment, never the repo."""
        conf = dict(self.channels.get("imessage") or {})
        conf["to"] = os.environ.get("LINQ_OWNER_NUMBER") or conf.get("to") or ""
        conf["enabled"] = bool(conf.get("enabled")) and bool(os.environ.get("LINQ_API_KEY"))
        return conf

    @property
    def session(self) -> dict[str, Any]:
        return self.raw.get("session", {})

    @property
    def policy(self) -> dict[str, Any]:
        return self.raw.get("policy", {})


_config: BotConfig | None = None


def load_config(path: Path | None = None) -> BotConfig:
    global _config
    if _config is None or path is not None:
        cfg_path = path or ROOT / "bot.json"
        _config = BotConfig(raw=json.loads(cfg_path.read_text()))
        ensure_data_dirs()
    return _config
