"""Unit tests for the local gate's steps and its record of a passing commit.

Issue #576: nothing checks a commit between merge and production, so ``./run
gate`` runs the suites and records the commit they passed on. ``deploy.sh``
reads that record, which is why these tests care most about what a record can
and cannot say: it names one exact commit, it is not written for a dirty tree,
and it reaches the remote a deploy host fetches from.

The git-backed tests build a real repository with a bare remote in a temporary
directory, so they exercise the git plumbing the gate actually runs rather than
a stand-in for it.
"""

import json
import os
import signal
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import gate
import pytest
import yaml

PORTS = {"e2e_port": "8399", "default_canon_e2e_port": "8398"}
# What gate_steps takes: the ports, the canon the first mode serves and the
# Postgres its Postgres step runs on.
STEP_CHOICES = {
    **PORTS,
    "canon_name": gate.TARMAR_CANON_NAME,
    "postgres_url": gate.DEFAULT_GATE_POSTGRES_URL,
}


# The real reader, kept before the fixture below stands in for it.
REAL_READ_TOOLCHAIN = gate.read_toolchain
STUB_TOOLCHAIN = "python 3.14.0, node v26.0.0, postgres 16.9, pango 1.58.2"


@pytest.fixture(autouse=True)
def toolchain_is_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test with a fixed toolchain line, whatever this machine has.

    Reading it runs the checkout's Python, node and psql, which a test
    repository does not have; the tests of the reader itself use stand-ins.
    """
    monkeypatch.setattr(gate, "read_toolchain", lambda **_choices: STUB_TOOLCHAIN)


# The real check, kept before the fixture below stands in for it.
REAL_INSTALLATION_DIFFERENCES = gate.installation_differences


@pytest.fixture(autouse=True)
def installs_are_not_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test with the installed packages taken as the locked ones.

    A test repository has no uv.lock or package-lock.json; the tests of the
    check itself build what they need.
    """
    monkeypatch.setattr(gate, "installation_differences", lambda *_given: [])


