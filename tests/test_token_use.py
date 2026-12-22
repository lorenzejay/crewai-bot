"""Less for the model to read, and nothing lost to the output limit."""

import json

import pytest

from bot.core import memory
from bot.gate import policy
from bot.integrations import composio_client
from tools import composio_execute as ce


def test_github_results_lose_links_and_nulls_but_not_content():
    pr = {
        "number": 12,
        "title": "Fix login",
        "html_url": "https://github.com/o/r/pull/12",
        "url": "https://api.github.com/repos/o/r/pulls/12",
        "comments_url": "https://api.github.com/…",
        "node_id": "PR_x",
        "merged_at": None,
        "draft": False,
        "user": {"login": "ana", "avatar_url": "https://…"},
        "labels": [{"name": "bug", "url": "https://…"}],
    }
    assert ce.compact([pr]) == [
        {
            "number": 12,
            "title": "Fix login",
            "html_url": "https://github.com/o/r/pull/12",
            "draft": False,
            "user": {"login": "ana"},
            "labels": [{"name": "bug"}],
        }
    ]


def test_other_toolkits_are_untouched_and_everything_is_capped(monkeypatch):
    monkeypatch.setattr(policy, "decide", lambda slug: "allow")
    monkeypatch.setattr(
        composio_client,
        "execute",
        lambda slug, args: {"preview_url": "https://p", "log": "x" * 50_000},
    )
    out = ce.ComposioExecuteTool()._run("DAYTONA_GET_PREVIEW", "test")
    assert "https://p" in out
    assert "[truncated:" in out
    assert len(out) < ce.MAX_RESULT_CHARS + 300


def test_search_leaves_out_what_the_bot_cannot_use(monkeypatch):
    from types import SimpleNamespace

    from composio_client.types.tool_router.session_search_response import (
        SessionSearchResponse,
    )

    from tools.composio_search import ComposioSearchTool

    result = SessionSearchResponse.model_construct(
        **{
            "success": True,
            "next_steps_guidance": ["go"],
            "session": {"id": "SESSION"},
            "time_info": {"message": "CLOCK"},
            "results": [
                {"use_case": "list prs", "reference_workbench_snippets": ["SNIPPET"]}
            ],
            "tool_schemas": {"GITHUB_LIST_PULL_REQUESTS": {"input_schema": {}}},
            "toolkit_connection_statuses": [],
        }
    )
    monkeypatch.setattr(
        composio_client,
        "session",
        lambda: SimpleNamespace(search=lambda query: result),
    )
    out = ComposioSearchTool()._run("list prs")
    assert "GITHUB_LIST_PULL_REQUESTS" in json.loads(out)["tool_schemas"]
    assert not any(word in out for word in ("SESSION", "CLOCK", "SNIPPET"))


@pytest.fixture
def notes(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "MEMORY_DIR", tmp_path)
    monkeypatch.setattr(memory, "DAILY_DIR", tmp_path / "daily")
    monkeypatch.setattr(memory, "HISTORY_DIR", tmp_path / ".history")
    monkeypatch.setattr(memory, "_LAST_DREAM", tmp_path / "last_dream")
    (tmp_path / "MEMORY.md").write_text("old memory\n")
    memory.append_note("a new fact")
    return tmp_path


class FakeLLM:
    def __init__(self, reply):
        self.call = lambda messages: reply


def test_dream_replaces_memory_when_the_reply_is_complete(notes):
    memory.dream(FakeLLM("# Facts\n- new\n<!-- end of memory -->"))
    assert (notes / "MEMORY.md").read_text() == "# Facts\n- new\n"


def test_dream_keeps_memory_when_the_reply_was_cut_off(notes):
    with pytest.raises(RuntimeError, match="incomplete"):
        memory.dream(FakeLLM("# Facts\n- ne"))
    assert (notes / "MEMORY.md").read_text() == "old memory\n"
    assert memory.last_dream_date() is None  # so it is tried again
