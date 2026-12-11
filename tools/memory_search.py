import json

from crewai.tools import BaseTool
from pydantic import BaseModel, Field


class MemorySearchInput(BaseModel):
    query: str = Field(description="Keywords to look for, e.g. 'acme api flaky test'.")


class MemorySearchTool(BaseTool):
    name: str = "memory_search"
    description: str = (
        "Search your daily notes and long-term memory by keyword. Use it before "
        "asking the user something you may already have been told."
    )
    args_schema: type[BaseModel] = MemorySearchInput

    def _run(self, query: str) -> str:
        from bot.core import memory
        from bot.integrations import observability

        with observability.span("memory_search", kind="tool", input=query) as sp:
            hits = memory.search(query)
            sp.output(hits)
        return json.dumps(hits) if hits else "No matching notes."
