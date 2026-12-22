"""iMessage through Keiki (https://onkeiki.com): the bot gets a number to text.

Inbound: a thread long-polls Keiki for *turns*. A turn from your number is
queued for the bot's worker and kept alive (lease + typing indicator) until it
is answered. Turns from anyone else are closed unanswered. Unclaimed texts wait
at Keiki for up to 24 hours, so a restart or deploy loses nothing.

Outbound: replies go into the turn they answer. Proactive reports have no turn,
so the report is saved first, then a *notice* asks Keiki to open one; the poller
receives it and sends the saved report as it is, without a model call.

Shared Keiki numbers allow 3 messages per text from you. So every reply is one
message, and a report that cannot be sent now stays saved: reports that pile up
go out together, right after the bot answers your next text.

Env: KEIKI_API_KEY, KEIKI_OWNER_NUMBER (E.164), and optionally
KEIKI_NOTICE_API_KEY (when the first key lacks the ``agents:write`` scope) and
KEIKI_API_BASE (tests and scripts/fake_keiki.py).
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from typing import Any, Callable

import httpx

from bot.core.config import STATE_DIR
from channels.keiki import API, KeikiClient, KeikiError, Turn

log = logging.getLogger(__name__)

MAX_TEXT = 6_000  # one message, never several: each one counts toward the 3
REFRESH_SECONDS = 20  # must stay under half of keiki.LEASE_MS
MAX_HELD = 20
_STATE = STATE_DIR / "keiki.json"


def plain(text: str) -> str:
    """iMessage shows markdown literally: keep the words, drop the syntax."""
    text = re.sub(
        r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1 (\2)", text
    )  # [t](u) -> t (u)
    text = re.sub(r"(\*\*|__|`)", "", text)
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.M)
    return text.strip()


def clip(text: str, limit: int = MAX_TEXT) -> str:
    cut = "\n…(cut)"
    return text if len(text) <= limit else text[: limit - len(cut)] + cut


class _OpenTurn:
    """A turn being answered: refreshes its lease until ``stop`` is set."""

    def __init__(self, turn: Turn) -> None:
        self.turn = turn
        self.sent = 0
        self.stop = threading.Event()


class IMessageChannel:
    """Channel for proactive reports, plus the inbox and reply path for texts."""

    name = "imessage"

    def __init__(
        self, conf: dict[str, Any], client: KeikiClient | None = None
    ) -> None:
        self.dry_run = bool(conf.get("dry_run"))
        self.reply_prefix = conf.get("reply_prefix", "")  # "[dev] " for a local bot
        self.to = conf.get("to", "")
        if not self.to and not self.dry_run:
            raise RuntimeError("iMessage is on but KEIKI_OWNER_NUMBER is not set")
        self.allowed = set(conf.get("allowed_senders") or [self.to])
        self.client = client
        if client is None and not self.dry_run:
            self.client = KeikiClient(
                os.environ["KEIKI_API_KEY"],
                notice_key=os.environ.get("KEIKI_NOTICE_API_KEY"),
                base=os.environ.get("KEIKI_API_BASE") or API,
            )
        self._lock = threading.RLock()  # guards _state and _open
        self._send_lock = threading.Lock()  # one delivery of held reports at a time
        self._state = _load_state()
        self._open: dict[str, _OpenTurn] = {}
        self._must_wait = False  # 3 messages sent; Keiki refuses more until you text
        self._stop = threading.Event()

    # --- outbound -----------------------------------------------------------------
    def notify(self, text: str, *, title: str) -> None:
        text = f"{title}\n\n{text}"
        if self.client is None:
            return self._dry(text)
        self._hold(text)
        self._ask_for_turn()

    def reply(self, text: str, msg: dict[str, Any]) -> None:
        """Answer the text ``msg`` came from (as handed to ``start``'s callback)."""
        if self.client is None:
            return self._dry(text)
        opened = self._open.get(msg.get("turn_id", ""))
        if opened is None:
            self._hold(text)
            return self._ask_for_turn()
        try:
            self._send(opened, text)
        except (KeikiError, httpx.HTTPError) as exc:
            # Turns end after 10 minutes, so a slow answer needs a new one.
            log.warning("iMessage reply not sent, saved for later: %s", exc)
            self._hold(text)
            self._must_wait = _needs_your_text(exc)
            if isinstance(exc, KeikiError) and exc.code == "turn_closed":
                self._ask_for_turn()
            return
        self._deliver_held(opened)

    def finish(self, msg: dict[str, Any], error: str | None = None) -> None:
        """Close the turn; Keiki hands out your next text only after this."""
        opened = self._open.get(msg.get("turn_id", ""))
        if opened is not None:
            self._close(opened, error)

    def _dry(self, text: str) -> None:  # dev: show what would have been texted
        print(f"\n\033[1;36m[iMessage dry-run]\033[0m {plain(text)}\n", flush=True)

    def _send(self, opened: _OpenTurn, text: str) -> None:
        opened.sent += 1
        self.client.send(
            opened.turn,
            clip(self.reply_prefix + plain(text)),
            key=f"{opened.turn.id}-{opened.sent}",
        )

    # --- held reports -------------------------------------------------------------
    def _hold(self, text: str) -> None:
        with self._lock:
            held = [*self._state.get("held", []), text][-MAX_HELD:]
            self._update(held=held)

    def _ask_for_turn(self) -> None:
        """Have Keiki open a turn, so the poller can send what is held."""
        agent_id = self._state.get("agent_id")
        if self._must_wait or not agent_id:
            log.info("report saved; it goes out after your next text")
            return
        try:
            self.client.notice(agent_id, self.to, "crewai-bot has a report to send.")
        except httpx.TimeoutException:
            pass  # Keiki answers once the turn is done; the poller has it either way
        except KeikiError as exc:
            hint = (
                " (the key needs the agents:write scope, or set KEIKI_NOTICE_API_KEY)"
                if exc.status in (401, 403)
                else ""
            )
            log.warning("report saved for your next text: %s%s", exc, hint)
        except httpx.HTTPError as exc:
            log.warning("report saved for your next text: %s", exc)

    def _deliver_held(self, opened: _OpenTurn) -> None:
        with self._send_lock:
            with self._lock:
                held = list(self._state.get("held", []))
            if not held:
                return
            # Newest first until the message is full; older ones stay in the outbox.
            texts: list[str] = []
            for text in reversed(held):
                if texts and len("\n\n".join([text, *texts])) > MAX_TEXT - 100:
                    break
                texts.insert(0, text)
            try:
                self._send(opened, "\n\n".join(texts))
            except (KeikiError, httpx.HTTPError) as exc:
                self._must_wait = _needs_your_text(exc)
                log.warning("reports still saved: %s", exc)
                return
            with self._lock:  # keep anything held while this was being sent
                now = self._state.get("held", [])
                self._update(held=[t for t in now if t not in held])

    # --- inbound --------------------------------------------------------------------
    def start(
        self,
        on_message: Callable[[dict[str, Any]], None],
        on_refused: Callable[[str], None] = lambda _reason: None,
    ) -> None:
        """Poll for texts in the background. ``on_refused`` is told, once, if Keiki
        rejects the key and polling stops."""
        if self.client is None:
            return
        threading.Thread(
            target=self._poll,
            args=(on_message, on_refused),
            name="imessage-poll",
            daemon=True,
        ).start()

    def stop(self) -> None:
        self._stop.set()

    def _poll(
        self,
        on_message: Callable[[dict[str, Any]], None],
        on_refused: Callable[[str], None],
    ) -> None:
        delay = 1
        while not self._stop.is_set():
            try:
                turn = self.client.next_turn()
                delay = 1
            except Exception as exc:  # the only inbound path: it must not die
                if _key_refused(exc):
                    log.error("iMessage stopped: %s", exc)
                    on_refused(str(exc))
                    return
                log.warning("iMessage poll failed, retrying in %ds: %s", delay, exc)
                self._stop.wait(delay)
                delay = min(delay * 2, 60)
                continue
            if turn is None:
                continue
            try:
                self._receive(turn, on_message)
            except Exception:
                log.exception("iMessage turn %s failed", turn.id)

    def _receive(self, turn: Turn, on_message: Callable[[dict[str, Any]], None]) -> None:
        if turn.conversation not in self.allowed or turn.held_back:
            log.warning(
                "iMessage from …%s ignored: not an allowed sender",
                turn.conversation[-4:],
            )
            self.client.complete(turn)
            return
        with self._lock:
            if turn.id in self._open:  # lease lapsed while we worked: use the new token
                self._open[turn.id].turn = turn
                return
            seen = turn.id in self._state.get("done", [])
            if not seen:
                opened = self._open[turn.id] = _OpenTurn(turn)
                if turn.agent_id and turn.agent_id != self._state.get("agent_id"):
                    self._update(agent_id=turn.agent_id)
        if seen:  # answered before a restart, but Keiki missed the completion
            self.client.complete(turn)
            return
        if not turn.text:  # our own notice (or a photo): send what is held
            self._deliver_held(opened)
            self._close(opened, None)
            return
        self._must_wait = False
        threading.Thread(
            target=self._keep_alive, args=(opened,), name="imessage-lease", daemon=True
        ).start()
        on_message({"turn_id": turn.id, "sender": turn.conversation, "text": turn.text})

    def _keep_alive(self, opened: _OpenTurn) -> None:
        while True:
            try:
                self.client.refresh(opened.turn)
                self.client.typing(opened.turn)
            except KeikiError as exc:
                if exc.code == "turn_closed":
                    return
            except httpx.HTTPError:
                pass
            if opened.stop.wait(REFRESH_SECONDS):
                return

    def _close(self, opened: _OpenTurn, error: str | None) -> None:
        opened.stop.set()
        with self._lock:
            self._open.pop(opened.turn.id, None)
            self._update(done=[*self._state.get("done", []), opened.turn.id][-200:])
        try:
            self.client.complete(opened.turn, error)
        except (KeikiError, httpx.HTTPError) as exc:
            log.warning("could not close iMessage turn: %s", exc)

    def _update(self, **values: Any) -> None:
        self._state.update(values)
        tmp = _STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._state))
        tmp.replace(_STATE)


def _key_refused(exc: Exception) -> bool:
    """Keiki says why it refuses a key, and retrying never helps. A bare 403 (a
    proxy in between, say) names no reason and may pass."""
    return (
        isinstance(exc, KeikiError)
        and exc.status in (401, 403)
        and exc.code != "http_error"
    )


def _needs_your_text(exc: Exception) -> bool:
    return isinstance(exc, KeikiError) and exc.code == "recipient_reply_required"


def _load_state() -> dict[str, Any]:
    """agent_id (learned from your first text), held reports, finished turn ids."""
    try:
        data = json.loads(_STATE.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}
