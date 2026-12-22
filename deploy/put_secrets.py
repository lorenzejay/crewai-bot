"""Copy the bot's secrets from a local .env into AWS SSM Parameter Store.

    uv run --extra aws python deploy/put_secrets.py --env .env.production --prefix /crewai-bot/

Writes each allowed, non-empty key as a SecureString under the prefix. Values
go straight from the file to the AWS API: never printed, never passed on a
command line (where other local processes could see them).

Use keys made for this deployment, not the ones on your laptop, so either can
be revoked without breaking the other.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import boto3
from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bot.integrations.aws_secrets import ALLOWED  # noqa: E402

REQUIRED = {"OPENROUTER_API_KEY", "COMPOSIO_API_KEY"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", default=".env", help="dotenv file to read")
    parser.add_argument("--prefix", default="/crewai-bot/")
    parser.add_argument("--region", default=None)
    args = parser.parse_args()

    if not (args.prefix.startswith("/") and args.prefix.endswith("/")):
        sys.exit("--prefix must start and end with /")
    values = {k: v for k, v in dotenv_values(args.env).items() if k in ALLOWED and v}
    missing = REQUIRED - values.keys()
    if missing:
        sys.exit(f"Missing in {args.env}: {', '.join(sorted(missing))}")

    ssm = boto3.client("ssm", region_name=args.region)
    for name, value in sorted(values.items()):
        ssm.put_parameter(
            Name=f"{args.prefix}{name}", Value=value, Type="SecureString", Overwrite=True
        )
        print(f"  set {args.prefix}{name}")
    skipped = sorted(ALLOWED - values.keys())
    if skipped:
        print(f"  not set (empty or absent): {', '.join(skipped)}")


if __name__ == "__main__":
    main()
