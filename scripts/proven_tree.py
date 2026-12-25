#!/usr/bin/env python3
"""Whether a commit on main holds a tree the full suite already passed.

A push to main runs CI again on what its pull request already proved (issue
#492). The ruleset on main requires the ``test (default canon)`` check on a
pull request's head and that the head be up to date with main, so a merge
leaves main holding exactly the tree that check ran on. This asks GitHub
whether that is so for one commit, and prints ``proven=true`` or
``proven=false`` for the workflow to read: true only when

* the commit came from a merged pull request (its merge commit is this one),
* the commit's tree is the same as that pull request's head's tree, and
* the latest run of the whole suite on that head passed: a run of ci.yml in
  this repository, on the labelled pull request or started by hand, whose
  own ``test (default canon)`` check passed. The ruleset accepts that check
  name from any workflow and event, a fork's pull request included, so the
  name alone proves nothing.

A pull_request run tests GitHub's merge of the head into main
(refs/pull/N/merge), not the head itself, yet its tree is the head's: the
ruleset merges only a head that is up to date with main, main only moves
forward (the ruleset's non_fast_forward rule refuses a push that rewrites
it), so the main the run merged into was already in the head, and
merging a commit into its own descendant changes nothing in the tree. A head
that was behind main when its run went cannot merge until it is updated,
which makes a new head and a new run.

Anything else, a direct push included, is ``false``, and CI runs everything;
so is GitHub not answering, or answering in a shape this does not expect.
Standard library only.
"""

import http.client
import json
import os
import sys
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# The check the ruleset on main requires, and who must report it: GitHub
# Actions, the app the ruleset names (scripts/ci-runner/protect-main.sh).
REQUIRED_CHECK = "test (default canon)"
GITHUB_ACTIONS_APP_ID = 15368
# The runs that may stand for the suite: ci.yml, on a labelled pull request
# (DEPLOY.md, "Merging a pull request") or started by hand.
# scripts/test_proven_tree.py holds the path to ci_layout's and the events to
# ci.yml's triggers.
FULL_SUITE_WORKFLOW = ".github/workflows/ci.yml"
FULL_SUITE_EVENTS = ("pull_request", "workflow_dispatch")
API_ROOT = "https://api.github.com"
# What the workflow reads from GITHUB_OUTPUT.
OUTPUT_NAME = "proven"

Fetch = Callable[[str], Any]

# What asking GitHub can raise short of a bug here: no connection, a timeout or
# an HTTP error (OSError, urllib.error.URLError among them), a dropped
# connection (http.client.HTTPException), a body that is not JSON
# (ValueError), or JSON of another shape (KeyError, TypeError, IndexError,
# AttributeError).
UNANSWERED = (
    OSError,
    http.client.HTTPException,
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    AttributeError,
)


@dataclass(frozen=True)
class Proof:
    """The answer, and why, for the log."""

    proven: bool
    reason: str


def github_fetch(token: str) -> Fetch:
    """A reader of GitHub's REST API with ``token``.

    Returns:
        A function from a path under the API root to its parsed JSON.
    """

    def fetch(path: str) -> Any:
        request = urllib.request.Request(
            f"{API_ROOT}/{path}",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)

    return fetch


@dataclass(frozen=True)
class MergedPull:
    """The pull request a commit on main is the merge of."""

    number: int
    head_sha: str


def merged_pull_request(
    fetch: Fetch, repository: str, commit_sha: str
) -> MergedPull | None:
    """The one pull request whose merge is ``commit_sha``, if there is one.

    A merge, squash or rebase merge alike: GitHub names the commit it made as
    the pull request's ``merge_commit_sha``. ``./run ship`` asks the same
    question before it reuses a gate record (issue #488).

    Args:
        fetch: Reads a path under the API root as JSON.
        repository: ``owner/name``.
        commit_sha: The commit main points at.

    Returns:
        Its number and head, or None when the commit is no one pull request's
        merge.
    """
    pulls = fetch(f"repos/{repository}/commits/{commit_sha}/pulls")
    merged_here = [pull for pull in pulls if pull.get("merge_commit_sha") == commit_sha]
    if len(merged_here) != 1:
        return None
    return MergedPull(merged_here[0]["number"], merged_here[0]["head"]["sha"])


