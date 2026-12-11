"""One Composio tool-router session for the bot's user.

The agent never sees hundreds of tool schemas. It gets two tools,
``composio_search`` (find the right tool for a use case) and
``composio_execute`` (run it), which keeps the context small.

Session-level limits are enforced by Composio itself:
- only the configured toolkits (Exa, GitHub, Daytona) are reachable
- tools tagged ``destructiveHint`` are disabled
- Composio's own remote sandbox is off, so code runs in Daytona
"""

from __future__ import annotations

import json
import logging
import threading
from typing import Any

from bot.core.config import STATE_DIR, load_config

log = logging.getLogger(__name__)

_lock = threading.Lock()
_composio: Any = None
_session: Any = None
_SESSION_FILE = STATE_DIR / "composio_session.json"


def client() -> Any:
    global _composio
    with _lock:
        if _composio is None:
            from composio import Composio

            _composio = Composio()  # reads COMPOSIO_API_KEY
        return _composio


def _session_kwargs() -> dict[str, Any]:
    cfg = load_config().composio
    kwargs: dict[str, Any] = {
        "toolkits": {"enable": cfg.get("toolkits", ["exa", "github", "daytona"])},
    }
    if cfg.get("disable_tags"):
        kwargs["tags"] = {"disable": cfg["disable_tags"]}
    if cfg.get("require_approval_tags"):
        kwargs.setdefault("tags", {})["require_approval"] = cfg["require_approval_tags"]
    if cfg.get("tools"):
        kwargs["tools"] = cfg["tools"]
    if cfg.get("disable_composio_sandbox", True):
        kwargs["sandbox"] = {"enable": False}
    return kwargs


def session() -> Any:
    """Return the bot's session, reusing the last one across restarts when possible."""
    global _session
    if _session is not None:
        return _session
    composio = client()
    with _lock:
        if _session is not None:
            return _session
        user_id = load_config().user_id
        kwargs = _session_kwargs()
        fingerprint = json.dumps({"user_id": user_id, **kwargs}, sort_keys=True)
        saved = _load_saved()
        if saved and saved.get("fingerprint") == fingerprint:
            try:
                _session = composio.use(saved["session_id"])
                return _session
            except Exception as exc:  # expired or deleted: make a new one
                log.info(
                    "Composio session %s not reusable: %s", saved["session_id"], exc
                )
        _session = composio.create(user_id=user_id, **kwargs)
        _SESSION_FILE.write_text(
            json.dumps({"session_id": _session.session_id, "fingerprint": fingerprint})
        )
        return _session


def _load_saved() -> dict[str, Any] | None:
    try:
        return json.loads(_SESSION_FILE.read_text())
    except (OSError, ValueError):
        return None


def execute(tool_slug: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Run one tool in the session and return a JSON-safe dict.

    Callers must pass the policy check first (see ``bot.gate.policy``).
    """
    from composio.exceptions import ToolInputRequiredError
    from composio_client import APIStatusError

    try:
        result = session().execute(tool_slug, arguments=arguments)
    except APIStatusError as exc:
        # e.g. 400 "No active connection found for toolkit(s) 'github'":
        # hand it back to the agent instead of crashing the turn.
        return {"result_type": "failed", "error": exc.message}
    except ToolInputRequiredError as exc:
        # Composio-side require_approval: nothing ran.
        return {
            "result_type": "input_required",
            "error": str(exc),
            "questions": {k: v.get("message") for k, v in exc.input_requests.items()},
        }
    return result.model_dump(mode="json", exclude_none=True)


def connection_status() -> dict[str, bool]:
    """Which configured toolkits have an active connected account."""
    items = session().toolkits()
    return {
        t.slug: bool(t.connection and t.connection.is_active)
        for t in getattr(items, "items", items)
    }


def connect_link(toolkit: str) -> str:
    """Start the sign-in for one toolkit and return the URL to open."""
    return session().authorize(toolkit).redirect_url
