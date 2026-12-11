"""Send a signed fake iMessage to a locally running bot (dev only).

Exercises the whole inbound path (signature check, de-duplication, queue, turn,
reply) without Linq: in dev the reply is printed by the bot, never texted.

    uv run python -m crewai_bot          # terminal 1
    uv run python scripts/fake_imessage.py "what's pending?"   # terminal 2

Signs with LINQ_WEBHOOK_SECRET and sends as LINQ_OWNER_NUMBER, both from .env.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sys
import time
import uuid
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    load_dotenv(ROOT / ".env")
    if (os.environ.get("CREWAI_BOT_ENV") or "dev") != "dev":
        print("refusing: this script is for CREWAI_BOT_ENV=dev only", file=sys.stderr)
        return 2
    text = " ".join(sys.argv[1:]).strip()
    if not text:
        print(__doc__)
        return 2
    if not text.lower().startswith("dev:"):
        text = f"dev: {text}"  # a local bot only handles texts meant for dev
    secret = os.environ.get("LINQ_WEBHOOK_SECRET", "")
    sender = os.environ.get("LINQ_OWNER_NUMBER", "")
    if not secret.startswith("whsec_") or not sender:
        print("set LINQ_WEBHOOK_SECRET and LINQ_OWNER_NUMBER in .env", file=sys.stderr)
        return 2

    event = {
        "event_id": f"dev-{uuid.uuid4()}",
        "event_type": "message.received",
        "data": {
            "direction": "inbound",
            "id": f"dev-msg-{uuid.uuid4().hex[:8]}",
            "chat": {"id": "dev-chat"},
            "sender_handle": {"handle": sender},
            "parts": [{"type": "text", "value": text}],
        },
    }
    body = json.dumps(event).encode()
    msg_id, ts = f"msg_{uuid.uuid4().hex[:12]}", str(int(time.time()))
    key = base64.b64decode(secret.removeprefix("whsec_"))
    sig = base64.b64encode(
        hmac.new(key, f"{msg_id}.{ts}.".encode() + body, hashlib.sha256).digest()
    )
    port = int(os.environ.get("BOT_WEBHOOK_PORT", "8787"))
    try:
        r = httpx.post(
            f"http://127.0.0.1:{port}/linq",
            content=body,
            headers={
                "content-type": "application/json",
                "webhook-id": msg_id,
                "webhook-timestamp": ts,
                "webhook-signature": f"v1,{sig.decode()}",
            },
            timeout=10,
        )
    except httpx.ConnectError:
        print(
            f"no bot listening on 127.0.0.1:{port}; start it with: uv run python -m crewai_bot"
        )
        return 1
    print(
        f"webhook -> {r.status_code}"
        + ("  (the bot prints its reply)" if r.status_code == 200 else "")
    )
    return 0 if r.status_code == 200 else 1


if __name__ == "__main__":
    raise SystemExit(main())
