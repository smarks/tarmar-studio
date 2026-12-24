"""Which run reports the required check, and when each workflow runs (#492).

Every push to a pull request runs the fast checks and the unit suites; the
browser suite runs once, by hand, just before the merge, and only that run
reports the check the ruleset on main requires. A push to main runs the suite
again only when it cannot show its tree already passed.
"""

from typing import Any

import ci_layout
import proven_tree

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


def test_the_whole_suite_runs_by_hand_and_on_main_and_never_on_a_pull_request() -> None:
    on = triggers(ci_layout.CI_WORKFLOW_PATH)
    assert set(on) == {"workflow_dispatch", "push"}
    assert on["push"]["branches"] == ["main"]


def test_only_the_whole_suite_reports_the_required_check() -> None:
    reporting = [
        name
        for name, job in ci_layout.jobs().items()
        if job.get("name") == proven_tree.REQUIRED_CHECK
    ]
    assert reporting == [f"{ci_layout.CI_WORKFLOW_PATH.name}:test"]


# The required check's own logic is held in scripts/test_ci_runner.py.


def test_the_suite_is_skipped_only_when_main_holds_a_passed_tree() -> None:
    jobs = ci_layout.load(ci_layout.CI_WORKFLOW_PATH)["jobs"]
    assert jobs["proof"]["if"] == "github.event_name == 'push'"
    (prove,) = [step for step in jobs["proof"]["steps"] if step.get("id") == "prove"]
    assert prove["run"] == "python3 scripts/proven_tree.py"
    assert jobs["proof"]["outputs"][proven_tree.OUTPUT_NAME] == (
        f"${{{{ steps.prove.outputs.{proven_tree.OUTPUT_NAME} }}}}"
    )
    for job_id in ("checks", "browser"):
        assert jobs[job_id]["needs"] == ["proof"], job_id
        # Run when the proof was skipped (by hand), failed, or did not hold.
        assert jobs[job_id]["if"] == (
            "${{ !cancelled() && needs.proof.outputs.proven != 'true' }}"
        ), job_id
