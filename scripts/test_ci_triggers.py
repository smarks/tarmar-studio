"""Which run reports the required check, and when each workflow runs (#492).

Every push to a pull request runs the fast checks and the unit suites; the
browser suite runs once, by hand, just before the merge, and only that run
reports the check the ruleset on main requires. A push to main runs the suite
again only when it cannot show its tree already passed.
"""

import os
import subprocess
from pathlib import Path
from typing import Any

import ci_layout
import proven_tree
import pytest

# PyYAML reads the bare key `on` as True.
TRIGGERS = True


def triggers(path: Any) -> dict[str, Any]:
    """A workflow's ``on:`` block, every trigger as a key."""
    on = ci_layout.load(path)[TRIGGERS]
    return on if isinstance(on, dict) else {on: None}


def test_a_pull_request_push_runs_only_the_fast_checks_and_unit_suites() -> None:
    assert set(triggers(ci_layout.PULL_REQUEST_WORKFLOW_PATH)) == {"pull_request"}
    jobs = ci_layout.load(ci_layout.PULL_REQUEST_WORKFLOW_PATH)["jobs"]
    called = {job["uses"] for job in jobs.values() if "uses" in job}
    assert called == {"./.github/workflows/checks.yml"}


def test_the_whole_suite_runs_on_main_by_hand_and_on_pull_requests() -> None:
    on = triggers(ci_layout.CI_WORKFLOW_PATH)
    assert set(on) == {"workflow_dispatch", "push", "pull_request"}
    assert on["push"]["branches"] == ["main"]


def test_only_the_whole_suite_reports_the_required_check() -> None:
    # Every workflow file, not only the suite's: a check of that name from any
    # of them would satisfy the ruleset.
    reporting = [
        f"{path.name}:{job_id}"
        for path in sorted(ci_layout.WORKFLOWS_DIR.glob("*.y*ml"))
        for job_id, job in ci_layout.load(path)["jobs"].items()
        if proven_tree.REQUIRED_CHECK in names_job_may_report(job_id, job)
    ]
    assert reporting == [f"{ci_layout.CI_WORKFLOW_PATH.name}:test"]


def names_job_may_report(job_id: str, job: dict[str, Any]) -> set[str]:
    """The check names a job can show: its name or id, and, for a matrix job,
    its base name followed by each matrix value in parentheses, as GitHub
    names an unnamed matrix job (``test`` with ``default canon`` is
    ``test (default canon)``)."""
    names = {job_id, job.get("name") or job_id}
    base = (job.get("name") or job_id).split(" (${{")[0]
    matrix = (job.get("strategy") or {}).get("matrix") or {}
    for values in matrix.values() if isinstance(matrix, dict) else []:
        for value in values if isinstance(values, list) else []:
            names.add(f"{base} ({value})")
    return names


def test_the_sweep_sees_a_matrix_job_named_for_the_required_check() -> None:
    job = {"strategy": {"matrix": {"canon": ["default canon"]}}}
    assert proven_tree.REQUIRED_CHECK in names_job_may_report("test", job)


# The required check's own logic is held in scripts/test_ci_runner.py.


def test_the_suite_is_skipped_only_when_main_holds_a_passed_tree() -> None:
    jobs = ci_layout.load(ci_layout.CI_WORKFLOW_PATH)["jobs"]
    scope = jobs["scope"]
    # The scope job runs on every event; each step picks its own.
    assert "if" not in scope
    steps = scope["steps"]
    (prove,) = [step for step in steps if step.get("id") == "prove"]
    assert prove["if"] == "github.event_name == 'push'"
    assert prove["run"] == "uv run --no-project scripts/proven_tree.py"
    # Before it, uv with the Python every job uses: the datahorde image has none.
    uv_index, uv = ci_layout.named_step(steps, "Install uv")
    assert uv["if"] == "github.event_name == 'push'"
    assert uv_index < steps.index(prove)
    _index, set_up_uv = ci_layout.named_step(
        ci_layout.load(ci_layout.SET_UP_ACTION_PATH)["runs"]["steps"], "Install uv"
    )
    assert uv["with"]["python-version"] == set_up_uv["with"]["python-version"]
    assert scope["permissions"]["actions"] == "read"
    # A decision that cannot be had leaves main's run green; the suite decides.
    assert scope["continue-on-error"] is True
    assert scope["outputs"][proven_tree.OUTPUT_NAME] == (
        f"${{{{ steps.prove.outputs.{proven_tree.OUTPUT_NAME} }}}}"
    )
    for job_id in ("checks", "browser"):
        assert jobs[job_id]["needs"] == ["scope"], job_id
        # Run when the scope was skipped or failed, the proof did not hold,
        # and the pull request (if any) is labelled.
        assert jobs[job_id]["if"] == (
            "${{ !cancelled() && needs.scope.outputs.proven != 'true' "
            "&& needs.scope.outputs.unlabelled != 'true' }}"
        ), job_id


def test_a_pull_request_runs_the_suite_only_with_the_label(tmp_path: Path) -> None:
    on = triggers(ci_layout.CI_WORKFLOW_PATH)
    assert on["pull_request"] == {
        "branches": ["main"],
        "types": ["labeled", "synchronize", "reopened"],
    }
    scope = ci_layout.load(ci_layout.CI_WORKFLOW_PATH)["jobs"]["scope"]
    assert scope["outputs"]["unlabelled"] == "${{ steps.label.outputs.unlabelled }}"
    (label,) = [step for step in scope["steps"] if step.get("id") == "label"]
    assert label["if"] == "github.event_name == 'pull_request'"
    assert label["env"]["LABELLED"] == (
        "${{ contains(github.event.pull_request.labels.*.name, env.FULL_SUITE_LABEL) }}"
    )
    # The label is written once in ci.yml, as the workflow's env.
    workflow = ci_layout.load(ci_layout.CI_WORKFLOW_PATH)
    assert workflow["env"]["FULL_SUITE_LABEL"] == ci_layout.FULL_SUITE_LABEL
    assert ci_layout.CI_WORKFLOW_PATH.read_text().count(ci_layout.FULL_SUITE_LABEL) == (
        # The env line, and the header comment naming it.
        2
    )
    # Run as GitHub runs it: unlabelled is true exactly when the label is absent.
    for labelled, unlabelled in (("true", "false"), ("false", "true")):
        output = tmp_path / f"output-{labelled}"
        subprocess.run(
            ["bash", "-e", "-c", label["run"]],
            env={**os.environ, "LABELLED": labelled, "GITHUB_OUTPUT": str(output)},
            check=True,
        )
        assert output.read_text() == f"unlabelled={unlabelled}\n"


def test_the_merge_steps_name_the_label() -> None:
    deploy = (ci_layout.REPOSITORY_ROOT / "DEPLOY.md").read_text()
    assert f"--remove-label {ci_layout.FULL_SUITE_LABEL}" in deploy
    assert f"--add-label {ci_layout.FULL_SUITE_LABEL}" in deploy


@pytest.mark.parametrize(
    "document", ["DEPLOY.md", "docs/architecture.md", "docs/project-structure.md"]
)
def test_the_documents_name_the_label_ci_uses(document: str) -> None:
    # Each names the label in its prose; renaming it fails here until they follow.
    text = (ci_layout.REPOSITORY_ROOT / document).read_text()
    assert f"`{ci_layout.FULL_SUITE_LABEL}`" in text