@pytest.fixture(autouse=True)
def caller_has_no_canon_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test with no ``TARMAR_CANON_DIR`` in the environment.

    The gate passes the caller's variable through to its first mode, and the
    suite's conftest deliberately preserves it for test workers, so a test that
    reads it implicitly would pass or fail with the shell the suite was started
    from (the gate's own second pass runs this file with it set). A test that
    needs the variable sets it itself.
    """
    monkeypatch.delenv(gate.CANON_DIR_ENV, raising=False)


@pytest.fixture(autouse=True)
def no_port_is_listening(monkeypatch: pytest.MonkeyPatch) -> set[int]:
    """Start every test with every port free, whatever this machine is running.

    The gate refuses a port something listens on (issue #966), so a test that
    asked the real network would pass or fail with whichever other gate or
    dev server happened to be up. A test that needs a port taken adds it to
    the returned set.
    """
    listening: set[int] = set()
    monkeypatch.setattr(gate, "port_listening", lambda port: port in listening)
    return listening


def git(repository: Path, *arguments: str) -> str:
    """Run git in ``repository`` and return its stripped stdout."""
    return subprocess.run(
        ["git", "-C", str(repository), *arguments],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def make_repository_with_remote(tmp_path: Path) -> tuple[Path, Path]:
    """Build a working repository with one commit and a bare origin.

    Args:
        tmp_path: The temporary directory to build in.

    Returns:
        The working checkout and the bare remote.
    """
    remote = tmp_path / "origin.git"
    subprocess.run(
        ["git", "init", "--bare", "--initial-branch=main", str(remote)],
        capture_output=True,
        check=True,
    )
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    git(checkout, "init", "--initial-branch=main")
    git(checkout, "config", "user.email", "gate@example.com")
    git(checkout, "config", "user.name", "Gate Test")
    git(checkout, "remote", "add", "origin", str(remote))
    (checkout / "tracked.txt").write_text("first\n", encoding="utf-8")
    git(checkout, "add", "tracked.txt")
    git(checkout, "commit", "-m", "first")
    git(checkout, "push", "--quiet", "origin", "main")
    return checkout, remote


def note_on(repository: Path, commit_sha: str) -> str | None:
    """The gate note a repository holds for a commit, if any."""
    return gate.read_gate_record(repository, commit_sha)


def test_the_steps_run_cheapest_first_then_the_suites_twice() -> None:
    steps = gate.gate_steps(**STEP_CHOICES)
    assert [step.name for step in steps] == [
        "ruff",
        "ruff format",
        "pyright",
        "makemigrations",
        "build_guides",
        "pytest (postgres)",
        "pytest (Tarmar canon)",
        "jest (Tarmar canon)",
        "playwright (Tarmar canon)",
        "pytest (default canon)",
        "jest (default canon)",
        "playwright (default canon)",
    ]
    commands = {step.name: step.command for step in steps}
    assert commands["pytest (Tarmar canon)"] == ["uv", "run", "pytest", "-q"]
    assert commands["jest (Tarmar canon)"] == ["npx", "jest"]
    playwright = commands["playwright (Tarmar canon)"]
    assert "scripts/update_js_coverage_threshold.py" in playwright
    assert "--check" in playwright
    for name in ("pytest", "jest", "playwright"):
        assert commands[f"{name} (default canon)"] == commands[f"{name} (Tarmar canon)"]


def test_each_pass_names_the_canon_it_serves_in_its_steps_and_its_port() -> None:
    # Issue #10: the opening line called the Tarmar pass's port the default
    # canon's, while the steps on it carried no canon at all. Both now come
    # from the label each step of a pass carries.
    steps = gate.gate_steps(**STEP_CHOICES)
    browser_steps = [step for step in steps if gate.E2E_PORT_ENV in step.environment]
    assert [(step.name, step.environment) for step in browser_steps] == [
        ("playwright (Tarmar canon)", {"E2E_PORT": "8399"}),
        ("playwright (default canon)", {"E2E_PORT": "8398"}),
    ]
    assert gate.e2e_ports_header(steps) == (
        "e2e ports 8399 for the Tarmar canon, 8398 for the default canon"
    )
    for step in steps:
        if step.canon_label is not None:
            assert step.name.endswith(f" ({step.canon_label})")


def test_a_first_mode_on_the_default_canon_is_named_for_it_too() -> None:
    # Without TARMAR_CANON_DIR both modes serve the default canon (#921), and
    # the gate says so rather than calling the first one anything else.
    steps = gate.gate_steps(**{**STEP_CHOICES, "canon_name": gate.DEFAULT_CANON_NAME})
    assert gate.e2e_ports_header(steps) == (
        "e2e ports 8399 for the default canon, 8398 for the default canon"
    )
    assert [step.name for step in steps].count("playwright (default canon)") == 2


def test_a_browser_step_that_names_no_canon_is_refused() -> None:
    # The opening line says which canon each port serves; a port with no
    # canon would bring back "for the None" (issue #10).
    with pytest.raises(ValueError, match="names no canon"):
        gate.GateStep("playwright", ["true"], {gate.E2E_PORT_ENV: "8399"})


def test_a_run_with_no_browser_step_names_no_ports(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert gate.e2e_ports_header([passing_step()]) == ""
    checkout, _ = make_repository_with_remote(tmp_path)
    monkeypatch.setattr(gate, "gate_steps", steps_stub(passing_step()))

    status = gate.run_gate(
        repository_root=checkout, e2e_port="8399", push=False, deploy=False
    )

    assert status == 0
    commit_sha = gate.head_commit_sha(checkout)
    assert f"[gate] gating {commit_sha} with 1 steps\n" in capsys.readouterr().out


def test_only_the_suite_steps_of_the_second_mode_set_a_canon_directory() -> None:
    canon_by_step = {
        step.name: step.canon_dir for step in gate.gate_steps(**STEP_CHOICES)
    }
    default_canon_steps = {
        name for name, canon_dir in canon_by_step.items() if canon_dir is not None
    }
    assert default_canon_steps == {
        "pytest (default canon)",
        "jest (default canon)",
        "playwright (default canon)",
    }
    for name in default_canon_steps:
        assert canon_by_step[name] == gate.DEFAULT_CANON_DIR


def test_the_default_canon_path_is_absolute() -> None:
    assert gate.DEFAULT_CANON_DIR.is_absolute()


def test_each_mode_gets_its_own_browser_port_and_never_the_default() -> None:
    steps = {step.name: step for step in gate.gate_steps(**STEP_CHOICES)}
    assert steps["playwright (Tarmar canon)"].environment == {"E2E_PORT": "8399"}
    assert steps["playwright (default canon)"].environment == {"E2E_PORT": "8398"}
    assert gate.DEFAULT_E2E_PORT != "8000"  # 8000 is the dev server's
    assert gate.DEFAULT_CANON_E2E_PORT != gate.DEFAULT_E2E_PORT


@pytest.mark.parametrize(
    ("first_port", "second_port"),
    [("8399", "8399"), ("8390", "9390"), ("9390", "8390")],
)
def test_ports_that_collide_with_each_other_or_a_fake_ollama_are_refused(
    first_port: str, second_port: str
) -> None:
    with pytest.raises(gate.GateError, match="collide"):
        gate.gate_steps(
            e2e_port=first_port,
            default_canon_e2e_port=second_port,
            canon_name=gate.TARMAR_CANON_NAME,
            postgres_url=gate.DEFAULT_GATE_POSTGRES_URL,
        )


def test_the_migration_check_runs_with_debug_so_it_needs_no_production_env() -> None:
    steps = {step.name: step for step in gate.gate_steps(**STEP_CHOICES)}
    assert steps["makemigrations"].environment == {"DEBUG": "true"}


def test_the_note_names_the_commit_the_port_and_every_step() -> None:
    body = gate.gate_note_body(
        commit_sha="0123456789abcdef0123456789abcdef01234567",
        tree="89abcdef0123456789abcdef0123456789abcdef",
        recorded_at=datetime(2026, 9, 21, 17, 4, 5, tzinfo=UTC),
        host="quantumfoam",
        toolchain=STUB_TOOLCHAIN,
        worktree=gate.WORKTREE_FRESH,
        canon_name="tarmar",
        canon_dir=Path("/srv/canon"),
        canon_commit="fedcba9876543210fedcba9876543210fedcba98",
        e2e_port="8390",
        default_canon_e2e_port="8391",
        step_names=["ruff", "pytest"],
    )
    assert body.splitlines() == [
        "gate: pass",
        "commit: 0123456789abcdef0123456789abcdef01234567",
        "tree: 89abcdef0123456789abcdef0123456789abcdef",
        "recorded: 2026-09-21T17:04:05Z",
        "host: quantumfoam",
        f"toolchain: {STUB_TOOLCHAIN}",
        "worktree: fresh",
        "environment: allowlisted",
        "canon: tarmar",
        "canon-dir: /srv/canon",
        "canon-commit: fedcba9876543210fedcba9876543210fedcba98",
        "e2e-port: 8390",
        "default-canon-e2e-port: 8391",
        "steps: ruff, pytest",
    ]


def test_a_record_lands_on_the_remote_against_that_one_commit(tmp_path: Path) -> None:
    checkout, remote = make_repository_with_remote(tmp_path)
    commit_sha = gate.head_commit_sha(checkout)

    gate.record_passing_commit(checkout, commit_sha, "gate: pass\n")

    assert note_on(checkout, commit_sha) == "gate: pass"
    # The remote is what deploy.sh fetches from, so the record has to be there.
    assert git(remote, "rev-parse", "--verify", gate.GATE_NOTES_REF)
    reader = tmp_path / "reader"
    subprocess.run(
        ["git", "clone", "--quiet", str(remote), str(reader)],
        capture_output=True,
        check=True,
    )
    assert gate.fetch_gate_notes(reader) is True
    assert note_on(reader, commit_sha) == "gate: pass"


def test_a_record_does_not_follow_the_next_commit(tmp_path: Path) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    recorded = gate.head_commit_sha(checkout)
    gate.record_passing_commit(checkout, recorded, "gate: pass\n", push=False)

    (checkout / "tracked.txt").write_text("second\n", encoding="utf-8")
    git(checkout, "commit", "--all", "-m", "second")

    assert note_on(checkout, recorded) == "gate: pass"
    assert note_on(checkout, gate.head_commit_sha(checkout)) is None


def test_a_local_only_record_never_reaches_the_remote(tmp_path: Path) -> None:
    checkout, remote = make_repository_with_remote(tmp_path)
    commit_sha = gate.head_commit_sha(checkout)

    gate.record_passing_commit(checkout, commit_sha, "gate: pass\n", push=False)

    assert note_on(checkout, commit_sha) == "gate: pass"
    listed = subprocess.run(
        ["git", "-C", str(remote), "rev-parse", "--verify", gate.GATE_NOTES_REF],
        capture_output=True,
        text=True,
    )
    assert listed.returncode != 0


def test_a_push_rejected_by_another_run_keeps_both_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout, remote = make_repository_with_remote(tmp_path)
    (checkout / "tracked.txt").write_text("second\n", encoding="utf-8")
    git(checkout, "commit", "--all", "-m", "second")
    git(checkout, "push", "--quiet", "origin", "main")
    ours = gate.head_commit_sha(checkout)
    theirs = git(checkout, "rev-parse", "HEAD~1")

    # Another machine's gate run records the older commit and pushes it while
    # this run is between its own fetch and its own push.
    other = tmp_path / "other"
    subprocess.run(
        ["git", "clone", "--quiet", str(remote), str(other)],
        capture_output=True,
        check=True,
    )
    git(other, "config", "user.email", "other@example.com")
    git(other, "config", "user.name", "Other Gate")
    gate.write_gate_note(other, theirs, "gate: pass (theirs)")
    assert gate.push_gate_notes(other).returncode == 0

    real_fetch = gate.fetch_gate_notes
    fetches: list[int] = []

    def fetch_that_misses_the_first_time(
        repository: Path, remote_name: str = "origin"
    ) -> bool:
        """Stand in for a fetch that ran before the other machine pushed."""
        fetches.append(1)
        if len(fetches) == 1:
            return False
        return real_fetch(repository, remote_name)

    monkeypatch.setattr(gate, "fetch_gate_notes", fetch_that_misses_the_first_time)

    gate.record_passing_commit(checkout, ours, "gate: pass (ours)")

    assert len(fetches) == 2  # the first push was rejected and retried
    reader = tmp_path / "reader"
    subprocess.run(
        ["git", "clone", "--quiet", str(remote), str(reader)],
        capture_output=True,
        check=True,
    )
    gate.fetch_gate_notes(reader)
    assert note_on(reader, ours) == "gate: pass (ours)"
    assert note_on(reader, theirs) == "gate: pass (theirs)"


def test_a_push_that_keeps_failing_is_reported_as_unrecorded(tmp_path: Path) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    git(checkout, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    commit_sha = gate.head_commit_sha(checkout)

    with pytest.raises(gate.GateError) as failure:
        gate.record_passing_commit(checkout, commit_sha, "gate: pass\n")

    assert commit_sha in str(failure.value)
    assert "will not see it" in str(failure.value)


def passing_step(name: str = "stub") -> gate.GateStep:
    """A step that does nothing and succeeds."""
    return gate.GateStep(name, ["bash", "-c", "true"])


def steps_stub(*steps: gate.GateStep) -> Callable[..., list[gate.GateStep]]:
    """Stand in for gate.gate_steps: ``steps``, whatever ports or canon it is
    asked for."""
    return lambda **_choices: list(steps)


def test_a_dirty_tree_is_refused_before_a_single_step_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    (checkout / "tracked.txt").write_text("edited\n", encoding="utf-8")
    ran: list[str] = []

    def record_that_it_ran(step: gate.GateStep, **kwargs: object) -> gate.StepResult:
        """Stand in for run_step, noting any step the gate tries to run."""
        ran.append(step.name)
        return gate.StepResult(step=step, returncode=0, seconds=0.0)

    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(passing_step()),
    )
    monkeypatch.setattr(gate, "run_step", record_that_it_ran)

    status = gate.run_gate(
        repository_root=checkout, e2e_port="8399", push=False, deploy=False
    )

    assert status == 1
    assert ran == []
    assert "tracked.txt" in capsys.readouterr().out
    assert note_on(checkout, gate.head_commit_sha(checkout)) is None


def test_no_step_sees_a_variable_outside_the_allowlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A gate started by hand holds its steps to the list ship does.
    checkout, _ = make_repository_with_remote(tmp_path)
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k nothing")
    monkeypatch.setenv("DATABASE_URL", "postgres://elsewhere/db")
    monkeypatch.setenv("HOME", str(tmp_path))
    saw = tmp_path / "saw"
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(
            gate.GateStep(
                "reads its environment",
                [
                    "bash",
                    "-c",
                    f'echo "[${{PYTEST_ADDOPTS-}}][${{DATABASE_URL-}}][$HOME]" > {saw}',
                ],
            )
        ),
    )

    status = gate.run_gate(
        repository_root=checkout, e2e_port="8399", push=False, deploy=False
    )

    assert status == 0
    assert saw.read_text() == f"[][][{tmp_path}]\n"
    record = note_on(checkout, gate.head_commit_sha(checkout))
    assert record is not None
    fields = gate.parse_gate_record(record)
    assert fields[gate.RECORD_ENVIRONMENT] == gate.ENVIRONMENT_ALLOWLISTED


def test_an_untracked_file_is_refused_whatever_the_checkout_shows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    git(checkout, "config", "status.showUntrackedFiles", "no")
    (checkout / "untracked.txt").write_text("not committed\n", encoding="utf-8")
    monkeypatch.setattr(gate, "gate_steps", steps_stub(passing_step()))

    status = gate.run_gate(
        repository_root=checkout, e2e_port="8399", push=False, deploy=False
    )

    assert status == 1
    assert "untracked.txt" in capsys.readouterr().out
    assert note_on(checkout, gate.head_commit_sha(checkout)) is None


def test_every_step_passing_records_the_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    commit_sha = gate.head_commit_sha(checkout)
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(passing_step("one"), passing_step("two")),
    )

    status = gate.run_gate(
        repository_root=checkout, e2e_port="8399", push=False, deploy=False
    )

    assert status == 0
    record = note_on(checkout, commit_sha)
    assert record is not None
    fields = gate.parse_gate_record(record)
    assert fields["commit"] == commit_sha
    assert fields["tree"] == git(checkout, "rev-parse", "HEAD^{tree}")
    assert fields["toolchain"] == STUB_TOOLCHAIN
    # A repository's main checkout is never fresh.
    assert fields["worktree"] == gate.WORKTREE_USED
    assert fields["e2e-port"] == "8399"


FRESH_IGNORES = ".venv/\nnode_modules/\n.env\n*.log\n"


def make_linked_worktree(tmp_path: Path) -> Path:
    """A linked worktree, provisioned as ship leaves one: .venv and node_modules."""
    checkout, _ = make_repository_with_remote(tmp_path)
    (checkout / ".gitignore").write_text(FRESH_IGNORES, encoding="utf-8")
    git(checkout, "add", ".gitignore")
    git(checkout, "commit", "--quiet", "-m", "ignores")
    worktree = tmp_path / "linked"
    git(checkout, "worktree", "add", "--quiet", "--detach", str(worktree))
    for provisioned in (".venv", "node_modules"):
        (worktree / provisioned).mkdir()
        (worktree / provisioned / "installed").write_text("", encoding="utf-8")
    return worktree


def test_a_provisioned_linked_worktree_is_fresh(tmp_path: Path) -> None:
    worktree = make_linked_worktree(tmp_path)
    assert gate.worktree_freshness(worktree, {}) == (gate.WORKTREE_FRESH, [])


@pytest.mark.parametrize(
    ("broken", "said"),
    [
        ("dotenv", f"holds {gate.DOTENV_FILE_NAME}"),
        ("dotenv path", f"{gate.DOTENV_PATH_ENV} is set"),
        ("other ignored", "!! server.log"),
        ("main", "not a linked worktree"),
        ("untracked, hidden by the checkout's settings", "?? notes.txt"),
        ("ignored, with untracked files hidden", "!! server.log"),
    ],
)
def test_each_broken_condition_makes_the_worktree_used(
    tmp_path: Path, broken: str, said: str
) -> None:
    worktree = make_linked_worktree(tmp_path)
    environment: dict[str, str] = {}
    if broken == "dotenv":
        (worktree / gate.DOTENV_FILE_NAME).write_text("DEBUG=true\n", encoding="utf-8")
    elif broken == "dotenv path":
        environment[gate.DOTENV_PATH_ENV] = str(tmp_path / "elsewhere.env")
    elif broken == "other ignored":
        (worktree / "server.log").write_text("left over\n", encoding="utf-8")
    elif broken == "untracked, hidden by the checkout's settings":
        git(worktree, "config", "status.showUntrackedFiles", "no")
        (worktree / "notes.txt").write_text("not committed\n", encoding="utf-8")
    elif broken == "ignored, with untracked files hidden":
        git(worktree, "config", "status.showUntrackedFiles", "no")
        (worktree / "server.log").write_text("left over\n", encoding="utf-8")
    else:
        worktree = tmp_path / "checkout"
        for provisioned in (".venv", "node_modules"):
            (worktree / provisioned).mkdir()

    worktree_state, reasons = gate.worktree_freshness(worktree, environment)

    assert worktree_state == gate.WORKTREE_USED
    assert any(said in reason for reason in reasons), reasons


def test_installed_packages_are_part_of_freshness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worktree = make_linked_worktree(tmp_path)
    monkeypatch.setattr(
        gate,
        "installation_differences",
        lambda *_given: ["its virtual environment is not exactly what uv.lock names"],
    )
    assert gate.worktree_freshness(worktree, {}) == (
        gate.WORKTREE_USED,
        ["its virtual environment is not exactly what uv.lock names"],
    )


def locked_python_project(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """A project with no dependencies, synced from its lock by the real uv.

    Returns:
        The project, and the environment to check it in.
    """
    project = tmp_path / "project"
    project.mkdir()
    (project / "pyproject.toml").write_text(
        '[project]\nname = "probe"\nversion = "0"\n'
        'requires-python = ">=3.11"\ndependencies = []\n',
        encoding="utf-8",
    )
    environment = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]}
    for command in (
        ["uv", "lock", "--offline", "-q"],
        ["uv", "sync", "--locked", "--offline", "-q", "--python", sys.executable],
    ):
        subprocess.run(command, cwd=project, env=environment, check=True)
    return project, environment


def test_a_virtual_environment_holding_an_unlocked_package_is_not_fresh(
    tmp_path: Path,
) -> None:
    project, environment = locked_python_project(tmp_path)
    assert gate.python_installation_difference(project, environment) == ""
    # A package uv.lock does not name, as pip would leave one: pytest would
    # load it if it were a plugin.
    site_packages = subprocess.run(
        [
            str(project / ".venv" / "bin" / "python"),
            "-c",
            "import sysconfig; print(sysconfig.get_paths()['purelib'])",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    stray = Path(site_packages) / "stray-1.0.dist-info"
    stray.mkdir()
    (stray / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: stray\nVersion: 1.0\n", encoding="utf-8"
    )
    (stray / "RECORD").write_text("", encoding="utf-8")

    difference = gate.python_installation_difference(project, environment)

    assert "not exactly what uv.lock names" in difference
    # uv's own last word on it.
    assert "The environment is outdated" in difference
    assert [
        reason
        for reason in REAL_INSTALLATION_DIFFERENCES(project, environment)
        if "uv.lock" in reason
    ] == [difference]


def test_a_virtual_environment_uv_cannot_check_is_not_fresh(
    tmp_path: Path,
) -> None:
    project, _ = locked_python_project(tmp_path)

    difference = gate.python_installation_difference(
        project, {"PATH": str(tmp_path / "no-tools")}
    )

    assert difference == (
        "uv could not check its virtual environment: FileNotFoundError"
    )


# The platform the npm tests judge optional packages by, whatever runs them.
DARWIN_ARM64 = gate.NodePlatform("darwin", "arm64", "")
NODE_MANIFEST = {
    "name": "probe",
    "version": "1.0.0",
    "devDependencies": {"ms": "^2.1.0", "@scope/binding": "^1.0.0"},
}
# What npm ci installs on DARWIN_ARM64: ms, a binding and its darwin-arm64
# build. The linux-musl build is ruled out by its platform, the wasm build by
# its cpu, and the helper only the wasm build requires goes with it.
INSTALLED_NODE_PACKAGES = {
    "node_modules/ms": {"version": "2.1.3", "integrity": "sha512-a"},
    "node_modules/@scope/binding": {
        "version": "1.0.0",
        "optionalDependencies": {
            "@scope/binding-darwin-arm64": "1.0.0",
            "@scope/binding-linux-musl": "1.0.0",
            "@scope/binding-wasm": "1.0.0",
        },
    },
    "node_modules/@scope/binding-darwin-arm64": {
        "version": "1.0.0",
        "optional": True,
        "os": ["darwin"],
        "cpu": ["arm64"],
    },
}
LEFT_OUT_NODE_PACKAGES = {
    "node_modules/@scope/binding-linux-musl": {
        "version": "1.0.0",
        "optional": True,
        "os": ["linux"],
        "libc": ["musl"],
    },
    "node_modules/@scope/binding-wasm": {
        "version": "1.0.0",
        "optional": True,
        "cpu": ["wasm32"],
        "dependencies": {"helper": "^1.0.0"},
    },
    "node_modules/helper": {"version": "1.0.0", "optional": True},
}
NODE_LOCKFILE_HEADER = {"name": "probe", "version": "1.0.0", "lockfileVersion": 3}


def installed_node_packages(tmp_path: Path) -> Path:
    """A checkout whose node_modules is what npm ci leaves on DARWIN_ARM64."""
    checkout = tmp_path / "node-checkout"
    root_entry = {name: NODE_MANIFEST[name] for name in NODE_MANIFEST}
    locked = {"": root_entry, **INSTALLED_NODE_PACKAGES, **LEFT_OUT_NODE_PACKAGES}
    write_json(checkout / "package.json", NODE_MANIFEST)
    write_json(
        checkout / "package-lock.json", {**NODE_LOCKFILE_HEADER, "packages": locked}
    )
    write_json(
        checkout / "node_modules" / ".package-lock.json",
        {**NODE_LOCKFILE_HEADER, "packages": INSTALLED_NODE_PACKAGES},
    )
    folders = [checkout / name for name in INSTALLED_NODE_PACKAGES]
    for folder in folders:
        folder.mkdir(parents=True, exist_ok=True)
    # npm writes its record last.
    for folder in [*folders, *{folder.parent for folder in folders}]:
        os.utime(folder, ns=(1_000_000_000, 1_000_000_000))
    os.utime(
        checkout / "node_modules" / ".package-lock.json",
        ns=(2_000_000_000, 2_000_000_000),
    )
    return checkout


def write_json(path: Path, value: object) -> None:
    """Write ``value`` to ``path`` as JSON, making its folder."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def edit_json(path: Path, edit: Callable[[dict], object]) -> None:
    """Apply ``edit`` to the JSON object in ``path``, keeping its time."""
    times = path.stat()
    value = json.loads(path.read_text(encoding="utf-8"))
    edit(value)
    path.write_text(json.dumps(value), encoding="utf-8")
    os.utime(path, ns=(times.st_atime_ns, times.st_mtime_ns))


def test_node_modules_as_npm_ci_leaves_them_are_fresh(tmp_path: Path) -> None:
    checkout = installed_node_packages(tmp_path)
    assert gate.node_installation_difference(checkout, DARWIN_ARM64) == ""


@pytest.mark.parametrize(
    ("broken", "said"),
    [
        ("lock moved", "not what package-lock.json names: node_modules/ms"),
        (
            "this platform's optional build missing",
            "not what package-lock.json names: "
            "node_modules/@scope/binding-darwin-arm64",
        ),
        (
            "an optional package an installed one requires missing",
            "not what package-lock.json names: node_modules/helper",
        ),
        ("package added", "changed since npm recorded it: node_modules"),
        (
            "package removed",
            "changed since npm recorded it: node_modules, node_modules/ms",
        ),
        ("never installed", "holds no .package-lock.json"),
        ("manifest moved", "package-lock.json's root entry is not package.json's"),
        ("another lockfile", "installed from another package-lock.json"),
    ],
)
def test_node_modules_that_differ_from_the_lockfile_are_not_fresh(
    tmp_path: Path, broken: str, said: str
) -> None:
    checkout = installed_node_packages(tmp_path)
    lockfile = checkout / "package-lock.json"
    record = checkout / "node_modules" / ".package-lock.json"
    if broken == "lock moved":
        # A pull that moves a package to another version, in range or not.
        edit_json(
            lockfile,
            lambda locked: locked["packages"]["node_modules/ms"].update(
                version="2.1.4"
            ),
        )
    elif broken == "this platform's optional build missing":
        edit_json(
            record,
            lambda installed: installed["packages"].pop(
                "node_modules/@scope/binding-darwin-arm64"
            ),
        )
    elif broken == "an optional package an installed one requires missing":
        edit_json(
            lockfile,
            lambda locked: locked["packages"]["node_modules/ms"].update(
                dependencies={"helper": "^1.0.0"}
            ),
        )
        edit_json(
            record,
            lambda installed: installed["packages"]["node_modules/ms"].update(
                dependencies={"helper": "^1.0.0"}
            ),
        )
    elif broken == "package added":
        (checkout / "node_modules" / "intruder").mkdir()
    elif broken == "package removed":
        (checkout / "node_modules" / "ms").rmdir()
    elif broken == "never installed":
        record.unlink()
    elif broken == "manifest moved":
        edit_json(
            checkout / "package.json",
            lambda manifest: manifest["devDependencies"].update(ms="^2.2.0"),
        )
    else:
        edit_json(record, lambda installed: installed.update(lockfileVersion=2))

    difference = gate.node_installation_difference(checkout, DARWIN_ARM64)

    assert said in difference, difference


@pytest.mark.parametrize(
    "contents",
    [
        "not json {",
        "[]",
        '{"packages": []}',
        '{"packages": null}',
        '{"packages": {"node_modules/ms": "2.1.3"}}',
    ],
    ids=["not JSON", "a list", "packages a list", "packages null", "entry a string"],
)
@pytest.mark.parametrize(
    "which", ["package-lock.json", "node_modules/.package-lock.json"]
)
def test_lockfiles_of_another_shape_are_not_fresh(
    tmp_path: Path, contents: str, which: str
) -> None:
    checkout = installed_node_packages(tmp_path)
    (checkout / which).write_text(contents, encoding="utf-8")

    difference = gate.node_installation_difference(checkout, DARWIN_ARM64)

    assert difference.startswith("its npm lockfiles could not be read"), difference


def test_a_lockfile_that_cannot_be_opened_is_not_fresh(tmp_path: Path) -> None:
    checkout = installed_node_packages(tmp_path)
    lockfile = checkout / "package-lock.json"
    lockfile.chmod(0)
    try:
        difference = gate.node_installation_difference(checkout, DARWIN_ARM64)
    finally:
        lockfile.chmod(0o644)

    assert difference.startswith("its npm lockfiles could not be read"), difference
    assert "Permission denied" in difference


@pytest.mark.parametrize(
    ("rules", "value", "allowed"),
    [
        (None, "darwin", True),
        (["darwin"], "darwin", True),
        (["linux", "win32"], "darwin", False),
        (["!win32"], "darwin", True),
        (["!darwin"], "darwin", False),
        ("darwin", "darwin", True),
        (["any"], "darwin", True),
        ({"darwin": True}, "darwin", True),
    ],
)
def test_platform_fields_are_read_as_npm_reads_them(
    rules: object, value: str, allowed: bool
) -> None:
    assert gate.platform_allows(rules, value) is allowed


def test_this_machine_is_named_as_npm_names_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(gate.sys, "platform", "linux")
    monkeypatch.setattr(gate.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(gate.platform, "libc_ver", lambda: ("glibc", "2.39"))
    assert gate.this_node_platform() == gate.NodePlatform("linux", "x64", "glibc")


def test_freshness_is_read_before_the_first_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The suites leave ignored files behind; the record says what the
    # checkout was when they started.
    worktree = make_linked_worktree(tmp_path)
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(
            gate.GateStep("writes a log", ["bash", "-c", "echo ran > suite.log"])
        ),
    )

    status = gate.run_gate(
        repository_root=worktree, e2e_port="8399", push=False, deploy=False
    )

    assert status == 0
    assert (worktree / "suite.log").exists()
    record = note_on(worktree, gate.head_commit_sha(worktree))
    assert record is not None
    assert gate.parse_gate_record(record)["worktree"] == gate.WORKTREE_FRESH


def test_the_dotenv_names_are_the_ones_settings_reads() -> None:
    settings = (gate.REPOSITORY_ROOT / "tarmar_studio" / "settings.py").read_text()
    assert f'os.environ.get("{gate.DOTENV_PATH_ENV}")' in settings
    assert f'BASE_DIR / "{gate.DOTENV_FILE_NAME}"' in settings


# What the stand-in interpreters print for gate.PYTHON_IDENTITY_CODE.
STAND_IN_PYTHON = "3.14.0 /uv/python/cpython-3.14.0"


def stand_in_tools(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A PATH whose uv, node and psql print versions, and a checkout to read in.

    Returns:
        The checkout, the PATH directory, and the file each stand-in writes
        its arguments to (psql adds the libpq server variable it saw).
    """
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    saw = tmp_path / "saw"
    (bin_dir / "uv").write_text(
        f'#!/bin/bash\necho "uv $*" >> {saw}\n'
        'case "$*" in *pango*) echo 1.58.2;; '
        f'*"python find"*) echo {bin_dir}/python3;; '
        f"*) echo {STAND_IN_PYTHON};; esac\n",
        encoding="utf-8",
    )
    (bin_dir / "python3").write_text(
        f'#!/bin/bash\necho "python3 $*" >> {saw}\necho {STAND_IN_PYTHON}\n',
        encoding="utf-8",
    )
    (bin_dir / "node").write_text("#!/bin/bash\necho v26.0.0\n", encoding="utf-8")
    (bin_dir / "psql").write_text(
        f'#!/bin/bash\necho "psql $* PGHOST=$PGHOST" >> {saw}\necho 16.9\n',
        encoding="utf-8",
    )
    for tool in bin_dir.iterdir():
        tool.chmod(0o755)
    return checkout, bin_dir, saw


def test_the_toolchain_names_each_version_in_order(tmp_path: Path) -> None:
    checkout, bin_dir, saw = stand_in_tools(tmp_path)

    toolchain = REAL_READ_TOOLCHAIN(
        repository_root=checkout,
        environment={"PATH": f"{bin_dir}:/usr/bin:/bin", "PGHOST": "elsewhere"},
        postgres_url="postgres://%2Ftmp/gate_8399",
    )

    assert toolchain == STUB_TOOLCHAIN
    uv_run = f"uv run --no-sync --project {checkout} python -c"
    # Python as a fresh uv sync picks it and as the suites run it, pango
    # through that interpreter; the server's own database, with libpq's own
    # choice of server left out.
    assert saw.read_text().splitlines() == [
        f"uv python find --system --project {checkout}",
        f"python3 -c {gate.PYTHON_IDENTITY_CODE}",
        f"{uv_run} {gate.PYTHON_IDENTITY_CODE}",
        f"psql postgres://%2Ftmp/{gate.POSTGRES_MAINTENANCE_DATABASE} -XAtqc "
        f"{gate.POSTGRES_VERSION_QUERY} PGHOST=",
        f"{uv_run} {gate.PANGO_VERSION_CODE}",
    ]


def test_a_python_other_than_the_one_uv_would_pick_is_unknown(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The same version, made from another installation: a different
    # interpreter all the same.
    checkout, bin_dir, _ = stand_in_tools(tmp_path)
    (bin_dir / "python3").write_text(
        "#!/bin/bash\necho 3.14.0 /opt/homebrew/python\n", encoding="utf-8"
    )

    toolchain = REAL_READ_TOOLCHAIN(
        repository_root=checkout,
        environment={"PATH": f"{bin_dir}:/usr/bin:/bin"},
        postgres_url=gate.DEFAULT_GATE_POSTGRES_URL,
    )

    assert toolchain.startswith(f"python {gate.TOOLCHAIN_UNKNOWN}, node v26.0.0")
    assert "uv sync would pick 3.14.0 /opt/homebrew/python" in (capsys.readouterr().out)


def test_a_version_that_cannot_be_read_is_unknown(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout, bin_dir, _ = stand_in_tools(tmp_path)
    (bin_dir / "node").unlink()
    (bin_dir / "uv").unlink()
    postgres_url = "postgres://gate:secret@localhost/postgres"
    (bin_dir / "psql").write_text(
        f'#!/bin/bash\necho "could not reach {postgres_url}" >&2\nexit 2\n',
        encoding="utf-8",
    )

    toolchain = REAL_READ_TOOLCHAIN(
        repository_root=checkout,
        environment={"PATH": f"{bin_dir}:/usr/bin:/bin"},
        postgres_url=postgres_url,
    )

    unknown = gate.TOOLCHAIN_UNKNOWN
    assert toolchain == (
        f"python {unknown}, node {unknown}, postgres {unknown}, pango {unknown}"
    )
    # Each warning names its part, never the command, which holds the URL.
    said = capsys.readouterr().out
    for label in ("python", "node", "postgres", "pango"):
        assert f"toolchain: {label}'s version could not be read" in said
    assert "secret" not in said


def test_the_first_failing_step_stops_the_run_and_records_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(
            gate.GateStep("failing", ["bash", "-c", "exit 3"]),
            gate.GateStep("later", ["bash", "-c", "touch ran-later"]),
        ),
    )

    status = gate.run_gate(
        repository_root=checkout, e2e_port="8399", push=False, deploy=False
    )

    assert status == 3
    assert not (checkout / "ran-later").exists()
    assert note_on(checkout, gate.head_commit_sha(checkout)) is None


def test_the_gate_imports_as_part_of_the_repository() -> None:
    # A spec imports it as scripts.gate, with only the repository root on the
    # path (e2e/export-pdf-limit.spec.js); its own imports must not need more.
    imported = subprocess.run(
        [sys.executable, "-c", "import scripts.gate"],
        cwd=gate.REPOSITORY_ROOT,
        env={name: value for name, value in os.environ.items() if name != "PYTHONPATH"},
        capture_output=True,
        text=True,
    )

    assert imported.returncode == 0, imported.stderr


def test_a_step_a_signal_ended_fails_the_gate_with_the_shell_s_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(gate.GateStep("killed", ["bash", "-c", "kill -KILL $$"])),
    )

    status = gate.run_gate(
        repository_root=checkout, e2e_port="8399", push=False, deploy=False
    )

    # 128 + SIGKILL, as a shell reports it; not the -9 subprocess gives, which
    # sys.exit would have turned into 247 (issue #287).
    assert status == 128 + signal.SIGKILL
    # The report gives the same number the gate exits with.
    assert "[gate] killed failed (exit 137) after " in capsys.readouterr().out
    assert note_on(checkout, gate.head_commit_sha(checkout)) is None


def test_a_failing_step_s_report_repeats_the_end_of_its_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Issue #36: the report names what failed, not only the exit code.

    The stub fails as makemigrations did on an unknown canon block: more
    output than the report keeps, and the refusal itself last, on stderr.
    """
    checkout, _ = make_repository_with_remote(tmp_path)
    commit_sha = gate.head_commit_sha(checkout)
    early_lines = gate.FAILED_STEP_TAIL_LINES
    refusal = "magic-rules.json: shieldwall is not a field this file takes"
    script = (
        f'for number in $(seq 1 {early_lines}); do echo "progress $number"; done; '
        f'echo "{refusal}" >&2; exit 1'
    )
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(gate.GateStep("makemigrations", ["bash", "-c", script])),
    )

    status = gate.run_gate(
        repository_root=checkout, e2e_port="8399", push=False, deploy=False
    )

    assert status == 1
    printed = capsys.readouterr().out
    # The whole output still goes to the log as the step runs ...
    assert "progress 1\n" in printed
    # ... and the report after the exit code repeats its end: the refusal and
    # the lines before it, as many as the report keeps, and no more.
    assert "[gate] makemigrations failed (exit 1) after " in printed
    summary_end = f"; nothing recorded for {commit_sha}. The end of its output:\n"
    assert summary_end in printed
    report = printed.split(summary_end, 1)[1].splitlines()
    assert report == [
        *(f"  progress {number}" for number in range(2, early_lines + 1)),
        f"  {refusal}",
    ]
    assert note_on(checkout, commit_sha) is None


def test_a_failing_step_that_printed_nothing_says_so(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(gate.GateStep("silent", ["bash", "-c", "exit 2"])),
    )

    status = gate.run_gate(
        repository_root=checkout, e2e_port="8399", push=False, deploy=False
    )

    assert status == 2
    assert capsys.readouterr().out.rstrip().endswith("; it printed nothing")


def test_a_python_step_s_output_arrives_in_the_order_it_was_written(
    tmp_path: Path,
) -> None:
    # Through a pipe Python block-buffers stdout but not stderr, so without
    # the gate's PYTHONUNBUFFERED the stderr line would come out first.
    environment = {
        name: value for name, value in os.environ.items() if name != "PYTHONUNBUFFERED"
    }
    script = "import sys; print('first'); print('second', file=sys.stderr)"
    step = gate.GateStep("python", [sys.executable, "-c", script])

    result = gate.run_step(step, repository_root=tmp_path, environment=environment)

    assert result.output_tail == ("first", "second")


def test_an_interrupted_step_s_remaining_output_is_still_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Ctrl-C reaches the step too; what it prints while it stops must still be
    # read and shown, not left in a pipe nobody reads.
    echoed: list[str] = []

    def interrupted_at_the_first_line(line: str, **kwargs: object) -> None:
        """Stand in for print; Ctrl-C arrives as the first line is shown."""
        echoed.append(line)
        if len(echoed) == 1:
            raise KeyboardInterrupt

    monkeypatch.setattr(gate, "print", interrupted_at_the_first_line, raising=False)
    step = gate.GateStep(
        "interrupted", ["bash", "-c", "echo running; echo stopping; echo stopped"]
    )

    with pytest.raises(KeyboardInterrupt):
        gate.run_step(step, repository_root=tmp_path, environment=dict(os.environ))

    assert echoed == ["running", "stopping", "stopped"]


def stop_leftover(pid: int) -> None:
    """Stop a process a gate step left running, failing if it had already ended.

    Each leftover below runs for a fixed time and then ends on its own, so a
    gate that waited it out comes back late rather than never, and finds no
    process here to stop: the test fails without timing anything.
    """
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pytest.fail(f"process {pid} had already ended: the gate waited it out")


def test_a_background_process_holding_the_output_does_not_hold_the_gate(
    tmp_path: Path,
) -> None:
    # The step exits, but a process it left running shares its output and
    # would keep the pipe open for thirty seconds.
    step = gate.GateStep(
        "leaves a sleeper",
        ["bash", "-c", "echo started; sleep 30 & echo $!; exit 0"],
    )

    result = gate.run_step(step, repository_root=tmp_path, environment=dict(os.environ))

    started_line, sleeper = result.output_tail
    stop_leftover(int(sleeper))
    assert started_line == "started"
    assert result.passed


def test_a_background_process_that_keeps_printing_is_cut_off_at_the_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A leftover that prints more often than the grace never lets the pipe go
    # quiet; the cap, counted from the step's exit, stops the reading anyway.
    # The loop prints for a minute at least, twice the cap the gate ships
    # with, and then ends, so a gate with no cap comes back after it.
    monkeypatch.setattr(gate, "STRAY_OUTPUT_CAP_SECONDS", 1.0)
    pid_file = tmp_path / "leftover.pid"
    script = (
        "echo started; (for tick in $(seq 300); do echo tick; sleep 0.2; done) & "
        f"echo $! > {pid_file}; exit 0"
    )
    step = gate.GateStep("leaves a chatty loop", ["bash", "-c", script])

    result = gate.run_step(step, repository_root=tmp_path, environment=dict(os.environ))

    stop_leftover(int(pid_file.read_text(encoding="utf-8")))
    assert result.passed
    assert result.output_tail[0] == "started"
    assert "tick" in result.output_tail


def test_a_tree_changed_by_the_suites_is_not_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    commit_sha = gate.head_commit_sha(checkout)
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(
            gate.GateStep(
                "rewrites the tree", ["bash", "-c", "echo edited > tracked.txt"]
            )
        ),
    )

    status = gate.run_gate(
        repository_root=checkout, e2e_port="8399", push=False, deploy=False
    )

    assert status == 1
    assert "tracked.txt" in capsys.readouterr().out
    assert note_on(checkout, commit_sha) is None


def test_a_commit_made_while_the_suites_ran_is_not_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    started_at = gate.head_commit_sha(checkout)
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(
            gate.GateStep(
                "commits underneath",
                [
                    "bash",
                    "-c",
                    "echo second > tracked.txt && git commit --all -m second",
                ],
            )
        ),
    )

    status = gate.run_gate(
        repository_root=checkout, e2e_port="8399", push=False, deploy=False
    )

    assert status == 1
    assert "HEAD moved" in capsys.readouterr().out
    assert note_on(checkout, started_at) is None
    assert note_on(checkout, gate.head_commit_sha(checkout)) is None


