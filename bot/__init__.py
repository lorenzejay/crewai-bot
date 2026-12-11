"""The runtime that turns the CrewAI agent in ``agent.json`` into a bot.

    python -m bot             chat + proactive
    python -m bot --daemon    no chat prompt (the server runs this)

- ``core/``: settings and environments, the turn lock and run modes,
  conversation history (SQLite), and memory (identity files, notes, dream)
- ``gate/``: the permission policy and approvals queue, enforced in code; the
  security boundary, so read this first when reviewing
- ``proactive/``: the scheduler (daily brief, dream), Composio triggers, and
  the worker that runs background turns
- ``integrations/``: Composio (all external tools), AWS secrets, tracing

What you extend lives outside this package, at the repo root: ``tools/``,
``skills/``, ``channels/`` and ``config/``. See EXTENDING.md.
"""
