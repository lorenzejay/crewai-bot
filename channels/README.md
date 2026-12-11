# channels/

Where the bot reaches you. One file per channel; `base.py` holds the interface
and `build()`, which turns channels on from `config/bot.json` → `channels`.

| Channel | Direction |
|---|---|
| `terminal.py` | Prints reports; asks y/N for writes in chat |
| `outbox.py` | Append-only log of everything sent (always on) |
| `github_issue.py` | Comments on one issue you watch |
| `imessage.py` | Two-way texts via Linq: signed webhook in, API out |

How to add one: [EXTENDING.md](../EXTENDING.md#a-channel).
