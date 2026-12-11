"""Run the local (dev) bot on real iMessage, through an ngrok tunnel.

    uv run python scripts/dev_imessage.py           # chat + real texts
    uv run python scripts/dev_imessage.py --daemon

One command does it all, and undoes it on exit (Ctrl+C):
1. starts ngrok on the local webhook port;
2. adds a second Linq webhook subscription pointing at the tunnel (production's
   subscription is never touched);
3. runs the bot with real iMessage instead of dry-run.

Both bots then receive every text. Start a text with "dev:" for this one;
production ignores those and answers everything else. Dev replies start with
"[dev]". Needs LINQ_API_KEY, LINQ_WEBHOOK_SECRET and LINQ_OWNER_NUMBER in .env.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
API = "https://api.linqapp.com/api/partner/v3"
VERSION = "2026-02-03"
PORT = 8787


def main() -> int:
    load_dotenv(ROOT / ".env")
    if (os.environ.get("CREWAI_BOT_ENV") or "dev") != "dev":
        print("refusing: dev only (CREWAI_BOT_ENV=dev)", file=sys.stderr)
        return 2
    key = os.environ.get("LINQ_API_KEY")
    if not key:
        print("set LINQ_API_KEY in .env", file=sys.stderr)
        return 2
    sys.path.insert(0, str(ROOT))
    from crewai_bot.config import STATE_DIR, ensure_data_dirs

    ensure_data_dirs()
    state = STATE_DIR / "linq_dev_subscription.json"
    linq = httpx.Client(
        base_url=API, headers={"Authorization": f"Bearer {key}"}, timeout=20
    )

    _remove_leftover(linq, state)
    ngrok = subprocess.Popen(
        ["ngrok", "http", str(PORT), "--log", "stdout"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    sub_id = None
    try:
        url = _tunnel_url()
        target = f"{url}/linq?version={VERSION}"
        r = linq.post(
            "/webhook-subscriptions",
            json={"target_url": target, "subscribed_events": ["message.received"]},
        )
        r.raise_for_status()
        data = r.json().get("data", r.json())
        sub_id = data["id"]
        state.write_text(json.dumps({"id": sub_id, "target_url": target}))
        print(f"tunnel {url} -> 127.0.0.1:{PORT}; Linq dev subscription {sub_id}")
        print(
            'text "dev: ..." to reach this bot; production answers everything else.\n'
        )

        env = {**os.environ, "CREWAI_BOT_IMESSAGE_LIVE": "1"}
        # Linq may sign this subscription's deliveries with its own secret.
        secret = next((v for k, v in data.items() if "secret" in k.lower() and v), None)
        if secret:
            env["LINQ_WEBHOOK_SECRET"] = secret
        return subprocess.call(
            [sys.executable, "-m", "crewai_bot", *sys.argv[1:]], env=env
        )
    except KeyboardInterrupt:
        return 0
    finally:
        if sub_id:
            _delete(linq, sub_id)
            state.unlink(missing_ok=True)
        ngrok.terminate()
        print("\ndev subscription removed, tunnel closed")


def _tunnel_url() -> str:
    for _ in range(40):
        try:
            tunnels = httpx.get("http://127.0.0.1:4040/api/tunnels", timeout=2).json()[
                "tunnels"
            ]
            for t in tunnels:
                if t.get("public_url", "").startswith("https://"):
                    return t["public_url"]
        except (httpx.HTTPError, KeyError, ValueError):
            pass
        time.sleep(0.5)
    raise SystemExit(
        "ngrok did not start (is it installed and signed in? `ngrok config check`)"
    )


def _remove_leftover(linq: httpx.Client, state: Path) -> None:
    """A crash can leave the last run's subscription behind; remove only that one."""
    try:
        old = json.loads(state.read_text())
    except (OSError, ValueError):
        return
    _delete(linq, old["id"])
    state.unlink(missing_ok=True)


def _delete(linq: httpx.Client, sub_id: str) -> None:
    try:
        linq.delete(f"/webhook-subscriptions/{sub_id}").raise_for_status()
    except httpx.HTTPError as exc:
        print(f"could not delete Linq subscription {sub_id}: {exc}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
