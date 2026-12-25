"""The CI runner's install files agree with each other and with ci.yml (#576).

Since #964 ci.yml no longer selects the Mac Studio runner: the repository
variable CI_RUNNER picks GitHub's machines or datahorde's. These tests hold
that choice, and the Mac files that remain until datahorde's runner replaces
them.

The runner lives under its own macOS account on a machine this suite can only
partly see, and the installer needs root, so nothing here registers anything.
What it can do is hold the four files together: the installer, the daemon it
installs, the workflow that selects the runner, and the branch-protection
script that names the workflow's job. launchd expands nothing and GitHub
matches labels by exact string, so any of those drifting fails silently as a
job that never starts.
"""

import json
import os
import plistlib
import re
import shlex
import subprocess
from pathlib import Path

import ci_layout
import pytest

CI_RUNNER_DIR = Path(__file__).resolve().parent / "ci-runner"
INSTALLER_PATH = CI_RUNNER_DIR / "install-runner.sh"
PROTECT_PATH = CI_RUNNER_DIR / "protect-main.sh"
REPOSITORY_PATH = CI_RUNNER_DIR / "repository.sh"
PLIST_PATH = CI_RUNNER_DIR / "com.origamisoftware.tarmar-ci-runner.plist"
README_PATH = CI_RUNNER_DIR / "README.md"
WORKFLOW_PATH = ci_layout.CI_WORKFLOW_PATH


def shell_constant(source: str, name: str) -> str:
    """The value of a double-quoted ``NAME="..."`` assignment in ``source``.

    ``${OTHER}`` references to earlier constants are expanded, so a path built
    from the runner's home compares against the daemon's literal one.
    """
    match = re.search(rf'^{name}="([^"]*)"', source, re.MULTILINE)
    assert match, f"{name} is not assigned in the installer"
    return re.sub(
        r"\$\{(\w+)\}",
        lambda reference: shell_constant(source, reference.group(1)),
        match.group(1),
    )


@pytest.fixture(scope="module")
def installer_source() -> str:
    return INSTALLER_PATH.read_text()


@pytest.fixture(scope="module")
def daemon() -> dict:
    return plistlib.loads(PLIST_PATH.read_bytes())


@pytest.fixture(scope="module")
def workflow() -> dict:
    return ci_layout.load(WORKFLOW_PATH)


# The commands the installer uses to look at or change the Mac: the directory
# service, launchd, Postgres, GitHub, and each change a real run makes. In
# these tests each is a stand-in that records being reached and fails, so no
# run consults the machine. Under heavy parallel load the real dscl answered a
# dry run's read with eDSInvalidReference and failed the run (issue #193); the
# stand-ins record a call even when the installer throws its output away, as
# it does with dscl's. stat and grep are left out on purpose: the preflight
# runs them on the home folder and pg_hba.conf, which hermetic_dry_run_plan
# points at files under tmp_path, and the home-mode tests need the real stat.
HOST_COMMANDS = (
    "dscl",
    "dseditgroup",
    "sysadminctl",
    "launchctl",
    "sudo",
    "psql",
    "gh",
    "uname",
    "openssl",
    "curl",
    "shasum",
    "ls",
    "install",
    "chown",
    "cp",
    "rm",
    "tar",
)
# A dry run has no sudo caller and asks ``id -un`` for one; the stand-in for
# id answers that question with this name and records any other.
STAND_IN_USER = "developer"
STAND_IN_LOG_ENV = "STAND_IN_LOG"
RECORDING_STAND_IN = f"""#!/bin/bash
echo "${{0##*/}} $*" >> "${STAND_IN_LOG_ENV}"
echo "stand-in for ${{0##*/}} reached: the installer touched the machine" >&2
exit 97
"""
ID_STAND_IN = f"""#!/bin/bash
if [ "$*" = "-un" ]; then
    echo {STAND_IN_USER}
    exit 0
fi
{RECORDING_STAND_IN.removeprefix("#!/bin/bash")}"""


def stand_in(path: Path, body: str) -> None:
    """Write an executable stand-in for a command."""
    path.write_text(body)
    path.chmod(0o755)