def test_check_reports_a_missing_record_and_then_a_present_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    commit_sha = gate.head_commit_sha(checkout)

    missing = gate.check_gate_record(
        repository_root=checkout, commit="HEAD", fetch=False
    )
    assert missing == 1
    assert commit_sha in capsys.readouterr().out

    gate.record_passing_commit(
        checkout, commit_sha, "gate: pass\ncanon: tarmar\n", push=False
    )
    present = gate.check_gate_record(
        repository_root=checkout, commit="HEAD", fetch=False
    )
    assert present == 0
    assert "gate: pass" in capsys.readouterr().out


def test_check_refuses_a_record_whose_first_mode_ran_the_default_canon(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Issue #921: without TARMAR_CANON_DIR both modes run the default canon,
    # and production serves the Tarmar one.
    checkout, _ = make_repository_with_remote(tmp_path)
    commit_sha = gate.head_commit_sha(checkout)
    for body in ("gate: pass\ncanon: default\n", "gate: pass\n"):
        gate.record_passing_commit(checkout, commit_sha, body, push=False)
        status = gate.check_gate_record(
            repository_root=checkout, commit="HEAD", fetch=False
        )
        assert status == 1
        output = capsys.readouterr().out
        assert "not the Tarmar canon" in output
        assert gate.CANON_DIR_ENV in output


def make_canon_checkout(tmp_path: Path) -> Path:
    """A canon that is a git checkout of its own, as smarks/tarmar-canon is."""
    canon_dir = tmp_path / "tarmar-canon"
    canon_dir.mkdir()
    git(canon_dir, "init", "--quiet", "--initial-branch=main")
    git(canon_dir, "config", "user.email", "canon@example.com")
    git(canon_dir, "config", "user.name", "Canon Test")
    (canon_dir / "canon.json").write_text('{"name": "tarmar"}\n', encoding="utf-8")
    git(canon_dir, "add", "canon.json")
    git(canon_dir, "commit", "--quiet", "-m", "canon")
    return canon_dir


def test_the_note_records_the_external_canons_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    canon_dir = make_canon_checkout(tmp_path)
    monkeypatch.setenv(gate.CANON_DIR_ENV, str(canon_dir))
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(passing_step()),
    )

    status = gate.run_gate(
        repository_root=checkout, e2e_port="8399", push=False, deploy=False
    )

    assert status == 0
    record = note_on(checkout, gate.head_commit_sha(checkout))
    assert record is not None
    fields = gate.parse_gate_record(record)
    assert fields["canon"] == "tarmar"
    assert fields["canon-commit"] == git(canon_dir, "rev-parse", "HEAD")


