"""Load secrets from AWS SSM Parameter Store in production.

Set ``SSM_PARAMETER_PREFIX`` (e.g. ``/crewai-bot/``) and the bot reads the
SecureString parameters under it at startup, using the EC2 instance's IAM role:
no access keys, no secrets file on disk or in the image, nothing in the repo.
Values live only in this process's environment.

Only the names in ``ALLOWED`` are loaded, so a stray parameter under the prefix
cannot set something like ``PATH`` or ``PYTHONPATH``.

Locally, leave the prefix unset and use ``.env``.
"""

from __future__ import annotations

import logging
import os

log = logging.getLogger(__name__)

ALLOWED = {
    "OPENROUTER_API_KEY",
    "COMPOSIO_API_KEY",
    "COMPOSIO_USER_ID",
    "BRAINTRUST_API_KEY",
    "CREWAI_AMP_PAT",
    "KEIKI_API_KEY",
    "KEIKI_NOTICE_API_KEY",
    "KEIKI_OWNER_NUMBER",
}


def load() -> int:
    """Copy allowed parameters into the environment. Returns how many loaded."""
    prefix = os.environ.get("SSM_PARAMETER_PREFIX")
    if not prefix:
        return 0
    import boto3  # installed with the `aws` extra (the Docker image has it)

    # boto3 reads AWS_DEFAULT_REGION but not AWS_REGION, so pass it explicitly.
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
    if not region:
        raise RuntimeError("SSM_PARAMETER_PREFIX is set but AWS_REGION is not")
    client = boto3.client("ssm", region_name=region)
    loaded = 0
    for page in client.get_paginator("get_parameters_by_path").paginate(
        Path=prefix, WithDecryption=True, Recursive=False
    ):
        for param in page["Parameters"]:
            name = param["Name"].rsplit("/", 1)[-1]
            if name in ALLOWED:
                os.environ[name] = param["Value"]
                loaded += 1
            else:
                log.warning("Ignoring SSM parameter %s: not an allowed name", name)
    log.info("Loaded %d secrets from SSM %s", loaded, prefix)
    return loaded