def run_installer_without_the_machine(
    work_dir: Path, installer: Path, *arguments: str
) -> subprocess.CompletedProcess[str]:
    """Run ``installer`` with every command in HOST_COMMANDS stood in.

    Args:
        work_dir: A throwaway directory for the stand-ins and their log.
        installer: The installer to run, the real one or a patched copy.
        *arguments: Its command-line arguments.

    Returns:
        The finished process, once it has been checked that no stand-in but
        ``id -un`` was reached.
    """
    stand_ins = work_dir / "stand-ins"
    stand_ins.mkdir()
    for command in HOST_COMMANDS:
        stand_in(stand_ins / command, RECORDING_STAND_IN)
    stand_in(stand_ins / "id", ID_STAND_IN)
    reached_log = work_dir / "reached-the-machine.log"
    # Without SUDO_USER, as a developer's dry run is: the caller comes from id.
    environment = {
        name: value for name, value in os.environ.items() if name != "SUDO_USER"
    }
    environment["PATH"] = f"{stand_ins}{os.pathsep}{environment['PATH']}"
    environment[STAND_IN_LOG_ENV] = str(reached_log)
    completed = subprocess.run(
        ["bash", str(installer), *arguments],
        capture_output=True,
        text=True,
        check=False,
        env=environment,
    )
    reached = reached_log.read_text() if reached_log.exists() else ""
    assert not reached, f"the installer reached the machine:\n{reached}"
    return completed


@pytest.fixture(scope="module")
def dry_run_output(tmp_path_factory: pytest.TempPathFactory) -> str:
    """The installer's whole plan, printed rather than done, as an ordinary user.

    The plan is hermetic: it comes from hermetic_dry_run_plan, so the home
    folder, pg_hba.conf and the installer's own directory (where it looks for
    the daemon's plist) are under a temporary directory, and every command in
    HOST_COMMANDS is stood in. ``--fresh`` plans as if nothing were installed;
    without it every "already there" step would be skipped and the plan would
    depend on the host.
    """
    return hermetic_dry_run_plan(tmp_path_factory.mktemp("dry-run"))


@pytest.mark.parametrize("script_path", [INSTALLER_PATH, PROTECT_PATH])
def test_scripts_parse_and_are_executable(script_path: Path):
    subprocess.run(["bash", "-n", str(script_path)], check=True)
    assert script_path.stat().st_mode & 0o111


def test_the_sourced_repository_file_parses():
    # Sourced by both scripts, never run, so it need not be executable.
    subprocess.run(["bash", "-n", str(REPOSITORY_PATH)], check=True)


def test_installer_refuses_outright_because_the_mac_runner_path_is_retired(
    tmp_path: Path,
):
    # No --dry-run: it must stop before touching anything, whatever the
    # repository's settings, and say where the self-hosted runner went.
    completed = run_installer_without_the_machine(tmp_path, INSTALLER_PATH)
    assert completed.returncode == 1
    assert "retired on 2026-10-10" in completed.stderr
    assert "datahorde" in completed.stderr
    assert "would run" not in completed.stdout


def test_dry_run_names_the_pinned_release_and_its_checksum(
    installer_source: str, dry_run_output: str
):
    version = shell_constant(installer_source, "RUNNER_VERSION")
    checksum = shell_constant(installer_source, "RUNNER_SHA256")
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)
    assert re.fullmatch(r"[0-9a-f]{64}", checksum)
    assert f"actions-runner-osx-arm64-{version}.tar.gz" in dry_run_output
    assert checksum in dry_run_output


def test_dry_run_changes_nothing_but_shows_every_step(
    dry_run_output: str, installer_source: str
):
    repository = shell_constant(REPOSITORY_PATH.read_text(), "REPOSITORY")
    runner_name = shell_constant(installer_source, "RUNNER_NAME")
    runner_group = shell_constant(installer_source, "RUNNER_GROUP")
    for step in (
        f"dseditgroup -o create -r Tarmar CI {runner_group}",
        "sysadminctl -addUser",
        "cannot read",
        "https://github.com/actions/runner/releases/download/",
        f"--url 'https://github.com/{repository}'",
        f"--name '{runner_name}'",
        "config.sh --unattended",
        "cp -R",
        "launchctl bootstrap system",
        "enable the CI workflow",
    ):
        assert step in dry_run_output, step
    assert "kickstart" not in dry_run_output


PASSWORD_ONLY_HBA = (
    "local   all   all   peer\nhost all all 127.0.0.1/32 scram-sha-256\n"
    "# host all all ::1/128 trust\n"
)
INSTALLER_HBA_LINE = 'POSTGRES_HBA="/opt/homebrew/var/postgresql@16/pg_hba.conf"'
INSTALLER_HOME_LINE = 'INVOKING_HOME="/Users/${INVOKING_USER}"'
needs_bsd_stat = pytest.mark.skipif(
    subprocess.run(["stat", "-f", "%Lp", "/"], capture_output=True).returncode != 0,
    reason="BSD stat (macOS), as the installer runs on",
)