def test_a_canon_checkout_with_changes_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    canon_dir = make_canon_checkout(tmp_path)
    (canon_dir / "the-world.md").write_text("# Unsaved\n", encoding="utf-8")
    monkeypatch.setenv(gate.CANON_DIR_ENV, str(canon_dir))
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(passing_step()),
    )

    status = gate.run_gate(
        repository_root=checkout, e2e_port="8399", push=False, deploy=False
    )

    assert status == 1
    assert "canon checkout" in capsys.readouterr().out
    assert note_on(checkout, gate.head_commit_sha(checkout)) is None


def test_the_command_line_defaults_to_running_and_pushing() -> None:
    default = gate.parse_arguments([])
    assert default.check is None
    assert default.no_push is False
    # No fixed default: a free port is picked (issue #966). This asserted
    # DEFAULT_E2E_PORT, the fixed port two sessions' gates collided on.
    assert default.e2e_port is None

    checking = gate.parse_arguments(["--check"])
    assert checking.check == "HEAD"
    assert gate.parse_arguments(["--check", "abc123"]).check == "abc123"
    assert gate.parse_arguments(["--no-push"]).no_push is True
    assert gate.parse_arguments(["--e2e-port", "8123"]).e2e_port == "8123"
    assert default.default_canon_e2e_port is None
    assert (
        gate.parse_arguments(
            ["--default-canon-e2e-port", "8124"]
        ).default_canon_e2e_port
        == "8124"
    )


