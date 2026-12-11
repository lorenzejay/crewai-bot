import json

from crewai.tools import BaseTool

# ~10k tokens. A single GitHub search can return >1 MB of JSON, which then rides
# along in every later model call of the turn (seen in Braintrust: 10k -> 550k
# prompt tokens). Truncate, and tell the model how to ask for less.
MAX_RESULT_CHARS = 40_000
from pydantic import BaseModel, Field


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
        out = json.dumps(result, default=str)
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
