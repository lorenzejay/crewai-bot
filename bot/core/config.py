"""Bot settings from ``config/bot.json``, and where data lives.

Environment: ``CREWAI_BOT_ENV`` is ``dev`` (the default: your laptop) or
``prod`` (set only on the server). In dev, ``bot.dev.json`` is layered over
``bot.json``: no schedules or triggers, and iMessage in dry-run (replies are
printed, never sent).

Code and templates live in ROOT (the repo, or the image). Everything the bot
writes lives in DATA_DIR (``CREWAI_BOT_DATA``; defaults to ``ROOT/.data``,
gitignored, so local runs never edit the tracked templates; ``/data`` in the
container, a mounted volume):

- ``DATA_DIR/memory``: identity files, MEMORY.md, daily notes. Seeded from the
  templates in ``ROOT/memory`` on first start, then never overwritten.
- ``DATA_DIR/state``: conversation history (history.db), Composio session,
  approvals, outbox, iMessage state.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

ROOT = Path(os.environ.get("CREWAI_BOT_HOME") or Path(__file__).resolve().parents[2])
# Read .env now: the environment and data dir below are fixed at import time.
load_dotenv(ROOT / ".env")

ENV = (os.environ.get("CREWAI_BOT_ENV") or "dev").strip().lower()
if ENV not in ("dev", "prod"):
    raise RuntimeError(f"CREWAI_BOT_ENV must be 'dev' or 'prod', not {ENV!r}")
IS_PROD = ENV == "prod"

DATA_DIR = Path(os.environ.get("CREWAI_BOT_DATA") or ROOT / ".data")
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
        """iMessage settings. On only when enabled in bot.json AND a Keiki key is
        set; the owner's number comes from the environment, never the repo."""
        conf = dict(self.channels.get("imessage") or {})
        conf["to"] = os.environ.get("KEIKI_OWNER_NUMBER") or conf.get("to") or ""
        # Dry-run (dev) needs no API key: nothing is received or sent. Turn it off
        # with CREWAI_BOT_IMESSAGE_LIVE=1, using a Keiki agent and key of its own:
        # two bots on one key would take turns answering your texts.
        conf["dry_run"] = bool(conf.get("dry_run")) and not (
            not IS_PROD and os.environ.get("CREWAI_BOT_IMESSAGE_LIVE") == "1"
        )
        conf["enabled"] = bool(conf.get("enabled")) and (
            conf["dry_run"] or bool(os.environ.get("KEIKI_API_KEY"))
        )
        return conf

    @property
    def session(self) -> dict[str, Any]:
        return self.raw.get("session", {})

    @property
    def policy(self) -> dict[str, Any]:
        return self.raw.get("policy", {})


def check_environment() -> None:
    """Refuse to start a production box as dev (it would run with iMessage in
    dry-run and no schedules). Deploys then roll back instead of going quiet."""
    if not IS_PROD and os.environ.get("SSM_PARAMETER_PREFIX"):
        raise SystemExit(
            "SSM_PARAMETER_PREFIX is set but CREWAI_BOT_ENV is not 'prod'. "
            "Set CREWAI_BOT_ENV=prod on the server."
        )


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in over.items():
        out[key] = (
            _merge(out[key], value)
            if isinstance(value, dict) and isinstance(out.get(key), dict)
            else value
        )
    return out


_config: BotConfig | None = None


def load_config(path: Path | None = None) -> BotConfig:
    """bot.json, with bot.<env>.json layered over it when that file exists."""
    global _config
    if _config is None or path is not None:
        cfg_path = path or ROOT / "config" / "bot.json"
        raw = json.loads(cfg_path.read_text())
        overlay = cfg_path.with_name(f"bot.{ENV}.json")
        if overlay.exists():
            raw = _merge(raw, json.loads(overlay.read_text()))
        _config = BotConfig(raw=raw)
        ensure_data_dirs()
    return _config