def test_there_is_no_flag_that_skips_the_default_canon_run() -> None:
    option_names = set(vars(gate.parse_arguments([])))
    # --no-deploy skips starting the Deploy workflow, never a step.
    assert option_names == {
        "check",
        "no_push",
        "no_deploy",
        "e2e_port",
        "default_canon_e2e_port",
    }


def test_the_steps_run_with_the_environment_the_run_wrapper_builds() -> None:
    environment = gate.build_step_environment()
    assert environment["PATH"]
    assert gate.build_step_environment(debug=True)["DEBUG"] == "true"


def test_the_caller_s_canon_passes_through_and_the_default_canon_overrides_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    external_canon = make_canon_directory(tmp_path)
    monkeypatch.setenv(gate.CANON_DIR_ENV, str(external_canon))
    first_mode = gate.build_step_environment()
    second_mode = gate.build_step_environment(canon_dir=gate.DEFAULT_CANON_DIR)

    # An external canon can be gated: the first mode sees it unchanged.
    assert first_mode[gate.CANON_DIR_ENV] == str(external_canon)
    assert second_mode[gate.CANON_DIR_ENV] == str(gate.DEFAULT_CANON_DIR)
    assert Path(second_mode[gate.CANON_DIR_ENV]).is_absolute()
    # Same base environment otherwise: the wrapper's PATH work reaches both.
    assert second_mode["PATH"] == first_mode["PATH"]


