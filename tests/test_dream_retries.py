from contextlib import contextmanager
from datetime import datetime
from types import SimpleNamespace

import pytest

from bot.proactive import engine as eng


class FakeSpan:
    def output(self, _):
        pass


@contextmanager
def fake_span(_name):
    yield FakeSpan()


@contextmanager
def fake_turn(_mode):
    yield


@pytest.fixture
def setup(monkeypatch):
    sent = []
    clock = [1000.0]
    monkeypatch.setattr(
        eng.channels, "get", lambda: SimpleNamespace(notify=lambda t, **k: sent.append(t))
    )
    monkeypatch.setattr(eng.observability, "span", fake_span)
    monkeypatch.setattr(eng, "turn", fake_turn)
    monkeypatch.setattr(eng.time, "monotonic", lambda: clock[0])

    def boom(*a, **k):
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(eng.memory, "dream", boom)
    monkeypatch.setattr(eng.memory, "last_dream_date", lambda: None)
    cfg = SimpleNamespace(
        dream={"max_attempts": 3, "retry_minutes": 60},
        heartbeat={},
        triggers={},
        raw={},
    )
    e = eng.ProactiveEngine(SimpleNamespace(llm=None), cfg, run_turn=lambda *a: "")
    return e, sent, clock


def _tick(e):
    """One scheduler pass for the dream, then run whatever it queued (as the worker does)."""
    now = datetime.now()
    if not e._dream_queued and e._dream_allowed(now):
        e._dream_queued = True
        e._handle(eng.Job(3, "dream", {}))


def test_failing_dream_retries_a_few_times_and_alerts_once(setup):
    e, sent, clock = setup
    # A whole night of 20-second scheduler ticks.
    for _ in range(24 * 180):
        _tick(e)
        clock[0] += 20
    assert e._dream_tries == 3
    assert len(sent) == 1 and "gave up after 3 attempts" in sent[0]


def test_retries_are_spaced_out(setup):
    e, _, clock = setup
    _tick(e)
    for _ in range(100):  # ~33 minutes of ticks: still inside retry_minutes
        clock[0] += 20
        _tick(e)
    assert e._dream_tries == 1


def test_same_error_alerts_at_most_hourly(setup):
    e, sent, clock = setup
    for _ in range(10):
        e._alert("event failed: boom")
        clock[0] += 60
    assert len(sent) == 1
    clock[0] += 3600
    e._alert("event failed: boom")
    assert len(sent) == 2


def test_out_of_credits_is_not_retried_and_alerts_once_a_day(setup, monkeypatch):
    e, sent, clock = setup
    calls = []

    def broke(*a, **k):
        calls.append(1)
        try:
            raise ValueError(
                "Error code: 400 - Your credit balance is too low to access the Anthropic API."
            )
        except ValueError as inner:
            raise RuntimeError("LLM call failed") from inner  # wrapped, as CrewAI does

    monkeypatch.setattr(eng.memory, "dream", broke)
    for _ in range(24 * 180):
        _tick(e)
        clock[0] += 20
    assert len(calls) == 1  # tried once, never retried
    assert len(sent) == 1 and "Out of model credits" in sent[0]
    # Heartbeats and events failing the same way don't text again that day.
    clock[0] = 1000.0 + 12 * 3600
    e._alert("x", key="out_of_credits", every=24 * 3600)
    assert len(sent) == 1


def test_out_of_credits_detection():
    assert eng.out_of_credits(Exception("Your credit balance is too low"))
    # The exact error the server sent (Dec 2026).
    assert eng.out_of_credits(
        Exception(
            "Error code: 400 - {'type': 'error', 'error': {'type': "
            "'invalid_request_error', 'message': 'Your credit balance is too low to "
            "access the Anthropic API. Please go to Plans & Billing to upgrade or "
            "purchase credits.'}, 'request_id': 'req_011Chz6vnjvBqs7TUTWZxioK'}"
        )
    )
    assert not eng.out_of_credits(Exception("overloaded_error"))


def test_openrouter_spend_limits_count_as_out_of_credits():
    assert eng.out_of_credits(
        Exception(
            "Error code: 403 - {'error': {'code': 403, 'message': 'Budget limit "
            "exceeded (daily limit). $1.00 of $1.00 used; resets "
            "2026-12-23T00:00:00.000Z.', 'metadata': {'limit_source': "
            "'openrouter_key_limit'}}}"
        )
    )
    # Too many requests at once: gone in seconds, so not a reason to stop.
    assert not eng.out_of_credits(
        Exception(
            "Error code: 402 - {'error': {'message': 'Insufficient credits', "
            "'metadata': {'reason': 'in_flight_budget_exhausted'}}}"
        )
    )


@pytest.mark.parametrize("error", ["Insufficient credits", "model exploded"])
def test_a_failed_text_is_always_answered(setup, monkeypatch, error):
    e, _, _ = setup
    replies, finished = [], []
    phone = SimpleNamespace(
        reply=lambda text, msg: replies.append(text),
        finish=lambda msg, error=None: finished.append(error),
    )
    monkeypatch.setattr(eng.channels, "get", lambda: SimpleNamespace(imessage=phone))
    monkeypatch.setattr(eng.history, "record", lambda *a, **k: None)

    def fail(*a):
        raise RuntimeError(error)

    e.run_turn = fail
    for _ in range(3):  # never throttled: you are waiting each time
        e._handle(eng.Job(0, "imessage", {"turn_id": "t", "text": "hi"}))
    assert len(replies) == 3 and finished == ["RuntimeError"] * 3