def hermetic_dry_run_plan(
    tmp_path: Path, *, hba_text: str = PASSWORD_ONLY_HBA, home_mode: int = 0o700
) -> str:
    """The dry-run plan with both preflight inputs supplied by the test.

    The installer checks the developer's home folder and Postgres's
    pg_hba.conf. Both are pointed at files under ``tmp_path``, each defaulting
    to the state the preflight accepts, so a test that varies one is never
    failed by how the machine running it happens to be set up (issue #171).
    Every other command that would look at the machine is stood in
    (issue #193).
    """
    hba_file = tmp_path / "pg_hba.conf"
    hba_file.write_text(hba_text)
    home_folder = tmp_path / "developer"
    home_folder.mkdir()
    home_folder.chmod(home_mode)
    # The installer sources repository.sh from its own directory.
    (tmp_path / "repository.sh").write_text(REPOSITORY_PATH.read_text())
    source = INSTALLER_PATH.read_text()
    assert INSTALLER_HBA_LINE in source, (
        "the installer no longer names pg_hba.conf this way"
    )
    assert INSTALLER_HOME_LINE in source, (
        "the installer no longer sets INVOKING_HOME this way"
    )
    patched = tmp_path / "install-runner.sh"
    patched.write_text(
        source.replace(INSTALLER_HBA_LINE, f'POSTGRES_HBA="{hba_file}"').replace(
            INSTALLER_HOME_LINE, f'INVOKING_HOME="{home_folder}"'
        )
    )
    try:
        completed = run_installer_without_the_machine(
            tmp_path, patched, "--dry-run", "--fresh"
        )
    finally:
        home_folder.chmod(0o700)
    assert completed.returncode == 0, completed.stderr
    return completed.stdout


def test_the_stand_ins_catch_a_call_whose_output_is_thrown_away(tmp_path: Path):
    # Without --fresh the plan asks dscl whether the group exists and sends
    # the answer to /dev/null, the shape of the read that failed under load
    # (issue #193). The stand-in records it all the same.
    with pytest.raises(AssertionError, match="dscl . -read /Groups/"):
        run_installer_without_the_machine(tmp_path, INSTALLER_PATH, "--dry-run")


def test_installer_sees_a_trusting_postgres(tmp_path: Path):
    # The hole the separate account exists to close: a local Postgres that
    # trusts every local connection lets a job act as its superuser. The dry
    # run reports where the real run stops; the message names the fix.
    plan = hermetic_dry_run_plan(
        tmp_path,
        hba_text="local   all   all   trust\nhost all all 127.0.0.1/32 trust\n",
    )
    assert "would refuse" in plan
    assert "trusts local connections" in plan
    assert "scram-sha-256" in plan


def test_installer_accepts_a_postgres_that_asks_for_a_password(tmp_path: Path):
    plan = hermetic_dry_run_plan(tmp_path, hba_text=PASSWORD_ONLY_HBA)
    assert "would refuse" not in plan
    assert "does not trust local connections" in plan


@needs_bsd_stat
@pytest.mark.parametrize("mode", [0o750, 0o711, 0o705])
def test_a_home_staff_or_anyone_can_enter_is_refused_before_the_account(
    tmp_path: Path, mode: int
):
    # macOS puts every local account in staff, the runner's included, so a
    # primary group of its own keeps nothing out (issue #946): the home's
    # mode must, and the plan says so before it creates the account.
    plan = hermetic_dry_run_plan(tmp_path, home_mode=mode)
    assert "would refuse" in plan
    assert "chmod 700" in plan
    assert "~/Public" in plan
    assert plan.index("chmod 700") < plan.index("sysadminctl -addUser")


@needs_bsd_stat
def test_a_home_only_its_owner_can_enter_passes_the_preflight(tmp_path: Path):
    plan = hermetic_dry_run_plan(tmp_path, home_mode=0o700)
    assert "is drwx------" in plan
    assert "would refuse" not in plan


def test_the_home_check_comes_before_the_account_is_created(installer_source: str):
    # A real run fails on it before step 1 creates anything (issue #946).
    assert installer_source.index('fail "$HOME_MODE_MESSAGE"') < installer_source.index(
        "# ---------------------------------------------------------------- 1. the user"
    )