def test_the_variable_is_absent_from_the_first_mode_when_the_caller_set_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert gate.CANON_DIR_ENV not in gate.build_step_environment()
    second_mode = gate.build_step_environment(canon_dir=gate.DEFAULT_CANON_DIR)
    assert second_mode[gate.CANON_DIR_ENV] == str(gate.DEFAULT_CANON_DIR)


def make_canon_directory(tmp_path: Path) -> Path:
    """A stand-in canon directory outside the checkout, so the tree stays clean."""
    canon_dir = tmp_path / "canon"
    canon_dir.mkdir()
    return canon_dir


def test_each_step_runs_with_its_own_modes_canon_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    canon_dir = make_canon_directory(tmp_path)
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(
            passing_step("own canon"),
            gate.GateStep("default canon", ["bash", "-c", "true"], canon_dir=canon_dir),
        ),
    )
    seen: dict[str, str | None] = {}

    def capture_environment(
        step: gate.GateStep, *, repository_root: Path, environment: dict[str, str]
    ) -> gate.StepResult:
        """Stand in for run_step, noting the canon variable each step receives."""
        seen[step.name] = environment.get(gate.CANON_DIR_ENV)
        return gate.StepResult(step=step, returncode=0, seconds=0.0)

    monkeypatch.setattr(gate, "run_step", capture_environment)

    status = gate.run_gate(
        repository_root=checkout, e2e_port="8399", push=False, deploy=False
    )

    assert status == 0
    assert seen == {"own canon": None, "default canon": str(canon_dir)}


def test_a_failing_default_canon_step_records_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    canon_dir = make_canon_directory(tmp_path)
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(
            passing_step("pytest"),
            gate.GateStep(
                "pytest (default canon)", ["bash", "-c", "exit 5"], canon_dir=canon_dir
            ),
        ),
    )

    status = gate.run_gate(
        repository_root=checkout, e2e_port="8399", push=False, deploy=False
    )

    assert status == 5
    assert note_on(checkout, gate.head_commit_sha(checkout)) is None


def test_the_note_lists_both_modes_and_both_ports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    canon_dir = make_canon_directory(tmp_path)
    external_canon = tmp_path / "external-canon"
    external_canon.mkdir()
    monkeypatch.setenv(gate.CANON_DIR_ENV, str(external_canon))
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(
            passing_step("pytest"),
            gate.GateStep(
                "pytest (default canon)", ["bash", "-c", "true"], canon_dir=canon_dir
            ),
        ),
    )

    status = gate.run_gate(
        repository_root=checkout,
        e2e_port="8399",
        default_canon_e2e_port="8398",
        push=False,
        deploy=False,
    )

    assert status == 0
    record = note_on(checkout, gate.head_commit_sha(checkout))
    assert record is not None
    assert "default-canon-e2e-port: 8398" in record
    assert "canon: tarmar" in record
    assert f"canon-dir: {external_canon}" in record
    assert "steps: pytest, pytest (default canon)" in record


def test_a_missing_default_canon_is_refused_before_any_step_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    absent = tmp_path / "no-such-canon"
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(
            gate.GateStep("touches", ["bash", "-c", "touch ran"]),
            gate.GateStep("default canon", ["bash", "-c", "true"], canon_dir=absent),
        ),
    )

    status = gate.run_gate(
        repository_root=checkout, e2e_port="8399", push=False, deploy=False
    )

    assert status == 1
    assert str(absent) in capsys.readouterr().out
    assert not (checkout / "ran").exists()
    assert note_on(checkout, gate.head_commit_sha(checkout)) is None


def test_colliding_ports_are_refused_before_any_step_runs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)

    status = gate.run_gate(
        repository_root=checkout,
        e2e_port="8399",
        default_canon_e2e_port="8399",
        push=False,
        deploy=False,
    )

    assert status == 1
    output = capsys.readouterr().out
    assert "refusing to run" in output
    assert "collide" in output
    assert note_on(checkout, gate.head_commit_sha(checkout)) is None


def test_a_checkout_records_its_own_canon_not_the_gate_script_s(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    in_tree_canon = checkout / "reference" / "content" / "dm-rules"
    in_tree_canon.mkdir(parents=True)
    (in_tree_canon / "index.md").write_text("# Canon\n", encoding="utf-8")
    git(checkout, "add", "reference/content/dm-rules/index.md")
    git(checkout, "commit", "-m", "add a canon")
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(passing_step()),
    )

    status = gate.run_gate(
        repository_root=checkout, e2e_port="8399", push=False, deploy=False
    )

    assert status == 0
    record = note_on(checkout, gate.head_commit_sha(checkout))
    assert record is not None
    assert "canon: tarmar" in record
    assert f"canon-dir: {in_tree_canon}" in record
    # Inside this checkout, the canon has no commit of its own.
    assert "canon-commit: none" in record


# Issue #966: two sessions' gates collided on the fixed ports 8390/8391, and
# Playwright's reuseExistingServer had one pass test the other worktree's code.


def candidate(checkout: Path, step: int) -> int:
    """The port ``step`` places after where ``checkout``'s search starts."""
    base = int(gate.DEFAULT_E2E_PORT)
    start = gate.first_e2e_port_for(checkout) - base
    return base + (start + step) % gate.E2E_PORT_SPAN


