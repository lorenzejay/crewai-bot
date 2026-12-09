"""Runtime for the proactive CrewAI bot.

The Agent itself is defined in ``agent.json`` (identity, model, tools, skills).
This package adds what turns that agent into a bot:

- ``composio_client``: one Composio session (Exa, GitHub, Daytona) for search -> execute
- ``policy``: permissions enforced in code, not just asked for in the prompt
- ``memory``: identity files loaded every session, daily notes searched on demand,
  and a nightly "dream" that folds notes into MEMORY.md
- ``channels``: where the bot reaches you (terminal, outbox file, a GitHub issue)
- ``proactive``: heartbeat schedule + Composio triggers that wake the bot
- ``__main__``: ties it together (``python -m crewai_bot``)
"""
