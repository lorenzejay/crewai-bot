import pytest

from crewai_bot import policy
from crewai_bot.runtime import turn


@pytest.mark.parametrize(
    "slug",
    [
        "GITHUB_DELETE_A_REPOSITORY",
        "GITHUB_MERGE_A_PULL_REQUEST",
        "GITHUB_UPDATE_BRANCH_PROTECTION",
        "GITHUB_CREATE_OR_UPDATE_A_REPOSITORY_SECRET",
        "GITHUB_ADD_A_REPOSITORY_COLLABORATOR",
        "GITHUB_TRANSFER_A_REPOSITORY",
    ],
)
@pytest.mark.parametrize("mode", ["attended", "remote", "unattended"])
def test_dangerous_actions_are_blocked_in_every_mode(slug, mode):
    with turn(mode):
        assert policy.decide(slug) == "block"


@pytest.mark.parametrize("mode", ["attended", "remote", "unattended"])
def test_reads_and_search_are_allowed(mode):
    with turn(mode):
        assert policy.decide("GITHUB_LIST_PULL_REQUESTS") == "allow"
        assert policy.decide("EXA_SEARCH") == "allow"


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("attended", "confirm"), ("remote", "queue"), ("unattended", "queue")],
)
def test_writes_need_a_human(mode, expected):
    with turn(mode):
        assert policy.decide("GITHUB_CREATE_AN_ISSUE_COMMENT") == expected
        assert (
            policy.decide("SOME_UNKNOWN_TOOL") == expected
        )  # unknown counts as a write


def test_sandbox_runs_only_when_someone_is_present():
    with turn("attended"):
        assert policy.decide("DAYTONA_RUN_CODE") == "allow"
    with turn("unattended"):
        assert policy.decide("DAYTONA_RUN_CODE") == "queue"
