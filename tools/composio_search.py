from crewai.tools import BaseTool
from pydantic import BaseModel, Field


# Parts of a search result the bot cannot use, left out to save tokens: Composio's
# own session and clock, and snippets for its sandbox (the bot uses Daytona).
_UNUSED = {
    "session": True,
    "time_info": True,
    "results": {"__all__": {"reference_workbench_snippets"}},
}


class ComposioSearchInput(BaseModel):
    use_case: str = Field(
        description=(
            "What you want to do, in plain words, e.g. 'list open pull requests in "
            "owner/repo', 'search the web for recent posts about X', 'create a Daytona "
            "sandbox and run a command'."
        )
    )


class ComposioSearchTool(BaseTool):
    name: str = "composio_search"
    description: str = (
        "Find the right Composio tool (Exa web search, GitHub, Daytona sandboxes) "
        "for a use case. Returns tool slugs, their input schemas and usage guidance. "
        "Always search before calling composio_execute with a slug you have not used "
        "in this conversation."
    )
    args_schema: type[BaseModel] = ComposioSearchInput
    # Tool schemas are large and cheap to look up again; don't carry them into
    # every later turn of a conversation that runs every 30 minutes.
    keep_across_turns: bool = False

    def _run(self, use_case: str) -> str:
        from bot.integrations import composio_client, observability

        with observability.span("composio_search", kind="tool", input=use_case) as sp:
            try:
                result = composio_client.session().search(query=use_case)
            except Exception as exc:
                out = f'{{"error": "composio search failed: {exc}"}}'
            else:
                out = result.model_dump_json(exclude_none=True, exclude=_UNUSED)
            sp.output(out)
        return out
