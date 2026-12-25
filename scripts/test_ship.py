"""Unit tests for ``./run ship``, the one command that deploys main.

The git-backed tests build real repositories with bare origins, so the fetch
and worktree plumbing are the real thing. Ship's Python install, the gate and
gh are stood in for, by stand-in scripts or functions, since they need the
suites, uv and GitHub.
"""

import contextlib
import dataclasses
import fcntl
import json
import os
import shlex
import signal
import subprocess
import sys
import termios
import threading
import time
from collections.abc import Collection, Iterable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import gate
import pytest
import ship

SHA = "a" * 40
TOOLCHAIN = "python 3.14.0, node v26.0.0, postgres 16.9, pango 1.58.2"


def git(repository: Path, *arguments: str) -> str:
    """Run git in ``repository`` and return its stripped stdout."""
    return subprocess.run(
        ["git", "-C", str(repository), *arguments],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def commit(repository: Path, content: str) -> None:
    (repository / "file.txt").write_text(f"{content}\n", encoding="utf-8")
    git(repository, "add", "file.txt")
    git(repository, "commit", "--quiet", "-m", content)


def make_repository_with_origin(tmp_path: Path, name: str) -> tuple[Path, Path]:
    """A checkout, and a bare origin that a second clone has moved past it.

    The checkout has never fetched the newer commit, so a ship that skipped
    its fetch would gate the wrong one.
    """
    origin = tmp_path / f"{name}-origin.git"
    subprocess.run(
        ["git", "init", "--quiet", "--bare", "--initial-branch=main", str(origin)],
        check=True,
    )
    checkout = tmp_path / name
    for clone in (checkout, tmp_path / f"{name}-elsewhere"):
        clone.mkdir()
        git(clone, "init", "--quiet", "--initial-branch=main")
        git(clone, "config", "user.email", "ship@example.com")
        git(clone, "config", "user.name", "Ship Test")
        git(clone, "remote", "add", "origin", str(origin))
    commit(checkout, "first")
    git(checkout, "push", "--quiet", "origin", "main")
    elsewhere = tmp_path / f"{name}-elsewhere"
    git(elsewhere, "pull", "--quiet", "origin", "main")
    commit(elsewhere, "merged elsewhere")
    git(elsewhere, "push", "--quiet", "origin", "main")
    return checkout, origin


@pytest.fixture()
def repositories(tmp_path: Path) -> tuple[Path, Path, Path, Path, Path]:
    app, app_origin = make_repository_with_origin(tmp_path, "app")
    canon, canon_origin = make_repository_with_origin(tmp_path, "canon")
    workspaces = tmp_path / "temporary"
    workspaces.mkdir()
    return app, canon, workspaces, app_origin, canon_origin


def stand_in(
    monkeypatch: pytest.MonkeyPatch,
    *,
    gate_raises: BaseException | None = None,
    deploy_outcome: str = ship.DEPLOYED,
    install_status: int = 0,
) -> dict[str, Any]:
    """Replace gh, ship's install, the gate and the Deploy follow-up."""
    seen: dict[str, Any] = {"steps": [], "step_environments": [], "order": []}

    def record_step(
        step: gate.GateStep, *, repository_root: Path, environment: dict[str, str]
    ) -> gate.StepResult:
        seen["steps"].append(tuple(step.command))
        seen["step_environments"].append(dict(environment))
        seen["order"].append("install")
        return gate.StepResult(step, install_status, 0.0, ("no network",))

    def record_gate(app: Path, environment: dict[str, str], *, deploy: bool) -> str:
        seen["order"].append("gate")
        canon_dir = Path(environment[ship.CANON_DIR_ENV])
        seen.update(
            environment=dict(environment),
            gated=git(app, "rev-parse", "HEAD"),
            canon=git(canon_dir, "rev-parse", "HEAD"),
            tmpdir=environment["TMPDIR"],
            e2e_output=environment[gate.E2E_OUTPUT_DIR_ENV],
            virtual_env="VIRTUAL_ENV" in environment,
            deploy=deploy,
        )
        kept = Path(environment[gate.E2E_OUTPUT_DIR_ENV])
        kept.mkdir(parents=True, exist_ok=True)
        (kept / "trace.zip").write_text("what the browser did")
        if gate_raises is not None:
            raise gate_raises
        return "4242" if deploy else ""

    def record_follow(run_id: str, app: Path) -> str:
        seen["followed"] = run_id
        if isinstance(deploy_outcome, BaseException):
            raise deploy_outcome
        return deploy_outcome

    real_run_quietly = ship.run_quietly

    def gh_is_logged_in(command, **options):
        if command[:3] == ["gh", "auth", "status"]:
            return ""
        return real_run_quietly(command, **options)

    monkeypatch.setattr(ship, "run_quietly", gh_is_logged_in)
    monkeypatch.setattr(gate, "run_step", record_step)
    monkeypatch.setattr(ship, "run_gate", record_gate)
    monkeypatch.setattr(ship, "follow_deploy", record_follow)
    # No pull request merged anything, unless a test says one did, and this
    # machine's toolchain is fixed; reading it runs uv, node and psql.
    monkeypatch.setattr(ship, "gh_api", lambda repository: lambda path: [])
    monkeypatch.setattr(gate, "read_toolchain", lambda **_choices: TOOLCHAIN)
    return seen


def assert_nothing_left(app: Path, canon: Path, workspaces: Path) -> None:
    assert list(workspaces.iterdir()) == []
    for repository in (app, canon):
        assert len(git(repository, "worktree", "list").splitlines()) == 1


def test_ship_gates_origins_heads_after_fetching_them(
    repositories, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, canon, workspaces, app_origin, canon_origin = repositories
    monkeypatch.setenv("VIRTUAL_ENV", "/somewhere/else")
    seen = stand_in(monkeypatch)

    status = ship.ship(
        repository_root=app, canon_checkout=canon, temporary_parent=workspaces
    )

    assert status == ship.EXIT_LIVE
    assert seen["gated"] == git(app_origin, "rev-parse", "main")
    assert seen["canon"] == git(canon_origin, "rev-parse", "main")
    assert seen["gated"] != git(app, "rev-parse", "HEAD")
    assert seen["followed"] == "4242"
    # Ship makes the first Python install, the gate's own, before ./run's
    # uv run could.
    assert seen["order"] == ["install", "gate"]
    assert seen["steps"] == [tuple(gate.provisioning_steps()[0].command)]
    # The suites' temporary files go in the workspace, not the system's (#987).
    assert seen["tmpdir"].startswith(str(workspaces))
    assert seen["virtual_env"] is False
    assert_nothing_left(app, canon, workspaces)


SIGN_INS = {"GH_TOKEN": "gh-token", "GITHUB_TOKEN": "github-token"}
SSH_AGENT = {"SSH_AUTH_SOCK": "/agent.sock"}


@pytest.mark.parametrize("deploy", [True, False])
def test_only_the_allowed_variables_reach_ships_install_and_the_gate(
    repositories, monkeypatch: pytest.MonkeyPatch, deploy: bool
) -> None:
    app, canon, workspaces, *_ = repositories
    # Each of these would change what the suites test without the record
    # saying so.
    for name, value in {
        "PYTEST_ADDOPTS": "-k nothing",
        "DATABASE_URL": "postgres://elsewhere/db",
        gate.DOTENV_PATH_ENV: "/somewhere/.env",
        "CI": "true",
        gate.BYTECODE_CACHE_ENV: "/somewhere/cache",
        **SIGN_INS,
        **SSH_AGENT,
        # Every allowed name set, so each one's presence is checked.
        "LANG": "en_US.UTF-8",
        "TERM": "xterm",
        "GH_HOST": "github.com",
        "GH_CONFIG_DIR": "/somewhere/gh",
        gate.GATE_POSTGRES_URL_ENV: "postgres://%2Ftmp/postgres",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("USER", "shipper")
    seen = stand_in(monkeypatch)

    status = ship.ship(
        repository_root=app,
        canon_checkout=canon,
        deploy=deploy,
        temporary_parent=workspaces,
    )

    assert status == ship.EXIT_LIVE
    gate_environment = seen["environment"]
    tmpdir = gate_environment["TMPDIR"]
    bytecode_cache = gate_environment[gate.BYTECODE_CACHE_ENV]
    assert tmpdir.startswith(str(workspaces))
    workspace = Path(tmpdir).parent
    assert Path(bytecode_cache) == workspace / ship.BYTECODE_CACHE_FOLDER
    # Ship's install: every allowed caller variable and the workspace's TMPDIR
    # and bytecode folder; no ssh agent, no gh token, nothing else.
    workspace_variables = {
        **{name: os.environ[name] for name in gate.CALLER_ENVIRONMENT_NAMES},
        "TMPDIR": tmpdir,
        gate.BYTECODE_CACHE_ENV: bytecode_cache,
    }
    assert seen["step_environments"] == [workspace_variables]
    # The gate: those, the ssh agent for its notes push, gh's tokens only
    # when it starts Deploy, and the two folders; nothing else.
    assert gate_environment == {
        **workspace_variables,
        **SSH_AGENT,
        **(SIGN_INS if deploy else {}),
        ship.CANON_DIR_ENV: gate_environment[ship.CANON_DIR_ENV],
        gate.E2E_OUTPUT_DIR_ENV: gate_environment[gate.E2E_OUTPUT_DIR_ENV],
        # ./run's uv runs must not sync with the sign-ins; no step sees it.
        gate.UV_NO_SYNC_ENV: "1",
    }
    assert gate.UV_NO_SYNC_ENV not in gate.GATE_ENVIRONMENT_NAMES


# What ./run gate imports before it reads whether the worktree is fresh:
# gate.py and its siblings, and ./run, which build_step_environment loads.
GATE_IMPORTS = (
    "run",
    ".gitignore",
    "scripts/gate.py",
    "scripts/exit_status.py",
    "reference/__init__.py",
    "reference/paths.py",
)
FRESHNESS_AS_THE_GATE_READS_IT = (
    "import sys; sys.path.insert(0, 'scripts'); import gate; "
    "print(gate.worktree_freshness(gate.REPOSITORY_ROOT, "
    "gate.build_step_environment())[0])"
)


@pytest.mark.parametrize("bytecode_written", [False, True])
def test_the_gate_reads_a_ships_worktree_as_fresh(
    tmp_path: Path, bytecode_written: bool
) -> None:
    # A repository holding the files the gate imports, and a linked worktree
    # of it, as ship makes one; the gate is started in it as a subprocess.
    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "--quiet", "--initial-branch=main")
    git(origin, "config", "user.email", "ship@example.com")
    git(origin, "config", "user.name", "Ship Test")
    for name in GATE_IMPORTS:
        copy = origin / name
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes((ship.REPOSITORY_ROOT / name).read_bytes())
    git(origin, "add", *GATE_IMPORTS)
    git(origin, "commit", "--quiet", "-m", "the gate")
    worktree = tmp_path / "app"
    git(origin, "worktree", "add", "--quiet", "--detach", str(worktree))
    (tmp_path / "canon").mkdir()
    environment = ship.gate_environment(
        dict(os.environ),
        canon=tmp_path / "canon",
        scratch=tmp_path,
        bytecode_cache=tmp_path / ship.BYTECODE_CACHE_FOLDER,
        kept_e2e_output=tmp_path / "kept",
        deploy=False,
    )
    if bytecode_written:
        del environment[gate.BYTECODE_CACHE_ENV]

    completed = subprocess.run(
        [sys.executable, "-c", FRESHNESS_AS_THE_GATE_READS_IT],
        cwd=worktree,
        env=environment,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0, completed.stderr
    # Without ship's setting, the gate's own imports leave __pycache__ behind;
    # with it, they are still cached, in the workspace's folder.
    expected = gate.WORKTREE_USED if bytecode_written else gate.WORKTREE_FRESH
    assert completed.stdout.strip() == expected
    cached = list((tmp_path / ship.BYTECODE_CACHE_FOLDER).rglob("*.pyc"))
    assert bool(cached) is not bytecode_written


def push_a_branch(tmp_path: Path, branch: str, content: str) -> str:
    """Push a commit on ``branch`` to the app's origin from another clone."""
    elsewhere = tmp_path / "app-elsewhere"
    git(elsewhere, "checkout", "--quiet", "-b", branch)
    commit(elsewhere, content)
    git(elsewhere, "push", "--quiet", "origin", branch)
    return git(elsewhere, "rev-parse", "HEAD")


def test_a_rehearsal_gates_a_commit_on_an_origin_branch(
    repositories, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, canon, workspaces, _, canon_origin = repositories
    pull_request_head = push_a_branch(tmp_path, "488-a-pull-request", "its head")
    seen = stand_in(monkeypatch)

    status = ship.ship(
        repository_root=app,
        canon_checkout=canon,
        deploy=False,
        ref=pull_request_head,
        temporary_parent=workspaces,
    )

    assert status == ship.EXIT_LIVE
    assert seen["gated"] == pull_request_head
    assert seen["canon"] == git(canon_origin, "rev-parse", "main")
    assert seen["deploy"] is False
    assert_nothing_left(app, canon, workspaces)


@pytest.mark.parametrize(
    "where",
    [
        "only here",
        "a deleted branch",
        "nowhere",
        "a forged ref",
        "a fork's pull request",
    ],
)
def test_a_commit_on_no_origin_branch_is_never_gated(
    repositories, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    app, canon, workspaces, *_ = repositories
    if where == "only here":
        commit(app, "never pushed")
        ref = git(app, "rev-parse", "HEAD")
    elif where == "a deleted branch":
        ref = push_a_branch(tmp_path, "gone", "pushed, then deleted")
        git(app, "fetch", "--quiet", "origin")
        git(tmp_path / "app-elsewhere", "push", "--quiet", "origin", "--delete", "gone")
    elif where == "a forged ref":
        commit(app, "never pushed")
        ref = git(app, "rev-parse", "HEAD")
        git(app, "update-ref", "refs/remotes/origin/evil", ref)
    elif where == "a fork's pull request":
        # Origin holds it, but not as a branch; a refspec in the checkout's
        # configuration has already fetched it under refs/remotes/origin/.
        elsewhere = tmp_path / "app-elsewhere"
        git(elsewhere, "checkout", "--quiet", "-b", "from-a-fork")
        commit(elsewhere, "a fork's head")
        ref = git(elsewhere, "rev-parse", "HEAD")
        git(elsewhere, "push", "--quiet", "origin", "HEAD:refs/pull/7/head")
        git(
            app,
            "config",
            "--add",
            "remote.origin.fetch",
            "+refs/pull/*/head:refs/remotes/origin/pull/*",
        )
        git(app, "fetch", "--quiet", "origin")
        assert git(app, "rev-parse", "refs/remotes/origin/pull/7") == ref
    else:
        ref = "b" * 40
    seen = stand_in(monkeypatch)

    status = ship.ship(
        repository_root=app,
        canon_checkout=canon,
        deploy=False,
        ref=ref,
        temporary_parent=workspaces,
    )

    assert status == ship.EXIT_NOT_DEPLOYED
    assert "gated" not in seen
    assert seen["steps"] == []
    assert_nothing_left(app, canon, workspaces)


def test_a_commit_other_than_mains_head_is_never_deployed(
    repositories, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, canon, workspaces, *_ = repositories
    pull_request_head = push_a_branch(tmp_path, "488-a-pull-request", "its head")
    seen = stand_in(monkeypatch)

    status = ship.ship(
        repository_root=app,
        canon_checkout=canon,
        ref=pull_request_head,
        temporary_parent=workspaces,
    )

    assert status == ship.EXIT_NOT_DEPLOYED
    assert "gated" not in seen
    assert seen["steps"] == []
    assert_nothing_left(app, canon, workspaces)


def test_a_failed_gates_traces_outlive_its_worktree(
    repositories, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gate ran in a worktree the ship removes (issue #376)."""
    app, canon, workspaces, _app_origin, _canon_origin = repositories
    seen = stand_in(monkeypatch, gate_raises=ship.ShipError("the gate failed"))

    status = ship.ship(
        repository_root=app, canon_checkout=canon, temporary_parent=workspaces
    )

    assert status == ship.EXIT_NOT_DEPLOYED
    trace = app.resolve() / ship.KEPT_E2E_OUTPUT / "trace.zip"
    assert seen["e2e_output"] == str(trace.parent)
    assert trace.read_text() == "what the browser did"
    assert_nothing_left(app, canon, workspaces)


def test_a_passed_gate_leaves_no_browser_output(
    repositories, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, canon, workspaces, _app_origin, _canon_origin = repositories
    stand_in(monkeypatch)

    status = ship.ship(
        repository_root=app, canon_checkout=canon, temporary_parent=workspaces
    )

    assert status == ship.EXIT_LIVE
    assert not (app / ship.KEPT_E2E_OUTPUT).exists()


@pytest.mark.parametrize(
    ("gate_raises", "deploy_outcome", "expected"),
    [
        (None, ship.ALREADY_LIVE, ship.EXIT_LIVE),
        (ship.ShipError("the gate failed"), ship.DEPLOYED, ship.EXIT_NOT_DEPLOYED),
        (None, ship.ShipError("Deploy stood down"), ship.EXIT_NOT_DEPLOYED),
        (
            None,
            ship.LostTrackOfDeploy("lost track of Deploy run 4242"),
            ship.EXIT_DEPLOY_UNKNOWN,
        ),
        (KeyboardInterrupt(), ship.DEPLOYED, ship.EXIT_INTERRUPTED),
        (ship.Interrupted("SIGHUP"), ship.DEPLOYED, ship.EXIT_INTERRUPTED),
    ],
)
def test_every_ending_reports_its_status_and_leaves_nothing_behind(
    repositories, monkeypatch: pytest.MonkeyPatch, gate_raises, deploy_outcome, expected
) -> None:
    app, canon, workspaces, *_ = repositories
    stand_in(monkeypatch, gate_raises=gate_raises, deploy_outcome=deploy_outcome)

    status = ship.ship(
        repository_root=app, canon_checkout=canon, temporary_parent=workspaces
    )

    assert status == expected
    assert_nothing_left(app, canon, workspaces)


def test_a_failed_fetch_stops_the_ship_and_leaves_nothing_behind(
    repositories, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, canon, workspaces, *_ = repositories
    stand_in(monkeypatch)
    git(canon, "remote", "set-url", "origin", "/nowhere/at/all.git")

    status = ship.ship(
        repository_root=app, canon_checkout=canon, temporary_parent=workspaces
    )

    assert status == ship.EXIT_NOT_DEPLOYED
    assert_nothing_left(app, canon, workspaces)


def test_a_cleanup_failure_is_reported_without_hiding_the_deploy(
    repositories, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    app, canon, workspaces, *_ = repositories
    stand_in(monkeypatch)
    real_remove = ship.remove_worktree

    def app_worktree_sticks(repository: Path, path: Path) -> None:
        if path.name == "app":
            raise ship.ShipError(f"could not remove {path}")
        real_remove(repository, path)

    monkeypatch.setattr(ship, "remove_worktree", app_worktree_sticks)

    status = ship.ship(
        repository_root=app, canon_checkout=canon, temporary_parent=workspaces
    )

    out = capsys.readouterr().out
    assert status == ship.EXIT_LEFT_BEHIND
    assert "is live" in out
    assert "left behind: app worktree" in out
    # The other steps still ran.
    assert len(git(canon, "worktree", "list").splitlines()) == 1


def test_a_killed_ships_worktrees_are_cleared_by_the_next(
    repositories, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, canon, workspaces, *_ = repositories
    stale = workspaces / f"{ship.WORKSPACE_PREFIX}killed" / "app"
    stale.parent.mkdir()
    git(app, "worktree", "add", "--quiet", "--detach", str(stale), "HEAD")
    stand_in(monkeypatch)

    ship.ship(repository_root=app, canon_checkout=canon, temporary_parent=workspaces)

    assert_nothing_left(app, canon, workspaces)


def test_a_rehearsal_gates_without_starting_deploy(
    repositories, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, canon, workspaces, *_ = repositories
    seen = stand_in(monkeypatch)

    status = ship.ship(
        repository_root=app,
        canon_checkout=canon,
        deploy=False,
        temporary_parent=workspaces,
    )

    assert status == ship.EXIT_LIVE
    assert seen["deploy"] is False
    assert "followed" not in seen
    assert_nothing_left(app, canon, workspaces)


def test_the_run_is_read_from_the_gates_own_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The real gate's wording, not a copy of it: a rewording there fails here.
    url = "https://github.com/smarks/tarmar-studio-private/actions/runs/38093998487"
    monkeypatch.setattr(gate, "remote_branch_head", lambda root, remote: SHA)
    monkeypatch.setattr(gate, "dispatch_deploy_workflow", lambda root, sha: url)
    with_url = gate.start_deploy_if_head(Path("."), SHA)
    monkeypatch.setattr(gate, "dispatch_deploy_workflow", lambda root, sha: "")
    without_url = gate.start_deploy_if_head(Path("."), SHA)

    found_with = ship.DEPLOY_STARTED_PATTERN.search(with_url)
    assert found_with is not None
    assert found_with.groups() == (SHA, "38093998487")
    found_without = ship.DEPLOY_STARTED_PATTERN.search(without_url)
    assert found_without is not None
    assert found_without.groups() == (SHA, None)


def write_script(directory: Path, name: str, body: str) -> Path:
    script = directory / name
    script.write_text(f"#!/bin/bash\n{body}\n", encoding="utf-8")
    script.chmod(0o755)
    return script


def test_run_gate_returns_the_run_the_gate_started(tmp_path: Path) -> None:
    write_script(
        tmp_path,
        "run",
        f"echo '[gate] started {gate.DEPLOY_WORKFLOW} for {SHA}: https://x/actions/runs/77'",
    )
    assert ship.run_gate(tmp_path, dict(os.environ), deploy=True) == "77"


def test_run_gate_looks_the_run_up_when_gh_printed_no_address(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_script(
        tmp_path, "run", f"echo '[gate] started {gate.DEPLOY_WORKFLOW} for {SHA}'"
    )
    monkeypatch.setattr(
        ship, "find_deploy_run", lambda sha, app: f"found-for-{sha[:4]}"
    )
    assert ship.run_gate(tmp_path, dict(os.environ), deploy=True) == "found-for-aaaa"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("echo '[gate] pytest failed'; exit 1", "the gate failed"),
        ("echo '[gate] not deploying: main moved'", "started no Deploy"),
    ],
)
def test_run_gate_stops_the_ship_when_nothing_was_started(
    tmp_path: Path, body: str, message: str
) -> None:
    write_script(tmp_path, "run", body)
    with pytest.raises(ship.ShipError, match=message):
        ship.run_gate(tmp_path, dict(os.environ), deploy=True)


def test_a_failed_install_stops_the_ship_before_the_gate(
    repositories, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    app, canon, workspaces, *_ = repositories
    seen = stand_in(monkeypatch, install_status=3)

    status = ship.ship(
        repository_root=app, canon_checkout=canon, temporary_parent=workspaces
    )

    assert status == ship.EXIT_NOT_DEPLOYED
    assert seen["order"] == ["install"]
    assert "install Python packages failed (exit 3): no network" in (
        capsys.readouterr().out
    )
    assert_nothing_left(app, canon, workspaces)


def test_a_signal_ended_gate_is_reported_as_a_shell_reports_it(
    tmp_path: Path,
) -> None:
    # 128 + SIGKILL, the number the run exits with, not subprocess's -9 (#287).
    write_script(tmp_path, "run", "kill -KILL $$")
    with pytest.raises(ship.ShipError, match=r"the gate failed \(exit 137\)"):
        ship.run_gate(tmp_path, dict(os.environ), deploy=True)


# What gh printed for the failed request in issue #33.
BAD_GATEWAY = "failed to get jobs: HTTP 502: Server Error"
RUN_ADDRESS = "https://github.com/smarks/tarmar-studio/actions/runs/9"


def fake_gh(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    watch_exits: Sequence[int],
    states: Sequence[str] = (),
    log: str = "",
    failed_log: str = "",
) -> list[float]:
    """Put a gh on PATH that answers ``run watch``, the run's state and its log.

    Each ``gh run watch`` exits with the next of ``watch_exits``, printing
    BAD_GATEWAY when that is non-zero; each state query prints the next of
    ``states``, where "502" fails the request as GitHub did. ``--log`` prints
    ``log``; ``--log-failed`` prints ``failed_log``; the run's address is
    RUN_ADDRESS. Waits are recorded rather than slept.

    Returns:
        The seconds follow_deploy asked to wait, in order.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (tmp_path / "watch_exits").write_text("".join(f"{code}\n" for code in watch_exits))
    (tmp_path / "states").write_text("".join(f"{state}\n" for state in states))
    (tmp_path / "failed_log").write_text(failed_log)
    write_script(
        bin_dir,
        "gh",
        f"""take() {{
  count=$(( $(cat "{tmp_path}/$1.count" 2>/dev/null || echo 0) + 1 ))
  echo "$count" > "{tmp_path}/$1.count"
  sed -n "${{count}}p" "{tmp_path}/$1"
}}
if [ "$2" = watch ]; then
  code=$(take watch_exits)
  if [ "$code" != 0 ]; then echo "{BAD_GATEWAY}" >&2; fi
  exit "$code"
fi
if [ "$4" = --log-failed ]; then cat "{tmp_path}/failed_log"; exit 0; fi
if [ "$5" = url ]; then echo "{RUN_ADDRESS}"; exit 0; fi
if [ "$4" = --json ]; then
  state=$(take states)
  if [ "$state" = 502 ]; then echo "HTTP 502: Server Error" >&2; exit 1; fi
  echo "$state"
  exit 0
fi
echo "{log}"
""",
    )
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    waits: list[float] = []
    monkeypatch.setattr(ship.time, "sleep", waits.append)
    return waits


@pytest.mark.parametrize(
    ("watch_exit", "log", "expected"),
    [
        (0, "[DEPLOY] Deployment complete!", ship.DEPLOYED),
        (0, "[DEPLOY] Already up to date. Use --force", ship.ALREADY_LIVE),
        (
            0,
            "main moved past a to b, which has no record. Nothing to do.",
            "stood down",
        ),
        (1, "", "did not finish green"),
    ],
)
def test_follow_deploy_says_what_the_run_did(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    watch_exit: int,
    log: str,
    expected: str,
) -> None:
    fake_gh(
        tmp_path,
        monkeypatch,
        watch_exits=[watch_exit],
        states=["completed failure"],
        log=log,
    )
    if expected in (ship.DEPLOYED, ship.ALREADY_LIVE):
        assert ship.follow_deploy("9", tmp_path) == expected
    else:
        with pytest.raises(ship.ShipError, match=expected):
            ship.follow_deploy("9", tmp_path)


# What gh run view --log-failed prints: job, step and timestamp in front of every
# line, and deploy.sh's coloured tags.
FAILED_LOG_PREFIX = "Deploy\tRun deploy.sh\t2026-10-18T12:00:00.1234567Z "
RED = "\x1b[0;31m"
GREEN = "\x1b[0;32m"
NO_COLOUR = "\x1b[0m"


def failed_log_of(*lines: str) -> str:
    return "\n".join(FAILED_LOG_PREFIX + line for line in lines)


def test_follow_deploy_shows_the_error_lines_of_a_failed_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_gh(
        tmp_path,
        monkeypatch,
        watch_exits=[1],
        states=["completed failure"],
        failed_log=failed_log_of(
            f"{GREEN}[DEPLOY]{NO_COLOUR} Verifying the green release",
            f"{RED}[ERROR]{NO_COLOUR} green is live and failing verification:",
            "the migration gap: 0042_example",
            "Traffic stays on green. Fix forward and deploy again.",
            f"{RED}[ERROR]{NO_COLOUR} second thing went wrong",
            "##[error]Process completed with exit code 1.",
        ),
    )

    with pytest.raises(ship.ShipError) as failure:
        ship.follow_deploy("9", tmp_path)

    message = str(failure.value)
    assert "did not finish green" in message
    assert (
        "  [ERROR] green is live and failing verification:\n"
        "  the migration gap: 0042_example\n"
        "  Traffic stays on green. Fix forward and deploy again.\n"
        "  [ERROR] second thing went wrong"
    ) in message
    assert "Verifying the green release" not in message
    assert "Process completed" not in message
    assert "\x1b" not in message
    assert "2026-10-18" not in message


def test_follow_deploy_points_at_the_run_when_its_log_holds_no_error_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_gh(
        tmp_path,
        monkeypatch,
        watch_exits=[1],
        states=["completed failure"],
        failed_log=failed_log_of(
            f"{GREEN}[DEPLOY]{NO_COLOUR} Starting",
            "##[error]Process completed with exit code 137.",
        ),
    )

    with pytest.raises(ship.ShipError) as failure:
        ship.follow_deploy("9", tmp_path)

    message = str(failure.value)
    assert f"its failed log held no {ship.ERROR_TAG} lines" in message
    assert RUN_ADDRESS in message


def test_follow_deploy_waits_for_a_failed_log_that_lags_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    counter = tmp_path / "asked"
    error_line = f"{RED}[ERROR]{NO_COLOUR} the canon is not gated"
    write_script(
        bin_dir,
        "gh",
        'if [ "$2" = watch ]; then exit 1; fi\n'
        'if [ "$5" = url ]; then echo "' + RUN_ADDRESS + '"; exit 0; fi\n'
        'if [ "$4" = --json ]; then echo "completed failure"; exit 0; fi\n'
        f'echo x >> "{counter}"\n'
        # The first request fails, the second finds nothing, the third has it.
        f'asked=$(wc -l < "{counter}")\n'
        'if [ "$asked" -lt 2 ]; then echo "HTTP 404" >&2; exit 1; fi\n'
        'if [ "$asked" -lt 3 ]; then exit 0; fi\n'
        f"printf '%s\\n' '{FAILED_LOG_PREFIX}{error_line}'",
    )
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    waits: list[float] = []
    monkeypatch.setattr(ship.time, "sleep", waits.append)

    with pytest.raises(ship.ShipError) as failure:
        ship.follow_deploy("9", tmp_path)

    assert "  [ERROR] the canon is not gated" in str(failure.value)
    assert len(counter.read_text().splitlines()) == 3
    assert waits == [ship.LOG_RETRY_SECONDS] * 2


def test_a_failed_log_that_cannot_be_fetched_is_said_not_hidden(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    write_script(
        bin_dir,
        "gh",
        'if [ "$2" = watch ]; then exit 1; fi\n'
        'if [ "$5" = url ]; then echo "' + RUN_ADDRESS + '"; exit 0; fi\n'
        'if [ "$4" = --json ]; then echo "completed failure"; exit 0; fi\n'
        'echo "HTTP 502: Server Error" >&2\nexit 1',
    )
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(ship.time, "sleep", lambda seconds: None)

    with pytest.raises(ship.ShipError) as failure:
        ship.follow_deploy("9", tmp_path)

    message = str(failure.value)
    assert "did not finish green" in message
    assert "could not be fetched" in message
    assert "HTTP 502" in message
    assert RUN_ADDRESS in message


@pytest.mark.parametrize(
    "argv",
    [
        ["--force"],
        ["--ref", SHA],
        ["--rehearse", "--ref"],
        ["--rehearse", "--ref", "--force"],
        ["--rehearse", SHA],
        ["--rehearse", "--ref", SHA, "--force"],
        ["--regate", "--rehearse"],
        ["--rehearse", "--regate"],
    ],
)
def test_ship_refuses_any_other_command_line(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert ship.main(argv) == 2
    assert capsys.readouterr().out.strip() == ship.USAGE


@pytest.mark.parametrize(
    "argv", [[], ["--regate"], ["--rehearse"], ["--rehearse", "--ref", SHA]]
)
def test_ship_needs_a_canon_checkout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
) -> None:
    monkeypatch.setenv(ship.CANON_DIR_ENV, str(tmp_path / "missing"))
    assert ship.main(argv) == 2
    assert "no canon checkout" in capsys.readouterr().out


@pytest.mark.parametrize(("printed", "found"), [("123", "123"), ("null", None)])
def test_find_deploy_run_asks_gh_for_the_commits_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, printed: str, found: str | None
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    write_script(bin_dir, "gh", f'echo "$*" > "{tmp_path}/asked"; echo {printed}')
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    if found:
        assert ship.find_deploy_run(SHA, tmp_path) == found
        asked = (tmp_path / "asked").read_text()
        assert (
            f"--commit {SHA}" in asked and f"--workflow {gate.DEPLOY_WORKFLOW}" in asked
        )
    else:
        with pytest.raises(ship.ShipError, match="cannot be found"):
            ship.find_deploy_run(SHA, tmp_path)


def test_an_interrupted_gate_is_stopped_with_everything_it_started(
    tmp_path: Path,
) -> None:
    # The gate's own children (Playwright, a dev server) must not outlive it.
    process = subprocess.Popen(
        ["bash", "-c", "sleep 60 & wait"], start_new_session=True, text=True
    )
    group = os.getpgid(process.pid)

    ship.stop_process_group(process)

    assert process.returncode is not None
    with pytest.raises(ProcessLookupError):
        os.killpg(group, 0)


def wait_until_unreaped(process: subprocess.Popen[Any]) -> None:
    """Wait until ``process`` has exited and is left unreaped (a zombie)."""
    proc_stat = Path("/proc") / str(process.pid) / "stat"
    deadline = time.monotonic() + 10
    while True:
        if proc_stat.parent.parent.joinpath("self").exists():
            state = proc_stat.read_text().rpartition(")")[2].split()[0]
        else:
            state = subprocess.run(
                ["ps", "-o", "stat=", "-p", str(process.pid)],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
        if state.startswith("Z"):
            return
        assert time.monotonic() < deadline, f"{process.pid} never exited: {state}"
        time.sleep(0.01)


def test_a_gate_that_exits_just_before_its_stop_counts_as_stopped(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Issue #303 on macOS: the gate exits after ship's look and before the
    # stop, left unreaped and alone in its group, and the kernel refuses the
    # signal to that group with EPERM rather than ESRCH.
    process = subprocess.Popen(["true"], start_new_session=True, text=True)
    real_poll = process.poll
    looks: list[int | None] = []

    def poll_that_looked_too_soon() -> int | None:
        # The first look is ship's, before the gate exited.
        looks.append(None if not looks else real_poll())
        return looks[-1]

    monkeypatch.setattr(process, "poll", poll_that_looked_too_soon)
    try:
        wait_until_unreaped(process)

        ship.stop_process_group(process)

        assert process.returncode == 0
        assert "still there" not in capsys.readouterr().out
    finally:
        process.wait()


def test_a_group_left_with_only_its_unreaped_leader_is_gone() -> None:
    process = subprocess.Popen(["true"], start_new_session=True, text=True)
    try:
        wait_until_unreaped(process)

        assert ship.group_is_gone(process)
    finally:
        process.wait()


class GateStandIn:
    """Stands in for the gate's process in stop_process_group.

    Its group is the fake process group of the test: ``running`` says whether
    the gate itself has yet to exit, and ``outlasts_the_stop`` whether it is
    still there when the half minute it gets to stop is up.
    """

    pid = 5000300

    def __init__(self, *, running: bool, outlasts_the_stop: bool) -> None:
        self.running = running
        self.outlasts_the_stop = outlasts_the_stop

    def poll(self) -> int | None:
        return None if self.running else 0

    def wait(self, timeout: float | None = None) -> int:
        if timeout is not None and self.outlasts_the_stop:
            raise subprocess.TimeoutExpired("gate", timeout)
        self.running = False
        return 0


@pytest.mark.parametrize(
    ("gate_running", "outlasts_the_stop", "gone_by", "reached_the_group"),
    [
        (True, False, signal.SIGTERM, []),
        (True, True, signal.SIGKILL, [signal.SIGTERM]),
        (False, False, signal.SIGKILL, []),
    ],
    ids=["the-stop", "the-kill-after-the-stop", "the-kill-of-what-it-left"],
)
def test_a_group_that_ends_before_the_signal_reaches_it_counts_as_stopped(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    gate_running: bool,
    outlasts_the_stop: bool,
    gone_by: int,
    reached_the_group: list[int],
) -> None:
    # Issue #303: every process in the group exits between ship's last look
    # and the signal, which then finds no group and raised ProcessLookupError,
    # turning a clean stop into a failed ship.
    monkeypatch.setattr(ship, "STOP_GRACE_SECONDS", 0.05)
    monkeypatch.setattr(ship, "STOP_GIVE_UP_SECONDS", 1)
    group = GateStandIn.pid
    group_left = [True]
    sent: list[int] = []

    def killpg(process_group: int, signal_number: int) -> None:
        assert process_group == group
        if signal_number == gone_by:
            group_left[0] = False
        if not group_left[0]:
            raise ProcessLookupError(3, "No such process")
        if signal_number != 0:
            sent.append(signal_number)

    monkeypatch.setattr(ship.os, "killpg", killpg)
    gate_process: Any = GateStandIn(
        running=gate_running, outlasts_the_stop=outlasts_the_stop
    )

    ship.stop_process_group(gate_process)

    assert not group_left[0]
    assert sent == reached_the_group
    assert "still there" not in capsys.readouterr().out


def test_the_outcomes_ship_reads_are_what_deploy_sh_prints() -> None:
    # Copies of deploy.sh's own words; a rewording there must fail here.
    deploy_script = (ship.REPOSITORY_ROOT / "deploy.sh").read_text()
    for outcome in (
        ship.DEPLOYED,
        ship.ALREADY_LIVE,
        ship.STOOD_DOWN,
        *ship.DEPLOY_SCRIPT_TAGS,
    ):
        assert outcome in deploy_script, outcome


def test_follow_deploy_waits_for_a_log_that_is_not_ready_yet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    counter = tmp_path / "asked"
    write_script(
        bin_dir,
        "gh",
        'if [ "$2" = watch ]; then exit 0; fi\n'
        f'echo x >> "{counter}"\n'
        f'if [ "$(wc -l < "{counter}")" -lt 3 ]; then exit 1; fi\n'
        'echo "[DEPLOY] Deployment complete!"',
    )
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(ship.time, "sleep", lambda seconds: None)

    assert ship.follow_deploy("9", tmp_path) == ship.DEPLOYED
    assert len(counter.read_text().splitlines()) == 3


@pytest.mark.parametrize(
    "states",
    [
        # gh run watch failed a request; the run was still going.
        ["in_progress "],
        # ...and so did the question of where the run stood.
        ["502", "in_progress "],
    ],
)
def test_follow_deploy_rides_out_a_failed_request_to_github(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, states: list[str]
) -> None:
    # Issue #33: an HTTP 502 while following the run is not a failed deploy.
    waits = fake_gh(
        tmp_path,
        monkeypatch,
        watch_exits=[1] * len(states) + [0],
        states=states,
        log="[DEPLOY] Deployment complete!",
    )

    assert ship.follow_deploy("9", tmp_path) == ship.DEPLOYED
    assert waits == [
        ship.POLL_RETRY_SECONDS * 2**attempt for attempt in range(len(states))
    ]


def test_follow_deploy_gives_up_on_a_github_that_keeps_failing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts = ship.POLL_FAILURE_LIMIT + 1
    waits = fake_gh(
        tmp_path, monkeypatch, watch_exits=[1] * attempts, states=["502"] * attempts
    )

    with pytest.raises(ship.LostTrackOfDeploy) as lost:
        ship.follow_deploy("9", tmp_path)

    message = str(lost.value)
    assert "lost track of Deploy run 9" in message
    assert "HTTP 502" in message
    assert "not a failed deploy" in message
    assert "did not finish green" not in message
    assert len(waits) == ship.POLL_FAILURE_LIMIT


def test_follow_deploy_believes_the_run_over_a_failed_watch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The watch's last request failed, but the run had already ended green.
    waits = fake_gh(
        tmp_path,
        monkeypatch,
        watch_exits=[1],
        states=["completed success"],
        log="[DEPLOY] Deployment complete!",
    )

    assert ship.follow_deploy("9", tmp_path) == ship.DEPLOYED
    assert waits == []


def start_detached(command: Sequence[str], *, cwd: Path) -> subprocess.Popen[bytes]:
    """Start ``command`` as Playwright starts a webServer: in a session of its own."""
    return subprocess.Popen(list(command), cwd=cwd, start_new_session=True)


def make_workspace(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A ship workspace with an app folder in it, and a folder outside it."""
    workspace = tmp_path / f"{ship.WORKSPACE_PREFIX}test"
    app = workspace / "app"
    app.mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    return workspace, app, elsewhere


def test_cleanup_stops_what_the_workspace_left_running(tmp_path: Path) -> None:
    # Issue #31: Playwright's dev server runs in a process group of its own,
    # out of reach of the signal that stops the gate's group.
    workspace, app, elsewhere = make_workspace(tmp_path)
    server = app / "serve.py"
    server.write_text("import time\ntime.sleep(300)\n", encoding="utf-8")
    running_in_workspace = start_detached(["sleep", "300"], cwd=app)
    running_from_workspace = start_detached(
        [sys.executable, str(server)], cwd=elsewhere
    )
    running_elsewhere = start_detached(["sleep", "300"], cwd=elsewhere)
    try:
        ship.stop_processes_in(workspace)

        assert running_in_workspace.wait(timeout=5) == -signal.SIGTERM
        assert running_from_workspace.wait(timeout=5) == -signal.SIGTERM
        assert running_elsewhere.poll() is None
    finally:
        for process in (
            running_in_workspace,
            running_from_workspace,
            running_elsewhere,
        ):
            process.kill()
            process.wait()


def test_cleanup_lists_every_process_only_before_and_after_its_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Issue #296: listing every process takes seconds on a busy machine, and
    # the cleanup listed them again at each look while it waited. While it
    # waits it asks only after what it found; the one listing after the wait
    # looks for anything started meanwhile (issue #298) and serves the report.
    workspace, app, _ = make_workspace(tmp_path)
    listings: list[Iterable[int] | None] = []
    for reader in ("processes_from_proc", "processes_from_ps"):
        real_reader = getattr(ship, reader)

        def counting(
            among: Iterable[int] | None = None, real_reader: Any = real_reader
        ) -> dict[int, ship.RunningProcess]:
            listings.append(among)
            return real_reader(among)

        monkeypatch.setattr(ship, reader, counting)
    running_in_workspace = start_detached(["sleep", "300"], cwd=app)
    try:
        ship.stop_processes_in(workspace)

        assert running_in_workspace.wait(timeout=5) == -signal.SIGTERM
        assert listings[0] is None
        assert listings[-1] is None
        assert listings[1:-1] and all(
            among is not None and set(among) == {running_in_workspace.pid}
            for among in listings[1:-1]
        )
    finally:
        running_in_workspace.kill()
        running_in_workspace.wait()


def test_asking_after_some_processes_leaves_out_those_that_ended(
    tmp_path: Path,
) -> None:
    # ps exits with 1 when no process asked about is running; that is an
    # answer, not a failure.
    _workspace, app, _ = make_workspace(tmp_path)
    running = start_detached(["sleep", "300"], cwd=app)
    ended = start_detached(["true"], cwd=app)
    ended.wait()
    try:
        assert list(ship.running_processes([running.pid, ended.pid])) == [running.pid]
        assert ship.running_processes([ended.pid]) == {}
        assert ship.running_processes([]) == {}
    finally:
        running.kill()
        running.wait()


def test_a_found_process_ps_still_lists_is_waited_for_and_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Found by its working directory alone, which lsof no longer reports: ps
    # still lists it, so it has not ended. Ship waits for it and names it,
    # rather than taking lsof's silence for its end.
    workspace, app, _ = make_workspace(tmp_path)
    lsof_answers = iter([f"p5000100\nfcwd\nn{app}\n"])

    def listing(command: Sequence[str], **_: Any) -> str:
        if command[0] == "lsof":
            return next(lsof_answers, "")
        return "5000100 1 S ?? sleep 300\n"

    monkeypatch.setattr(ship, "run_quietly", listing)
    monkeypatch.setattr(ship.os, "getsid", lambda process_id: 7)
    monkeypatch.setattr(ship, "PROC", tmp_path / "no-proc")
    monkeypatch.setattr(ship, "STOP_GRACE_SECONDS", 0.1)
    monkeypatch.setattr(ship, "STOP_GIVE_UP_SECONDS", 0.3)

    with pytest.raises(ship.ShipError, match=r"still running: 5000100 sleep 300$"):
        ship.stop_processes_in(workspace)


def in_the_workspace(
    app: Path,
    command: str,
    *,
    has_terminal: bool = False,
    session_id: int | None = None,
) -> ship.RunningProcess:
    """A process as ship would list it, running in ``app``."""
    return ship.RunningProcess(
        command=command,
        working_directory=str(app),
        parent_process_id=1,
        has_terminal=has_terminal,
        session_id=session_id,
    )


def machine_listing(
    monkeypatch: pytest.MonkeyPatch,
    running: dict[int, ship.RunningProcess],
    on_stop: dict[int, Any],
) -> list[tuple[set[int], int]]:
    """Stand in for the machine: ``running`` is what is listed now.

    A process sent a signal ends then and there, after calling its entry in
    ``on_stop``, if any, which may start others. Returns the signals sent, as
    (process ids, signal) in order.
    """
    sent: list[tuple[set[int], int]] = []

    def running_processes(
        among: Collection[int] | None = None,
    ) -> dict[int, ship.RunningProcess]:
        if among is None:
            return dict(running)
        return {
            process_id: running[process_id]
            for process_id in among
            if process_id in running
        }

    def signal_each(process_ids: Iterable[int], signal_number: int) -> set[int]:
        process_ids = set(process_ids)
        sent.append((process_ids, signal_number))
        for process_id in sorted(process_ids):
            running.pop(process_id, None)
            if process_id in on_stop:
                on_stop[process_id]()
        return set()

    monkeypatch.setattr(ship, "running_processes", running_processes)
    monkeypatch.setattr(ship, "signal_each", signal_each)
    return sent


def test_cleanup_stops_what_starts_in_the_workspace_while_it_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Issue #298: the cleanup waited on only what its first listing found, so
    # a child started in the workspace by a process shutting down was neither
    # stopped nor reported.
    workspace, app, _ = make_workspace(tmp_path)
    running = {5000400: in_the_workspace(app, "server")}

    def start_a_child() -> None:
        running[5000401] = in_the_workspace(app, "child of the server")

    sent = machine_listing(monkeypatch, running, {5000400: start_a_child})

    ship.stop_processes_in(workspace)

    assert sent == [({5000400}, signal.SIGTERM), ({5000401}, signal.SIGTERM)]
    assert running == {}
    assert "stopping 5000401" in capsys.readouterr().out


def test_cleanup_stops_looking_after_its_sweeps_and_reports_what_is_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Someone's supervisor, in their terminal, restarts its worker each time
    # ship stops it: ship must end, and name what is still there.
    workspace, app, _ = make_workspace(tmp_path)
    # Worker n runs as process supervisor + n.
    supervisor = 5000500
    running = {
        supervisor: in_the_workspace(
            app, "supervisor", has_terminal=True, session_id=None
        )
    }
    on_stop: dict[int, Any] = {}

    def start_worker(number: int) -> None:
        """Start worker ``number``; stopping it starts the next."""
        running[supervisor + number] = in_the_workspace(app, f"worker {number}")
        on_stop[supervisor + number] = lambda: start_worker(number + 1)

    start_worker(1)
    sent = machine_listing(monkeypatch, running, on_stop)

    last_worker = ship.STOP_SWEEPS + 1
    with pytest.raises(
        ship.ShipError,
        match=rf"still running: {supervisor} supervisor \(it has a terminal\); "
        rf"{supervisor + last_worker} worker {last_worker}$",
    ):
        ship.stop_processes_in(workspace)
    assert [process_ids for process_ids, _ in sent] == [
        {supervisor + worker} for worker in range(1, last_worker)
    ]


@pytest.mark.parametrize(
    ("script", "silent_one_is_ok", "answer"),
    [
        ("echo listed; exit 1", True, "listed"),
        ("echo listed; exit 1", False, None),
        ("echo listed; echo broken >&2; exit 1", True, None),
        ("echo listed; exit 2", True, None),
    ],
)
def test_only_a_silent_exit_of_one_is_taken_as_an_answer(
    script: str, silent_one_is_ok: bool, answer: str | None
) -> None:
    command = ["sh", "-c", script]
    if answer is None:
        with pytest.raises(ship.ShipError, match="failed"):
            ship.run_quietly(command, silent_one_is_ok=silent_one_is_ok)
    else:
        assert ship.run_quietly(command, silent_one_is_ok=silent_one_is_ok) == answer


def test_a_look_slower_than_the_whole_wait_still_ends_in_the_kill(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Issue #301: on a busy machine one look took longer than the whole
    # wait, and the wait gave up on the clock before it had killed anything.
    monkeypatch.setattr(ship, "STOP_GRACE_SECONDS", 0.05)
    monkeypatch.setattr(ship, "STOP_GIVE_UP_SECONDS", 0.1)
    killed: list[bool] = []

    def is_gone() -> bool:
        if not killed:
            time.sleep(0.2)
        return bool(killed)

    assert ship.wait_until_gone(is_gone, lambda: killed.append(True))
    assert killed == [True]


def test_cleanup_kills_what_ignores_the_stop_when_its_first_look_is_slow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # What #301's ship met: the first look at the found processes outlasted
    # the wait, and they were reported still running, never killed.
    workspace, app, _ = make_workspace(tmp_path)
    ready = app / "ready"
    stubborn = start_detached(
        [
            sys.executable,
            "-c",
            "import pathlib, signal, time; "
            "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            f"pathlib.Path({str(ready)!r}).touch(); time.sleep(300)",
        ],
        cwd=app,
    )
    monkeypatch.setattr(ship, "STOP_GRACE_SECONDS", 0.5)
    monkeypatch.setattr(ship, "STOP_GIVE_UP_SECONDS", 1)
    real_running_processes = ship.running_processes
    looks: list[Collection[int] | None] = []

    def slow_first_look(
        among: Collection[int] | None = None,
    ) -> dict[int, ship.RunningProcess]:
        if among is not None and not looks:
            time.sleep(1.5)
        if among is not None:
            looks.append(among)
        return real_running_processes(among)

    try:
        deadline = time.monotonic() + 10
        while not ready.exists():
            assert time.monotonic() < deadline, "the process never ignored SIGTERM"
            time.sleep(0.05)
        monkeypatch.setattr(ship, "running_processes", slow_first_look)

        ship.stop_processes_in(workspace)

        assert stubborn.wait(timeout=5) == -signal.SIGKILL
    finally:
        stubborn.kill()
        stubborn.wait()


def test_a_killed_process_its_parent_has_not_reaped_counts_as_gone(
    tmp_path: Path,
) -> None:
    # A zombie (killed, not yet waited for by its parent, this test) runs
    # nothing and cannot be killed again: the cleanup does not wait on it.
    workspace, app, _ = make_workspace(tmp_path)
    child = start_detached(["sleep", "300"], cwd=app)
    try:
        assert list(ship.processes_in(workspace)) == [child.pid]
        os.kill(child.pid, signal.SIGKILL)
        deadline = time.monotonic() + 10
        while ship.running_processes([child.pid]):
            assert time.monotonic() < deadline, "the zombie is still taken as running"
            time.sleep(0.05)
        # Still in the process table, unreaped: signal 0 reaches a zombie.
        os.kill(child.pid, 0)
        ship.stop_processes_in(workspace)
        assert ship.processes_in(workspace) == {}
    finally:
        child.kill()
        child.wait()


# A shell that ignores SIGTERM and stays alive until it is itself killed. Its
# sleep ignores SIGTERM too (it inherits the trap). The shell loops on ``wait``
# so that the sleep dying first, which ends a lone ``wait``, does not let the
# shell exit by itself with status 0: only SIGKILL ends it (issue #281). The
# loop starts no process of its own, so nothing is left behind to find.
STUBBORN_SHELL = "trap '' TERM; sleep 300 & while :; do wait; done"
KILL_GAP_SECONDS = 0.2


@pytest.mark.parametrize("shell_killed_first", [True, False], ids=["shell", "sleep"])
def test_cleanup_kills_what_will_not_stop_when_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shell_killed_first: bool
) -> None:
    workspace, app, _ = make_workspace(tmp_path)
    monkeypatch.setattr(ship, "STOP_GRACE_SECONDS", 0.5)
    stubborn = start_detached(["bash", "-c", STUBBORN_SHELL], cwd=app)
    signal_each = ship.signal_each

    def kill_in_the_order_under_test(
        process_ids: Iterable[int], signal_number: int
    ) -> set[int]:
        # ship signals a set, so the order the two are killed in is not fixed;
        # the test fixes it, to cover both.
        if signal_number != signal.SIGKILL:
            return signal_each(process_ids, signal_number)
        ordered = sorted(
            process_ids,
            key=lambda process_id: (process_id == stubborn.pid) != shell_killed_first,
        )
        refused: set[int] = set()
        for process_id in ordered:
            refused |= signal_each([process_id], signal_number)
            # Long enough for the other to notice the first one's death, as it
            # does when the machine is busy; without it the second kill
            # usually lands before the shell has reacted.
            time.sleep(KILL_GAP_SECONDS)
        return refused

    monkeypatch.setattr(ship, "signal_each", kill_in_the_order_under_test)
    try:
        # The sleep starts after the trap is set, and inherits it.
        deadline = time.monotonic() + 10
        while not ship.processes_in(workspace).keys() - {stubborn.pid}:
            assert time.monotonic() < deadline, "the sleep never started"
        ship.stop_processes_in(workspace)

        assert stubborn.wait(timeout=5) == -signal.SIGKILL
        assert ship.processes_in(workspace) == {}
    finally:
        # The whole group, so a failure here leaves no sleep behind either.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(stubborn.pid, signal.SIGKILL)
        stubborn.wait()


def test_a_process_ship_cannot_stop_is_reported_as_left_behind(
    repositories, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    app, canon, workspaces, *_ = repositories
    stand_in(monkeypatch)

    def refuses(workspace: Path) -> None:
        raise ship.ShipError("still running: 4321 ./run dev 127.0.0.1:8547")

    monkeypatch.setattr(ship, "stop_processes_in", refuses)

    status = ship.ship(
        repository_root=app, canon_checkout=canon, temporary_parent=workspaces
    )

    assert status == ship.EXIT_LEFT_BEHIND
    assert "left behind: processes: still running: 4321" in capsys.readouterr().out
    assert_nothing_left(app, canon, workspaces)


def test_an_interrupted_ship_leaves_no_dev_server_running(
    repositories, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The incident in issue #31: the ship stopped during Playwright, and the
    # dev server Playwright had started detached outlived it.
    app, canon, workspaces, *_ = repositories
    stand_in(monkeypatch)
    started: list[subprocess.Popen[bytes]] = []

    def gate_starts_a_server_then_is_stopped(
        app_worktree: Path, environment: dict[str, str], *, deploy: bool
    ) -> str:
        started.append(start_detached(["sleep", "300"], cwd=app_worktree))
        raise ship.Interrupted("SIGTERM")

    monkeypatch.setattr(ship, "run_gate", gate_starts_a_server_then_is_stopped)
    try:
        status = ship.ship(
            repository_root=app, canon_checkout=canon, temporary_parent=workspaces
        )

        assert status == ship.EXIT_INTERRUPTED
        assert started[0].wait(timeout=5) == -signal.SIGTERM
        assert_nothing_left(app, canon, workspaces)
    finally:
        for process in started:
            process.kill()
            process.wait()


def test_processes_are_read_from_proc_where_there_is_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Linux's way (CI's containers may have no ps), checked on any machine.
    workspace, app, elsewhere = make_workspace(tmp_path)
    proc = tmp_path / "proc"

    def fake_process(
        name: str,
        state: str,
        cwd: Path,
        *arguments: str,
        parent: int = 1,
        terminal: int = 0,
        session: int = 1,
    ) -> None:
        entry = proc / name
        entry.mkdir(parents=True)
        (entry / "stat").write_text(
            f"{name} (a (strange) name) {state} {parent} 1 {session} {terminal} 0\n"
        )
        (entry / "cmdline").write_bytes(
            b"".join(f"{argument}\0".encode() for argument in arguments)
        )
        (entry / "cwd").symlink_to(cwd)

    # Above Linux's largest process id, so no real process is one of these;
    # except ship's parent and grandparent, whose command lines name the
    # workspace and which must not be found.
    fake_process("self", "R", elsewhere, "python")
    fake_process("5000100", "S", app, "sleep", "300")
    fake_process("5000101", "Z", app, "sleep", "300")
    fake_process("5000102", "S", elsewhere, "python", str(app / "serve.py"))
    fake_process("5000103", "S", elsewhere, "sleep", "300")
    fake_process("5000104", "S", app, "-zsh", terminal=34816, session=5000104)
    fake_process(str(os.getppid()), "S", app, "bash", str(app), parent=5000200)
    fake_process("5000200", "S", app, "bash", str(app))
    monkeypatch.setattr(ship, "PROC", proc)

    found = ship.processes_in(workspace)

    assert found == {
        5000100: ship.RunningProcess("sleep 300", str(app), 1, False, session_id=1),
        5000102: ship.RunningProcess(
            f"python {app / 'serve.py'}", str(elsewhere), 1, False, session_id=1
        ),
        5000104: ship.RunningProcess("-zsh", str(app), 1, True, session_id=5000104),
    }


def test_a_killed_ships_processes_are_stopped_by_the_next(
    repositories, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A ship killed outright runs no cleanup; the next one finds what it left.
    app, canon, workspaces, *_ = repositories
    stale = workspaces / f"{ship.WORKSPACE_PREFIX}killed" / "app"
    stale.parent.mkdir()
    git(app, "worktree", "add", "--quiet", "--detach", str(stale), "HEAD")
    left_running = start_detached(["sleep", "300"], cwd=stale)
    stand_in(monkeypatch)
    try:
        ship.ship(
            repository_root=app, canon_checkout=canon, temporary_parent=workspaces
        )

        assert left_running.wait(timeout=5) == -signal.SIGTERM
        assert_nothing_left(app, canon, workspaces)
    finally:
        left_running.kill()
        left_running.wait()


def test_a_workspace_is_named_only_by_a_whole_path(tmp_path: Path) -> None:
    workspace, *_ = make_workspace(tmp_path)
    pattern = ship.workspace_pattern(workspace)

    for named in (
        f"{workspace}",
        f"python {workspace}/app/serve.py",
        f"server --root={workspace}/app",
        f"bash -c '{workspace}/app/run dev'",
        f'"{workspace}"',
    ):
        assert pattern.search(named), named
    for not_named in (
        f"tail /other{workspace}/app/log",
        f"ls {workspace}-other/app",
        f"ls {workspace}x",
    ):
        assert not pattern.search(not_named), not_named


def test_a_workspace_named_through_a_link_is_found_where_it_resolves(
    tmp_path: Path,
) -> None:
    # On macOS ship names /tmp/tarmar-ship-..., and the kernel reports the
    # working directory of what runs there as /private/tmp/tarmar-ship-...
    real_parent = tmp_path / "real"
    real_parent.mkdir()
    workspace, app, _ = make_workspace(real_parent)
    linked_parent = tmp_path / "linked"
    linked_parent.symlink_to(real_parent)
    running = start_detached(["sleep", "300"], cwd=app)
    try:
        found = ship.processes_in(linked_parent / workspace.name)

        assert list(found) == [running.pid]
        assert found[running.pid].working_directory == str(app)
    finally:
        running.kill()
        running.wait()


def test_cleanup_never_stops_what_started_ship(tmp_path: Path) -> None:
    # A shell whose command names the workspace (ls it, then ./run ship).
    workspace, *_ = make_workspace(tmp_path)
    ship_code = (
        f"import sys; sys.path.insert(0, {str(Path(ship.__file__).parent)!r}); "
        "import ship; from pathlib import Path; "
        f"ship.stop_processes_in(Path({str(workspace)!r})); print('survived')"
    )
    shell_command = (
        f": {shlex.quote(str(workspace))}; "
        f"{shlex.quote(sys.executable)} -c {shlex.quote(ship_code)}; exit $?"
    )

    finished = subprocess.run(
        ["bash", "-c", shell_command], capture_output=True, text=True, timeout=60
    )

    assert finished.returncode == 0, finished.stderr
    assert "survived" in finished.stdout


def test_cleanup_reports_a_process_with_a_terminal_and_leaves_it(
    tmp_path: Path,
) -> None:
    # Someone's shell, cd'd into the workspace: stopping it would close their
    # terminal.
    workspace, app, _ = make_workspace(tmp_path)
    controller, terminal = os.openpty()

    def take_the_terminal() -> None:
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)

    shell = subprocess.Popen(
        ["sleep", "300"],
        cwd=app,
        stdin=terminal,
        stdout=terminal,
        stderr=terminal,
        start_new_session=True,
        preexec_fn=take_the_terminal,
    )
    try:
        assert ship.processes_in(workspace)[shell.pid].has_terminal

        with pytest.raises(ship.ShipError, match=rf"{shell.pid} .*it has a terminal"):
            ship.stop_processes_in(workspace)

        assert shell.poll() is None
    finally:
        shell.kill()
        shell.wait()
        os.close(controller)
        os.close(terminal)


def test_an_interrupted_gate_leaves_its_detached_server_to_the_cleanup(
    tmp_path: Path,
) -> None:
    # The real run_gate, interrupted while its stand-in gate runs a server the
    # way Playwright does. Stopping the gate's group misses the server (the
    # cause of issue #31); the workspace cleanup stops it.
    workspace, app, _ = make_workspace(tmp_path)
    server_id_file = app / "server.pid"
    (app / "start_server.py").write_text(
        "import pathlib, subprocess\n"
        "server = subprocess.Popen(['sleep', '300'], start_new_session=True)\n"
        f"pathlib.Path({str(server_id_file)!r}).write_text(str(server.pid))\n",
        encoding="utf-8",
    )
    write_script(
        app, "run", f"{shlex.quote(sys.executable)} start_server.py\nexec sleep 300"
    )

    def both_sleeps_run() -> bool:
        # The server has recorded itself and start_server.py has exited, so
        # all that runs is the server and the gate's own sleep.
        found = ship.processes_in(workspace)
        return server_id_file.exists() and [
            process.command for process in found.values()
        ] == ["sleep 300", "sleep 300"]

    gate_returned = threading.Event()

    def interrupt_once_both_run() -> None:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not both_sleeps_run():
            if gate_returned.wait(0.1):
                return
        if not gate_returned.is_set():
            os.kill(os.getpid(), signal.SIGUSR1)

    previous = signal.signal(signal.SIGUSR1, ship.raise_interrupted)
    interrupter = threading.Thread(target=interrupt_once_both_run, daemon=True)
    try:
        interrupter.start()
        with pytest.raises(ship.Interrupted):
            try:
                ship.run_gate(app, dict(os.environ), deploy=True)
            finally:
                gate_returned.set()
        server_id = int(server_id_file.read_text())

        assert list(ship.processes_in(workspace)) == [server_id]
        ship.stop_processes_in(workspace)
        assert ship.processes_in(workspace) == {}
    finally:
        # The thread has signalled or never will before the handler goes, so
        # a late SIGUSR1 cannot reach the default handler and end the worker.
        gate_returned.set()
        interrupter.join()
        signal.signal(signal.SIGUSR1, previous)
        if server_id_file.exists():
            with contextlib.suppress(ProcessLookupError):
                os.kill(int(server_id_file.read_text()), signal.SIGKILL)


def test_cleanup_stops_its_own_sessions_terminal_holders_but_not_others(
    tmp_path: Path,
) -> None:
    # Ship run from a terminal: what uv sync or npm ci started shares that
    # terminal and is ship's to stop. A shell in another terminal is not.
    workspace, app, elsewhere = make_workspace(tmp_path)
    ships_controller, ships_terminal = os.openpty()
    others_controller, others_terminal = os.openpty()

    def take_the_terminal() -> None:
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)

    others_shell = subprocess.Popen(
        ["sleep", "300"],
        cwd=app,
        stdin=others_terminal,
        start_new_session=True,
        preexec_fn=take_the_terminal,
    )
    ship_code = f"""
import json, subprocess, sys
sys.path.insert(0, {str(Path(ship.__file__).parent)!r})
import ship
from pathlib import Path
workspace = Path({str(workspace)!r})
install_script = subprocess.Popen(["sleep", "300"], cwd=workspace / "app")
seen = ship.running_processes([install_script.pid])[install_script.pid]
try:
    ship.stop_processes_in(workspace)
    reported = ""
except ship.ShipError as failure:
    reported = str(failure)
print(json.dumps({{
    "install_script": install_script.pid,
    "install_script_has_terminal": seen.has_terminal,
    "install_script_exit": install_script.wait(timeout=5),
    "reported": reported,
}}))
"""
    # Ship in a session of its own, with its own terminal.
    shipping = subprocess.run(
        [sys.executable, "-c", ship_code],
        cwd=elsewhere,
        stdin=ships_terminal,
        capture_output=True,
        text=True,
        start_new_session=True,
        preexec_fn=take_the_terminal,
        timeout=60,
    )
    try:
        assert shipping.returncode == 0, shipping.stderr
        outcome = json.loads(shipping.stdout.splitlines()[-1])
        assert outcome["install_script_has_terminal"]
        assert outcome["install_script_exit"] == -signal.SIGTERM
        assert (
            f"{others_shell.pid} sleep 300 (it has a terminal)" in outcome["reported"]
        )
        assert str(outcome["install_script"]) not in outcome["reported"]
        assert others_shell.poll() is None
    finally:
        others_shell.kill()
        others_shell.wait()
        for descriptor in (
            ships_controller,
            ships_terminal,
            others_controller,
            others_terminal,
        ):
            os.close(descriptor)


def test_a_session_ship_may_not_read_is_not_taken_for_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # getsid can refuse; the process is then reported, not signalled, and the
    # refusal does not escape the cleanup (or remove_stale_worktrees).
    workspace, app, _ = make_workspace(tmp_path)
    listings = {
        "lsof": f"p5000100\nfcwd\nn{app}\np5000101\nfcwd\nn{app}\n",
        "ps": "5000100 1 Ss ttys009 -zsh\n5000101 1 S ?? sleep 300\n",
    }
    monkeypatch.setattr(ship, "run_quietly", lambda command, **_: listings[command[0]])
    real_getsid = os.getsid

    def getsid(process_id: int) -> int:
        if process_id == 5000100:
            raise PermissionError(1, "Operation not permitted")
        return 7 if process_id == 5000101 else real_getsid(process_id)

    monkeypatch.setattr(ship.os, "getsid", getsid)
    monkeypatch.setattr(ship, "PROC", tmp_path / "no-proc")

    assert ship.processes_from_ps() == {
        5000100: ship.RunningProcess("-zsh", str(app), 1, True, session_id=None),
        5000101: ship.RunningProcess("sleep 300", str(app), 1, False, session_id=7),
    }
    listings["ps"] = "5000100 1 Ss ttys009 -zsh\n"
    with pytest.raises(ship.ShipError, match=r"5000100 -zsh \(it has a terminal\)"):
        ship.stop_processes_in(workspace)


def ps_listing_processes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, ps: str, lsof: str = ""
) -> dict[int, ship.RunningProcess]:
    """What ``processes_from_ps`` makes of a ``ps`` listing, every session 7."""
    listings = {"lsof": lsof, "ps": ps}
    monkeypatch.setattr(ship, "run_quietly", lambda command, **_: listings[command[0]])
    monkeypatch.setattr(ship.os, "getsid", lambda process_id: 7)
    monkeypatch.setattr(ship, "PROC", tmp_path / "no-proc")
    return ship.processes_from_ps()


def test_a_command_line_holding_a_newline_is_one_process_in_the_ps_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ps prints an argument's newline as is, so the command spans more lines
    # and the later ones start with the argument's remainder, not a process
    # id. The remainder is joined to its command; it is not a process, and
    # it must not stop the cleanup (a cleanup that died here left the
    # workspace behind on 2026-10-14).
    _workspace, app, _ = make_workspace(tmp_path)
    assert ps_listing_processes(
        monkeypatch,
        tmp_path,
        ps=(
            '5000100 1 S ?? npm exec playwright test NOTE="first\n'
            'second", PATH=/usr/bin TERM=xterm LANG=C\n'
            "5000101 1 S ?? sleep 300\n"
        ),
        lsof=f"p5000100\nfcwd\nn{app}\n",
    ) == {
        5000100: ship.RunningProcess(
            'npm exec playwright test NOTE="first second", PATH=/usr/bin '
            "TERM=xterm LANG=C",
            str(app),
            1,
            False,
            session_id=7,
        ),
        5000101: ship.RunningProcess("sleep 300", "", 1, False, session_id=7),
    }


@pytest.mark.parametrize(
    "remainder",
    [
        "2 > /dev/null",  # digits, too few fields for a row
        "5 apples and oranges",  # digits, a parent that is not a number
        "0 3 * * * /usr/bin/true",  # crontab text: process id 0 is never a row
        "1 1 S ?? /sbin/launchd",  # the shape of a row, naming a listed process
        "5000099 1 S ?? sh",  # the shape of a row, naming a listed zombie
    ],
)
def test_a_remainder_that_starts_with_digits_is_still_a_remainder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, remainder: str
) -> None:
    assert ps_listing_processes(
        monkeypatch,
        tmp_path,
        ps=(
            "1 0 Ss ?? /sbin/launchd\n5000099 1 Z ?? sh\n"
            f"5000100 1 S ?? sh -c echo\n{remainder}\n"
        ),
    ) == {
        1: ship.RunningProcess("/sbin/launchd", "", 0, False, session_id=7),
        5000100: ship.RunningProcess(
            f"sh -c echo {remainder}", "", 1, False, session_id=7
        ),
    }


def test_a_remainder_after_a_zombie_is_dropped_and_names_no_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The zombie is left out, so its remainder has no command to join; it
    # must not attach to the live process before it, which the workspace
    # path in it would otherwise mark as the workspace's to stop.
    workspace, app, _ = make_workspace(tmp_path)
    running = ps_listing_processes(
        monkeypatch,
        tmp_path,
        ps=f"5000100 1 S ?? sleep 300\n5000101 1 Z ?? sh -c echo\n{app}/manage.py\n",
    )
    assert running == {
        5000100: ship.RunningProcess("sleep 300", "", 1, False, session_id=7)
    }
    monkeypatch.setattr(ship, "processes_from_ps", lambda among=None: running)
    assert ship.processes_in(workspace) == {}


def test_a_workspace_path_after_the_newline_still_marks_the_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, app, _ = make_workspace(tmp_path)
    running = ps_listing_processes(
        monkeypatch,
        tmp_path,
        ps=f"5000100 1 S ?? python -c print\n{app}/manage.py runserver\n",
    )
    monkeypatch.setattr(ship, "processes_from_ps", lambda among=None: running)
    assert list(ship.processes_in(workspace)) == [5000100]


# ---- Reusing a gate record (issue #488) ----

EXPECTED_STEPS = gate.format_step_names(
    [
        step.name
        for step in gate.gate_steps(
            e2e_port=gate.DEFAULT_E2E_PORT,
            default_canon_e2e_port=gate.DEFAULT_CANON_E2E_PORT,
            canon_name=gate.TARMAR_CANON_NAME,
            postgres_url=gate.DEFAULT_GATE_POSTGRES_URL,
        )
    ]
)
NOW = datetime(2026, 12, 24, 18, 0, 0, tzinfo=UTC)
TARGET = ship.ReuseTarget(
    tree="1" * 40,
    canon_commit="2" * 40,
    host="quantumfoam",
    toolchain=TOOLCHAIN,
    steps=EXPECTED_STEPS,
)
CANDIDATE = "3" * 40


def reusable_fields(**changes: str) -> dict[str, str]:
    """A record's fields that may be reused for TARGET at NOW, with ``changes``."""
    fields = {
        gate.RECORD_GATE: gate.GATE_PASS,
        gate.RECORD_COMMIT: CANDIDATE,
        gate.RECORD_TREE: TARGET.tree,
        gate.RECORD_RECORDED: gate.format_record_time(NOW - timedelta(hours=3)),
        gate.RECORD_HOST: TARGET.host,
        gate.RECORD_TOOLCHAIN: TARGET.toolchain,
        gate.RECORD_WORKTREE: gate.WORKTREE_FRESH,
        gate.RECORD_ENVIRONMENT: gate.ENVIRONMENT_ALLOWLISTED,
        gate.RECORD_INSTALLED: gate.RECORD_INSTALLED_BY_GATE,
        gate.RECORD_CANON: gate.TARMAR_CANON_NAME,
        gate.RECORD_CANON_COMMIT: TARGET.canon_commit,
        gate.RECORD_STEPS: TARGET.steps,
    }
    fields.update({key.replace("_", "-"): value for key, value in changes.items()})
    return fields


def test_a_record_that_keeps_every_rule_may_be_reused() -> None:
    assert ship.reuse_refusal(CANDIDATE, reusable_fields(), TARGET, NOW) == ""


@pytest.mark.parametrize(
    "changes",
    [
        {"commit": "4" * 40},
        {"gate": "fail"},
        {"tree": "5" * 40},
        {"canon": gate.DEFAULT_CANON_NAME},
        {"canon_commit": "6" * 40},
        {"worktree": gate.WORKTREE_USED},
        {"environment": "inherited"},
        {"installed": gate.RECORD_INSTALLED_AS_FOUND},
        {"host": "elsewhere"},
        {"toolchain": "python 3.14.1, node v26.0.0, postgres 16.9, pango 1.58.2"},
        {"steps": "ruff, pyright"},
        {"recorded": gate.format_record_time(NOW - timedelta(hours=25))},
        {"recorded": gate.format_record_time(NOW + timedelta(minutes=5))},
        {"recorded": "yesterday"},
    ],
    ids=lambda changes: next(iter(changes)),
)
def test_each_rule_on_its_own_stops_a_reuse(changes: dict[str, str]) -> None:
    assert ship.reuse_refusal(CANDIDATE, reusable_fields(**changes), TARGET, NOW)


@pytest.mark.parametrize(
    "missing",
    [
        gate.RECORD_TREE,
        gate.RECORD_WORKTREE,
        gate.RECORD_ENVIRONMENT,
        gate.RECORD_INSTALLED,
    ],
)
def test_a_record_made_before_these_fields_is_never_reused(missing: str) -> None:
    fields = reusable_fields()
    del fields[missing]
    assert ship.reuse_refusal(CANDIDATE, fields, TARGET, NOW)


def test_a_toolchain_with_an_unread_version_is_never_reused() -> None:
    unread = (
        f"python 3.14.0, node {gate.TOOLCHAIN_UNKNOWN}, postgres 16.9, pango 1.58.2"
    )
    target = dataclasses.replace(TARGET, toolchain=unread)
    fields = reusable_fields(toolchain=unread)
    assert ship.reuse_refusal(CANDIDATE, fields, target, NOW)


def test_a_derived_record_names_the_merge_and_keeps_the_original_time() -> None:
    original = gate.format_gate_record(list(reusable_fields().items()))
    merge = "7" * 40
    reused_at = NOW + timedelta(hours=1)

    derived = gate.parse_gate_record(
        ship.derived_record(
            original, commit_sha=merge, reused_from=CANDIDATE, reused_at=reused_at
        )
    )

    assert derived == {
        **reusable_fields(),
        gate.RECORD_COMMIT: merge,
        gate.RECORD_REUSED_FROM: CANDIDATE,
        gate.RECORD_REUSED: gate.format_record_time(reused_at),
    }


def merge_a_pull_request(tmp_path: Path, *, change: bool = True) -> tuple[str, str]:
    """Merge a pull request into the app's origin, as GitHub's merge button does.

    Args:
        tmp_path: The test's folder, holding the app's other clone.
        change: False for a pull request whose commit changes nothing, so the
            merge's tree is its first parent's too.

    Returns:
        The merge commit and the pull request's head.
    """
    elsewhere = tmp_path / "app-elsewhere"
    git(elsewhere, "checkout", "--quiet", "-b", "488-the-pull-request")
    if change:
        commit(elsewhere, "the pull request's change")
    else:
        git(elsewhere, "commit", "--quiet", "--allow-empty", "-m", "no change")
    head = git(elsewhere, "rev-parse", "HEAD")
    git(elsewhere, "push", "--quiet", "origin", "488-the-pull-request")
    git(elsewhere, "checkout", "--quiet", "main")
    git(elsewhere, "merge", "--quiet", "--no-ff", "-m", "Merge #7", head)
    git(elsewhere, "push", "--quiet", "origin", "main")
    return git(elsewhere, "rev-parse", "HEAD"), head


def record_a_pass(
    app: Path, canon_origin: Path, commit_sha: str, **changes: str
) -> str:
    """Push a reusable gate record for ``commit_sha`` from ``app``, as the gate does."""
    git(app, "fetch", "--quiet", "origin")
    fields = reusable_fields(
        **{
            "commit": commit_sha,
            "tree": git(app, "rev-parse", f"{commit_sha}^{{tree}}"),
            "recorded": gate.format_record_time(datetime.now(UTC) - timedelta(hours=1)),
            "host": gate.this_host(),
            "canon_commit": git(canon_origin, "rev-parse", "main"),
            **changes,
        }
    )
    body = gate.format_gate_record(list(fields.items()))
    gate.write_gate_note(app, commit_sha, body)
    assert gate.push_gate_notes(app).returncode == 0
    return body


def github_names_the_pull_request(
    monkeypatch: pytest.MonkeyPatch, merge: str, head: str
) -> None:
    """gh api answers that ``merge`` is pull request #7's merge, of ``head``."""
    pulls = [{"number": 7, "merge_commit_sha": merge, "head": {"sha": head}}]
    monkeypatch.setattr(
        ship,
        "gh_api",
        lambda repository: lambda path: pulls if path.endswith("/pulls") else {},
    )


def deploy_starts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stand in for gh starting Deploy; returns the commits it was started for."""
    started: list[str] = []

    def dispatch(repository_root: Path, commit_sha: str) -> str:
        started.append(commit_sha)
        return "https://github.com/smarks/tarmar-studio/actions/runs/555"

    monkeypatch.setattr(gate, "dispatch_deploy_workflow", dispatch)
    return started


def origin_record(origin: Path, commit_sha: str) -> dict[str, str]:
    """The gate record origin holds for ``commit_sha``."""
    return gate.parse_gate_record(
        git(origin, "notes", "--ref=gate", "show", commit_sha)
    )


def test_a_merge_reuses_its_pull_requests_record_without_gating(
    repositories, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, canon, workspaces, app_origin, canon_origin = repositories
    merge, head = merge_a_pull_request(tmp_path)
    original = record_a_pass(app, canon_origin, head)
    seen = stand_in(monkeypatch)
    github_names_the_pull_request(monkeypatch, merge, head)
    started = deploy_starts(monkeypatch)

    status = ship.ship(
        repository_root=app, canon_checkout=canon, temporary_parent=workspaces
    )

    assert status == ship.EXIT_LIVE
    assert "gated" not in seen
    assert seen["steps"] == []
    assert started == [merge]
    assert seen["followed"] == "555"
    derived = origin_record(app_origin, merge)
    assert derived[gate.RECORD_COMMIT] == merge
    assert derived[gate.RECORD_REUSED_FROM] == head
    kept = gate.parse_gate_record(original)
    assert derived[gate.RECORD_RECORDED] == kept[gate.RECORD_RECORDED]
    assert_nothing_left(app, canon, workspaces)


def test_a_record_on_mains_head_itself_is_used_as_it_is(
    repositories, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, canon, workspaces, app_origin, canon_origin = repositories
    merge, _ = merge_a_pull_request(tmp_path)
    original = record_a_pass(app, canon_origin, merge)
    seen = stand_in(monkeypatch)
    started = deploy_starts(monkeypatch)

    status = ship.ship(
        repository_root=app, canon_checkout=canon, temporary_parent=workspaces
    )

    assert status == ship.EXIT_LIVE
    assert "gated" not in seen
    assert seen["steps"] == []
    assert started == [merge]
    assert origin_record(app_origin, merge) == gate.parse_gate_record(original)


def test_mains_previous_commit_is_never_a_candidate(
    repositories, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A pull request that changed nothing leaves the merge with its first
    # parent's tree; that parent's record still does not stand for it.
    app, canon, workspaces, _, canon_origin = repositories
    merge, head = merge_a_pull_request(tmp_path, change=False)
    parent = git(tmp_path / "app-elsewhere", "rev-parse", f"{merge}^1")
    record_a_pass(app, canon_origin, parent)
    seen = stand_in(monkeypatch)
    github_names_the_pull_request(monkeypatch, merge, head)

    status = ship.ship(
        repository_root=app, canon_checkout=canon, temporary_parent=workspaces
    )

    assert status == ship.EXIT_LIVE
    assert seen["gated"] == merge


def test_a_squash_merge_reuses_its_head_after_the_branch_is_gone(
    repositories, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, canon, workspaces, app_origin, canon_origin = repositories
    elsewhere = tmp_path / "app-elsewhere"
    git(elsewhere, "checkout", "--quiet", "-b", "488-squashed")
    commit(elsewhere, "the pull request's change")
    head = git(elsewhere, "rev-parse", "HEAD")
    git(elsewhere, "push", "--quiet", "origin", "488-squashed")
    record_a_pass(app, canon_origin, head)
    git(elsewhere, "checkout", "--quiet", "main")
    git(elsewhere, "merge", "--quiet", "--squash", head)
    git(elsewhere, "commit", "--quiet", "-m", "Squashed #7")
    squash = git(elsewhere, "rev-parse", "HEAD")
    git(elsewhere, "push", "--quiet", "origin", "main", ":488-squashed")
    # The checkout fetched the branch while it lived, then forgets the head.
    git(app, "fetch", "--quiet", "--prune", "origin")
    seen = stand_in(monkeypatch)
    github_names_the_pull_request(monkeypatch, squash, head)
    started = deploy_starts(monkeypatch)

    status = ship.ship(
        repository_root=app, canon_checkout=canon, temporary_parent=workspaces
    )

    assert status == ship.EXIT_LIVE
    assert "gated" not in seen
    assert seen["steps"] == []
    assert started == [squash]
    assert origin_record(app_origin, squash)[gate.RECORD_REUSED_FROM] == head


@pytest.mark.parametrize(
    ("why", "said"),
    [
        ("notes fetch fails", "no gate records could be fetched from origin"),
        ("toolchain unread", "this machine's toolchain could not all be read"),
        ("regate", ""),
        ("rehearse", ""),
    ],
)
def test_ship_gates_when_it_may_not_reuse(
    repositories,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    why: str,
    said: str,
) -> None:
    app, canon, workspaces, _, canon_origin = repositories
    merge, head = merge_a_pull_request(tmp_path)
    record_a_pass(app, canon_origin, head)
    seen = stand_in(monkeypatch)
    github_names_the_pull_request(monkeypatch, merge, head)
    if why == "notes fetch fails":
        monkeypatch.setattr(gate, "fetch_gate_notes", lambda *arguments: False)
    elif why == "toolchain unread":
        unread = TOOLCHAIN.replace("v26.0.0", gate.TOOLCHAIN_UNKNOWN)
        monkeypatch.setattr(gate, "read_toolchain", lambda **_choices: unread)

    status = ship.ship(
        repository_root=app,
        canon_checkout=canon,
        deploy=why != "rehearse",
        regate=why == "regate",
        temporary_parent=workspaces,
    )

    assert status == ship.EXIT_LIVE
    assert seen["gated"] == merge
    out = capsys.readouterr().out
    assert said in out
    assert "reusing" not in out.replace("not reusing", "")
    assert_nothing_left(app, canon, workspaces)


def test_a_record_naming_the_merges_tree_on_a_head_that_lacks_it_is_refused(
    repositories,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Main moved before the merge, so the merge holds a tree its pull
    # request's head never did. A record on the head whose tree line names the
    # merge's tree is not taken: the head's own tree is read.
    app, canon, workspaces, _, canon_origin = repositories
    elsewhere = tmp_path / "app-elsewhere"
    git(elsewhere, "checkout", "--quiet", "-b", "488-behind-main")
    commit(elsewhere, "the pull request's change")
    head = git(elsewhere, "rev-parse", "HEAD")
    git(elsewhere, "push", "--quiet", "origin", "488-behind-main")
    git(elsewhere, "checkout", "--quiet", "main")
    (elsewhere / "meanwhile.txt").write_text("merged meanwhile\n", encoding="utf-8")
    git(elsewhere, "add", "meanwhile.txt")
    git(elsewhere, "commit", "--quiet", "-m", "merged meanwhile")
    git(elsewhere, "merge", "--quiet", "--no-ff", "-m", "Merge #7", head)
    git(elsewhere, "push", "--quiet", "origin", "main")
    merge = git(elsewhere, "rev-parse", "HEAD")
    git(app, "fetch", "--quiet", "origin")
    merge_tree = git(app, "rev-parse", f"{merge}^{{tree}}")
    assert git(app, "rev-parse", f"{head}^{{tree}}") != merge_tree
    record_a_pass(app, canon_origin, head, tree=merge_tree)
    seen = stand_in(monkeypatch)
    github_names_the_pull_request(monkeypatch, merge, head)

    status = ship.ship(
        repository_root=app, canon_checkout=canon, temporary_parent=workspaces
    )

    assert status == ship.EXIT_LIVE
    assert seen["gated"] == merge
    assert f"not reusing {head}'s record: its tree is not {merge}'s" in (
        capsys.readouterr().out
    )


@pytest.mark.parametrize(
    "reply",
    [
        [{"number": 7, "merge_commit_sha": "MERGE"}],
        [{"number": 7, "merge_commit_sha": "MERGE", "head": None}],
        {"message": "Not Found"},
    ],
    ids=["no head", "head is null", "not a list"],
)
def test_a_reply_from_github_of_another_shape_leaves_mains_head_alone(
    repositories,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    reply: Any,
) -> None:
    app, canon, workspaces, _, canon_origin = repositories
    merge, head = merge_a_pull_request(tmp_path)
    record_a_pass(app, canon_origin, head)
    seen = stand_in(monkeypatch)
    answer = json.loads(json.dumps(reply).replace("MERGE", merge))
    monkeypatch.setattr(ship, "gh_api", lambda repository: lambda path: answer)

    status = ship.ship(
        repository_root=app, canon_checkout=canon, temporary_parent=workspaces
    )

    assert status == ship.EXIT_LIVE
    assert seen["gated"] == merge
    assert f"could not ask GitHub which pull request {merge} merged" in (
        capsys.readouterr().out
    )


def test_deploy_sh_accepts_a_derived_record(
    repositories, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, canon, workspaces, _, canon_origin = repositories
    merge, head = merge_a_pull_request(tmp_path)
    record_a_pass(app, canon_origin, head)
    stand_in(monkeypatch)
    github_names_the_pull_request(monkeypatch, merge, head)
    deploy_starts(monkeypatch)
    assert (
        ship.ship(
            repository_root=app, canon_checkout=canon, temporary_parent=workspaces
        )
        == ship.EXIT_LIVE
    )
    host = tmp_path / "deploy-host"
    git(tmp_path, "clone", "--quiet", str(app_origin_of(app)), str(host))

    asked = subprocess.run(
        [
            "bash",
            "-c",
            'set -e; source "$1"; has_passing_tarmar_record "$2"',
            "deploy-function",
            str(ship.REPOSITORY_ROOT / "deploy.sh"),
            merge,
        ],
        cwd=host,
        env={
            **os.environ,
            "TARMAR_APP_DIR": str(host),
            "TARMAR_LOCAL_BIN": str(tmp_path / "bin"),
            "TARMAR_UPSTREAM_CONF": str(tmp_path / "upstream.conf"),
        },
        capture_output=True,
        text=True,
    )

    assert asked.returncode == 0, asked.stderr


def app_origin_of(app: Path) -> Path:
    """The bare origin the app checkout pushes to."""
    return Path(git(app, "remote", "get-url", "origin"))
