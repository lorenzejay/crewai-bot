"""GitHub issue: comments on one issue you watch, e.g. a pinned "bot inbox"."""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)


class GitHubIssueChannel:
    """Comment on one issue you watch, e.g. a pinned "bot inbox" issue.

    Uses your connected GitHub account through Composio, so GitHub notifications
    (email, mobile app) reach you with no extra integration.
    """

    name = "github_issue"

    def __init__(self, target: str) -> None:
        repo, number = target.split("#", 1)
        self.owner, self.repo = repo.split("/", 1)
        self.issue_number = int(number)

    def notify(self, text: str, *, title: str) -> None:
        from bot.integrations import composio_client

        result = composio_client.execute(
            "GITHUB_CREATE_AN_ISSUE_COMMENT",
            {
                "owner": self.owner,
                "repo": self.repo,
                "issue_number": self.issue_number,
                "body": f"**{title}**\n\n{text}",
            },
        )
        if result.get("result_type") != "completed":
            log.warning("GitHub issue channel failed: %s", result.get("error"))
