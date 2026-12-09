---
name: sandbox-verify
description: Run code in an isolated Daytona sandbox to verify a claim - reproduce a bug, run a PR's tests, or try a snippet. Use whenever running code would settle a question.
---

# Sandbox verify

1. composio_search for Daytona tools to create a sandbox, run commands, and delete/stop it.
2. Create a sandbox. Clone the repo (for a PR: fetch the PR head ref) and install dependencies.
3. Run the narrowest command that answers the question (a single test file before the full suite). Keep stdout/stderr tails.
4. Report the exact command and the result (pass/fail with the key lines), not a paraphrase.
5. Clean up: stop or remove the sandbox when done, unless the user asked to keep it.
6. Never paste secrets into a sandbox. If the code needs credentials, stop and tell the user.
