"""Tracing: Braintrust over OpenTelemetry, plus CrewAI AMP (see ``setup_amp``).

Off unless BRAINTRUST_API_KEY is set. Traces go to the Braintrust project named
by BRAINTRUST_PARENT (default ``project_name:crewai-bot`` in prod,
``project_name:crewai-bot-dev`` in dev).

What gets traced:
- one root span per turn: ``turn:chat``, ``turn:heartbeat``, ``turn:event``,
  ``turn:approval``, plus ``dream``; tagged with mode (attended/unattended)
- every model call (OpenRouter, via the OpenAI SDK instrumentor): prompts,
  completions, tokens, nested under the turn
- every tool call (Composio search/execute, memory), with the policy decision

The CrewAI instrumentor from the CrewAI docs is not used: it hooks
``Crew.kickoff``, ``Task`` and the generic ``LLM.call``, none of which a
standalone conversational Agent on a native provider goes through.
"""

from __future__ import annotations

import atexit
import json
import logging
import os
from contextlib import contextmanager
from typing import Any, Iterator

log = logging.getLogger(__name__)

_tracer: Any = None


def setup() -> bool:
    """Configure tracing once. Returns True when traces go to Braintrust."""
    global _tracer
    if _tracer is not None:
        return True
    if not os.environ.get("BRAINTRUST_API_KEY"):
        return False
    try:
        from braintrust.otel import BraintrustSpanProcessor
        from opentelemetry import trace
        from opentelemetry.sdk.trace import TracerProvider
    except ImportError as exc:
        log.warning("Braintrust tracing unavailable: %s", exc)
        return False

    from bot.core.config import IS_PROD

    # Dev traces go to their own project so they never mix with production's.
    os.environ.setdefault(
        "BRAINTRUST_PARENT",
        "project_name:crewai-bot" if IS_PROD else "project_name:crewai-bot-dev",
    )
    # Record prompt and completion text on model spans, not just metadata.
    os.environ.setdefault("TRACELOOP_TRACE_CONTENT", "true")

    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        provider = TracerProvider()
        trace.set_tracer_provider(provider)
    provider.add_span_processor(BraintrustSpanProcessor())
    _instrument_model_sdk(provider)
    atexit.register(provider.shutdown)  # flush buffered spans on exit

    _tracer = trace.get_tracer("crewai-bot")
    return True


def setup_amp() -> bool:
    """Send CrewAI's own execution traces to CrewAI AMP. Returns True when on.

    Off unless a personal access token is set: ``CREWAI_AMP_PAT`` (this bot's
    name for it) or ``CREWAI_USER_PAT`` (CrewAI's). CrewAI then traces every
    ``Agent`` turn itself, authenticated with the token, alongside Braintrust.
    ``CREWAI_TRACING_ENABLED=false`` still turns it off.
    """
    token = os.environ.get("CREWAI_USER_PAT") or os.environ.get("CREWAI_AMP_PAT")
    if not token:
        return False
    os.environ["CREWAI_USER_PAT"] = token
    os.environ.setdefault("CREWAI_TRACING_ENABLED", "true")
    return os.environ["CREWAI_TRACING_ENABLED"].lower() not in ("false", "0")


def _instrument_model_sdk(provider: Any) -> None:
    """Trace calls of whichever model SDK is installed (agent.json -> llm)."""
    try:  # OpenRouter (and other compatible APIs) via the openai SDK
        from opentelemetry.instrumentation.openai import OpenAIInstrumentor

        OpenAIInstrumentor().instrument(tracer_provider=provider)
    except ImportError:
        pass


def _json(value: Any) -> str:
    return json.dumps(value, default=str)[:20_000]


class _Span:
    def __init__(self, span: Any) -> None:
        self._span = span

    def output(self, value: Any) -> None:
        if self._span is not None:
            self._span.set_attribute("braintrust.output_json", _json(value))

    def meta(self, **values: Any) -> None:
        if self._span is not None:
            for key, value in values.items():
                self._span.set_attribute(f"bot.{key}", str(value))


@contextmanager
def span(
    name: str, *, kind: str = "task", input: Any = None, **metadata: Any
) -> Iterator[_Span]:
    """A Braintrust span; a no-op when tracing is off.

    ``kind`` is Braintrust's span type: task, tool, llm, function.
    """
    if _tracer is None:
        yield _Span(None)
        return
    with _tracer.start_as_current_span(name) as otel_span:
        otel_span.set_attribute("braintrust.span_attributes", _json({"type": kind}))
        if input is not None:
            otel_span.set_attribute("braintrust.input_json", _json(input))
        if metadata:
            otel_span.set_attribute("braintrust.metadata", _json(metadata))
        yield _Span(otel_span)
