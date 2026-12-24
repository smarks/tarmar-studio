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
* the required check passed on that head, reported by GitHub Actions.

Anything else, a direct push included, is ``false``, and CI runs everything.
Standard library only, so the job needs no set-up beyond a checkout.
"""

import json
import os
import sys
import urllib.error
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
API_ROOT = "https://api.github.com"
# What the workflow reads from GITHUB_OUTPUT.
OUTPUT_NAME = "proven"

Fetch = Callable[[str], Any]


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


def prove(fetch: Fetch, repository: str, commit_sha: str) -> Proof:
    """Whether ``commit_sha`` on main holds a tree the full suite passed.

    Args:
        fetch: Reads a path under the API root as JSON.
        repository: ``owner/name``.
        commit_sha: The commit main now points at.
    """
    pulls = fetch(f"repos/{repository}/commits/{commit_sha}/pulls")
    merged_here = [pull for pull in pulls if pull.get("merge_commit_sha") == commit_sha]
    if len(merged_here) != 1:
        return Proof(False, f"{commit_sha} is not one pull request's merge")
    pull = merged_here[0]
    head_sha = pull["head"]["sha"]
    commit_tree = fetch(f"repos/{repository}/commits/{commit_sha}")["commit"]["tree"]
    head_tree = fetch(f"repos/{repository}/commits/{head_sha}")["commit"]["tree"]
    if commit_tree["sha"] != head_tree["sha"]:
        return Proof(
            False,
            f"{commit_sha}'s tree differs from #{pull['number']}'s head {head_sha}",
        )
    check_name = urllib.parse.quote(REQUIRED_CHECK)
    check_runs = fetch(
        f"repos/{repository}/commits/{head_sha}/check-runs?check_name={check_name}"
    )["check_runs"]
    passed = [
        run
        for run in check_runs
        if run.get("conclusion") == "success"
        and (run.get("app") or {}).get("id") == GITHUB_ACTIONS_APP_ID
    ]
    if not passed:
        return Proof(
            False, f"{REQUIRED_CHECK!r} did not pass on #{pull['number']}'s head"
        )
    return Proof(
        True,
        f"{commit_sha} holds #{pull['number']}'s head {head_sha}, where "
        f"{REQUIRED_CHECK!r} passed",
    )


def main() -> int:
    """Read the run's environment, ask GitHub, and write the answer.

    GitHub not answering is not a failure of this job: nothing is proven, and
    CI runs everything, which is the safe answer.
    """
    try:
        proof = prove(
            github_fetch(os.environ["GITHUB_TOKEN"]),
            os.environ["GITHUB_REPOSITORY"],
            os.environ["GITHUB_SHA"],
        )
    except urllib.error.URLError as failure:
        proof = Proof(False, f"GitHub did not answer ({failure}); running everything")
    print(proof.reason)
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        output.write(f"{OUTPUT_NAME}={'true' if proof.proven else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
