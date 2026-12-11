from crewai.tools import BaseTool
from pydantic import BaseModel, Field


class MemoryNoteInput(BaseModel):
    note: str = Field(
        description="One self-contained fact, decision, preference or open loop."
    )
    tags: list[str] = Field(
        default_factory=list,
        description="Optional short tags, e.g. ['repo:acme/api', 'todo'].",
    )


class MemoryNoteTool(BaseTool):
    name: str = "memory_note"
    description: str = (
        "Save something worth remembering beyond this conversation to today's daily "
        "notes. Notes are searchable with memory_search and folded into long-term "
        "memory every night. Write notes that make sense without the conversation."
    )
    args_schema: type[BaseModel] = MemoryNoteInput

    def _run(self, note: str, tags: list[str] | None = None) -> str:
        from bot.core import memory
        from bot.integrations import observability

        with observability.span(
            "memory_note", kind="tool", input={"note": note, "tags": tags}
        ) as sp:
            path = memory.append_note(note, tags)
            sp.output(path.name)
        return f"Saved to {path.name}."
