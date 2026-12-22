"""Proactivity: the bot wakes without you.

Two wake sources feed one job queue, drained by one worker thread:
- Schedule: a daily brief at fixed times (``proactive.heartbeat.at``, or every N
  minutes) works through ``memory/HEARTBEAT.md``, plus a nightly dream that
  consolidates memory. Timing logic lives in ``schedule.py``, prompts in
  ``prompts.py``.
- Events: Composio triggers (new PR, new issue, ...) arrive over Composio's
  realtime channel, so no public webhook URL is needed for local runs.
- iMessage: texts you send the bot's number (``channels/imessage.py``) are
  queued ahead of everything else and answered in the same chat.

Each job runs as an *unattended* turn in the same conversation you chat in, so
the bot remembers what it did on its own. Writes in unattended turns are queued
for approval by ``policy``. The bot reports only when something needs you;
otherwise it answers ``HEARTBEAT_OK`` / ``NO_ACTION`` and stays quiet.
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

import channels
from bot.core import history, memory
from bot.core.config import STATE_DIR, BotConfig
from bot.core.runtime import turn
from bot.gate import policy
from bot.integrations import observability
from bot.proactive.prompts import (
    EVENT_PROMPT,
    HEARTBEAT_PROMPT,
    IMESSAGE_HELP,
    IMESSAGE_PROMPT,
    QUIET_TOKENS,
)
from bot.proactive.schedule import due_slot, in_quiet_hours, init_slots, mark_slot

log = logging.getLogger(__name__)


# Billing errors: retrying cannot help until someone adds credits.
_NO_CREDITS = (
    "credit balance",
    "insufficient credit",
    "insufficient_quota",
    "out of credits",
    "billing",
    # OpenRouter: the key's or workspace's own spend limit
    "budget limit exceeded",
    "key limit exceeded",
    "openrouter_key_limit",
)
# OpenRouter also answers 402 for a moment when many requests run at once.
_TRANSIENT = "in_flight_budget"


def out_of_credits(exc: BaseException | None) -> bool:
    """True if this error (or one it wraps) says the model account is out of credits
    or its spend limit is used up."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        text = str(exc).lower()
        if _TRANSIENT not in text and any(s in text for s in _NO_CREDITS):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


@dataclass(order=True)
class Job:
    priority: int
    kind: str = field(compare=False)
    data: dict[str, Any] = field(default_factory=dict, compare=False)