def test_every_postgres_attempt_refuses_to_prompt_for_a_password(
    installer_source: str,
):
    # Without -w psql asks on /dev/tty, which no redirection stops, and a
    # developer who answers turns the check into a connection with a
    # password (issue #947).
    # Every place psql runs: the binary followed by its options, across a
    # line continuation if there is one.
    invocations = re.findall(r'"\$psql_binary"(?:\s|\\)+(-[^\n]*)', installer_source)
    assert invocations, "the installer no longer runs psql"
    for options in invocations:
        assert options.startswith("-w "), options
    # Both attempts, TCP and the socket, go through that one invocation.
    assert installer_source.count('postgres_attempt_connects "$psql_binary"') == 2
    # Its stderr is printed, not thrown away.
    assert "2>&1 >/dev/null" in installer_source
    assert (
        "/dev/null 2>&1; then"
        not in installer_source.split("postgres_attempt_connects()")[1].split("\n}\n")[
            0
        ]
    )


def test_nothing_runs_as_the_runner_from_a_directory_it_cannot_enter(
    installer_source: str,
):
    # sudo -u keeps the working directory (issue #947).
    first_sudo = installer_source.index('sudo -u "$')
    assert installer_source.index("\ncd /\n") < first_sudo


# What ci.yml's runs-on resolves to for each value of CI_RUNNER (issue #964).
GITHUB_HOSTED = "ubuntu-24.04"
DATAHORDE_LABELS = ["self-hosted", "Linux", "tarmar-datahorde"]
RUNS_ON = (
    f"${{{{ vars.CI_RUNNER == 'datahorde' && "
    f"fromJSON('{json.dumps(DATAHORDE_LABELS)}') || '{GITHUB_HOSTED}' }}}}"
)


def test_every_job_runs_where_ci_runner_says():
    # Unset: GitHub's machines. "datahorde": the container runner there. No
    # value selects the Mac Studio runner, whose labels are not datahorde's.
    # A job that calls one of the suite's own workflows runs nowhere itself;
    # that workflow's jobs are held here too (issue #492).
    suite_workflows = {
        f"./{path.relative_to(ci_layout.REPOSITORY_ROOT).as_posix()}"
        for path in ci_layout.SUITE_WORKFLOW_PATHS
    }
    for job_name, job in ci_layout.jobs().items():
        if "uses" in job:
            assert job["uses"] in suite_workflows, job_name
        else:
            assert job["runs-on"] == RUNS_ON, job_name


def test_the_datahorde_labels_are_not_the_mac_runners(installer_source: str):
    mac_labels = set(shell_constant(installer_source, "RUNNER_LABELS").split(","))
    assert "tarmar-datahorde" not in mac_labels
    assert set(DATAHORDE_LABELS) - mac_labels == {"Linux", "tarmar-datahorde"}


def test_every_suite_job_sets_up_its_own_tools_first():
    # Each job is a machine of its own (issue #492): right after its checkout
    # it sets up its tools, through the one composite action.
    for job in (
        ci_layout.LINT_JOB,
        ci_layout.PYTEST_JOB,
        ci_layout.BROWSER_SHARD_JOB,
        ci_layout.BROWSER_COVERAGE_JOB,
    ):
        steps = ci_layout.job_steps(job)
        assert steps[0]["uses"].startswith("actions/checkout@"), job
        assert ci_layout.set_up_index(steps) == 1, job
    shard_steps = ci_layout.job_steps(ci_layout.BROWSER_SHARD_JOB)
    shard_set_up = shard_steps[ci_layout.set_up_index(shard_steps)]
    assert shard_set_up["with"]["browser"] == "true"


def test_the_job_sets_up_its_own_tools_in_either_mode():
    # Neither machine is trusted to hold uv, Node or the browser already.
    steps = ci_layout.set_up_steps()
    uses = [step.get("uses", "") for step in steps]
    assert any(action.startswith("astral-sh/setup-uv@") for action in uses)
    assert any(action.startswith("actions/setup-node@") for action in uses)
    setup_uv = next(
        step for step in steps if step.get("uses", "").startswith("astral-sh/setup-uv@")
    )
    # Not the newest CPython uv can find: 3.15.0 had no Pillow wheel.
    assert setup_uv["with"]["python-version"] == "3.14"
    install = next(
        step for step in steps if step.get("name") == "Install Playwright browser"
    )
    # apt (--with-deps) only where the job has root: GitHub's own machines.
    assert "runner.environment == 'github-hosted' && '--with-deps'" in install["run"]


def test_daemon_label_matches_the_filename_and_the_installer(
    daemon: dict, installer_source: str
):
    assert daemon["Label"] == PLIST_PATH.stem
    assert daemon["Label"] == shell_constant(installer_source, "SERVICE_LABEL")


