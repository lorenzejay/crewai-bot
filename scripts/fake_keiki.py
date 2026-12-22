"""A stand-in for Keiki on your machine: text a local bot without an account.

    uv run python scripts/fake_keiki.py        # terminal 1: type texts here

    # terminal 2: the bot, polling the stand-in instead of onkeiki.com
    KEIKI_API_BASE=http://127.0.0.1:8788/api/v1 KEIKI_API_KEY=fake \\
    KEIKI_OWNER_NUMBER=+15550000000 CREWAI_BOT_IMESSAGE_LIVE=1 \\
    uv run python -m bot --daemon

Implements what the bot uses of Keiki's inbox API, including the shared line's
limit of 3 messages per text. The tests run against it too.
"""

from __future__ import annotations

import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

OWNER = "+15550000000"
SENDS_PER_TEXT = 3


class FakeKeiki:
    def __init__(self, port: int = 0) -> None:
        self.cond = threading.Condition()
        self.pending: list[dict[str, Any]] = []  # {phone, messages}
        self.turns: dict[str, dict[str, Any]] = {}
        self.sent: list[str] = []  # what reached the phone
        self.completed: list[tuple[str, str]] = []  # (turn id, status)
        self.notices = 0
        self.sends_left = 0
        self._epoch = 0
        self.key_error: str | None = None  # e.g. "key_revoked": refuse every poll
        self.on_sent = lambda text: None
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self._answer(*fake._poll(self.path))

            def do_POST(self) -> None:  # noqa: N802
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
                self._answer(*fake._post(self.path, token, json.loads(body or b"{}")))

            def _answer(self, status: int, data: dict[str, Any]) -> None:
                raw = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/api/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def text(self, text: str, phone: str = OWNER, **extra: Any) -> None:
        """A text from ``phone`` arrives."""
        with self.cond:
            self.sends_left = SENDS_PER_TEXT
            self._queue(phone, {"text": text, "messageId": f"m{time.time_ns()}"}, extra)

    def expire(self) -> None:
        """Every open turn hits its deadline."""
        with self.cond:
            for turn in self.turns.values():
                turn["open"] = False
            self.cond.notify_all()

    def disconnect(self) -> None:
        """End every waiting poll, as when the bot's process goes away."""
        with self.cond:
            self._epoch += 1
            self.cond.notify_all()

    def _queue(self, phone: str, message: dict, extra: dict | None = None) -> None:
        for item in self.pending:  # waiting messages of one chat share a turn
            if item["phone"] == phone:
                item["messages"].append(message)
                break
        else:
            self.pending.append(
                {"phone": phone, "messages": [message], "extra": extra or {}}
            )
        self.cond.notify_all()

    def _busy(self, phone: str) -> bool:
        return any(t["open"] and t["phone"] == phone for t in self.turns.values())

    def _poll(self, path: str) -> tuple[int, dict[str, Any]]:
        if self.key_error:
            return 401, {"error": "Unauthorized", "code": self.key_error}
        wait = re.search(r"wait=(\d+)", path)
        deadline = time.monotonic() + (int(wait[1]) if wait else 25)
        with self.cond:
            epoch = self._epoch
            while True:
                if epoch != self._epoch:
                    return 200, {"turn": None}
                for item in self.pending:
                    if not self._busy(item["phone"]):
                        self.pending.remove(item)
                        return 200, {"turn": self._claim(item)}
                left = deadline - time.monotonic()
                if left <= 0:
                    return 200, {"turn": None}
                self.cond.wait(left)

    def _claim(self, item: dict[str, Any]) -> dict[str, Any]:
        turn_id = f"turn-{len(self.turns) + 1}"
        self.turns[turn_id] = {"phone": item["phone"], "open": True, "keys": set()}
        return {
            "type": "keiki.turn",
            "version": 1,
            "turnId": turn_id,
            "turnToken": f"ht_{turn_id}",
            "agentId": "agent-1",
            "conversationId": item["phone"],
            "heldBack": False,
            "silent": all(m.get("silent") for m in item["messages"]),
            "channel": {"channel": "sms"},
            "messages": item["messages"],
            "keiki": {"apiBase": self.base, "turnUrl": f"{self.base}/turns/{turn_id}"},
            **item["extra"],
        }

    def _post(self, path: str, token: str, body: dict) -> tuple[int, dict[str, Any]]:
        if path.endswith("/notice"):
            with self.cond:
                self.notices += 1
                notice = {"text": body["text"]}
                self._queue(
                    body["phone"], {**notice, "silent": True, "notice": notice}
                )
            return 200, {"ok": True}
        match = re.fullmatch(r"/api/v1/turns/([^/]+)/(\w+)", path)
        turn = self.turns.get(match[1]) if match else None
        if turn is None:
            return 404, {"error": "not_found"}
        if token != f"ht_{match[1]}":
            return 401, {"error": "Unauthorized"}
        action = match[2]
        with self.cond:
            if action == "complete":
                if turn["open"]:
                    self.completed.append((match[1], body["status"]))
                turn["open"] = False
                self.cond.notify_all()
                return 200, {"ok": True}
            if not turn["open"]:
                return 409, {"error": "turn_closed"}
            if action != "messages":
                return 200, {"ok": True}
            if body["idempotencyKey"] in turn["keys"]:
                return 200, {"ok": True, "duplicate": True}
            if self.sends_left <= 0:
                return 429, {"error": "recipient_reply_required", "retryable": False}
            turn["keys"].add(body["idempotencyKey"])
            self.sends_left -= 1
            self.sent.append(body["text"])
        self.on_sent(body["text"])
        return 200, {"ok": True, "messageId": f"out-{len(self.sent)}"}


def main() -> None:
    fake = FakeKeiki(port=8788)
    fake.on_sent = lambda text: print(f"\nbot › {text}\n", flush=True)
    print(f"fake Keiki on {fake.base}; type a text and press Enter")
    for line in sys.stdin:
        if line.strip():
            fake.text(line.strip())


if __name__ == "__main__":
    main()
