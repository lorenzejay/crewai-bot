"""iMessage through Linq: the bot gets its own number.

Outbound: replies go to the chat a text came from
(``POST /v3/chats/{chat_id}/messages``); proactive reports go to your number
(``POST /v3/messages``, Linq picks the line and reuses the chat).

Inbound: Linq posts signed ``message.received`` webhooks to a small local
server. Each delivery is verified (Standard Webhooks HMAC, 5-minute replay
window), de-duplicated on ``event_id``, filtered to the allowed senders, and
queued as a job; the HTTP reply returns immediately, as Linq requires a 2xx
within 10 seconds.

Linq needs a public https URL for the webhook. In production Caddy terminates
TLS and forwards only ``/linq`` here (deploy/). Locally, run a tunnel such as
``ngrok http 8787`` and register ``https://<tunnel>/linq?version=2026-02-03``
for ``message.received``.

Hardening: bodies over 1 MB are refused before they are read; the signature is
checked before the body is parsed; seen event ids survive restarts; only
``POST /linq`` and ``GET /healthz`` exist.

Env: LINQ_API_KEY, LINQ_WEBHOOK_SECRET (``whsec_...``), LINQ_OWNER_NUMBER,
BOT_BIND (default 127.0.0.1; 0.0.0.0 inside the container).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
import uuid
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

import httpx

from bot.core.config import STATE_DIR

log = logging.getLogger(__name__)

API = "https://api.linqapp.com/api/partner/v3"
MAX_TEXT = 9_000  # Linq's limit is 10,000 characters per text part
MAX_BODY = 1_000_000  # bytes; a real message.received is a few KB
_STATE = STATE_DIR / "imessage.json"
_SEEN = STATE_DIR / "imessage_seen.json"


def plain(text: str) -> str:
    """iMessage shows markdown literally: keep the words, drop the syntax."""
    text = re.sub(
        r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1 (\2)", text
    )  # [t](u) -> t (u)
    text = re.sub(r"(\*\*|__|`)", "", text)
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.M)
    return text.strip()


class LinqClient:
    def __init__(self, api_key: str) -> None:
        self._http = httpx.Client(
            base_url=API,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=20,
        )

    def send(
        self, text: str, *, chat_id: str | None = None, to: str | None = None
    ) -> str | None:
        """Send text; returns the chat id it landed in."""
        chunks = [text[i : i + MAX_TEXT] for i in range(0, len(text), MAX_TEXT)] or [""]
        for chunk in chunks:
            message = {
                "parts": [{"type": "text", "value": chunk}],
                "idempotency_key": str(uuid.uuid4()),
            }
            if chat_id:
                r = self._http.post(
                    f"/chats/{chat_id}/messages", json={"message": message}
                )
            else:
                r = self._http.post("/messages", json={"to": [to], "message": message})
            r.raise_for_status()
            chat_id = chat_id or r.json().get("chat_id")
        return chat_id


class IMessageChannel:
    """Channel for proactive reports, plus the reply path for inbound texts."""

    name = "imessage"

    def __init__(self, conf: dict[str, Any]) -> None:
        self.dry_run = bool(conf.get("dry_run"))
        self.reply_prefix = conf.get("reply_prefix", "")  # "[dev] " for a local bot
        if not conf.get("to") and not self.dry_run:
            raise RuntimeError("iMessage is on but LINQ_OWNER_NUMBER is not set")
        self.to = conf.get("to", "")
        self.client = None if self.dry_run else LinqClient(os.environ["LINQ_API_KEY"])
        self._chat_id = _load_state().get("chat_id")

    def notify(self, text: str, *, title: str) -> None:
        self.reply(f"{title}\n\n{text}")

    def reply(self, text: str, chat_id: str | None = None) -> None:
        if self.client is None:  # dev: show what would have been texted
            print(f"\n\033[1;36m[iMessage dry-run]\033[0m {plain(text)}\n", flush=True)
            log.info("iMessage dry-run: %d chars not sent", len(text))
            return
        chat_id = chat_id or self._chat_id
        new_id = self.client.send(
            self.reply_prefix + plain(text), chat_id=chat_id, to=self.to
        )
        if new_id and new_id != self._chat_id:
            self._chat_id = new_id
            _STATE.write_text(json.dumps({"chat_id": new_id}))


def _load_state() -> dict[str, Any]:
    try:
        return json.loads(_STATE.read_text())
    except (OSError, ValueError):
        return {}


# --- inbound webhooks --------------------------------------------------------


def verify(secret: str, body: bytes, headers: Any, *, tolerance: int = 300) -> bool:
    """Standard Webhooks check, as documented by Linq."""
    msg_id = headers.get("webhook-id")
    ts = headers.get("webhook-timestamp")
    sig = headers.get("webhook-signature")
    if not (msg_id and ts and sig):
        return False
    try:
        if abs(time.time() - int(ts)) > tolerance:
            return False  # replay protection
        key = base64.b64decode(secret.removeprefix("whsec_"))
    except ValueError:
        return False
    signed = f"{msg_id}.{ts}.".encode() + body
    expected = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
    return any(
        s.startswith("v1,") and hmac.compare_digest(expected, s[3:])
        for s in sig.split(" ")
    )


def parse_inbound(event: dict[str, Any]) -> dict[str, Any] | None:
    """Pull chat id, sender and text out of a message.received event (2026-02-03)."""
    if event.get("event_type") != "message.received":
        return None
    data = event.get("data") or {}
    if data.get("direction") != "inbound":
        return None
    text = "\n".join(
        p.get("value", "") for p in data.get("parts", []) if p.get("type") == "text"
    ).strip()
    if not text:
        return None
    return {
        "chat_id": (data.get("chat") or {}).get("id"),
        "sender": (data.get("sender_handle") or {}).get("handle"),
        "message_id": data.get("id"),
        "text": text,
    }


def route(text: str, conf: dict[str, Any]) -> str | None:
    """Prod and a local dev bot can both receive your texts; a prefix picks one.

    ``only_prefix`` (dev): handle only texts starting with it, prefix stripped.
    ``ignore_prefix`` (prod): skip texts starting with it. Returns the text to
    handle, or None when the text belongs to the other environment.
    """
    lowered = text.lstrip().lower()
    only, skip = conf.get("only_prefix"), conf.get("ignore_prefix")
    if only:
        if not lowered.startswith(only.lower()):
            return None
        return text.lstrip()[len(only) :].strip() or None
    if skip and lowered.startswith(skip.lower()):
        return None
    return text


def start_webhook_server(
    conf: dict[str, Any], on_message: Callable[[dict[str, Any]], None]
) -> ThreadingHTTPServer:
    secret = os.environ.get("LINQ_WEBHOOK_SECRET", "")
    if not secret.startswith("whsec_"):
        raise RuntimeError(
            "iMessage is on but LINQ_WEBHOOK_SECRET (whsec_...) is not set"
        )
    allowed = set(conf.get("allowed_senders") or [conf["to"]])
    seen: OrderedDict[str, None] = OrderedDict.fromkeys(_load_seen())
    seen_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        server_version = "bot"
        sys_version = ""

        def do_GET(self) -> None:  # noqa: N802
            self._answer(200 if self.path == "/healthz" else 404)

        def do_POST(self) -> None:  # noqa: N802
            if self.path.split("?", 1)[0] != "/linq":
                return self._answer(404)
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self._answer(400)
            if length <= 0 or length > MAX_BODY:
                return self._answer(413)
            body = self.rfile.read(length)
            if not verify(secret, body, self.headers):
                log.warning("iMessage webhook: bad signature, dropped")
                return self._answer(401)
            try:
                event = json.loads(body)
            except ValueError:
                return self._answer(400)
            event_id = event.get("event_id", "")
            with seen_lock:  # at-least-once delivery: drop duplicates
                if event_id in seen:
                    return self._answer(200)
                seen[event_id] = None
                if len(seen) > 1000:
                    seen.popitem(last=False)
                _save_seen(list(seen))
            self._answer(200)  # acknowledge fast; the turn runs on the worker
            msg = parse_inbound(event)
            if msg is None:
                return
            if msg["sender"] not in allowed:
                log.warning(
                    "iMessage from %s ignored: not in allowed_senders", msg["sender"]
                )
                return
            routed = route(msg["text"], conf)
            if routed is None:
                return  # meant for the other environment
            msg["text"] = routed
            on_message(msg)

        def _answer(self, code: int) -> None:
            self.send_response(code)
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass  # keep the chat terminal quiet

    host = os.environ.get("BOT_BIND", "127.0.0.1")
    port = int(conf.get("webhook_port", 8787))
    server = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(
        target=server.serve_forever, name="imessage-webhook", daemon=True
    ).start()
    log.info("iMessage webhook listening on http://%s:%s/linq", host, port)
    return server


def _load_seen() -> list[str]:
    try:
        return [str(x) for x in json.loads(_SEEN.read_text())][-1000:]
    except (OSError, ValueError, TypeError):
        return []


def _save_seen(ids: list[str]) -> None:
    tmp = _SEEN.with_suffix(".tmp")
    tmp.write_text(json.dumps(ids))
    tmp.replace(_SEEN)