def prove(fetch: Fetch, repository: str, commit_sha: str) -> Proof:
    """Whether ``commit_sha`` on main holds a tree the full suite passed.

    Args:
        fetch: Reads a path under the API root as JSON.
        repository: ``owner/name``.
        commit_sha: The commit main now points at.
    """
    merged = merged_pull_request(fetch, repository, commit_sha)
    if merged is None:
        return Proof(False, f"{commit_sha} is not one pull request's merge")
    head_sha = merged.head_sha
    commit_tree = fetch(f"repos/{repository}/commits/{commit_sha}")["commit"]["tree"]
    head_tree = fetch(f"repos/{repository}/commits/{head_sha}")["commit"]["tree"]
    if commit_tree["sha"] != head_tree["sha"]:
        return Proof(
            False,
            f"{commit_sha}'s tree differs from #{merged.number}'s head {head_sha}",
        )
    workflow_runs = fetch(
        f"repos/{repository}/actions/runs?head_sha={head_sha}&per_page=100"
    )["workflow_runs"]
    suite_runs = [
        run
        for run in workflow_runs
        if run["path"] == FULL_SUITE_WORKFLOW
        and run["event"] in FULL_SUITE_EVENTS
        and (run.get("head_repository") or {}).get("full_name") == repository
    ]
    if not suite_runs:
        return Proof(False, f"the whole suite never ran on #{merged.number}'s head")
    # The latest run decides: a later failed one on the same head wins.
    latest = max(suite_runs, key=lambda run: (run["created_at"], run["id"]))
    if latest["status"] != "completed" or latest["conclusion"] != "success":
        return Proof(
            False,
            f"the latest whole-suite run on #{merged.number}'s head, "
            f"{latest['id']}, is {latest['status']}, {latest['conclusion']}",
        )
    check_name = urllib.parse.quote(REQUIRED_CHECK)
    check_runs = fetch(
        f"repos/{repository}/check-suites/{latest['check_suite_id']}"
        f"/check-runs?check_name={check_name}"
    )["check_runs"]
    passed_in_that_run = [
        check
        for check in check_runs
        if check["conclusion"] == "success"
        and (check.get("app") or {}).get("id") == GITHUB_ACTIONS_APP_ID
    ]
    if not passed_in_that_run:
        return Proof(
            False,
            f"{REQUIRED_CHECK!r} did not pass in run {latest['id']} on "
            f"#{merged.number}'s head",
        )
    return Proof(
        True,
        f"{commit_sha} holds #{merged.number}'s head {head_sha}, where run "
        f"{latest['id']} of the whole suite passed {REQUIRED_CHECK!r}",
    )


def main() -> int:
    """Read the run's environment, ask GitHub, and write the answer.

    GitHub not answering, or answering in a shape this does not expect, is
    not a failure of this job, which would turn main red: nothing is proven,
    and CI runs everything, which is the safe answer. The reason is logged.
    """
    try:
        proof = prove(
            github_fetch(os.environ["GITHUB_TOKEN"]),
            os.environ["GITHUB_REPOSITORY"],
            os.environ["GITHUB_SHA"],
        )
    except UNANSWERED as failure:
        proof = Proof(
            False,
            f"no proof from GitHub ({type(failure).__name__}: {failure}); "
            "running everything",
        )
        # Shown on the run's summary, so a proof that keeps failing is seen.
        print(f"::warning::{proof.reason}")
    print(proof.reason)
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        output.write(f"{OUTPUT_NAME}={'true' if proof.proven else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
