"""Where CI's jobs and steps live, for the tests that hold them to the rest.

Since issue #492 CI is several jobs in several files: ci.yml (the whole
suite, started by hand before a merge, and on a push to main) and
pull-request.yml (every push to a pull request) call checks.yml, ci.yml calls
browser-tests.yml too, and every job sets up its tools through one composite
action. The tests that read a step or a job's ``runs-on`` find it through
here, so the layout is written down once.
"""

from pathlib import Path
from typing import Any

import yaml

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS_DIR = REPOSITORY_ROOT / ".github" / "workflows"
CI_WORKFLOW_PATH = WORKFLOWS_DIR / "ci.yml"
CHECKS_WORKFLOW_PATH = WORKFLOWS_DIR / "checks.yml"
BROWSER_WORKFLOW_PATH = WORKFLOWS_DIR / "browser-tests.yml"
PULL_REQUEST_WORKFLOW_PATH = WORKFLOWS_DIR / "pull-request.yml"
# Every file whose jobs run the suite.
SUITE_WORKFLOW_PATHS = (
    CI_WORKFLOW_PATH,
    PULL_REQUEST_WORKFLOW_PATH,
    CHECKS_WORKFLOW_PATH,
    BROWSER_WORKFLOW_PATH,
)
SET_UP_ACTION_PATH = REPOSITORY_ROOT / ".github" / "actions" / "set-up" / "action.yml"
# How a job's step names the composite action.
SET_UP_ACTION_USES = "./.github/actions/set-up"

# The label that starts the full suite on a pull request (issue #492): written
# once in ci.yml's env and in DEPLOY.md's merge steps, held together by
# scripts/test_ci_triggers.py.
FULL_SUITE_LABEL = "full-suite"

# The jobs, as (file, job id): the unit suites, and one browser shard.
PYTEST_JOB = (CHECKS_WORKFLOW_PATH, "pytest")
LINT_JOB = (CHECKS_WORKFLOW_PATH, "lint")
BROWSER_SHARD_JOB = (BROWSER_WORKFLOW_PATH, "shard")
BROWSER_COVERAGE_JOB = (BROWSER_WORKFLOW_PATH, "coverage")


def load(path: Path) -> dict[Any, Any]:
    """A workflow or action file, parsed.

    Keys are strings but one: PyYAML reads a workflow's bare ``on`` as True.
    """
    return yaml.safe_load(path.read_text())


def jobs() -> dict[str, dict[str, Any]]:
    """Every job in the suite's workflows, keyed ``file:job``."""
    return {
        f"{path.name}:{job_id}": job
        for path in SUITE_WORKFLOW_PATHS
        for job_id, job in load(path)["jobs"].items()
    }


def job_steps(job: tuple[Path, str]) -> list[dict[str, Any]]:
    """The steps of ``job``, as (file, job id)."""
    path, job_id = job
    return load(path)["jobs"][job_id]["steps"]


def set_up_steps() -> list[dict[str, Any]]:
    """The composite action's steps, which every job runs."""
    return load(SET_UP_ACTION_PATH)["runs"]["steps"]


def named_step(steps: list[dict[str, Any]], name: str) -> tuple[int, dict[str, Any]]:
    """The step called ``name`` among ``steps``, with its position."""
    return next(
        (index, step) for index, step in enumerate(steps) if step.get("name") == name
    )


def set_up_index(steps: list[dict[str, Any]]) -> int:
    """Where among a job's ``steps`` the composite action runs."""
    return next(
        index
        for index, step in enumerate(steps)
        if step.get("uses") == SET_UP_ACTION_USES
    )
