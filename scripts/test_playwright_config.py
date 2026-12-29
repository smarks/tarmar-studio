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

import ci_layout
import httpx
import pytest
import update_js_coverage_threshold

from common.services import ollama_client

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
# The browser shard's step that keeps a failed run's traces (#393).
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
    "{retries: config.retries, trace: config.use.trace, outputDir: config.outputDir,"
    " workers: config.workers}"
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


@pytest.mark.parametrize(
    ("in_ci", "workers"), [(True, 2), (False, 4)], ids=["CI", "local"]
)
def test_the_workers_stay_under_the_login_limiter(in_ci: bool, workers: int) -> None:
    # More than ten sign-ins hashing at once read as failures (#432); each CI
    # shard has a four-core runner to itself (#492).
    assert resolved_config(in_ci=in_ci)["workers"] == workers


@pytest.mark.parametrize("in_ci", [True, False], ids=["CI", "local"])
def test_playwright_records_no_trace_of_its_own(in_ci: bool) -> None:
    # e2e/traces.js keeps a failing test's trace; Playwright's own recording
    # would double it, and 'on-first-retry' would never record at all.
    assert resolved_config(in_ci=in_ci)["trace"] == "off"


def test_ci_keeps_the_traces_of_a_failed_run_from_where_playwright_writes_them():
    _index, kept = ci_layout.named_step(
        ci_layout.job_steps(ci_layout.BROWSER_SHARD_JOB), TRACES_STEP
    )
    # Only a failed run has traces worth keeping, and they are kept briefly.
    assert kept["if"] == "failure()"
    assert kept["uses"].startswith("actions/upload-artifact@")
    assert kept["with"]["retention-days"] == 7
    # CI sets no output folder, so Playwright writes to its default one.
    for path in ci_layout.SUITE_WORKFLOW_PATHS:
        assert OUTPUT_DIR_ENV not in path.read_text(), path.name
    output = resolved_config(in_ci=True)["outputDir"]
    assert kept["with"]["path"].rstrip("/") == output
    # One artifact per shard: two of one name in a run would collide.
    assert "${{ matrix.shard }}" in kept["with"]["name"]


# The folder every test's JS coverage is written to (e2e/coverage.js) and nyc
# reads by default, which CI carries from each shard to the coverage job (#492).
JS_COVERAGE_DIR = ".nyc_output"


def test_ci_carries_the_coverage_from_where_the_tests_write_it() -> None:
    coverage_source = (REPOSITORY_ROOT / "e2e" / "coverage.js").read_text()
    assert f"path.join(__dirname, '..', '{JS_COVERAGE_DIR}')" in coverage_source
    browser = ci_layout.load(ci_layout.BROWSER_WORKFLOW_PATH)
    assert browser["env"]["JS_COVERAGE_DIR"] == JS_COVERAGE_DIR
    _index, kept = ci_layout.named_step(
        ci_layout.job_steps(ci_layout.BROWSER_SHARD_JOB),
        "Keep this shard's JS coverage",
    )
    # A folder whose name starts with a dot is left out unless asked for.
    assert kept["with"]["include-hidden-files"] is True
    assert kept["with"]["path"] == "${{ env.JS_COVERAGE_DIR }}/"
    assert kept["with"]["if-no-files-found"] == "error"
    _index, gathered = ci_layout.named_step(
        ci_layout.job_steps(ci_layout.BROWSER_COVERAGE_JOB),
        "Gather every shard's JS coverage",
    )
    # One folder per shard, counted before they are put together.
    assert "merge-multiple" not in gathered["with"]
    sets = gathered["with"]["path"]
    _index, counted = ci_layout.named_step(
        ci_layout.job_steps(ci_layout.BROWSER_COVERAGE_JOB),
        "Every shard's JS coverage arrived",
    )
    assert counted["env"]["SHARDS"] == "${{ inputs.shards }}"
    assert f"find {sets} -mindepth 1 -maxdepth 1 -type d" in counted["run"]
    assert f'cp {sets}/*/* "$JS_COVERAGE_DIR"/' in counted["run"]
    shard_name, artifact_pattern = kept["with"]["name"], gathered["with"]["pattern"]
    assert shard_name.startswith(artifact_pattern.removesuffix("*"))


def test_each_shard_runs_its_share_and_the_coverage_job_judges_once() -> None:
    script = "scripts/update_js_coverage_threshold.py"
    shard_runs = [
        step["run"]
        for step in ci_layout.job_steps(ci_layout.BROWSER_SHARD_JOB)
        if script in step.get("run", "")
    ]
    assert shard_runs == [
        f"uv run python {script} --shard "
        "${{ matrix.shard }}/${{ strategy.job-total }}"
    ]
    judging = [
        step["run"]
        for step in ci_layout.job_steps(ci_layout.BROWSER_COVERAGE_JOB)
        if script in step.get("run", "")
    ]
    assert judging == [f"uv run python {script} --merged"]
    browser = ci_layout.load(ci_layout.BROWSER_WORKFLOW_PATH)
    assert browser["jobs"]["coverage"]["needs"] == ["shard"]
    # Every shard runs to its end, so one failure hides no other.
    assert browser["jobs"]["shard"]["strategy"]["fail-fast"] is False
    # The shards are written once, as the workflow's input, 1..N.
    shards_input = browser[True]["workflow_call"]["inputs"]["shards"]
    assert browser["jobs"]["shard"]["strategy"]["matrix"]["shard"] == (
        "${{ fromJSON(inputs.shards) }}"
    )
    shards = json.loads(shards_input["default"])
    assert shards == list(range(1, len(shards) + 1))


def test_a_coverage_file_names_the_shard_that_wrote_it() -> None:
    coverage_source = (REPOSITORY_ROOT / "e2e" / "coverage.js").read_text()
    assert "`coverage-${shardPrefix()}${safeName}-${uniqueStamp()}.json`" in (
        coverage_source
    )
    assert "shard-${current}-of-${total}-" in coverage_source
    # Set by the script: a run given a test list has no config.shard (#603).
    shard_env = update_js_coverage_threshold.SHARD_ENV
    assert f"process.env.{shard_env};" in coverage_source


def test_the_script_clears_the_folder_the_tests_write_to(monkeypatch) -> None:
    commands = []

    def fake_run(command: list[str], **options: object) -> subprocess.CompletedProcess:
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(update_js_coverage_threshold.subprocess, "run", fake_run)
    update_js_coverage_threshold.run_e2e_tests()
    assert commands[0] == ["npx", "rimraf", JS_COVERAGE_DIR]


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
