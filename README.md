# crewai-bot

A personal engineering bot that works while you don't. Built on CrewAI's
**conversational Agent**, it reaches GitHub, the web (Exa) and coding sandboxes
(Daytona) through **Composio**, texts you from its own iMessage number, and
sends a daily brief (08:30 by default) of what needs you.

Every action it takes passes a permission gate written in code, not in a prompt.
See [SECURITY.md](SECURITY.md) for the threat model.

```text
you (terminal or iMessage) ─┐
daily brief, 08:30 ─────────┼─▶ one turn at a time ─▶ Agent (Claude) ─▶ permission gate ─▶ Composio ─▶ Exa · GitHub · Daytona
GitHub events (triggers) ───┤                                    │
nightly memory "dream" ─────┘                                    └─▶ reply: terminal · iMessage · outbox
```

A full walkthrough with diagrams is in `docs/architecture.html`.

## What makes it a bot, not a chat

| Part | How it works here | Where |
|---|---|---|
| Model | Claude Sonnet 5.5 | `agent.json` |
| Loop | CrewAI's agent loop runs tools until the turn is done | CrewAI |
| Tools + auth | Search Composio for the right tool, then run it, so context stays small. OAuth lives in Composio. | `tools/`, `bot/integrations/composio_client.py` |
| Channels | Terminal, iMessage via Linq (two-way), an outbox file | `channels/` |
| Identity + memory | `SOUL`/`IDENTITY`/`USER`/`MEMORY.md` load every conversation; daily notes are searched; a 3am "dream" folds them into `MEMORY.md` | `memory/`, `bot/core/memory.py` |
| Proactivity | Heartbeat checklist, Composio triggers, one prioritized job queue: your texts first | `bot/proactive/`, `memory/HEARTBEAT.md` |
| Permissions | Block, allow, ask, or queue for approval, decided in code | `bot/gate/policy.py`, `config/bot.json` → `policy` |
| Observability | One Braintrust trace per turn, with every model call and gate decision | `bot/integrations/observability.py` |

Conversations renew daily (and on restart), so a bot that never stops never
outgrows its context. Every message in and out (terminal, iMessage, the bot's own
reports) is kept in SQLite on the data volume (`state/history.db`,
`bot/core/history.py`), and each new conversation starts from long-term memory
plus the latest messages, so a thread carries on across restarts and redeploys.
History older than 90 days is pruned (`config/bot.json` → `history`).

## Run it locally

