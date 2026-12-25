"""The push to main skips the suite only for a tree it already passed (#492)."""

import http.client
import json
import urllib.error
from pathlib import Path
from typing import Any

import ci_layout
import proven_tree
import pytest

REPOSITORY = "smarks/tarmar-studio"
MERGE = "m" * 40
HEAD = "h" * 40
TREE = "t" * 40
RUNS_PATH = f"repos/{REPOSITORY}/actions/runs?head_sha={HEAD}&per_page=100"
SUITE = 900


def check_path(suite: int) -> str:
    """Where the proof reads the required check of one run's check suite."""
    return (
        f"repos/{REPOSITORY}/check-suites/{suite}"
        "/check-runs?check_name=test%20%28default%20canon%29"
    )


def suite_run(**changes: Any) -> dict[str, Any]:
    """A completed, passed run of ci.yml on a pull request here, as GitHub lists it."""
    return {
        "id": 1,
        "path": proven_tree.FULL_SUITE_WORKFLOW,
        "event": "pull_request",
        "head_repository": {"full_name": REPOSITORY},
        "status": "completed",
        "conclusion": "success",
        "check_suite_id": SUITE,
        "created_at": "2026-12-24T22:00:00Z",
    } | changes


def required_check(**changes: Any) -> dict[str, Any]:
    """The required check, passed, reported by GitHub Actions."""
    return {
        "conclusion": "success",
        "app": {"id": proven_tree.GITHUB_ACTIONS_APP_ID},
    } | changes


def github(
    *,
    pulls: list[dict[str, Any]] | None = None,
    head_tree: str = TREE,
    workflow_runs: list[dict[str, Any]] | None = None,
    check_runs: list[dict[str, Any]] | None = None,
    other_suites: dict[int, list[dict[str, Any]]] | None = None,
) -> proven_tree.Fetch:
    """A stand-in for GitHub's API: one merged pull request by default, whose
    head holds the merge's tree and whose one hand-started suite run passed."""
    answers = {
        f"repos/{REPOSITORY}/commits/{MERGE}/pulls": (
            [{"number": 7, "merge_commit_sha": MERGE, "head": {"sha": HEAD}}]
            if pulls is None
            else pulls
        ),
        f"repos/{REPOSITORY}/commits/{MERGE}": {"commit": {"tree": {"sha": TREE}}},
        f"repos/{REPOSITORY}/commits/{HEAD}": {"commit": {"tree": {"sha": head_tree}}},
        RUNS_PATH: {
            "workflow_runs": [suite_run()] if workflow_runs is None else workflow_runs
        },
        check_path(SUITE): {
            "check_runs": [required_check()] if check_runs is None else check_runs
        },
    } | {
        check_path(suite): {"check_runs": runs}
        for suite, runs in (other_suites or {}).items()
    }
    return answers.__getitem__


def test_a_merge_of_a_passed_head_with_its_tree_is_proven() -> None:
    proof = proven_tree.prove(github(), REPOSITORY, MERGE)
    assert proof.proven
    assert "#7" in proof.reason


def test_a_commit_no_pull_request_merged_is_not_proven() -> None:
    assert not proven_tree.prove(github(pulls=[]), REPOSITORY, MERGE).proven


def test_a_pull_request_that_only_contains_the_commit_is_not_proven() -> None:
    # Listed for the commit, but merged as another commit.
    pulls = [{"number": 7, "merge_commit_sha": "o" * 40, "head": {"sha": HEAD}}]
    assert not proven_tree.prove(github(pulls=pulls), REPOSITORY, MERGE).proven


def test_a_tree_that_differs_from_the_head_is_not_proven() -> None:
    proof = proven_tree.prove(github(head_tree="x" * 40), REPOSITORY, MERGE)
    assert not proof.proven
    assert "differs" in proof.reason


@pytest.mark.parametrize(
    "workflow_runs",
    [
        [],
        # A same-named check from another event's run.
        [suite_run(event="push")],
        [suite_run(event="pull_request_target")],
        [suite_run(path=".github/workflows/another.yml")],
        [suite_run(head_repository={"full_name": "someone/fork"})],
        [suite_run(head_repository=None)],
        [suite_run(conclusion="failure")],
        [suite_run(status="in_progress", conclusion=None)],
        # A newer run on the same head failed: it decides.
        [
            suite_run(id=1, created_at="2026-12-24T22:00:00Z"),
            suite_run(
                id=2,
                created_at="2026-12-24T23:00:00Z",
                conclusion="failure",
                check_suite_id=901,
            ),
        ],
    ],
    ids=[
        "none",
        "push run",
        "pull_request_target run",
        "another workflow",
        "a fork's",
        "no repository",
        "failed",
        "running",
        "newer failed run",
    ],
)
def test_only_the_latest_hand_started_suite_run_here_can_prove(
    workflow_runs: list[dict[str, Any]],
) -> None:
    assert not proven_tree.prove(
        github(workflow_runs=workflow_runs), REPOSITORY, MERGE
    ).proven


def test_the_check_is_read_from_the_latest_runs_own_suite() -> None:
    # The latest run passed, but its suite holds no passing required check;
    # an older run's suite does. That older pass proves nothing.
    workflow_runs = [
        suite_run(id=1),
        suite_run(id=2, created_at="2026-12-24T23:00:00Z", check_suite_id=901),
    ]
    assert not proven_tree.prove(
        github(workflow_runs=workflow_runs, other_suites={901: []}),
        REPOSITORY,
        MERGE,
    ).proven


