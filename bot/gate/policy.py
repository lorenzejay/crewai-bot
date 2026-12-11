"""Permissions enforced in code.

A prompt can ask the model to be careful; this module makes it so. Every
Composio call from the agent goes through ``decide()``:

- ``block``:   matches ``policy.blocked``; never runs, whatever the OAuth scope allows
- ``allow``:   reads (``policy.read_patterns``) and ``policy.always_allow``;
               ``policy.present_allow`` (running code in Daytona) only while you
               are there, chatting or texting. In background turns it is queued:
               a heartbeat reads untrusted text (PR bodies, issues, web pages),
               and a sandbox with internet access is a way to send data out.
- ``confirm``: any other call during a chat turn; a human answers y/N in the
               terminal, outside the model's reach
- ``queue``:   any other call during a heartbeat, trigger or iMessage turn; saved
               to ``state/approvals.json`` for you to approve with ``/approve <id>``
               in the terminal or by texting ``approve <id>``

Unknown tools are treated as writes. Blocked wins over allowed. Queued actions
expire after ``policy.approval_ttl_hours`` (default 24): an old approval may no
longer match the world it was asked in.
"""

from __future__ import annotations

import fnmatch
import json
import threading
import time
import uuid
from typing import Any, Literal

from bot.core.config import STATE_DIR, load_config
from bot.core.runtime import current_mode

Decision = Literal["allow", "confirm", "queue", "block"]

_APPROVALS = STATE_DIR / "approvals.json"
_lock = threading.Lock()


def _matches(slug: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(slug.upper(), p.upper()) for p in patterns)


def decide(tool_slug: str) -> Decision:
    policy = load_config().policy
    if _matches(tool_slug, policy.get("blocked", [])):
        return "block"
    if _matches(tool_slug, policy.get("always_allow", [])) or _matches(
        tool_slug, policy.get("read_patterns", [])
    ):
        return "allow"
    mode = current_mode()
    if mode != "unattended" and _matches(tool_slug, policy.get("present_allow", [])):
        return "allow"
    return "confirm" if mode == "attended" else "queue"


def _ttl_seconds() -> float:
    return float(load_config().policy.get("approval_ttl_hours", 24)) * 3600


def _expired(item: dict[str, Any]) -> bool:
    return time.time() - float(item.get("created_ts", 0)) > _ttl_seconds()


# --- approval queue ---------------------------------------------------------


def _read() -> list[dict[str, Any]]:
    try:
        return json.loads(_APPROVALS.read_text())
    except (OSError, ValueError):
        return []


def _write(items: list[dict[str, Any]]) -> None:
    _APPROVALS.write_text(json.dumps(items, indent=2))


def enqueue(tool_slug: str, arguments: dict[str, Any], reason: str) -> dict[str, Any]:
    item = {
        "id": uuid.uuid4().hex[:6],
        "tool_slug": tool_slug,
        "arguments": arguments,
        "reason": reason,
        "status": "pending",
        "created": time.strftime("%Y-%m-%d %H:%M"),
        "created_ts": time.time(),
    }
    with _lock:
        items = _read()
        items.append(item)
        _write(items)
    return item


def pending() -> list[dict[str, Any]]:
    return [i for i in _read() if i["status"] == "pending" and not _expired(i)]


def run_approval(item_id: str, status: Literal["approved", "denied"]) -> str | None:
    """Resolve a queued action and, if approved, run it.

    The runner executes it, never the model: approval comes from a human typing
    ``/approve`` or texting ``approve``, outside the model's reach. Returns a note
    for the agent to report back, or None when no such pending action exists.
    """
    from bot.integrations import composio_client

    item = resolve(item_id, status)
    if item is None:
        return None
    if status == "approved":
        result = composio_client.execute(item["tool_slug"], item["arguments"])
        outcome = json.dumps(result, default=str)[:3000]
    else:
        outcome = "Not executed."
    return (
        f"[system] The user {status} the queued action {item['id']} "
        f"({item['tool_slug']}). Result: {outcome}\nTell the user briefly what happened."
    )


def resolve(
    item_id: str, status: Literal["approved", "denied"]
) -> dict[str, Any] | None:
    with _lock:
        items = _read()
        for item in items:
            if (
                item["id"] == item_id
                and item["status"] == "pending"
                and not _expired(item)
            ):
                item["status"] = status
                item["resolved"] = time.strftime("%Y-%m-%d %H:%M")
                _write(items)
                return item
    return None