You need [uv](https://docs.astral.sh/uv/), an Anthropic API key, and a
[Composio](https://composio.dev) project API key (`ak_...`) with Exa, GitHub and
Daytona connected. For real texts locally, also [ngrok](https://ngrok.com)
(signed in) and the Linq keys (see [iMessage](#imessage)).

```sh
cp .env.example .env        # fill in the keys; never commit .env
uv sync
uv run python -m bot             # chat in the terminal (iMessage in dry-run)
uv run python scripts/dev_imessage.py   # chat + real iMessage: text "dev: ..." to reach it
uv run pytest                           # unit tests: no keys, no network
```

Add `--daemon` to either run command for no chat prompt.

Then fill in `.data/memory/USER.md` (who you are, which repos matter) and adjust
`.data/memory/HEARTBEAT.md`. To watch a repo for new PRs and issues, replace `OWNER` /
`REPO` in `config/bot.json` → `proactive.triggers`.

### Environments

`CREWAI_BOT_ENV` is `dev` by default; only the server sets `prod`.

| | dev (your laptop) | prod (the server) |
|---|---|---|
| Settings | `config/bot.json` with `config/bot.dev.json` layered over it | `config/bot.json` |
| Data | `.data/` (gitignored) | `/data` volume |
| Secrets | `.env` | SSM Parameter Store |
| Daily brief, dream, triggers | off; run them with `/heartbeat`, `/dream` | on |
| iMessage | only texts starting with `dev:`; dry-run unless tunneled (below) | everything except `dev:` texts |
| Braintrust project | `crewai-bot-dev` | `crewai-bot` |

Dev still uses your real Composio connections, so it reads real GitHub; writes
still ask you first.

**Real iMessage locally:** `uv run python scripts/dev_imessage.py` starts an ngrok
tunnel, adds a second Linq webhook subscription pointing at it (production's is
untouched), and runs the bot with real replies. Text `dev: ...` to reach your
laptop; production ignores those and answers everything else, so every text gets
one reply. Dev replies start with `[dev]`. Ctrl+C removes the subscription and
closes the tunnel. Without a tunnel, `uv run python scripts/fake_imessage.py
"what's pending?"` sends the running bot a signed fake text instead.
A server with `SSM_PARAMETER_PREFIX` set refuses to start as dev, so a missing
`CREWAI_BOT_ENV=prod` fails the deploy (and rolls it back) instead of going quiet.

Chat commands: `/apps`, `/connect <app>`, `/approvals`, `/approve <id>`,
`/deny <id>`, `/heartbeat`, `/dream`, `/remember <text>`, `/quit`.

## iMessage

The bot gets its own number through [Linq](https://linqapp.com): reports arrive as
texts, and you can text back. Text `approvals`, `approve <id>`, `deny <id>` or
`heartbeat`; anything else is a conversation.

1. Get a Linq number and API key; set `LINQ_API_KEY` and `LINQ_OWNER_NUMBER` (your
   own number, the only one the bot will talk to).
2. Create a Linq webhook for `message.received` pointing at
   `https://<host>/linq?version=2026-02-03`, and set `LINQ_WEBHOOK_SECRET` to its
   signing secret. In production, Terraform prints the URL. Locally you don't
   create one by hand: `scripts/dev_imessage.py` adds a temporary second webhook
   through ngrok and removes it on exit (see [Environments](#environments)).

## Deploy to AWS

One Graviton instance (`t4g.micro`, about $11/month) runs the bot and Caddy
(automatic HTTPS). No SSH, secrets in SSM Parameter Store, deploys from GitHub
Actions over OIDC. Everything is in `deploy/`.

1. **Image.** Push to `main`: `.github/workflows/deploy.yml` runs CI (secret
   scan, dependency audit, Terraform validate, image checks), then builds the
   arm64 image and pushes it to GHCR. Make the package public (or add pull
   credentials). Only `main` can deploy, so protect it: require a pull request
   and a passing `ci` before merging.
2. **Infrastructure.**
   ```sh
   cd deploy/terraform
   cp example.tfvars terraform.tfvars   # set bot_image and github_repo
   terraform init && terraform apply
   ```
3. **Secrets.** Create keys just for this deployment (with a spend limit on the
   model key), put them in a local `.env.production`, then:
   ```sh
   uv run --extra aws python deploy/put_secrets.py --env .env.production
   ```
4. **Wire up.** Register the `webhook_url` output in Linq. In GitHub, set the
   repository variables `AWS_REGION`, `AWS_DEPLOY_ROLE_ARN` and `AWS_INSTANCE_ID`
   from `terraform output`; later pushes to `main` roll out automatically. A
   rollout pulls the new image before stopping the old one, and rolls back if
   the bot doesn't stay up for 45 seconds.
5. **Shell, if you need one:** `terraform output shell` (SSM Session Manager).

`deploy/docker-compose.yml` runs the same two containers on any other Docker host.

## Permissions

| Decision | When | Example |
|---|---|---|
| block | `policy.blocked` | delete a repo, merge, edit secrets or branch protection |
| allow | reads, Exa; Daytona while you're present | list PRs, search the web, run tests while you chat |
| confirm | any other write while you chat in the terminal | you answer y/N |
| queue | any other write in a background or texted turn; Daytona in background turns | waits for `approve <id>`; expires after 24h |

Approvals are executed by the runner, not the model, so the model cannot approve
its own request. Composio adds its own limits underneath: only three toolkits,
GitHub tools tagged destructive switched off, and its sandbox disabled.

## Observability

Set `BRAINTRUST_API_KEY` and every turn becomes a trace in the Braintrust project
`crewai-bot`: `turn:chat`, `turn:imessage`, `turn:heartbeat`, `turn:event`,
`turn:approval`, `dream`. Each holds the Claude calls (prompts, tokens) and the
tool calls with `bot.policy_decision`, an audit trail of everything the bot tried.

Set `CREWAI_AMP_PAT` (a personal access token from CrewAI AMP) and CrewAI also
traces every agent turn to your AMP account. Either one, both or neither can be on.

## Layout

To add a tool, skill or channel, see [EXTENDING.md](EXTENDING.md).

```text
agent.json        the Agent: role, model, tools, skills
config/           bot.json (schedule, triggers, channels, policy) + bot.dev.json (dev overrides)

tools/            ← extend: one file per tool the agent can call
skills/           ← extend: skills/<name>/SKILL.md, loaded when relevant
channels/         ← extend: one file per way the bot reaches you
memory/           templates for identity and memory (copied to the data dir)

bot/              the runtime (python -m bot)
  core/           settings + environments, turn lock, history (SQLite), memory
  gate/           permission policy + approvals: the security boundary
  proactive/      scheduler, triggers, background turns, prompts
  integrations/   Composio, AWS secrets, tracing

deploy/           Caddyfile, Compose, Terraform, secrets script
tests/            unit tests (gate, webhook signatures, schedule, history, config)
scripts/          dev_imessage.py (real texts via ngrok), fake_imessage.py (signed test texts)
Dockerfile        non-root, read-only image; no secrets inside
```

Data the bot writes (memory, history, approvals, outbox) lives in `CREWAI_BOT_DATA`
(`/data` in the container, `.data/` locally) and is never committed or copied
into the image.
