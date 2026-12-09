---
name: github-triage
description: Triage a GitHub pull request or issue - summarize it, assess risk, and propose the next action. Use for PR/issue trigger events and when the user asks "what's going on with X".
---

# GitHub triage

1. Fetch the item with composio_search -> composio_execute (PR: metadata, files changed, review status, checks; issue: body, labels, recent comments).
2. Check memory_search for earlier context on this repo or author.
3. For a PR, decide whether running it would change your assessment. If yes, follow the sandbox-verify skill.
4. Classify:
   - **Needs the user now**: review requested from them, CI broken on main, security-related, a customer-facing bug.
   - **FYI**: worth a line in the next message.
   - **Noise**: bots, dependency bumps that pass CI, drafts. Reply NO_ACTION.
5. Report in at most 5 lines: what it is (with link), risk, your evidence, and one suggested next step.
6. If a comment or label would help, propose it via composio_execute; it will be queued for approval. Never merge or delete.
7. memory_note what you reported, tagged `reported` and `repo:<owner>/<repo>`.
