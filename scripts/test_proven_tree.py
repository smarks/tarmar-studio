"""The push to main skips the suite only for a tree it already passed (#492)."""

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
CHECK_PATH = f"repos/{REPOSITORY}/commits/{HEAD}/check-runs?check_name=test%20%28default%20canon%29"


def github(
    *,
    pulls: list[dict[str, Any]] | None = None,
    head_tree: str = TREE,
    check_runs: list[dict[str, Any]] | None = None,
) -> proven_tree.Fetch:
    """A stand-in for GitHub's API: one merged pull request by default, whose
    head holds the merge's tree and passed the required check."""
    answers = {
        f"repos/{REPOSITORY}/commits/{MERGE}/pulls": (
            [{"number": 7, "merge_commit_sha": MERGE, "head": {"sha": HEAD}}]
            if pulls is None
            else pulls
        ),
        f"repos/{REPOSITORY}/commits/{MERGE}": {"commit": {"tree": {"sha": TREE}}},
        f"repos/{REPOSITORY}/commits/{HEAD}": {"commit": {"tree": {"sha": head_tree}}},
        CHECK_PATH: {
            "check_runs": (
                [
                    {
                        "conclusion": "success",
                        "app": {"id": proven_tree.GITHUB_ACTIONS_APP_ID},
                    }
                ]
                if check_runs is None
                else check_runs
            )
        },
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
    "check_runs",
    [
        [],
        [{"conclusion": "failure", "app": {"id": proven_tree.GITHUB_ACTIONS_APP_ID}}],
        [{"conclusion": "skipped", "app": {"id": proven_tree.GITHUB_ACTIONS_APP_ID}}],
        [{"conclusion": "success", "app": {"id": 1}}],
        [{"conclusion": "success", "app": None}],
    ],
    ids=["none", "failed", "skipped", "another app", "no app"],
)
def test_a_head_without_a_passing_check_from_actions_is_not_proven(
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


def test_github_not_answering_proves_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def refuse(path: str) -> Any:
        raise urllib.error.URLError("down")

    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.setenv("GITHUB_REPOSITORY", REPOSITORY)
    monkeypatch.setenv("GITHUB_SHA", MERGE)
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setattr(proven_tree, "github_fetch", lambda token: refuse)
    assert proven_tree.main() == 0
    assert output.read_text() == f"{proven_tree.OUTPUT_NAME}=false\n"


def test_the_check_it_asks_for_is_the_one_the_full_suite_reports() -> None:
    full_suite = ci_layout.load(ci_layout.CI_WORKFLOW_PATH)
    assert full_suite["jobs"]["test"]["name"] == proven_tree.REQUIRED_CHECK


def test_the_check_it_asks_for_is_the_one_the_ruleset_script_requires() -> None:
    protect = ci_layout.REPOSITORY_ROOT / "scripts" / "ci-runner" / "protect-main.sh"
    assert f'REQUIRED_CHECK="{proven_tree.REQUIRED_CHECK}"' in protect.read_text()
    assert f'GITHUB_ACTIONS_APP_ID="{proven_tree.GITHUB_ACTIONS_APP_ID}"' in (
        protect.read_text()
    )