def test_free_ports_are_picked_past_any_port_or_fake_ollama_port_in_use(
    tmp_path: Path, no_port_is_listening: set[int]
) -> None:
    # The first candidate's app port is taken, the second's fake Ollama.
    no_port_is_listening.update(
        {candidate(tmp_path, 0), candidate(tmp_path, 1) + gate.FAKE_OLLAMA_PORT_OFFSET}
    )

    first, second = gate.choose_e2e_ports(
        tmp_path, e2e_port=None, default_canon_e2e_port=None
    )

    assert (int(first), int(second)) == (candidate(tmp_path, 2), candidate(tmp_path, 3))
    gate.gate_steps(  # no collision
        e2e_port=first,
        default_canon_e2e_port=second,
        canon_name=gate.TARMAR_CANON_NAME,
        postgres_url=gate.DEFAULT_GATE_POSTGRES_URL,
    )


def test_the_search_starts_where_the_checkout_says_and_stays_in_the_span(
    tmp_path: Path,
) -> None:
    one = gate.first_e2e_port_for(tmp_path / "one")
    assert one == gate.first_e2e_port_for(tmp_path / "one")
    base = int(gate.DEFAULT_E2E_PORT)
    starts = {gate.first_e2e_port_for(tmp_path / str(number)) for number in range(20)}
    assert all(base <= start < base + gate.E2E_PORT_SPAN for start in starts)
    assert len(starts) > 1  # different checkouts, different starting points


def test_a_named_port_is_kept_and_the_other_avoids_its_claims(
    tmp_path: Path,
) -> None:
    named = candidate(tmp_path, 0)

    first, second = gate.choose_e2e_ports(
        tmp_path, e2e_port=str(named), default_canon_e2e_port=None
    )

    assert first == str(named)
    assert second == str(candidate(tmp_path, 1))


def test_no_free_port_in_the_span_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gate, "port_listening", lambda port: True)

    with pytest.raises(gate.GateError, match="no free e2e port"):
        gate.choose_e2e_ports(tmp_path, e2e_port=None, default_canon_e2e_port=None)


@pytest.mark.parametrize("taken_offset", [0, gate.FAKE_OLLAMA_PORT_OFFSET])
def test_a_named_port_in_use_is_refused_before_any_step_runs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    no_port_is_listening: set[int],
    taken_offset: int,
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    no_port_is_listening.add(8398 + taken_offset)
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(gate.GateStep("touches", ["bash", "-c", "touch ran"])),
    )

    status = gate.run_gate(
        repository_root=checkout,
        e2e_port="8399",
        default_canon_e2e_port="8398",
        push=False,
        deploy=False,
    )

    assert status == 1
    output = capsys.readouterr().out
    assert "refusing to run" in output
    assert f"port {8398 + taken_offset} is already listening" in output
    assert not (checkout / "ran").exists()
    assert note_on(checkout, gate.head_commit_sha(checkout)) is None


def test_a_port_taken_before_its_browser_step_records_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    no_port_is_listening: set[int],
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)

    def run_and_take(
        step: gate.GateStep, *, repository_root: Path, environment: dict[str, str]
    ) -> gate.StepResult:
        """Stand in for run_step; the first step leaves 8399 taken."""
        no_port_is_listening.add(8399)
        return gate.StepResult(step=step, returncode=0, seconds=0.0)

    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(
            passing_step("pytest"),
            gate.GateStep(
                "playwright (Tarmar canon)",
                ["bash", "-c", "true"],
                {"E2E_PORT": "8399"},
                canon_label="Tarmar canon",
            ),
        ),
    )
    monkeypatch.setattr(gate, "run_step", run_and_take)

    status = gate.run_gate(
        repository_root=checkout, e2e_port="8399", push=False, deploy=False
    )

    assert status == 1
    assert (
        "playwright (Tarmar canon): port 8399 is already listening"
        in capsys.readouterr().out
    )
    assert note_on(checkout, gate.head_commit_sha(checkout)) is None


def test_the_note_records_the_ports_the_gate_picked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    expected = gate.choose_e2e_ports(
        checkout, e2e_port=None, default_canon_e2e_port=None
    )
    choices_given: list[tuple[str, str, str, str]] = []

    def steps_for(
        *,
        e2e_port: str,
        default_canon_e2e_port: str,
        canon_name: str,
        postgres_url: str,
    ) -> list[gate.GateStep]:
        """Stand in for gate_steps, noting the ports, canon and Postgres the
        gate chose."""
        choices_given.append(
            (e2e_port, default_canon_e2e_port, canon_name, postgres_url)
        )
        return [passing_step()]

    monkeypatch.setattr(gate, "gate_steps", steps_for)
    monkeypatch.delenv(gate.GATE_POSTGRES_URL_ENV, raising=False)

    status = gate.run_gate(repository_root=checkout, push=False, deploy=False)

    assert status == 0
    [(first_port, second_port, canon_name, postgres_url)] = choices_given
    assert (first_port, second_port) == expected
    assert postgres_url == gate.DEFAULT_GATE_POSTGRES_URL
    record = note_on(checkout, gate.head_commit_sha(checkout))
    assert record is not None
    assert f"e2e-port: {expected[0]}" in record.splitlines()
    assert f"default-canon-e2e-port: {expected[1]}" in record.splitlines()
    # The first mode's steps are named for the canon the note records (#10).
    assert f"canon: {canon_name}" in record.splitlines()


def test_the_postgres_step_runs_the_marked_tests_alone_on_the_postgres_named(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Issue #436: the tests only Postgres can run, which every other pytest
    # run leaves out, on this machine's Postgres; serial and without coverage,
    # so the step is those few tests and not a second run of the suite (#404).
    socket_url = "postgres://%2Fopt%2Fhomebrew%2Fvar/postgres"
    step = postgres_step(socket_url)
    # --isolated: the prod group never lands in the .venv the suites run
    # from (#436 review); --locked, as CI syncs.
    assert step.command[:6] == [
        "uv",
        "run",
        "--isolated",
        "--locked",
        "--group",
        "prod",
    ]
    marker_at = step.command.index("-m") + 1
    assert step.command[marker_at] == gate.POSTGRES_MARKER
    assert {"-n0", "--no-cov"} <= set(step.command)
    assert step.environment == {
        "DATABASE_URL": "postgres://%2Fopt%2Fhomebrew%2Fvar/gate_8399"
    }
    assert step.canon_dir is None


def postgres_step(postgres_url: str, **choices: str) -> gate.GateStep:
    """The gate's Postgres step for a Postgres URL and any other choices."""
    (step,) = [
        step
        for step in gate.gate_steps(
            **{**STEP_CHOICES, **choices, "postgres_url": postgres_url}
        )
        if step.name == gate.POSTGRES_STEP_NAME
    ]
    return step


def test_two_gates_at_once_name_two_databases() -> None:
    # Gates may run at once; their browser ports differ, and so do these
    # (#436 review: both made and dropped test_postgres).
    first = postgres_step(gate.DEFAULT_GATE_POSTGRES_URL)
    second = postgres_step(
        gate.DEFAULT_GATE_POSTGRES_URL, e2e_port="8402", default_canon_e2e_port="8403"
    )
    assert first.environment["DATABASE_URL"] != second.environment["DATABASE_URL"]
    assert second.environment["DATABASE_URL"].endswith(
        f"/{gate.GATE_DATABASE_PREFIX}8402"
    )


def test_the_postgres_step_runs_without_libpq_s_own_choice_of_server() -> None:
    # PGHOSTADDR sent a /tmp socket URL to TCP (#436 review).
    step = postgres_step(gate.DEFAULT_GATE_POSTGRES_URL)
    assert set(step.unset) == {"PGHOST", "PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE"}
    inherited = {name: "elsewhere" for name in step.unset} | {"KEPT": "yes"}
    environment = gate.step_environment(step, inherited)
    assert not set(step.unset) & set(environment)
    assert environment["KEPT"] == "yes"
    assert environment["DATABASE_URL"] == step.environment["DATABASE_URL"]


def stand_in_pg_isready(tmp_path: Path, body: str) -> str:
    """A pg_isready that runs ``body`` and nothing else."""
    script = tmp_path / "pg_isready"
    script.write_text(f"#!/bin/bash\n{body}\n", encoding="utf-8")
    script.chmod(0o755)
    return str(script)


def test_a_postgres_that_answers_lets_the_gate_run(tmp_path: Path) -> None:
    answers = stand_in_pg_isready(tmp_path, "exit 0")
    step = postgres_step(gate.DEFAULT_GATE_POSTGRES_URL)
    assert gate.postgres_refusal(step, pg_isready=answers) == ""


def test_no_postgres_stops_the_gate_and_says_how_to_start_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Asked without the variables that would send it elsewhere.
    monkeypatch.setenv("PGHOSTADDR", "203.0.113.9")
    silent = stand_in_pg_isready(
        tmp_path,
        '[ -z "${PGHOSTADDR:-}" ] || exit 9\necho "$1:5432 - no response"; exit 2',
    )
    refusal = gate.postgres_refusal(
        postgres_step(gate.DEFAULT_GATE_POSTGRES_URL), pg_isready=silent
    )
    assert "--host=/tmp:5432 - no response" in refusal
    assert gate.START_POSTGRES_HINT in refusal


def test_no_pg_isready_is_a_refusal_too(tmp_path: Path) -> None:
    refusal = gate.postgres_refusal(
        postgres_step(gate.DEFAULT_GATE_POSTGRES_URL),
        pg_isready=str(tmp_path / "missing"),
    )
    assert "is not installed" in refusal


def test_the_gate_asks_for_postgres_before_its_first_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    stand_ins = tmp_path / "bin"
    stand_ins.mkdir()
    stand_in_pg_isready(stand_ins, "exit 2")
    monkeypatch.setenv("PATH", f"{stand_ins}:{os.environ['PATH']}")
    ran: list[str] = []
    first = gate.GateStep("first", ["bash", "-c", "true"])
    monkeypatch.setattr(gate, "run_step", lambda step, **_: ran.append(step.name))
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(first, postgres_step(gate.DEFAULT_GATE_POSTGRES_URL)),
    )

    assert gate.run_gate(repository_root=checkout, push=False, deploy=False) == 1
    assert ran == []
    assert gate.START_POSTGRES_HINT in capsys.readouterr().out


