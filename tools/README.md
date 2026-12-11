# tools/

One file per tool the agent can call (CrewAI `BaseTool`). List each one in
`agent.json` → `tools` as `custom:<name>`.

| Tool | Does |
|---|---|
| `composio_search` | Finds the right Composio tool (Exa, GitHub, Daytona…) for a use case |
| `composio_execute` | Runs a Composio tool, through the permission gate |
| `memory_note` | Saves a durable note to today's notes |
| `memory_search` | Searches notes and long-term memory |

How to add one: [EXTENDING.md](../EXTENDING.md#a-tool).