def test_daemon_runs_as_the_runner_user_in_the_runner_directory(
    daemon: dict, installer_source: str
):
    runner_user = shell_constant(installer_source, "RUNNER_USER")
    runner_home = shell_constant(installer_source, "RUNNER_HOME")
    runner_dir = shell_constant(installer_source, "RUNNER_DIR")
    assert daemon["UserName"] == runner_user
    # Its own primary group, so its files are not group staff. That does not
    # keep the account out of staff (macOS adds every local account), so the
    # developer's home is shut by its own mode (issue #946).
    assert daemon["GroupName"] == shell_constant(installer_source, "RUNNER_GROUP")
    assert daemon["GroupName"] != "staff"
    assert daemon["WorkingDirectory"] == runner_dir
    # The wrapper at the runner root, where the installer copies it and where
    # the runner's self-updater looks for it.
    assert daemon["ProgramArguments"][-1] == f"{runner_dir}/runsvc.sh"
    assert (
        f"cp {runner_dir}/bin/runsvc.sh {runner_dir}/runsvc.sh"
        in installer_source.replace('"', "").replace("${RUNNER_DIR}", runner_dir)
    )
    assert daemon["EnvironmentVariables"]["HOME"] == runner_home
    for key in ("StandardOutPath", "StandardErrorPath"):
        assert daemon[key].startswith(runner_home + "/")


def test_daemon_path_is_the_installers_path(daemon: dict, installer_source: str):
    # The job finds uv and node through this; two different values would give
    # the listener one PATH and the registration another.
    assert daemon["EnvironmentVariables"]["PATH"] == shell_constant(
        installer_source, "RUNNER_PATH"
    )
    assert daemon["EnvironmentVariables"]["PATH"].startswith("/opt/homebrew/bin:")


def test_daemon_starts_at_boot_and_comes_back(daemon: dict):
    assert daemon["RunAtLoad"] is True
    assert daemon["KeepAlive"] is True


def test_daemon_is_not_throttled_as_a_background_process(daemon: dict):
    # launchd throttles an unclassified daemon's CPU and I/O; the suites need
    # every core and Playwright's timing.
    assert daemon["ProcessType"] == "Interactive"


def test_protection_binds_admins_and_github_actions():
    source = PROTECT_PATH.read_text()
    # Everyone who pushes is the owner, so an admin exemption exempts everyone.
    assert '"enforce_admins": true' in source
    assert '"app_id": ${GITHUB_ACTIONS_APP_ID}' in source
    assert shell_constant(source, "GITHUB_ACTIONS_APP_ID") == "15368"


def test_protection_requires_exactly_the_check_the_workflow_produces(
    workflow: dict,
):
    source = PROTECT_PATH.read_text()
    job = workflow["jobs"]["test"]
    # One job, no matrix (issue #921): GitHub names its status check after
    # the job's `name:` as written.
    assert "strategy" not in job
    assert shell_constant(source, "REQUIRED_CHECK") == job["name"]
    assert source.count('"context": "${REQUIRED_CHECK}"') == 1
    assert source.count('"context":') == 1


# Stand-ins for gh on the final step's PATH: each records what it was asked;
# the refused one then fails, as a fork's read-only token makes gh do.
STAND_INS = {
    "gh": '#!/bin/sh\necho "$@" >> "$GH_CALLS"\n',
    "gh-refused": '#!/bin/sh\necho "$@" >> "$GH_CALLS"\nexit 1\n',
}


def run_final_step(
    path: Path,
    job_id: str,
    results: str,
    proven: str = "",
    unlabelled: str = "",
    tools: Path | None = None,
    fork: str = "false",
) -> subprocess.CompletedProcess[str]:
    """A workflow's final job's one step, run as GitHub runs it.

    Args:
        path: The workflow file.
        job_id: Its final job, which judges every other job's result.
        results: The judged jobs' results, space-separated.
        proven: The scope job's proof, for ci.yml: empty when it did not run.
        unlabelled: The scope job's label answer, for ci.yml.
        tools: A folder holding a gh stand-in, put first on PATH.
        fork: Whether the pull request comes from a fork, for ci.yml.
    """
    (step,) = ci_layout.load(path)["jobs"][job_id]["steps"]
    environment = {
        **os.environ,
        "RESULTS": results,
        "PROVEN": proven,
        "UNLABELLED": unlabelled,
        "FORK": fork,
        "RUN_ID": "123",
        "FULL_SUITE_LABEL": ci_layout.FULL_SUITE_LABEL,
    }
    if tools is not None:
        environment["PATH"] = f"{tools}{os.pathsep}{os.environ['PATH']}"
        environment["GH_CALLS"] = str(tools / "gh-calls")
    return subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        env=environment,
        capture_output=True,
        text=True,
    )


def run_the_gate_step(
    results: str, proven: str = ""
) -> subprocess.CompletedProcess[str]:
    """The required check's step on ``results``."""
    return run_final_step(WORKFLOW_PATH, "test", results, proven)


