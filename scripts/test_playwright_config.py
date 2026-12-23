"""The browser suite's settings, as Playwright reads them.

No browser test is retried and Playwright records no trace of its own (issue
#393). No server is reused that the run did not start, and the app is pointed
at the fake Ollama the run starts (issue #438): a dev server started by hand
calls whatever Ollama its environment or ``.env`` names, ``localhost:11434`` by
default, which on the Mac Studio is production's shared host, and Playwright
reusing one would put the GM specs on it.
"""

import json
import os
import subprocess
from collections.abc import Mapping
from pathlib import Path

import httpx
import pytest
import yaml

from common.services import ollama_client

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
WORKFLOW_PATH = REPOSITORY_ROOT / ".github" / "workflows" / "ci.yml"
# The ci.yml step that keeps a failed run's traces (#393).
TRACES_STEP = "Keep the failing browser tests' traces"
# Set by GitHub Actions on every run; the config reads it to tell CI from a Mac.
CI_ENV = "CI"
# Gives a worktree or the gate a port of its own (#966).
E2E_PORT_ENV = "E2E_PORT"
# Moves Playwright's output folder; ./run ship sets it for its gate, CI never.
OUTPUT_DIR_ENV = "E2E_OUTPUT_DIR"
# Every variable the config reads to choose its settings, cleared before each
# read so only what a test sets counts.
CONFIG_ENVS = (CI_ENV, E2E_PORT_ENV, OUTPUT_DIR_ENV)
# What of the config a test reads, as JavaScript over the loaded ``config``.
SETTINGS = (
    "{retries: config.retries, trace: config.use.trace, outputDir: config.outputDir}"
)
SERVERS = "config.webServer"
# The runs a config is read for: a Mac on the default port, a worktree or the
# gate on a port of its own, and CI.
RUNS: dict[str, dict[str, str]] = {
    "default port": {},
    "own port": {E2E_PORT_ENV: "8290"},
    "CI": {CI_ENV: "true", E2E_PORT_ENV: "8290"},
}
# The package playwright.config.js requires. The gate and CI install it to run
# the browser suite; the deploy host runs pytest without it (deploy.sh syncs
# Python dependencies only), so there the config cannot load and these tests
# have nothing to read. The gate's record is what lets a commit deploy, so a
# skip here is never the only run.
PLAYWRIGHT_PACKAGE = REPOSITORY_ROOT / "node_modules" / "@playwright" / "test"

pytestmark = pytest.mark.skipif(
    not PLAYWRIGHT_PACKAGE.is_dir(),
    reason="the Playwright package is not installed (the gate and CI install it)",
)


def read_config(expression: str, overrides: Mapping[str, str]) -> object:
    """What ``expression`` gives over ``playwright.config.js``, as JSON reads it.

    Read with none of :data:`CONFIG_ENVS` set from outside, then with
    ``overrides``.

    Args:
        expression: JavaScript over the loaded ``config``.
        overrides: Variables set for the read.

    Returns:
        The parsed JSON.
    """
    environment = {
        name: value for name, value in os.environ.items() if name not in CONFIG_ENVS
    }
    environment.update(overrides)
    printed = subprocess.run(
        [
            "node",
            "-e",
            "const config = require('./playwright.config.js');"
            f"console.log(JSON.stringify({expression}));",
        ],
        cwd=REPOSITORY_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(printed.stdout)


def as_object(value: object, what: str) -> dict[str, object]:
    """``value`` as a JSON object, or a failure naming ``what`` it was meant to be."""
    assert isinstance(value, dict), f"{what} is not an object: {value!r}"
    return {str(key): member for key, member in value.items()}


def as_text(value: object, what: str) -> str:
    """``value`` as a JSON string, or a failure naming ``what`` it was meant to be."""
    assert isinstance(value, str), f"{what} is not a string: {value!r}"
    return value


def resolved_config(*, in_ci: bool) -> dict[str, object]:
    """The settings ``playwright.config.js`` gives, in CI or out of it."""
    overrides = {CI_ENV: "true"} if in_ci else {}
    return as_object(read_config(SETTINGS, overrides), "the settings")


def web_servers(overrides: Mapping[str, str]) -> list[dict[str, object]]:
    """The servers ``playwright.config.js`` starts, with ``overrides`` set."""
    servers = read_config(SERVERS, overrides)
    assert isinstance(servers, list), f"webServer is not a list: {servers!r}"
    return [as_object(server, "a web server") for server in servers]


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


@pytest.mark.parametrize("overrides", RUNS.values(), ids=RUNS.keys())
def test_no_server_is_reused(overrides: dict[str, str]) -> None:
    servers = web_servers(overrides)
    assert servers
    assert [server["reuseExistingServer"] for server in servers] == [False] * len(
        servers
    )


@pytest.mark.parametrize("overrides", RUNS.values(), ids=RUNS.keys())
def test_the_app_is_pointed_at_the_fake_ollama_it_starts(
    overrides: dict[str, str],
) -> None:
    fake_ollama, app = web_servers(overrides)
    app_environment = as_object(app["env"], "the app's environment")
    origin = httpx.URL(
        as_text(app_environment[ollama_client.BASE_URL_ENV], "the app's Ollama")
    )
    assert origin.port == httpx.URL(as_text(fake_ollama["url"], "the fake's url")).port
    assert origin.port != httpx.URL(ollama_client.DEFAULT_BASE_URL).port