def test_runs_started_in_the_same_second_are_ordered_by_id() -> None:
    # Listed passed one first: max() alone would keep it.
    workflow_runs = [
        suite_run(id=1),
        suite_run(id=2, conclusion="failure", check_suite_id=901),
    ]
    assert not proven_tree.prove(
        github(workflow_runs=workflow_runs), REPOSITORY, MERGE
    ).proven


@pytest.mark.parametrize("event", proven_tree.FULL_SUITE_EVENTS)
def test_a_labelled_pull_request_run_or_one_by_hand_can_prove(event: str) -> None:
    workflow_runs = [suite_run(event=event)]
    assert proven_tree.prove(
        github(workflow_runs=workflow_runs), REPOSITORY, MERGE
    ).proven


def test_a_newer_cancelled_unlabelled_run_outweighs_an_older_pass() -> None:
    workflow_runs = [
        suite_run(id=1),
        suite_run(
            id=2,
            created_at="2026-12-24T23:00:00Z",
            conclusion="cancelled",
            check_suite_id=901,
        ),
    ]
    assert not proven_tree.prove(
        github(workflow_runs=workflow_runs), REPOSITORY, MERGE
    ).proven


def test_an_older_failed_run_does_not_outweigh_a_newer_pass() -> None:
    workflow_runs = [
        suite_run(id=1, conclusion="failure", check_suite_id=899),
        suite_run(id=2, created_at="2026-12-24T23:00:00Z"),
    ]
    assert proven_tree.prove(
        github(workflow_runs=workflow_runs), REPOSITORY, MERGE
    ).proven


@pytest.mark.parametrize(
    "check_runs",
    [
        [],
        [required_check(conclusion="failure")],
        [required_check(conclusion="skipped")],
        [required_check(app={"id": 1})],
        [required_check(app=None)],
    ],
    ids=["none", "failed", "skipped", "another app", "no app"],
)
def test_the_check_must_have_passed_in_that_run(
    check_runs: list[dict[str, Any]],
) -> None:
    assert not proven_tree.prove(
        github(check_runs=check_runs), REPOSITORY, MERGE
    ).proven


def test_main_writes_the_answer_for_the_workflow(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.setenv("GITHUB_REPOSITORY", REPOSITORY)
    monkeypatch.setenv("GITHUB_SHA", MERGE)
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setattr(proven_tree, "github_fetch", lambda token: github())
    assert proven_tree.main() == 0
    assert output.read_text() == f"{proven_tree.OUTPUT_NAME}=true\n"


@pytest.mark.parametrize(
    "failure",
    [
        urllib.error.URLError("down"),
        TimeoutError("timed out"),
        http.client.RemoteDisconnected("closed"),
        json.JSONDecodeError("not JSON", "<html>", 0),
        KeyError("workflow_runs"),
        TypeError("'NoneType' object is not subscriptable"),
        IndexError("list index out of range"),
        AttributeError("'list' object has no attribute 'get'"),
    ],
    ids=[
        "no connection",
        "timeout",
        "dropped",
        "not JSON",
        "missing key",
        "null",
        "short list",
        "list for object",
    ],
)
def test_no_answer_from_github_proves_nothing_and_does_not_fail(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    failure: Exception,
) -> None:
    def refuse(path: str) -> Any:
        raise failure

    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.setenv("GITHUB_REPOSITORY", REPOSITORY)
    monkeypatch.setenv("GITHUB_SHA", MERGE)
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setattr(proven_tree, "github_fetch", lambda token: refuse)
    assert proven_tree.main() == 0
    assert output.read_text() == f"{proven_tree.OUTPUT_NAME}=false\n"
    printed = capsys.readouterr().out
    assert type(failure).__name__ in printed
    # A warning on the run's summary, so a proof that keeps failing is seen.
    assert printed.startswith("::warning::no proof from GitHub")


def test_the_run_it_trusts_is_the_full_suite_workflow() -> None:
    assert ci_layout.REPOSITORY_ROOT / proven_tree.FULL_SUITE_WORKFLOW == (
        ci_layout.CI_WORKFLOW_PATH
    )
    on = ci_layout.load(ci_layout.CI_WORKFLOW_PATH)[True]
    assert set(proven_tree.FULL_SUITE_EVENTS) <= set(on)


def test_the_check_it_asks_for_is_the_one_the_full_suite_reports() -> None:
    full_suite = ci_layout.load(ci_layout.CI_WORKFLOW_PATH)
    assert full_suite["jobs"]["test"]["name"] == proven_tree.REQUIRED_CHECK


def test_the_check_it_asks_for_is_the_one_the_ruleset_script_requires() -> None:
    protect = ci_layout.REPOSITORY_ROOT / "scripts" / "ci-runner" / "protect-main.sh"
    assert f'REQUIRED_CHECK="{proven_tree.REQUIRED_CHECK}"' in protect.read_text()
    assert f'GITHUB_ACTIONS_APP_ID="{proven_tree.GITHUB_ACTIONS_APP_ID}"' in (
        protect.read_text()
    )