def stand_in_folder(folder: Path, which: str) -> Path:
    """``folder`` holding the ``which`` stand-in as ``gh``."""
    tool = folder / "gh"
    tool.write_text(STAND_INS[which])
    tool.chmod(0o755)
    return folder


@pytest.fixture
def stand_ins(tmp_path: Path) -> Path:
    """A folder holding a gh stand-in that does what it is asked."""
    return stand_in_folder(tmp_path, "gh")


def test_the_pull_request_verdict_waits_for_every_job_and_passes_only_on_success():
    # The same shape as the required check, without the proof (issue #492).
    jobs = ci_layout.load(ci_layout.PULL_REQUEST_WORKFLOW_PATH)["jobs"]
    job = jobs["passed"]
    assert set(job["needs"]) == set(jobs) - {"passed", "notify"}
    assert job["if"] == "always()"
    (step,) = job["steps"]
    assert step["env"]["RESULTS"] == "${{ join(needs.*.result, ' ') }}"
    path = ci_layout.PULL_REQUEST_WORKFLOW_PATH
    assert run_final_step(path, "passed", "success").returncode == 0
    for other in ("failure", "cancelled", "skipped"):
        assert run_final_step(path, "passed", other).returncode != 0, other


def test_the_required_check_waits_for_every_job_of_the_suite(workflow: dict):
    # A job added to ci.yml and left out of `needs`, or out of the results the
    # step judges, would be passed over by the check the ruleset requires
    # (issue #492).
    job = workflow["jobs"]["test"]
    suite_jobs = set(workflow["jobs"]) - {"test", "notify"}
    assert set(job["needs"]) == suite_jobs
    # Whatever happened: a skipped required check counts as passing.
    assert job["if"] == "always()"
    (step,) = job["steps"]
    judged = re.findall(r"needs\.([\w-]+)\.result", step["env"]["RESULTS"])
    assert set(judged) == suite_jobs - {"scope"}
    assert step["env"]["PROVEN"] == "${{ needs.scope.outputs.proven }}"
    assert step["env"]["UNLABELLED"] == "${{ needs.scope.outputs.unlabelled }}"
    assert step["env"]["RUN_ID"] == "${{ github.run_id }}"
    # Cancelling its own run needs actions: write, and nothing else more.
    assert job["permissions"] == {"actions": "write", "contents": "read"}


def test_the_required_check_passes_only_when_every_job_succeeded():
    assert run_the_gate_step("success success").returncode == 0
    assert run_the_gate_step("success success", proven="false").returncode == 0
    for other in ("failure", "cancelled", "skipped"):
        assert run_the_gate_step(f"success {other}").returncode != 0, other
        assert run_the_gate_step(f"{other} success").returncode != 0, other
        unproven = run_the_gate_step(f"{other} success", proven="false")
        assert unproven.returncode != 0, other


@pytest.mark.parametrize(
    ("results", "proven"),
    [
        ("skipped skipped", ""),
        ("success success", ""),
        ("success success", "true"),
        ("skipped skipped", "true"),
    ],
    ids=["suite skipped", "suite passed", "proven too", "proven, skipped"],
)
def test_an_unlabelled_pull_request_cancels_its_run_and_never_passes(
    stand_ins: Path, results: str, proven: str
):
    # Without the label the suite never ran; the check must not pass. The step
    # cancels its own run, so the run ends cancelled, not failed, and fails.
    completed = run_final_step(
        WORKFLOW_PATH, "test", results, proven, unlabelled="true", tools=stand_ins
    )
    assert completed.returncode != 0
    assert (stand_ins / "gh-calls").read_text() == "run cancel 123\n"


@pytest.mark.parametrize("which", list(STAND_INS))
@pytest.mark.parametrize("fork", ["true", "false"])
def test_an_unlabelled_run_never_passes_whatever_the_cancel_does(
    tmp_path: Path, which: str, fork: str
):
    tools = stand_in_folder(tmp_path, which)
    completed = run_final_step(
        WORKFLOW_PATH,
        "test",
        "skipped skipped",
        unlabelled="true",
        tools=tools,
        fork=fork,
    )
    assert completed.returncode != 0
    calls = tools / "gh-calls"
    # A fork's token cannot cancel, so a fork's run does not try.
    if fork == "true":
        assert not calls.exists()
    else:
        assert calls.read_text() == "run cancel 123\n"


