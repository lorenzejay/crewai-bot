# Security

crewai-bot acts on its own, while nobody is watching. It reads untrusted text
(pull requests, issues, web pages) and holds keys to a model, your GitHub and a
phone number. This page explains how it is kept safe, and how to report a problem.

## Reporting a vulnerability

Please use GitHub's private vulnerability reporting (Security → Report a
vulnerability) rather than a public issue. We aim to reply within three working days.

## Threat model

| Threat | What stops it |
|---|---|
| The model decides to do something harmful | The permission gate (`crewai_bot/policy.py`) is code, not a prompt. Deletes, merges, branch protection, secrets, collaborators and transfers are blocked outright. Any other write needs a human: a y/N prompt in the terminal, or a queued request you approve by text. The runner executes approved calls, so the model cannot approve its own request. Unknown tools count as writes. |
| Prompt injection in a PR, issue or web page | Tool output is marked as data, not instructions. In background turns, which read the most untrusted text, writes are queued and running code in Daytona is queued too, so injected text cannot run code with internet access or change anything without you. Approvals expire after 24 hours. |
| A forged or replayed iMessage | Every webhook is checked against Linq's signature (HMAC-SHA256, constant-time compare) before it is parsed, older than 5 minutes is rejected, event ids are de-duplicated across restarts, and only your number may talk to the bot. Bodies over 1 MB are refused unread. |
| Stolen keys | Secrets live in AWS SSM Parameter Store as SecureStrings, readable only by the instance's IAM role, and are loaded into memory at start: not in the image, the repo, or a file on the server. Use keys made for the deployment, with a spend limit on the model key, so a leak is capped and revocable. |
| A compromised container | Runs as a non-root user with a read-only filesystem, every Linux capability dropped, `no-new-privileges`, memory and process limits. Only Caddy is reachable from the internet, and it forwards one path. A firewall rule lets only the bot's container reach the instance metadata service, so a compromised Caddy cannot get the instance role's credentials. Both images are pinned by digest. |
| A compromised server | No SSH: no key pair, port 22 closed, `sshd` disabled. Shell access is SSM Session Manager (IAM-authenticated, logged in CloudTrail). The instance role has a minimal Session Manager policy instead of AWS's `AmazonSSMManagedInstanceCore`, which can read every parameter in the account. IMDSv2 only, encrypted disk, daily OS security updates. |
| A compromised CI pipeline | GitHub Actions deploys with a short-lived OIDC role that can only send a command to this one instance, from the `main` branch of this one repository. No AWS keys are stored in GitHub. `main` cannot be force-pushed or deleted. |
| A runaway loop or noisy repo | Background turns are capped per day (`proactive.max_unattended_turns_per_day`). Each conversation is renewed daily, so context, and cost, cannot grow forever. |
| Vulnerable dependencies | Locked with `uv.lock`; CI runs `pip-audit` and a secret scan of the full history on every push; Dependabot proposes updates weekly. |

## What you should do when deploying

1. Create **new** keys for the deployment (Anthropic with a spend limit, a
   Composio project key, Linq, Braintrust, CrewAI AMP). Do not reuse your laptop's.
   Both tracing services receive prompts and replies, including memory and
   message text: leave their keys unset if that's not acceptable.
2. Connect GitHub in Composio with the **narrowest scopes** that cover what you
   want the bot to do.
3. Turn on billing alerts for the model provider.
4. Rotate every key at once if anything looks wrong. `deploy/put_secrets.py`
   rewrites them in SSM, then `systemctl restart crewai-bot` picks them up.

## Known limits

- Exa searches run without approval; a search query is a narrow channel through
  which injected text could try to leak data. The bot is told never to put
  secrets or memory contents into queries.
- The bot keeps one data volume on the instance: memory, state and the message
  history (`history.db`, your texts and its replies, pruned after 90 days).
  Files there are owner-only. The disk is encrypted and snapshotted daily
  (kept 7 days). Recent messages are restored into the prompt, so they reach
  Claude and any tracing service, like every turn does.
- Restored history can carry text the bot once quoted from an untrusted source.
  It is wrapped as a record and marked as data, and every action still goes
  through the gate, but an injection that reached a reply is replayed for up to
  `history.restore_hours`.
