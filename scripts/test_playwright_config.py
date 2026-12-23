"""The browser suite's settings, as Playwright reads them (issue #393)."""

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
# Prints the settings the config resolves to under the environment it is given.
READ_CONFIG = (
    "const config = require('./playwright.config.js');"
    "console.log(JSON.stringify({retries: config.retries, trace: config.use.trace,"
    " outputDir: config.outputDir}));"
)
WORKFLOW_PATH = REPOSITORY_ROOT / ".github" / "workflows" / "ci.yml"
# The ci.yml step that keeps a failed run's traces (#393).
TRACES_STEP = "Keep the failing browser tests' traces"
# Set by GitHub Actions on every run; the config reads it to tell CI from a Mac.
CI_ENV = "CI"
# Moves Playwright's output folder; ./run ship sets it for its gate, CI never.
OUTPUT_DIR_ENV = "E2E_OUTPUT_DIR"


def resolved_config(*, in_ci: bool) -> dict[str, object]:
    """The settings ``playwright.config.js`` gives, in CI or out of it.

    Read with neither of the variables that change them set from outside, as
    CI runs it.
    """
    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in (CI_ENV, OUTPUT_DIR_ENV)
    }
    if in_ci:
        environment[CI_ENV] = "true"
    printed = subprocess.run(
        ["node", "-e", READ_CONFIG],
        cwd=REPOSITORY_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(printed.stdout)


@pytest.mark.parametrize("in_ci", [True, False], ids=["CI", "local"])
def test_no_browser_test_is_retried(in_ci: bool) -> None:
    # A retry turned a failure into "flaky" and the run green (#393).
    assert resolved_config(in_ci=in_ci)["retries"] == 0


@pytest.mark.parametrize("in_ci", [True, False], ids=["CI", "local"])
def test_playwright_records_no_trace_of_its_own(in_ci: bool) -> None:
    # e2e/traces.js keeps a failing test's trace; Playwright's own recording
    # would double it, and 'on-first-retry' would never record at all.
    assert resolved_config(in_ci=in_ci)["trace"] == "off"


def test_ci_keeps_the_traces_of_a_failed_run_from_where_playwright_writes_them():
    steps = yaml.safe_load(WORKFLOW_PATH.read_text())["jobs"]["test"]["steps"]
    (kept,) = [step for step in steps if step.get("name") == TRACES_STEP]
    # Only a failed run has traces worth keeping, and they are kept briefly.
    assert kept["if"] == "failure()"
    assert kept["uses"].startswith("actions/upload-artifact@")
    assert kept["with"]["retention-days"] == 7
    # CI sets no output folder, so Playwright writes to its default one.
    assert OUTPUT_DIR_ENV not in WORKFLOW_PATH.read_text()
    output = resolved_config(in_ci=True)["outputDir"]
    assert kept["with"]["path"].rstrip("/") == output