def test_the_step_tells_a_fork_from_this_repository(workflow: dict):
    (step,) = workflow["jobs"]["test"]["steps"]
    assert step["env"]["FORK"] == (
        "${{ github.event_name == 'pull_request' "
        "&& github.event.pull_request.head.repo.full_name != github.repository }}"
    )
    assert "$FULL_SUITE_LABEL" in step["run"]


def test_a_labelled_pull_request_is_judged_on_the_suite(stand_ins: Path):
    for unlabelled in ("false", ""):
        passed = run_final_step(
            WORKFLOW_PATH,
            "test",
            "success success",
            unlabelled=unlabelled,
            tools=stand_ins,
        )
        assert passed.returncode == 0
        failed = run_final_step(
            WORKFLOW_PATH,
            "test",
            "success failure",
            unlabelled=unlabelled,
            tools=stand_ins,
        )
        assert failed.returncode != 0
    assert not (stand_ins / "gh-calls").exists()


def test_the_required_check_passes_on_main_when_the_tree_is_proven():
    # The suite's jobs are skipped then, because nothing needs to run again.
    assert run_the_gate_step("skipped skipped", proven="true").returncode == 0


@pytest.mark.parametrize(
    ("path", "final_job"),
    [
        (ci_layout.CI_WORKFLOW_PATH, "test"),
        (ci_layout.PULL_REQUEST_WORKFLOW_PATH, "passed"),
    ],
    ids=["ci", "pull request"],
)
def test_a_cancelled_run_sends_no_mail(path: Path, final_job: str):
    # A newer push cancels the run, and the final job, which runs whatever
    # happens, then fails without anything being wrong.
    notify = ci_layout.load(path)["jobs"]["notify"]
    assert notify["if"].startswith("${{ !cancelled()")
    assert final_job in notify["needs"]


def test_an_unlabelled_run_sends_no_mail(workflow: dict):
    # A fork's unlabelled run cannot cancel itself, so notify itself must
    # stand aside for every unlabelled run.
    notify = workflow["jobs"]["notify"]
    assert notify["needs"] == ["scope", "test"]
    assert notify["if"] == (
        "${{ !cancelled() && needs.scope.outputs.unlabelled != 'true' }}"
    )


def test_ci_runs_the_default_canon_with_the_variable_unset(workflow: dict):
    # The public configuration: no TARMAR_CANON_DIR anywhere, and no canon in
    # the checkout, so reference.paths falls back to reference/default_canon.
    assert workflow["jobs"]["test"]["name"] == "test (default canon)"
    for path in (*ci_layout.SUITE_WORKFLOW_PATHS, ci_layout.SET_UP_ACTION_PATH):
        assert "TARMAR_CANON_DIR" not in path.read_text(), path.name


def test_the_guides_check_runs_unconditionally():
    # build/ holds only the player-facing guides since #921, the same under
    # any canon.
    guides = next(
        step
        for step in ci_layout.job_steps(ci_layout.LINT_JOB)
        if "build_guides.py" in step.get("run", "")
    )
    assert "if" not in guides


def test_readme_names_the_same_release(installer_source: str):
    version = shell_constant(installer_source, "RUNNER_VERSION")
    assert version in README_PATH.read_text()


VARIABLES_QUESTION = (
    "api --paginate repos/smarks/tarmar-studio/actions/variables?per_page=100"
    ' --jq .variables[] | select(.name == "CI_RUNNER") | .value'
)
APPROVAL_QUESTION = (
    "api repos/smarks/tarmar-studio/actions/permissions/fork-pr-contributor-approval"
    " --jq .approval_policy"
)


