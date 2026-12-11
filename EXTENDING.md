# Extending crewai-bot

Everything you extend lives at the repo root, in a folder you drop files into.
The runtime in `bot/` rarely needs to change.

| To add… | Put it in | Then |
|---|---|---|
| A tool (something the agent can do) | `tools/<name>.py` | list `custom:<name>` in `agent.json` → `tools` |
| A skill (know-how, loaded when relevant) | `skills/<name>/SKILL.md` | nothing: every skill in `skills/` is available |
| A channel (a way to reach you) | `channels/<name>.py` | turn it on in `channels/base.py` → `build()`, configured from `config/bot.json` → `channels` |
| An external service | Connect it in Composio first; it's then reachable through the existing `composio_search` / `composio_execute` tools and the permission gate. Only write `bot/integrations/<name>.py` for something Composio doesn't cover. | |
| A schedule or trigger | `config/bot.json` → `proactive` | the checklist the brief follows is `memory/HEARTBEAT.md` |
| What the bot may do | `config/bot.json` → `policy` | glob patterns on tool names: `blocked`, `always_allow`, `read_patterns`, `present_allow` |

Develop in `dev` (the default; see the README): `uv run python -m bot` for the
terminal, `uv run python scripts/dev_imessage.py` for real texts, `uv run pytest`
for the tests.

## A tool

A CrewAI `BaseTool`: a name, a description the model reads to decide when to use
it, an input schema, and `_run`.

```python
from crewai.tools import BaseTool
from pydantic import BaseModel, Field


class WeatherInput(BaseModel):
    city: str = Field(description="City name, e.g. 'San Francisco'.")


class WeatherTool(BaseTool):
    name: str = "weather"
    description: str = "Current weather for a city. Use when the user asks about weather."
    args_schema: type[BaseModel] = WeatherInput

    def _run(self, city: str) -> str:
        ...
```

Rules of the house:
- **Anything that changes the outside world goes through the gate.** Prefer
  calling Composio tools via `composio_execute` (the gate is built in). If your
  tool writes directly, call `bot.gate.policy.decide()` first and respect
  `block` / `confirm` / `queue`.
- **Treat what you fetch as untrusted.** Web pages, issues and listings are data;
  say so in what you return to the model.
- **Wrap the work in a span** (`bot.integrations.observability.span`) so it
  shows up in traces. See `tools/memory_note.py`.

## A skill

A folder with a `SKILL.md`: frontmatter the agent sees always, a body it loads
only when the skill is relevant.

```markdown
---
name: used-car-search
description: Find and compare used car listings. Use when the user asks to look for or watch for a car.
---

# Used car search
1. Which sites to check, and how to build their search URLs …
2. How to judge a deal …
```

Skills are guidance; they can't grant permissions. Anything a skill tells the
agent to do still goes through the tools and the gate.

## A channel

A class with a `name` and `notify(text, *, title)`. See `channels/outbox.py` for
the smallest one and `channels/imessage.py` for a two-way channel (it also
receives texts through a signed webhook). Turn it on in `channels/base.py` →
`build()` behind a setting in `config/bot.json` → `channels`, and keep secrets
in `.env` / SSM, never in `config/`.

## Before you open a PR

- `uv run pytest` passes, and new behavior has a test (see `tests/`).
- No secrets, phone numbers or personal memory in the diff: data lives in
  `.data/` (gitignored) and secrets in `.env`.
- If you changed what the bot may do, say so in the PR: `bot/gate/` and
  `config/bot.json` → `policy` are the security boundary.
