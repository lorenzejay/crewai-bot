# channels/

Where the bot reaches you. One file per channel; `base.py` holds the interface
and `build()`, which turns channels on from `config/bot.json` → `channels`.

| Channel | Direction |
|---|---|
| `terminal.py` | Prints reports; asks y/N for writes in chat |
| `outbox.py` | Append-only log of everything sent (always on) |
| `github_issue.py` | Comments on one issue you watch |
| `imessage.py` | Two-way texts via Keiki, by polling; `keiki.py` is its API client |

How to add one: [EXTENDING.md](../EXTENDING.md#a-channel).