def opt_in_check_with_stand_in_gh(tmp_path: Path, stand_in_body: str):
    """Run require_self_hosted_runner_opt_in as register-from-mac.sh does, under
    its shell options and through a shell function, against a stand-in gh, and
    return the finished process."""
    stand_in_gh = tmp_path / "gh"
    stand_in(stand_in_gh, f"#!/bin/bash\n{stand_in_body}\n")
    return subprocess.run(
        [
            "bash",
            "-c",
            "set -euo pipefail; "
            f'source "{REPOSITORY_PATH}"; '
            f'wrapped_gh() {{ "{stand_in_gh}" "$@"; }}; '
            "require_self_hosted_runner_opt_in wrapped_gh; "
            'echo "went on"',
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def answers_settings(ci_runner: str, approval_policy: str) -> str:
    """A stand-in gh body that answers only the two questions the scripts must
    ask: the CI_RUNNER variable's value, and the fork approval policy."""
    return (
        f'case "$*" in\n'
        f"  {shlex.quote(VARIABLES_QUESTION)}) echo {shlex.quote(ci_runner)} ;;\n"
        f"  {shlex.quote(APPROVAL_QUESTION)}) echo {shlex.quote(approval_policy)} ;;\n"
        f"  *) exit 1 ;;\n"
        f"esac"
    )


def test_an_opted_in_repository_with_approval_required_lets_the_scripts_go_on(
    tmp_path: Path,
):
    completed = opt_in_check_with_stand_in_gh(
        tmp_path, answers_settings("datahorde", "all_external_contributors")
    )
    assert completed.returncode == 0, completed.stderr
    assert "went on" in completed.stdout


@pytest.mark.parametrize("ci_runner", ["", "github", "Datahorde"])
def test_a_repository_that_has_not_opted_in_stops_the_scripts(
    tmp_path: Path, ci_runner: str
):
    # Issue #961: a runner on a public repository runs any fork's pull request
    # on the host. CI_RUNNER unset (the default) means GitHub's machines.
    completed = opt_in_check_with_stand_in_gh(
        tmp_path, answers_settings(ci_runner, "all_external_contributors")
    )
    assert completed.returncode != 0
    assert "went on" not in completed.stdout
    assert "refusing" in completed.stderr
    assert "CI_RUNNER" in completed.stderr


@pytest.mark.parametrize(
    "approval_policy",
    ["first_time_contributors", "first_time_contributors_new_to_github", ""],
)
def test_a_repository_that_runs_fork_workflows_unapproved_stops_the_scripts(
    tmp_path: Path, approval_policy: str
):
    completed = opt_in_check_with_stand_in_gh(
        tmp_path, answers_settings("datahorde", approval_policy)
    )
    assert completed.returncode != 0
    assert "went on" not in completed.stdout
    assert "refusing" in completed.stderr
    assert "outside collaborators" in completed.stderr


def test_a_gh_that_cannot_answer_stops_the_scripts(tmp_path: Path):
    completed = opt_in_check_with_stand_in_gh(tmp_path, "exit 1")
    assert completed.returncode != 0
    assert "went on" not in completed.stdout
    assert "could not read" in completed.stderr


def test_a_gh_that_cannot_read_the_approval_policy_stops_the_scripts(tmp_path: Path):
    completed = opt_in_check_with_stand_in_gh(
        tmp_path,
        f'[ "$*" = {shlex.quote(VARIABLES_QUESTION)} ] || exit 1\necho datahorde',
    )
    assert completed.returncode != 0
    assert "went on" not in completed.stdout
    assert "could not read the fork pull request approval policy" in completed.stderr


def test_the_opt_in_value_is_the_one_ci_yml_switches_on():
    workflow = WORKFLOW_PATH.read_text()
    value = shell_constant(REPOSITORY_PATH.read_text(), "SELF_HOSTED_CI_RUNNER")
    assert f"vars.CI_RUNNER == '{value}'" in workflow


def first_line_matching(source: str, pattern: str) -> int:
    """Where the first line matching ``pattern`` starts in ``source``."""
    match = re.search(pattern, source, re.MULTILINE)
    assert match, pattern
    return match.start()


def test_the_repository_is_named_once_and_checked_before_either_script_acts(
    installer_source: str,
):
    protect_source = PROTECT_PATH.read_text()
    assert shell_constant(REPOSITORY_PATH.read_text(), "REPOSITORY") == (
        "smarks/tarmar-studio"
    )
    for source, first_action in (
        (installer_source, r"^\s*act dseditgroup -o create"),
        (protect_source, r"^gh api -X PUT"),
    ):
        assert not re.search(r"^REPOSITORY=", source, re.MULTILINE)
        assert re.search(r'^source ".*repository\.sh"', source, re.MULTILINE)
    sourced = first_line_matching(installer_source, r'^source ".*repository\.sh"')
    refusal = first_line_matching(installer_source, r'^\s*fail "\$RETIRED_MESSAGE"')
    assert (
        sourced
        < refusal
        < first_line_matching(installer_source, r"^\s*act dseditgroup -o create")
    )
    # The opt-in rule guards the datahorde registration; neither Mac script
    # runs it. Branch protection suits a public repository.
    assert "require_" not in installer_source
    assert "require_" not in protect_source


def test_the_dry_run_says_the_path_is_retired_before_it_plans_any_change(
    dry_run_output: str,
):
    assert dry_run_output.index("retired") < dry_run_output.index(
        "dseditgroup -o create"
    )


def test_readme_names_the_same_repository():
    repository = shell_constant(REPOSITORY_PATH.read_text(), "REPOSITORY")
    named = set(re.findall(r"repos/([\w.-]+/[\w.-]+)/", README_PATH.read_text()))
    assert named == {repository}
