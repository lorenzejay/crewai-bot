# crewai-bot

A personal engineering bot that works while you don't. Built on CrewAI's
**conversational Agent**, it reaches GitHub, the web (Exa) and coding sandboxes
(Daytona) through **Composio**, texts you from its own iMessage number, and
sends a daily brief (08:30 by default) of what needs you.

Every action it takes passes a permission gate written in code, not in a prompt.
See [SECURITY.md](SECURITY.md) for the threat model.

```text
you (terminal or iMessage) ─┐
daily brief, 08:30 ─────────┼─▶ one turn at a time ─▶ Agent (model) ──▶ permission gate ─▶ Composio ─▶ Exa · GitHub · Daytona
GitHub events (triggers) ───┤                                    │
nightly memory "dream" ─────┘                                    └─▶ reply: terminal · iMessage · outbox
```

A full walkthrough with diagrams is in `docs/architecture.html`.

## What makes it a bot, not a chat

| Part | How it works here | Where |
|---|---|---|
| Model | Mistral 5 Flash through OpenRouter; any OpenRouter model works | `agent.json` → `llm` |
| Loop | CrewAI's agent loop runs tools until the turn is done | CrewAI |
| Tools + auth | Search Composio for the right tool, then run it, so context stays small. OAuth lives in Composio. | `tools/`, `bot/integrations/composio_client.py` |
| Channels | Terminal, iMessage via Keiki (two-way), an outbox file | `channels/` |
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