class ProactiveEngine:
    def __init__(
        self, agent: Any, cfg: BotConfig, run_turn: Callable[[str, str, str], str]
    ):
        self.agent = agent
        self.cfg = cfg
        self.run_turn = run_turn  # (message, mode, kind) -> reply text
        self.jobs: queue.PriorityQueue[Job] = queue.PriorityQueue()
        self._stop = threading.Event()
        self._subscription: Any = None
        self._last_heartbeat = (
            time.monotonic()
        )  # first heartbeat one interval after start
        self._dream_queued = False
        # Tonight's dream attempts: a failed dream is retried a few times, spaced
        # out, then left until tomorrow (instead of re-queued every 20 seconds).
        self._dream_day: Any = None
        self._dream_tries = 0
        self._dream_next = 0.0
        self._last_alert: dict[str, float] = {}  # error text -> when you were told

    # --- lifecycle --------------------------------------------------------------
    def start_worker(self) -> None:
        if not getattr(self, "_worker_started", False):
            self._worker_started = True
            threading.Thread(
                target=self._worker, name="bot-worker", daemon=True
            ).start()

    def start(self) -> None:
        self.start_worker()
        threading.Thread(
            target=self._scheduler, name="bot-scheduler", daemon=True
        ).start()
        if self.cfg.triggers.get("enabled", True):
            try:
                self._start_triggers()
            except Exception:
                log.exception("Composio triggers failed to start; schedule still runs")

    def stop(self) -> None:
        self._stop.set()
        if self._subscription is not None:
            self._subscription.stop()

    def enqueue(self, kind: str, data: dict[str, Any] | None = None) -> None:
        # You (texting) before events before heartbeats before dreams.
        priority = {"imessage": 0, "event": 1, "heartbeat": 2, "dream": 3}.get(kind, 2)
        self.jobs.put(Job(priority, kind, data or {}))

    # --- schedule -----------------------------------------------------------------
    def _scheduler(self) -> None:
        hb = self.cfg.heartbeat
        at = hb.get("at")
        slots = sorted([at] if isinstance(at, str) else at or [])
        every = max(1, int(hb.get("every_minutes", 30))) * 60
        if slots:
            init_slots(slots, datetime.now())
        while not self._stop.wait(20):
            now = datetime.now()
            if not hb.get("enabled", True):
                pass
            elif slots:
                # Fixed daily times: each slot runs once a day, also after a restart
                # (a missed slot runs once when the bot is back, outside quiet hours).
                due = due_slot(slots, now)
                if due and not in_quiet_hours(now, hb.get("quiet_hours")):
                    mark_slot(due, now)
                    self.enqueue("heartbeat")
            elif time.monotonic() - self._last_heartbeat >= every:
                self._last_heartbeat = time.monotonic()
                if not in_quiet_hours(now, hb.get("quiet_hours")):
                    self.enqueue("heartbeat")
            dr = self.cfg.dream
            if dr.get("enabled", True) and now.strftime("%H:%M") >= dr.get(
                "at", "03:00"
            ):
                if (
                    memory.last_dream_date() != now.date()
                    and not self._dream_queued
                    and self._dream_allowed(now)
                ):
                    self._dream_queued = True
                    self.enqueue("dream")

    def _dream_allowed(self, now: datetime) -> bool:
        if self._dream_day != now.date():
            self._dream_day, self._dream_tries, self._dream_next = now.date(), 0, 0.0
        return (
            self._dream_tries < int(self.cfg.dream.get("max_attempts", 3))
            and time.monotonic() >= self._dream_next
        )

    # --- events ---------------------------------------------------------------------
    def _start_triggers(self) -> None:
        from bot.integrations import composio_client

        composio = composio_client.client()
        user_id = self.cfg.user_id
        active = 0
        for sub in self.cfg.triggers.get("subscriptions", []):
            conf = sub.get("config", {})
            if {"OWNER", "REPO"} & {str(v) for v in conf.values()}:
                log.info(
                    "Skipping trigger %s: fill in its config in bot.json", sub["slug"]
                )
                continue
            try:
                composio.triggers.create(
                    sub["slug"], user_id=user_id, trigger_config=conf
                )
                active += 1
            except Exception as exc:
                log.warning("Trigger %s not created: %s", sub["slug"], exc)
        if not active:
            return
        self._subscription = composio.triggers.subscribe()

        @self._subscription.handle(user_id=user_id)
        def _on_event(event: Any) -> None:
            self.enqueue("event", dict(event))

    # --- worker -----------------------------------------------------------------------
    def _worker(self) -> None:
        while not self._stop.is_set():
            self._handle(self.jobs.get())

    def _handle(self, job: Job) -> None:
        try:
            self._run(job)
        except Exception as exc:
            log.exception("proactive %s failed", job.kind)
            if job.kind == "imessage":
                self._answer_failure(job.data, exc)
            elif out_of_credits(exc):
                # Every job fails the same way: one message a day, not one per job.
                self._alert(
                    "Out of model credits (or over the key's spend limit), so background "
                    f"jobs are failing. Add credits or raise the limit. ({exc})",
                    key="out_of_credits",
                    every=24 * 3600,
                )
            else:
                self._alert(f"{job.kind} failed: {exc}")

    def _answer_failure(self, msg: dict[str, Any], exc: Exception) -> None:
        """You are waiting for an answer: say what went wrong, every time."""
        channel = channels.get().imessage
        if channel is None:
            return
        why = (
            "I'm out of model credits or over the key's spend limit."
            if out_of_credits(exc)
            else f"That failed: {str(exc)[:300]}"
        )
        channel.reply(why, msg)
        channel.finish(msg, error=type(exc).__name__)

    def _alert(self, text: str, *, key: str | None = None, every: int = 3600) -> None:
        """Tell you about a failure, but the same failure at most once per ``every``."""
        key = key or text
        now = time.monotonic()
        if now - self._last_alert.get(key, -1e9) < every:
            log.info("not re-sending: %s", text)
            return
        self._last_alert[key] = now
        channels.get().notify(text, title="Bot error")

    def _run_dream(self) -> None:
        # Count the attempt and set the next allowed time before running, so the
        # scheduler cannot queue a second dream while this one is still going.
        self._dream_allowed(datetime.now())
        self._dream_tries += 1
        self._dream_next = (
            time.monotonic() + int(self.cfg.dream.get("retry_minutes", 60)) * 60
        )
        self._dream_queued = False
        tries = int(self.cfg.dream.get("max_attempts", 3))
        try:
            with turn("unattended"), observability.span("dream") as sp:
                summary = memory.dream(
                    self.agent.llm, days=int(self.cfg.dream.get("days_to_fold", 7))
                )
                sp.output(summary)
        except Exception as exc:
            if out_of_credits(exc):
                self._dream_tries = tries  # no retries tonight: they would fail too
                raise
            if self._dream_tries < tries:
                log.warning(
                    "dream attempt %d/%d failed, retrying later: %s",
                    self._dream_tries, tries, exc,
                )
                return
            raise RuntimeError(
                f"{exc} (gave up after {tries} attempts; next try tomorrow)"
            ) from exc
        log.info("dream: %s", summary)

    def run_now(self, kind: str) -> None:
        self._run(Job(0, kind, {}))

    def _over_budget(self) -> bool:
        """Cap background turns per day, so a loop or a noisy repo cannot run up
        the model bill. Your own texts and chats are never capped."""
        cap = int(
            self.cfg.raw.get("proactive", {}).get("max_unattended_turns_per_day", 25)
        )
        path = STATE_DIR / "budget.json"
        today = datetime.now().date().isoformat()
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            data = {}
        if data.get("date") != today:
            data = {"date": today, "turns": 0, "warned": False}
        if data["turns"] >= cap:
            if not data["warned"]:
                data["warned"] = True
                channels.get().notify(
                    f"Hit today's cap of {cap} background turns; heartbeats and events "
                    "are paused until midnight. Texts still work.",
                    title="Budget",
                )
            path.write_text(json.dumps(data))
            return True
        data["turns"] += 1
        path.write_text(json.dumps(data))
        return False

    def _run(self, job: Job) -> None:
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        if job.kind in {"heartbeat", "event"} and self._over_budget():
            log.warning("%s skipped: daily background budget reached", job.kind)
            return
        if job.kind == "dream":
            self._run_dream()
            return

        if job.kind == "imessage":
            self._run_imessage(job.data, now)
            return

        if job.kind == "heartbeat":
            message = HEARTBEAT_PROMPT.format(
                now=now, checklist=memory.heartbeat_checklist()
            )
            title = "Heartbeat"
        elif job.kind == "event":
            event = job.data
            payload = json.dumps(event.get("payload") or {}, indent=1, default=str)
            if len(payload) > 4000:
                payload = payload[:4000] + "\n…(truncated)"
            message = EVENT_PROMPT.format(
                now=now,
                slug=event.get("trigger_slug"),
                toolkit=event.get("toolkit_slug"),
                payload=payload,
            )
            title = f"Event · {event.get('trigger_slug')}"
        else:
            log.warning("unknown job %s", job.kind)
            return

        reply = self.run_turn(message, "unattended", job.kind).strip()
        if reply and not any(reply.startswith(t) for t in QUIET_TOKENS):
            history.record("proactive", "assistant", f"{title}: {reply}", kind=job.kind)
            channels.get().notify(reply, title=title)
        else:
            log.info("%s: nothing to report", job.kind)

    def _run_imessage(self, msg: dict[str, Any], now: str) -> None:
        """A text from you: commands are handled here, anything else is a turn."""
        channel = channels.get().imessage
        if channel is None:
            return
        text = msg["text"].strip()
        word, _, arg = text.lstrip("/").partition(" ")
        word = word.lower()
        is_command = word in {"approvals", "pending", "heartbeat", "help"} or (
            word in {"approve", "deny"} and bool(arg.strip())
        )
        history.record(
            "imessage", "user", text, kind="command" if is_command else "imessage"
        )

        if word in {"approvals", "pending"}:
            items = policy.pending()
            reply = (
                "\n".join(f"{i['id']}: {i['tool_slug']} ({i['reason']})" for i in items)
                or "Nothing waiting."
            )
        elif word in {"approve", "deny"} and arg.strip():
            status = "approved" if word == "approve" else "denied"
            note = policy.run_approval(arg.strip(), status)
            reply = (
                self.run_turn(note, "remote", "approval")
                if note
                else f"No pending action {arg.strip()}."
            )
        elif word == "heartbeat":
            reply = "Running a heartbeat now."
            history.record("imessage", "assistant", reply, kind="command")
            channel.reply(reply, msg)
            channel.finish(msg)
            self.enqueue("heartbeat")
            return
        elif word == "help":
            reply = IMESSAGE_HELP
        else:
            reply = self.run_turn(
                IMESSAGE_PROMPT.format(now=now, text=text), "remote", "imessage"
            )
        history.record(
            "imessage", "assistant", reply, kind="command" if is_command else "imessage"
        )
        channel.reply(reply, msg)
        channel.finish(msg)
