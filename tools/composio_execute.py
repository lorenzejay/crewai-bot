import json
from typing import Any

from crewai.tools import BaseTool
from pydantic import BaseModel, Field

# ~3-4k tokens. A single GitHub search can return >1 MB of JSON, which then rides
# along in every later model call of the turn (seen in Braintrust: 10k -> 550k
# prompt tokens). Truncate, and tell the model how to ask for less.
MAX_RESULT_CHARS = 12_000

# GitHub repeats a dozen API links per user, repo and issue. Keep the ones a
# person or a sandbox can open; drop the rest before truncating, so the limit
# above is spent on content.
_KEEP_URLS = {"html_url", "clone_url", "download_url"}
_NOISE = {"url", "node_id", "gravatar_id", "avatar_url", "_links"}


def compact(value: Any) -> Any:
    """A GitHub result without nulls, opaque ids and API links."""
    if isinstance(value, dict):
        return {
            k: compact(v)
            for k, v in value.items()
            if v is not None
            and k not in _NOISE
            and (k in _KEEP_URLS or not k.endswith("_url"))
        }
    if isinstance(value, list):
        return [compact(v) for v in value]
    return value


class ComposioExecuteInput(BaseModel):
    tool_slug: str = Field(
        description="Exact tool slug from composio_search, e.g. GITHUB_LIST_PULL_REQUESTS."
    )
    arguments_json: str = Field(
        default="{}",
        description="The tool's arguments as a JSON object string matching its input schema.",
    )
    reason: str = Field(
        description="One sentence on why you are calling this; shown to the user if approval is needed."
    )


class ComposioExecuteTool(BaseTool):
    name: str = "composio_execute"
    description: str = (
        "Run one Composio tool by slug. Reads run immediately. Writes (creating "
        "issues, comments, PRs, ...) need the user's approval: in chat the user is "
        "asked directly; in background runs the call is queued and you should tell "
        "the user it is waiting. Some tools are blocked by policy and never run."
    )
    args_schema: type[BaseModel] = ComposioExecuteInput

    def _run(self, tool_slug: str, reason: str, arguments_json: str = "{}") -> str:
        from bot.integrations import observability

        with observability.span(
            f"composio_execute:{tool_slug}",
            kind="tool",
            input={
                "tool_slug": tool_slug,
                "arguments": arguments_json,
                "reason": reason,
            },
        ) as sp:
            out = self._gated_run(tool_slug, reason, arguments_json, sp)
            sp.output(out)
        return out

    def _gated_run(self, tool_slug: str, reason: str, arguments_json: str, sp) -> str:
        import channels
        from bot.gate import policy
        from bot.integrations import composio_client

        try:
            arguments = json.loads(arguments_json or "{}")
            if not isinstance(arguments, dict):
                raise ValueError("arguments_json must be a JSON object")
        except ValueError as exc:
            return json.dumps({"error": f"invalid arguments_json: {exc}"})

        decision = policy.decide(tool_slug)
        sp.meta(policy_decision=decision)
        if decision == "block":
            return json.dumps(
                {
                    "status": "blocked",
                    "error": f"{tool_slug} is blocked by the bot's policy.",
                }
            )
        if decision == "confirm":
            answer = channels.get().confirm(
                f"{tool_slug}\nwhy: {reason}\nargs: {json.dumps(arguments, indent=2)[:1500]}"
            )
            sp.meta(
                human_answer={None: "unavailable", True: "approved", False: "denied"}[
                    answer
                ]
            )
            if answer is None:
                decision = "queue"  # nobody can answer right now
            elif not answer:
                return json.dumps(
                    {"status": "denied", "error": "The user declined this action."}
                )
        if decision == "queue":
            item = policy.enqueue(tool_slug, arguments, reason)
            return json.dumps(
                {
                    "status": "queued_for_approval",
                    "approval_id": item["id"],
                    "note": "Not executed. The user can approve it with /approve "
                    + item["id"],
                }
            )

        result = composio_client.execute(tool_slug, arguments)
        if tool_slug.upper().startswith("GITHUB_"):
            result = compact(result)
        out = json.dumps(result, default=str, ensure_ascii=False, separators=(",", ":"))
        sp.meta(result_type=result.get("result_type"), result_chars=len(out))
        if len(out) > MAX_RESULT_CHARS:
            sp.meta(truncated=True)
            out = (
                out[:MAX_RESULT_CHARS]
                + f"\n...[truncated: {len(out):,} chars total. Ask for less: lower "
                "per_page/limit, narrow the query (repo:, is:open, review-requested:), "
                "or fetch one item at a time.]"
            )
        return out