You need [uv](https://docs.astral.sh/uv/), an [OpenRouter](https://openrouter.ai) API key, and a
[Composio](https://composio.dev) project API key (`ak_...`) with Exa, GitHub and
Daytona connected.

```sh
cp .env.example .env        # fill in the keys; never commit .env
uv sync
uv run python -m bot             # chat in the terminal (iMessage in dry-run)
uv run pytest                    # unit tests: no keys, no network
```

Add `--daemon` for no chat prompt.

Then fill in `.data/memory/USER.md` (who you are, which repos matter) and adjust
`.data/memory/HEARTBEAT.md`. To watch a repo for new PRs and issues, replace `OWNER` /
`REPO` in `config/bot.json` → `proactive.triggers`.

### Environments

`CREWAI_BOT_ENV` is `dev` by default. Set `prod` only where the bot really lives: a
server, or [your own machine](#run-it-for-real-on-your-own-machine).

| | dev | prod |
|---|---|---|
| Settings | `config/bot.json` with `config/bot.dev.json` layered over it | `config/bot.json` |
| Data | `.data/` (gitignored) | `/data` volume on the server, `.data/` on your machine |
| Secrets | `.env` | SSM Parameter Store on the server, `.env` on your machine |
| Daily brief, dream, triggers | off; run them with `/heartbeat`, `/dream` | on |
| iMessage | dry-run: reports are printed, no texts received (change it below) | on, once `KEIKI_API_KEY` is set |
| Braintrust project | `crewai-bot-dev` | `crewai-bot` |

Dev still uses your real Composio connections, so it reads real GitHub; writes
still ask you first.

**Texts locally, without an account:** `scripts/fake_keiki.py` stands in for Keiki on
your machine. Type a text there and the bot answers it; its header has the two
commands.

**Real texts locally:** create a second Keiki agent for your laptop, put its key in
`.env`, run with `CREWAI_BOT_IMESSAGE_LIVE=1`, and text that agent's join code to
switch over (text production's code to switch back). Don't reuse production's key:
the two bots would take turns answering your texts. Dev replies start with `[dev]`.

A server with `SSM_PARAMETER_PREFIX` set refuses to start as dev, so a missing
`CREWAI_BOT_ENV=prod` fails the deploy (and rolls it back) instead of going quiet.

Chat commands: `/apps`, `/connect <app>`, `/approvals`, `/approve <id>`,
`/deny <id>`, `/heartbeat`, `/dream`, `/remember <text>`, `/quit`.

## iMessage

Texts go through [Keiki](https://onkeiki.com): reports arrive as texts, and you can
text back. Text `approvals`, `approve <id>`, `deny <id>` or `heartbeat`; anything
else is a conversation. The bot polls Keiki over HTTPS, so it needs no webhook, open
port or tunnel, and texts sent while it is down wait for it (up to 24 hours).

1. On Keiki, create an agent with an **external harness**. In its **Setup**, choose
   **Connect your agent → Pull → Create key** and set it as `KEIKI_API_KEY`.
2. Set `KEIKI_OWNER_NUMBER` to your own number (E.164, like `+14155550123`), the only
   one the bot will talk to.
3. Start the bot and text the agent's join code to the shared number. Keiki does not
   let a bot text first, so reports start after this first text.

To text you on its own, the bot also needs the `agents:write` scope. If the log says
the key lacks it, create a key that has it for the same agent and set it as
`KEIKI_NOTICE_API_KEY`. Without it, reports go out with the answer to your next text.

**The shared number allows 3 messages after each text you send.** The bot sends one
message per answer or report. When the 3 are used up, reports are saved and sent
together after your next text; the outbox always has them all. A dedicated number
costs extra on Keiki; see [their pricing](https://onkeiki.com/pricing).

## Cost

Most of the bill is input: every step of a turn sends the whole conversation again.
What keeps it down, and where to change it:

| Setting | Value | Where |
|---|---|---|
| Model and reasoning effort | Mistral 5 Flash, `low` | `agent.json` → `llm` |
| Longest reply, reasoning included | 12,000 tokens | `agent.json` → `llm.max_tokens` |
| Highest price accepted, per 1M tokens | $0.50 in, $2 out | `agent.json` → `provider.max_price` |
| Steps per turn | 15 | `agent.json` → `max_iter` |
| Tool result size | 12,000 characters, GitHub link noise removed | `tools/composio_execute.py` |
| Turns before a fresh conversation | 30 | `config/bot.json` → `session` |
| Background turns per day | 25 | `config/bot.json` → `proactive` |

Also give the OpenRouter key a **credit limit that resets daily**: it is the only hard
stop. When it is reached the bot says so once, and answers texts with the reason.

To try another model, change `llm.model` to `openrouter/<name>`. Two things to know:

- CrewAI does not send a model's reasoning back to it between tool calls. DeepSeek's
  thinking models reject that (HTTP 400), so use them with `"reasoning_effort": "none"`.
- `data_collection: deny` keeps requests away from providers that store or train on
  prompts. The bot sends your memory and private GitHub content, so leave it on.

## Run it for real on your own machine

Nothing needs to reach the bot from outside, so it can live on a laptop or a Mac mini
instead of a server. Fill in `.env`, add `CREWAI_BOT_ENV=prod` to it, and run:

```sh
uv run python -m bot            # add --daemon for no chat prompt
```

That turns on the daily brief, the dream, triggers and real texts. While the machine
sleeps the bot does too: texts wait at Keiki for up to 24 hours, and a missed brief runs
when it is back (outside quiet hours). GitHub events that fire meanwhile may be missed.
On a Mac, `caffeinate -i` before the command keeps it from idling to sleep.

Run one real bot at a time. If one is on AWS, stop it first, and remove the
`AWS_DEPLOY_ROLE_ARN` repository variable so pushes to `main` no longer deploy there.

## Deploy to AWS

Optional: only for a bot that must run while your machine is off.


One Graviton instance (`t4g.micro`, about $11/month) runs the bot. No SSH, secrets in SSM Parameter Store, deploys from GitHub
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
4. **Wire up.** In GitHub, set the
   repository variables `AWS_REGION`, `AWS_DEPLOY_ROLE_ARN` and `AWS_INSTANCE_ID`
   from `terraform output`; later pushes to `main` roll out automatically. A
   rollout pulls the new image before stopping the old one, and rolls back if
   the bot doesn't stay up for 45 seconds.
5. **Shell, if you need one:** `terraform output shell` (SSM Session Manager).

`deploy/docker-compose.yml` runs the same containers on any other Docker host.

Terraform and Compose still set up Caddy and open ports 80 and 443 for the webhook the
bot used before Keiki. Nothing needs them now, and nothing listens behind Caddy.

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
`turn:approval`, `dream`. Each holds the model calls (prompts, tokens) and the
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
tests/            unit tests (gate, iMessage, model request, schedule, history, config)
scripts/          fake_keiki.py (a local stand-in for Keiki)
Dockerfile        non-root, read-only image; no secrets inside
```

Data the bot writes (memory, history, approvals, outbox) lives in `CREWAI_BOT_DATA`
(`/data` in the container, `.data/` locally) and is never committed or copied
into the image.
