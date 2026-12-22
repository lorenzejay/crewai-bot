"""A small client for Keiki's pull ("inbox") API: https://onkeiki.com/docs/external-harness

Only outbound HTTPS: the bot long-polls for texts, so there is no webhook, open
port or tunnel. Two credentials are involved: the API key claims turns and sends
notices; each claimed turn carries its own short-lived token for replying.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

API = "https://onkeiki.com/api/v1"
POLL_SECONDS = 25  # Keiki allows 0-30
LEASE_MS = 60_000  # a crashed bot's text is handed out again after this long


class KeikiError(Exception):
    def __init__(self, status: int, code: str, message: str = "") -> None:
        super().__init__(f"Keiki {status} {code}" + (f": {message}" if message else ""))
        self.status = status
        self.code = code


@dataclass
class Turn:
    """One claimed turn: what the user texted, and the token to answer it."""

    id: str
    url: str
    token: str = field(repr=False)
    agent_id: str = ""
    conversation: str = ""  # the other person's number, for a 1:1 chat
    held_back: bool = False
    text: str = ""  # what they typed; empty for a turn that only carries a notice

    @classmethod
    def parse(cls, data: dict[str, Any]) -> Turn:
        texts = [
            (m.get("text") or "").strip()
            for m in data.get("messages") or []
            # Our own notices come back as silent messages; they are not the user.
            if not m.get("silent") and not m.get("notice")
        ]
        return cls(
            id=data["turnId"],
            url=data["keiki"]["turnUrl"].rstrip("/"),
            token=data["turnToken"],
            agent_id=data.get("agentId") or "",
            conversation=data.get("conversationId") or "",
            held_back=bool(data.get("heldBack")),
            text="\n".join(t for t in texts if t),
        )


class KeikiClient:
    def __init__(
        self, api_key: str, *, notice_key: str | None = None, base: str = API
    ) -> None:
        self._key = api_key
        self._notice_key = notice_key or api_key
        self._base = base.rstrip("/")
        self._http = httpx.Client(timeout=30)

    def next_turn(self, wait: int = POLL_SECONDS) -> Turn | None:
        """Wait for the next turn. None when nothing arrived (or only a reaction)."""
        data = self._call(
            "GET",
            f"{self._base}/harness/inbox/next",
            self._key,
            params={"wait": wait, "leaseMs": LEASE_MS},
            timeout=wait + 15,
        )
        return Turn.parse(data["turn"]) if data.get("turn") else None

    def send(self, turn: Turn, text: str, *, key: str) -> None:
        """Deliver a text. Never retried here: after a 502 it may have arrived."""
        self._call(
            "POST",
            f"{turn.url}/messages",
            turn.token,
            json={"text": text, "idempotencyKey": key},
        )

    def refresh(self, turn: Turn) -> None:
        self._call("POST", f"{turn.url}/lease", turn.token)

    def typing(self, turn: Turn) -> None:
        self._call("POST", f"{turn.url}/typing", turn.token)

    def complete(self, turn: Turn, error: str | None = None) -> None:
        body = {"status": "failed", "error": error} if error else {"status": "completed"}
        for last in (False, False, True):  # safe to repeat: Keiki ignores duplicates
            try:
                self._call("POST", f"{turn.url}/complete", turn.token, json=body)
                return
            except KeikiError as exc:
                if last or exc.status < 500:
                    raise
            except httpx.TransportError:
                if last:
                    raise

    def notice(self, agent_id: str, phone: str, text: str) -> None:
        """Ask Keiki to open a turn in an existing chat, so we can send into it."""
        self._call(
            "POST",
            f"{self._base}/developer/agents/{agent_id}/notice",
            self._notice_key,
            json={"text": text, "phone": phone},
        )

    def _call(self, method: str, url: str, token: str, **kwargs: Any) -> dict[str, Any]:
        r = self._http.request(
            method, url, headers={"Authorization": f"Bearer {token}"}, **kwargs
        )
        try:
            data = r.json()
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        if not r.is_success:
            # Poll errors name the reason in `code`; turn errors use `error`.
            code = data.get("code") or data.get("error") or "http_error"
            raise KeikiError(r.status_code, str(code), str(data.get("message") or ""))
        return data