@pytest.mark.parametrize(
    "local_url",
    [
        gate.DEFAULT_GATE_POSTGRES_URL,
        "postgres://me@localhost:5432/postgres",
        "postgres://me@127.0.0.1/postgres",
        "postgres://me@[::1]/postgres",
        "postgres://me@localhost/postgres?sslmode=disable",
    ],
)
def test_a_postgres_on_this_machine_is_accepted(local_url: str) -> None:
    gate.gate_steps(**{**STEP_CHOICES, "postgres_url": local_url})


@pytest.mark.parametrize(
    "remote_url",
    [
        "postgres://app:secret@db.example.com:5432/tarmar",
        "postgres://app@192.168.4.163/tarmar",
        # No host leaves libpq to choose one (#436 review).
        "postgres:///postgres",
        # A query parameter that names a server wins over the host
        # dj-database-url read (#436 review).
        "postgres://%2Ftmp/postgres?host=db.example.com",
        "postgres://%2Ftmp/postgres?hostaddr=203.0.113.9",
        "postgres://localhost/postgres?service=production",
        "postgres://localhost/postgres?sslmode=disable&host=db.example.com",
        # A comma makes the host a list libpq tries in turn (#436 review).
        "postgres://%2Ftmp%2C192.168.4.163/postgres",
        "postgres://%2Fno%2Fsuch%2C127.0.0.1/postgres",
        "postgres://localhost,db.example.com/postgres",
        "postgres://%2Ftmp%20x/postgres",
        # Not a Postgres URL at all.
        "mysql://localhost/postgres",
        "sqlite:///postgres",
        # A URL urlsplit cannot read: a bracketed host list, a quoted comma
        # after a bracketed host, and a list of ports. Each is refused, not a
        # traceback.
        "postgres://[::1,127.0.0.1]/postgres",
        "postgres://[::1]%2C127.0.0.1/postgres",
        "postgres://%2Ftmp:5432,5433/postgres",
    ],
)
def test_a_postgres_on_another_machine_is_refused(remote_url: str) -> None:
    # The step makes and drops a test database and runs every migration in it.
    with pytest.raises(gate.GateError, match=gate.GATE_POSTGRES_URL_ENV):
        gate.gate_steps(**{**STEP_CHOICES, "postgres_url": remote_url})


def test_the_gate_runs_the_postgres_step_on_the_postgres_its_variable_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    named = "postgres://me@localhost:5433/postgres"
    urls_given: list[str] = []

    def steps_for(**choices: str) -> list[gate.GateStep]:
        urls_given.append(choices["postgres_url"])
        return [passing_step()]

    monkeypatch.setattr(gate, "gate_steps", steps_for)
    monkeypatch.setenv(gate.GATE_POSTGRES_URL_ENV, named)

    assert gate.run_gate(repository_root=checkout, push=False, deploy=False) == 0
    assert urls_given == [named]


# Spencer, 2026-10-10: Deploy started on every push to main and refused each
# merge, which had no record yet, so every merge showed a red run. Deploy now
# starts only when a gate run has recorded the head of main.


def test_a_pass_on_the_head_of_main_starts_deploy_for_that_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    commit_sha = gate.head_commit_sha(checkout)
    started: list[tuple[Path, str]] = []
    monkeypatch.setattr(
        gate,
        "dispatch_deploy_workflow",
        lambda root, sha: started.append((root, sha)) or "",
    )

    outcome = gate.start_deploy_if_head(checkout, commit_sha)

    assert started == [(checkout, commit_sha)]
    assert outcome.startswith(f"started deploy.yml for {commit_sha}")


def test_a_pass_on_an_older_commit_starts_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    older = gate.head_commit_sha(checkout)
    push_a_newer_main(checkout)
    started: list[str] = []
    monkeypatch.setattr(
        gate, "dispatch_deploy_workflow", lambda root, sha: started.append(sha) or ""
    )

    outcome = gate.start_deploy_if_head(checkout, older)

    # deploy.sh deploys the head; the head's own gate run starts that deploy.
    assert started == []
    assert outcome.startswith("not deploying")


def push_a_newer_main(checkout: Path) -> None:
    """Move origin's main one commit past the checkout's HEAD."""
    (checkout / "tracked.txt").write_text("second\n", encoding="utf-8")
    git(checkout, "commit", "--quiet", "-am", "second")
    git(checkout, "push", "--quiet", "origin", "main")
    git(checkout, "reset", "--quiet", "--hard", "HEAD~1")


def run_passing_gate(
    tmp_path: Path,
    checkout: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    push: bool,
    deploy: bool,
    tarmar_canon: bool = True,
) -> tuple[int, list[str]]:
    """Run a gate whose one step passes, recording any Deploy it starts."""
    if tarmar_canon:
        monkeypatch.setenv(gate.CANON_DIR_ENV, str(make_canon_checkout(tmp_path)))
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(passing_step()),
    )
    started: list[str] = []
    monkeypatch.setattr(
        gate, "dispatch_deploy_workflow", lambda root, sha: started.append(sha) or ""
    )
    status = gate.run_gate(repository_root=checkout, push=push, deploy=deploy, **PORTS)
    return status, started


def test_a_pushed_tarmar_record_of_the_head_starts_deploy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    status, started = run_passing_gate(
        tmp_path, checkout, monkeypatch, push=True, deploy=True
    )
    assert status == 0
    assert started == [gate.head_commit_sha(checkout)]


def test_a_default_canon_record_starts_no_deploy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # deploy.sh refuses it, so starting Deploy would only make a red run.
    checkout, _ = make_repository_with_remote(tmp_path)
    status, started = run_passing_gate(
        tmp_path, checkout, monkeypatch, push=True, deploy=True, tarmar_canon=False
    )
    assert status == 0
    assert started == []
    assert "not deploying: this record ran the default canon" in capsys.readouterr().out


def test_a_gate_run_on_a_commit_main_has_moved_past_starts_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    push_a_newer_main(checkout)
    status, started = run_passing_gate(
        tmp_path, checkout, monkeypatch, push=True, deploy=True
    )
    assert status == 0
    assert started == []


@pytest.mark.parametrize(("push", "deploy"), [(False, True), (True, False)])
def test_no_deploy_without_a_pushed_record_or_when_told_not_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, push: bool, deploy: bool
) -> None:
    # A local-only record is invisible to deploy.sh, so a deploy would refuse.
    checkout, _ = make_repository_with_remote(tmp_path)
    status, started = run_passing_gate(
        tmp_path, checkout, monkeypatch, push=push, deploy=deploy
    )
    assert status == 0
    assert started == []


def test_a_deploy_that_will_not_start_fails_the_run_but_keeps_the_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout, _ = make_repository_with_remote(tmp_path)
    commit_sha = gate.head_commit_sha(checkout)
    monkeypatch.setenv(gate.CANON_DIR_ENV, str(make_canon_checkout(tmp_path)))
    monkeypatch.setattr(
        gate,
        "gate_steps",
        steps_stub(passing_step()),
    )

    def gh_refuses(root: Path, sha: str) -> str:
        raise subprocess.CalledProcessError(1, ["gh"], stderr="HTTP 403")

    monkeypatch.setattr(gate, "dispatch_deploy_workflow", gh_refuses)

    status = gate.run_gate(repository_root=checkout, push=True, deploy=True, **PORTS)

    assert status == 1
    assert note_on(checkout, commit_sha) is not None
    assert "did not start: HTTP 403" in capsys.readouterr().out


def test_the_command_line_starts_deploy_unless_told_not_to(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[bool] = []
    monkeypatch.setattr(
        gate, "run_gate", lambda **options: calls.append(options["deploy"]) or 0
    )
    gate.main([])
    gate.main(["--no-deploy"])
    assert calls == [True, False]


def test_deploy_starts_only_on_request_not_on_push() -> None:
    workflow = yaml.safe_load(
        (
            gate.REPOSITORY_ROOT / ".github" / "workflows" / gate.DEPLOY_WORKFLOW
        ).read_text()
    )
    # PyYAML reads the bare key `on` as True.
    triggers = workflow.get("on", workflow.get(True))
    assert set(triggers) == {"workflow_dispatch"}


def test_deploy_is_started_with_exactly_this_gh_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []

    def record_call(
        command: list[str], **options: object
    ) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(gate.subprocess, "run", record_call)
    gate.dispatch_deploy_workflow(tmp_path, "abc123")

    assert calls == [
        [
            "gh",
            "workflow",
            "run",
            "deploy.yml",
            "--ref",
            "main",
            "-f",
            "command=--expect abc123",
        ]
    ]
