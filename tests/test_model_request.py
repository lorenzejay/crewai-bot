"""What the bot really sends to OpenRouter, captured by a local stand-in.

Settings that are silently dropped cost money or privacy, not an error, so check
the request itself: price and data policy, output cap, reasoning effort.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


def _completion(message, finish_reason):
    return {
        "id": "gen-1",
        "object": "chat.completion",
        "created": 0,
        "model": "test",
        "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


@pytest.fixture
def openrouter():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(body)
            if not any(m["role"] == "tool" for m in body["messages"]):
                call = {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "memory_search",
                        "arguments": '{"query": "deploy"}',
                    },
                }
                message = {
                    "role": "assistant",
                    "content": None,
                    "reasoning": "look it up",
                    "tool_calls": [call],
                }
                out = _completion(message, "tool_calls")
            else:
                out = _completion({"role": "assistant", "content": "done"}, "stop")
            raw = json.dumps(out).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/api/v1", requests
    server.shutdown()


def test_requests_carry_the_price_privacy_and_output_limits(openrouter, monkeypatch):
    base, requests = openrouter
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    monkeypatch.setenv("CREWAI_TRACING_ENABLED", "false")
    monkeypatch.setenv("OPENROUTER_BASE_URL", base)
    from bot.__main__ import build_agent

    agent = build_agent()
    reply = agent.handle_turn("what do we know about the deploy?")

    assert reply.raw == "done"
    assert len(requests) == 2  # the tool call, then the answer: nothing extra
    for body in requests:
        assert body["model"] == "mistralai/mistral-5-flash"
        assert body["provider"]["data_collection"] == "deny"
        assert body["provider"]["max_price"] == {"prompt": 0.5, "completion": 2}
        assert body["reasoning_effort"] == "low"
        assert body["max_tokens"] == 12000
    assert agent.llm.get_context_window_size() > 50_000  # unknown models get 8k
    assert reply.usage_metrics
