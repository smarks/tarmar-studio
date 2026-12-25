#!/usr/bin/env python
"""Deploy the head of main, completely, in one command: ``./run ship``.

A deploy needs the suites run on the exact commit at the head of main, with
the Tarmar canon at the head of its own main, and a record of the pass pushed
for deploy.sh (issue #576); the gate then starts the Deploy workflow (Spencer,
2026-10-10). Doing that by hand meant a clean checkout of main, a provisioned
environment, the canon checkout brought up to date, the right
TARMAR_CANON_DIR, and watching the run the gate started. This does all of it:

1. checks gh is logged in, and clears away anything an earlier, killed ship
   left behind, processes included;
2. fetches main here and in the canon checkout;
3. makes a detached worktree of each at their heads, in a temporary
   directory, so no checkout anyone is working in is touched;
4. provisions the app worktree (uv sync, npm ci);
5. runs ``./run gate`` there against the canon worktree, which records the
   pass and starts Deploy;
6. follows that Deploy run to the end, then reads its log for what it did:
   deployed, already up to date, or stood down because main moved on;
7. stops anything still running from inside the temporary directory (the
   dev server Playwright starts is outside the gate's process group), then
   removes both worktrees and the directory, whatever happened, including
   Ctrl-C or a closed terminal.

Exit status: 0 when the commit is live (deployed now, or already); 1 when
nothing was deployed (a check failed, the gate failed, Deploy failed or stood
down); 3 when the deploy result stands but something could not be removed or
stopped; 4 when GitHub stopped answering while the Deploy run was being
followed, so whether it deployed is not known; 130 when interrupted.
Before step 3, ship looks for a record it may reuse instead (issue #488): on
main's head, or on the head of the pull request merged as it, passed on the
same tree, canon, machine and toolchain, from a fresh worktree, within
``REUSE_MAX_AGE``, with the gate's own steps. A record on the pull request's
head is copied onto main's head; then Deploy starts and is followed, with no
worktree made and no gate run. ``--regate`` runs the gate anyway.

``--rehearse`` does everything but start Deploy: the full gate runs and its
pass is recorded, and production is not touched. ``--rehearse --ref COMMIT``
gates that commit instead of main's head, the same way; it must be on one of
origin's branches. It is the gate a pull request's head gets before it merges.

Provisioning and the gate run with only the caller's variables named in
``ENVIRONMENT_NAMES``, so nothing else in the caller's shell can change what
the suites test (issue #488). Sign-ins go only where they are used: the ssh
agent to the gate, for pushing its record, and gh's tokens to a gate that
starts Deploy.
"""

import contextlib
import dataclasses
import fcntl
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
from collections.abc import Callable, Collection, Iterable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import gate
import proven_tree
from exit_status import CTRL_C_STATUS, shell_status

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
CANON_DIR_ENV = "TARMAR_CANON_DIR"
# Where the canon checkout lives on the Mac unless TARMAR_CANON_DIR says.
DEFAULT_CANON_CHECKOUT = Path.home() / "dev" / "tarmar-canon"
BRANCH = gate.DEPLOY_BRANCH
WORKSPACE_PREFIX = "tarmar-ship-"
# Held for the whole of a ship; a workspace whose lock can be taken belongs to
# a ship that is no longer running.
LOCK_NAME = ".ship.lock"
# Where Playwright keeps a failed test's trace (playwright.config.js). The
# gate's worktree goes when the ship ends, and a trace inside it went too
# (issue #376), so a ship keeps them in the checkout it was started from, in a
# folder of its own: Playwright empties test-results before every run there.
E2E_OUTPUT_DIR_ENV = "E2E_OUTPUT_DIR"
KEPT_E2E_OUTPUT = Path("test-results-ship")
# Short, so the sockets Chromium makes under TMPDIR stay within macOS's
# 104-character limit on socket paths.
DEFAULT_TEMPORARY_PARENT = Path("/tmp")
# The only variables of the caller's that reach provisioning and the gate,
# each when it is set (issue #488). Anything else in the caller's shell could
# change what the suites test without the record saying so: PYTEST_ADDOPTS
# with a -k, DATABASE_URL, TARMAR_DOTENV_PATH, CI. The shell's basics, where
# gh keeps its settings, and the gate's own Postgres; ``./run`` adds the
# Homebrew library path. uv's cache and Playwright's browsers live under HOME.
ENVIRONMENT_NAMES = (
    "PATH",
    "HOME",
    "USER",
    "LANG",
    "TERM",
    "GH_HOST",
    "GH_CONFIG_DIR",
    gate.GATE_POSTGRES_URL_ENV,
)
# Sign-ins, which only the gate gets, and only for what it does with them.
# The gate pushes its record to origin with git over ssh, which may need the
# ssh agent; provisioning fetches nothing that needs a sign-in (uv.lock's git
# sources are https, npm's registry is public).
GIT_SIGN_IN_NAMES = ("SSH_AUTH_SOCK",)
# gh's tokens, for the gate starting Deploy; a rehearsal starts none, so its
# gate does not get them. Without them gh signs in from its own settings.
GH_SIGN_IN_NAMES = ("GH_TOKEN", "GITHUB_TOKEN")
# Set by ship, beside TMPDIR: Python keeps its compiled bytecode in a folder
# of the workspace, outside the app worktree. The gate's own imports, and its
# loading of ./run, would otherwise leave __pycache__ folders in the worktree
# before it reads whether the worktree is fresh; caching itself stays on for
# the suites and the dev servers.
BYTECODE_CACHE_ENV = "PYTHONPYCACHEPREFIX"
BYTECODE_CACHE_FOLDER = "bytecode"
USAGE = (
    "usage: ./run ship [--regate | --rehearse [--ref COMMIT]]  "
    f"({CANON_DIR_ENV} names another canon checkout)"
)
# How old a gate record may be and still be reused for main's head (issue
# #488): its pull request's gate and the merge are usually the same day, and
# the machine and its tools are compared too, so this bounds what neither
# records, such as a system library upgraded since.
REUSE_MAX_AGE = timedelta(hours=24)
# gh fills these in from the checkout's remote.
GH_REPOSITORY = "{owner}/{repo}"
# The run's log can lag the end of the run: how often, and how far apart, to
# ask for it again before giving up.
LOG_ATTEMPTS = 6
LOG_RETRY_SECONDS = 5
# A request made while following the run can fail on GitHub's side (an HTTP
# 502, issue #33) while the run itself carries on: how many such failures to
# ride out, and the first wait after one, doubled after each (10 s to 160 s,
# about five minutes in all).
POLL_FAILURE_LIMIT = 5
POLL_RETRY_SECONDS = 10
# How long a process that was asked to stop gets before SIGKILL, and how long
# ship waits for it in all before reporting it and going on.
STOP_GRACE_SECONDS = 10
STOP_GIVE_UP_SECONDS = 30
# How many times ship stops what it finds in its workspace and looks again for
# what started there meanwhile, before reporting whatever is still there.
STOP_SWEEPS = 3
# Where Linux lists its processes; macOS has none, and ship asks ps and lsof.
PROC = Path("/proc")
# One row of ``ps -o pid=,ppid=,stat=,tty=,command=``. A line that does not
# look like a row is the rest of a command line that holds a newline.
PS_ROW_PATTERN = re.compile(
    r"\s*(?P<pid>\d+)\s+(?P<ppid>\d+)\s+(?P<state>[A-Z]\S*)\s+(?P<tty>\S+)"
    r"(?:\s+(?P<command>.*))?"
)
# What the gate announces when it has started Deploy (gate.start_deploy_if_head);
# the run's address follows when gh printed one.
DEPLOY_STARTED_PATTERN = re.compile(
    rf"started {re.escape(gate.DEPLOY_WORKFLOW)} for ([0-9a-f]{{40}})"
    r"(?:: \S*/actions/runs/(\d+))?"
)
# What deploy.sh logs for each way a Deploy run can end green.
DEPLOYED = "Deployment complete!"
ALREADY_LIVE = "Already up to date."
STOOD_DOWN = "Nothing to do."
# How deploy.sh tags the lines it prints (log, warn and error there), and the
# prefix Actions gives its own lines. An error's message can run on over
# several lines; the next tagged line ends it.
ERROR_TAG = "[ERROR]"
DEPLOY_SCRIPT_TAGS = ("[DEPLOY]", "[WARN]", ERROR_TAG)
ACTIONS_TAG = "##["
LOG_LINE_TAGS = (*DEPLOY_SCRIPT_TAGS, ACTIONS_TAG)
# gh run view --log-failed prefixes each line with its job and step names,
# tab-separated, and a timestamp; deploy.sh colours its tags.
LOG_LINE_PREFIX = re.compile(r"^(?:[^\t]*\t[^\t]*\t)?(?:\d{4}-\d\d-\d\dT[\d:.]+Z )?")
TERMINAL_COLOUR = re.compile(r"\x1b\[[0-9;]*m")

EXIT_LIVE = 0
EXIT_NOT_DEPLOYED = 1
EXIT_LEFT_BEHIND = 3
EXIT_DEPLOY_UNKNOWN = 4
EXIT_INTERRUPTED = CTRL_C_STATUS


class ShipError(Exception):
    """A step of the ship could not be completed; nothing more is deployed."""


class LostTrackOfDeploy(ShipError):
    """GitHub stopped answering about the Deploy run, which may still be going."""


class Interrupted(Exception):
    """A signal asked the ship to stop."""


def announce(message: str) -> None:
    """Print a progress line, flushed so it interleaves with the steps."""
    print(f"[ship] {message}", flush=True)


def run_quietly(
    command: Sequence[str], *, cwd: Path | None = None, silent_one_is_ok: bool = False
) -> str:
    """Run ``command`` and return its stdout, stripped.

    ``silent_one_is_ok`` takes an exit status of 1 with nothing on stderr as
    success: how ps says that none of the processes named with -p is
    running.

    Raises:
        ShipError: the command failed or is not installed.
    """
    try:
        completed = subprocess.run(
            list(command), cwd=cwd, capture_output=True, text=True, check=True
        )
    except FileNotFoundError as failure:
        raise ShipError(f"{command[0]} is not installed") from failure
    except subprocess.CalledProcessError as failure:
        if silent_one_is_ok and failure.returncode == 1 and not failure.stderr.strip():
            return failure.stdout.strip()
        raise ShipError(
            f"{' '.join(command)} failed: {(failure.stderr or failure.stdout).strip()}"
        ) from failure
    return completed.stdout.strip()


def git(repository: Path, *arguments: str) -> str:
    """Run git in ``repository`` and return its stdout, stripped."""
    return run_quietly(["git", "-C", str(repository), *arguments])


def head_of_main(repository: Path) -> str:
    """Fetch ``repository``'s origin and return the sha of origin's main."""
    git(repository, "fetch", "--quiet", "origin", BRANCH)
    return git(repository, "rev-parse", f"origin/{BRANCH}")


def commit_on_origin_branch(repository: Path, ref: str) -> str:
    """The commit ``ref`` names, once it is known to be on one of origin's branches.

    Origin is fetched first, pruned, so a branch deleted there does not count.
    A commit only on a fork, or only in this checkout, is refused: a fork's
    head is pushed to a branch here before it is gated (DEPLOY.md).

    Raises:
        ShipError: ``ref`` names no commit, or one on no branch of origin.
    """
    remote = gate.DEFAULT_REMOTE
    # Every branch of origin's and nothing else, pruned, whatever refspecs the
    # checkout's own configuration names: a ref under refs/remotes/origin/
    # that origin does not hold as a branch (planted by hand, or fetched from
    # a fork's pull request) is removed before it can vouch for a commit.
    git(
        repository,
        "fetch",
        "--quiet",
        "--prune",
        remote,
        f"+refs/heads/*:refs/remotes/{remote}/*",
    )
    try:
        commit_sha = git(
            repository, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"
        )
    except ShipError as failure:
        raise ShipError(f"{ref} names no commit here") from failure
    branches = git(
        repository,
        "for-each-ref",
        "--contains",
        commit_sha,
        "--format=%(refname)",
        f"refs/remotes/{remote}/",
    )
    if not branches:
        raise ShipError(
            f"{commit_sha} is on no branch of {remote}; push it to a branch there first"
        )
    return commit_sha


def those_set(caller: dict[str, str], names: Iterable[str]) -> dict[str, str]:
    """The entries of ``caller`` named in ``names``."""
    return {name: caller[name] for name in names if name in caller}


def provisioning_environment(
    caller: dict[str, str], *, scratch: Path, bytecode_cache: Path
) -> dict[str, str]:
    """The environment ``uv sync`` and ``npm ci`` run with: no sign-ins.

    Args:
        caller: Ship's own environment.
        scratch: Where temporary files go, inside the workspace, so they go
            when it does (issue #987).
        bytecode_cache: Where Python keeps compiled bytecode, inside the
            workspace and outside the app worktree.

    Returns:
        The names in ``ENVIRONMENT_NAMES`` that ``caller`` sets, TMPDIR and
        ``BYTECODE_CACHE_ENV``.
    """
    return {
        **those_set(caller, ENVIRONMENT_NAMES),
        "TMPDIR": str(scratch),
        BYTECODE_CACHE_ENV: str(bytecode_cache),
    }


@dataclasses.dataclass(frozen=True)
class ReuseTarget:
    """What a gate record must say to be reused for main's head now."""

    tree: str
    canon_commit: str
    host: str
    toolchain: str
    steps: str


def reuse_refusal(
    candidate: str, fields: dict[str, str], target: ReuseTarget, now: datetime
) -> str:
    """Why ``candidate``'s record may not be reused for ``target``, or "" if it may.

    Args:
        candidate: The commit the record sits on.
        fields: The record, as ``gate.parse_gate_record`` reads it.
        target: What main's head and this machine are now.
        now: The time to judge the record's age by.

    Returns:
        The first rule the record breaks, or an empty string.
    """
    wanted = [
        (gate.RECORD_COMMIT, candidate),
        (gate.RECORD_GATE, gate.GATE_PASS),
        (gate.RECORD_TREE, target.tree),
        (gate.RECORD_CANON, gate.TARMAR_CANON_NAME),
        (gate.RECORD_CANON_COMMIT, target.canon_commit),
        (gate.RECORD_WORKTREE, gate.WORKTREE_FRESH),
        (gate.RECORD_HOST, target.host),
        (gate.RECORD_TOOLCHAIN, target.toolchain),
        (gate.RECORD_STEPS, target.steps),
    ]
    for key, value in wanted:
        if fields.get(key) != value:
            return f"its {key} is {fields.get(key) or 'missing'}, not {value}"
    if toolchain_has_unknown(fields[gate.RECORD_TOOLCHAIN]):
        return "its toolchain has a version that could not be read"
    try:
        recorded = gate.parse_record_time(fields.get(gate.RECORD_RECORDED, ""))
    except ValueError:
        return f"its {gate.RECORD_RECORDED} time cannot be read"
    if recorded > now:
        return f"it was {gate.RECORD_RECORDED} later than now"
    if now - recorded > REUSE_MAX_AGE:
        return f"it is older than {REUSE_MAX_AGE}"
    return ""


def toolchain_has_unknown(toolchain: str) -> bool:
    """Whether a ``toolchain:`` line holds a version that could not be read."""
    return any(
        part.rpartition(" ")[2] == gate.TOOLCHAIN_UNKNOWN
        for part in toolchain.split(", ")
    )


def derived_record(
    record: str, *, commit_sha: str, reused_from: str, reused_at: datetime
) -> str:
    """The record written on ``commit_sha`` from ``reused_from``'s record.

    The same fields, ``commit:`` changed to the merge, and the source and time
    of the reuse added. ``recorded:`` is kept, so a derived record never
    extends how long the original may be reused.
    """
    fields = gate.parse_gate_record(record)
    fields[gate.RECORD_COMMIT] = commit_sha
    fields[gate.RECORD_REUSED_FROM] = reused_from
    fields[gate.RECORD_REUSED] = gate.format_record_time(reused_at)
    return gate.format_gate_record(list(fields.items()))


def gh_api(repository: Path) -> Callable[[str], Any]:
    """A reader of GitHub's REST API through gh, run in ``repository``."""

    def fetch(path: str) -> Any:
        return json.loads(run_quietly(["gh", "api", path], cwd=repository))

    return fetch


def reuse_candidates(repository: Path, commit_sha: str) -> list[str]:
    """The commits whose record may stand for ``commit_sha``, in order.

    ``commit_sha`` itself, then the head of the pull request merged as it,
    found the way proven_tree.py finds it. Main's previous commit is never one.
    """
    try:
        merged = proven_tree.merged_pull_request(
            gh_api(repository), GH_REPOSITORY, commit_sha
        )
    except (ShipError, *proven_tree.UNANSWERED) as failure:
        announce(
            f"could not ask GitHub which pull request {commit_sha} merged: {failure}"
        )
        merged = None
    if merged is None or merged.head_sha == commit_sha:
        return [commit_sha]
    return [commit_sha, merged.head_sha]


def commit_tree(repository: Path, commit_sha: str) -> str:
    """The tree ``commit_sha`` holds, fetching the commit from origin if needed.

    Returns:
        The tree's sha, or "" when the commit cannot be had.
    """
    for attempt in ("here", "after fetching it"):
        if attempt != "here":
            try:
                git(repository, "fetch", "--quiet", gate.DEFAULT_REMOTE, commit_sha)
            except ShipError:
                return ""
        try:
            return git(
                repository, "rev-parse", "--verify", "--quiet", f"{commit_sha}^{{tree}}"
            )
        except ShipError:
            continue
    return ""


def find_reusable_record(
    repository: Path, commit_sha: str, canon_sha: str, environment: dict[str, str]
) -> tuple[str, str] | None:
    """A record that may stand for ``commit_sha`` with canon ``canon_sha``.

    Args:
        repository: The checkout ship runs from.
        commit_sha: Main's head.
        canon_sha: The canon's head.
        environment: What this machine's toolchain is read with.

    Returns:
        The commit the record sits on and the record, or None, each reason
        announced.
    """
    if not gate.fetch_gate_notes(repository):
        announce("no gate records could be fetched from origin; gating")
        return None
    postgres_url = gate.gate_postgres_url(environment)
    toolchain = gate.read_toolchain(
        repository_root=repository, environment=environment, postgres_url=postgres_url
    )
    if toolchain_has_unknown(toolchain):
        announce(
            f"this machine's toolchain could not all be read ({toolchain}); gating"
        )
        return None
    try:
        steps = gate.gate_steps(
            e2e_port=gate.DEFAULT_E2E_PORT,
            default_canon_e2e_port=gate.DEFAULT_CANON_E2E_PORT,
            canon_name=gate.TARMAR_CANON_NAME,
            postgres_url=postgres_url,
        )
    except gate.GateError as failure:
        announce(f"the gate's steps cannot be listed ({failure}); gating")
        return None
    target = ReuseTarget(
        tree=git(repository, "rev-parse", f"{commit_sha}^{{tree}}"),
        canon_commit=canon_sha,
        host=socket.gethostname(),
        toolchain=toolchain,
        steps=gate.format_step_names([step.name for step in steps]),
    )
    now = datetime.now(UTC)
    for candidate in reuse_candidates(repository, commit_sha):
        record = gate.read_gate_record(repository, candidate)
        if record is None:
            announce(f"{candidate} has no gate record")
            continue
        if commit_tree(repository, candidate) != target.tree:
            announce(
                f"not reusing {candidate}'s record: its tree is not {commit_sha}'s"
            )
            continue
        refusal = reuse_refusal(candidate, gate.parse_gate_record(record), target, now)
        if refusal:
            announce(f"not reusing {candidate}'s record: {refusal}")
            continue
        return candidate, record
    return None


def deploy_reused_record(
    repository: Path, commit_sha: str, candidate: str, record: str
) -> str:
    """Record ``commit_sha`` from ``candidate``'s record if need be, and start Deploy.

    Returns:
        The Deploy run's id.

    Raises:
        ShipError: the record would not push, Deploy would not start, or main
            moved on.
    """
    if candidate != commit_sha:
        try:
            gate.record_passing_commit(
                repository,
                commit_sha,
                derived_record(
                    record,
                    commit_sha=commit_sha,
                    reused_from=candidate,
                    reused_at=datetime.now(UTC),
                ),
            )
        except (gate.GateError, subprocess.CalledProcessError) as failure:
            raise ShipError(f"could not record {commit_sha}: {failure}") from failure
        announce(f"recorded {commit_sha} from {candidate}'s gate record")
    try:
        started = gate.start_deploy_if_head(repository, commit_sha)
    except (subprocess.CalledProcessError, FileNotFoundError) as failure:
        raise ShipError(f"{gate.DEPLOY_WORKFLOW} did not start: {failure}") from failure
    announce(started)
    match = DEPLOY_STARTED_PATTERN.search(started)
    if not match:
        raise ShipError(
            f"{BRANCH} moved on, so nothing was started; run ./run ship again"
        )
    return match.group(2) or find_deploy_run(commit_sha, repository)


def gate_environment(
    caller: dict[str, str],
    *,
    canon: Path,
    scratch: Path,
    bytecode_cache: Path,
    kept_e2e_output: Path,
    deploy: bool,
) -> dict[str, str]:
    """The environment the gate runs with.

    Args:
        caller: Ship's own environment.
        canon: The canon worktree the gate runs against.
        scratch: Where the suites' temporary files go.
        bytecode_cache: Where Python keeps compiled bytecode.
        kept_e2e_output: Where Playwright keeps a failed test's trace.
        deploy: Whether the gate will start Deploy, which gh's tokens are for.

    Returns:
        The provisioning environment, the git sign-in, gh's tokens when
        ``deploy`` is True, and the canon and trace folders.
    """
    return {
        **provisioning_environment(
            caller, scratch=scratch, bytecode_cache=bytecode_cache
        ),
        **those_set(caller, GIT_SIGN_IN_NAMES),
        **(those_set(caller, GH_SIGN_IN_NAMES) if deploy else {}),
        CANON_DIR_ENV: str(canon),
        E2E_OUTPUT_DIR_ENV: str(kept_e2e_output),
    }


def add_worktree(repository: Path, path: Path, commit_sha: str) -> None:
    """Check ``commit_sha`` out, detached, as a new worktree at ``path``."""
    git(repository, "worktree", "add", "--quiet", "--detach", str(path), commit_sha)


def remove_worktree(repository: Path, path: Path) -> None:
    """Remove the worktree at ``path`` from ``repository``, however it stands.

    ``git worktree remove`` first; if that fails, delete the directory and let
    ``git worktree prune`` forget it.

    Raises:
        ShipError: the worktree is still there.
    """
    if path.exists():
        try:
            git(repository, "worktree", "remove", "--force", str(path))
        except ShipError:
            shutil.rmtree(path, ignore_errors=True)
    git(repository, "worktree", "prune")
    if path.exists():
        raise ShipError(f"could not remove {path}")


def workspace_is_in_use(workspace: Path) -> bool:
    """Whether a running ship holds ``workspace``'s lock."""
    lock_path = workspace / LOCK_NAME
    if not lock_path.exists():
        return False
    with lock_path.open() as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(lock_file, fcntl.LOCK_UN)
    return False


def remove_stale_worktrees(repository: Path) -> None:
    """Remove worktrees an earlier ship left in ``repository`` when it was killed.

    A workspace another ship is still using (it holds the lock) is left alone.
    """
    listing = git(repository, "worktree", "list", "--porcelain")
    for line in listing.splitlines():
        if not line.startswith("worktree "):
            continue
        path = Path(line.removeprefix("worktree "))
        workspace = path.parent
        if not workspace.name.startswith(WORKSPACE_PREFIX):
            continue
        if workspace_is_in_use(workspace):
            announce(f"leaving {path}: another ship is using it")
            continue
        announce(f"removing {path}, left by an earlier ship")
        try:
            stop_processes_in(workspace)
        except ShipError as failure:
            announce(f"left running by an earlier ship: {failure}")
        remove_worktree(repository, path)
        shutil.rmtree(workspace, ignore_errors=True)


def run_step(command: Sequence[str], *, cwd: Path, environment: dict[str, str]) -> None:
    """Run one provisioning step, its output shown as it goes.

    Raises:
        ShipError: the step failed or its program is not installed.
    """
    announce(" ".join(command))
    try:
        completed = subprocess.run(list(command), cwd=cwd, env=environment, check=False)
    except FileNotFoundError as failure:
        raise ShipError(f"{command[0]} is not installed") from failure
    if completed.returncode != 0:
        raise ShipError(
            f"{' '.join(command)} failed (exit {shell_status(completed.returncode)})"
        )


def find_deploy_run(commit_sha: str, app: Path) -> str:
    """The newest Deploy run started by hand for ``commit_sha``, when gh printed none.

    Raises:
        ShipError: there is none.
    """
    found = run_quietly(
        [
            "gh",
            "run",
            "list",
            "--workflow",
            gate.DEPLOY_WORKFLOW,
            "--event",
            "workflow_dispatch",
            "--commit",
            commit_sha,
            "--limit",
            "1",
            "--json",
            "databaseId",
            "--jq",
            ".[0].databaseId",
        ],
        cwd=app,
    )
    if not found or found == "null":
        raise ShipError(
            f"the gate started Deploy for {commit_sha} but its run cannot be found"
        )
    return found


def run_gate(app: Path, environment: dict[str, str], *, deploy: bool) -> str:
    """Run the gate in ``app``, echoing its output; return the Deploy run id.

    Returns an empty string when ``deploy`` is False. If interrupted, the gate
    and everything it started are stopped before the interruption goes on.

    Raises:
        ShipError: the gate failed, or passed without starting Deploy.
    """
    command = ["./run", "gate", *([] if deploy else ["--no-deploy"])]
    announce(" ".join(command))
    process = subprocess.Popen(
        command,
        cwd=app,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    started_for = ""
    run_id = ""
    try:
        assert process.stdout is not None
        for line in process.stdout:
            print(line, end="", flush=True)
            match = DEPLOY_STARTED_PATTERN.search(line)
            if match:
                started_for, run_id = match.group(1), match.group(2) or ""
        process.wait()
    except BaseException:
        # Ctrl-C reaches the gate's process group and is forwarded again by
        # uv, so a second one arrives here; it must not cut the shutdown short.
        held = signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            stop_process_group(process)
        finally:
            signal.signal(signal.SIGINT, held)
        raise
    if process.returncode != 0:
        raise ShipError(
            f"the gate failed (exit {shell_status(process.returncode)}); nothing deployed"
        )
    if not deploy:
        return ""
    if not started_for:
        raise ShipError(
            "the gate passed but started no Deploy (see its last line: main may "
            "have moved while it ran); run ./run ship again"
        )
    return run_id or find_deploy_run(started_for, app)


def signal_led_group(process: subprocess.Popen[str], signal_number: int) -> None:
    """Send ``signal_number`` to the process group ``process`` leads.

    macOS refuses (EPERM) a signal to a group whose only member is an exited
    process its parent has not reaped, which ``process`` is when it ends
    between ship's last look and the signal. So a refusal reaps ``process``
    and tries once more; refused again, the group holds a process this user
    may not signal.

    Raises:
        ProcessLookupError: no process is left in the group.
        PermissionError: the group holds a process this user may not signal.
    """
    try:
        os.killpg(process.pid, signal_number)
    except PermissionError:
        process.poll()
        os.killpg(process.pid, signal_number)


def group_is_gone(process: subprocess.Popen[str]) -> bool:
    """Whether no process is left in the process group ``process`` leads.

    ``process`` is reaped first if it has exited: an exited process not yet
    reaped keeps its group from reading as gone.
    """
    process.poll()
    try:
        signal_led_group(process, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def signal_group(process: subprocess.Popen[str], signal_number: int) -> None:
    """Signal the group ``process`` leads; a group already gone is passed over.

    Every process in the group can exit between ship's last look and the
    signal. A group that has already gone is stopped, which is what the
    signal was for (issue #303).
    """
    try:
        signal_led_group(process, signal_number)
    except ProcessLookupError:
        return


def stop_process_group(process: subprocess.Popen[str]) -> None:
    """Stop ``process`` and everything it started, giving it a chance to tidy up.

    ``process`` must lead its own process group (started with
    ``start_new_session=True``, as the gate is), so the group's id is its
    process id: asking the system for it fails once ``process`` has exited.

    Waits for the whole group, not just ``process``: the gate's children
    (Playwright, a dev server) can still be finishing after it exits, and the
    cleanup that follows must not delete files under them.
    """
    if process.poll() is None:
        signal_group(process, signal.SIGTERM)
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            signal_group(process, signal.SIGKILL)
            process.wait()
    if not wait_until_gone(
        lambda: group_is_gone(process), lambda: signal_group(process, signal.SIGKILL)
    ):
        announce(
            f"process group {process.pid} is still there after "
            f"{STOP_GIVE_UP_SECONDS} s; going on"
        )


def wait_until_gone(is_gone: Callable[[], bool], kill: Callable[[], None]) -> bool:
    """Wait for something asked to stop, killing it if it takes too long.

    STOP_GRACE_SECONDS to finish, then ``kill``, then up to the rest of
    STOP_GIVE_UP_SECONDS to go before giving up (an exited process not yet
    reaped cannot be killed, so this must not spin). The kill always comes
    before the giving up: on a busy machine one look can take longer than
    the whole wait, and a wait that gave up on the clock alone left what it
    never killed running (issue #301).

    Returns:
        Whether ``is_gone`` came true.
    """
    started = time.monotonic()
    killed_at: float | None = None
    while not is_gone():
        now = time.monotonic()
        if killed_at is None:
            if now - started > STOP_GRACE_SECONDS:
                kill()
                killed_at = time.monotonic()
        elif now - killed_at > STOP_GIVE_UP_SECONDS - STOP_GRACE_SECONDS:
            return False
        time.sleep(0.1)
    return True


@dataclasses.dataclass(frozen=True)
class RunningProcess:
    """A process as ship sees it when looking for what its workspace left running."""

    command: str
    # Empty when it cannot be read (another user's process).
    working_directory: str
    parent_process_id: int
    # A controlling terminal in a session other than ship's means someone's
    # shell or a program they are running; ship reports such a process rather
    # than closing their terminal. One in ship's own session is ship's (what
    # uv sync or npm ci started), and is stopped.
    has_terminal: bool
    # None when it cannot be read, which counts as not ship's session: a
    # terminal holder whose session is unknown is reported, not signalled.
    session_id: int | None


def processes_from_proc(
    among: Collection[int] | None = None,
) -> dict[int, RunningProcess]:
    """Every live process, read from /proc (Linux, where ps may not be installed).

    With ``among``, only those of these processes still running. An exited
    process not yet reaped (a zombie) is left out: it runs nothing and cannot
    be stopped.
    """
    processes: dict[int, RunningProcess] = {}
    entries = (
        PROC.iterdir()
        if among is None
        else (PROC / str(process_id) for process_id in among)
    )
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            # The fields after the parenthesised name (which may hold spaces):
            # state, parent, process group, session, terminal (0 for none).
            fields = (entry / "stat").read_text().rpartition(")")[2].split()
            arguments = (entry / "cmdline").read_bytes()
        except (FileNotFoundError, ProcessLookupError):
            continue  # It exited while this looked.
        if fields[0] == "Z":
            continue
        try:
            working_directory = os.readlink(entry / "cwd")
        except (FileNotFoundError, ProcessLookupError):
            continue  # It exited while this looked.
        except PermissionError:
            working_directory = ""  # Another user's; its command line still shows.
        processes[int(entry.name)] = RunningProcess(
            command=arguments.replace(b"\0", b" ").decode(errors="replace").strip(),
            working_directory=working_directory,
            parent_process_id=int(fields[1]),
            has_terminal=fields[4] != "0",
            session_id=int(fields[3]),
        )
    return processes


def processes_from_ps(
    among: Collection[int] | None = None,
) -> dict[int, RunningProcess]:
    """Every live process, from ps, with this user's working directories from lsof.

    For macOS, which has no /proc. With ``among``, only those of these
    processes still running, from ps alone: their working directories are
    not read, since lsof saying nothing of a process does not mean it has
    ended. Zombies are left out, as from /proc. A command line holding a
    newline spans several of ps's lines; the later ones are joined to it
    with a space, so a workspace path after the newline still counts.

    Raises:
        ShipError: ps or lsof failed.
    """
    if among is not None and not among:
        return {}
    # Only the processes asked about (-p), when there are some: listing every
    # one takes seconds on a busy machine (issue #296).
    selection = ["-A"] if among is None else ["-p", ",".join(map(str, sorted(among)))]
    directories: dict[int, str] = {}
    process_id = 0
    lsof_fields = (
        run_quietly(
            ["lsof", "-a", "-d", "cwd", "-u", str(os.getuid()), "-F", "pn", "-w"]
        )
        if among is None
        else ""
    )
    for line in lsof_fields.splitlines():
        if line.startswith("p"):
            process_id = int(line[1:])
        elif line.startswith("n"):
            directories[process_id] = line[1:]
    processes: dict[int, RunningProcess] = {}
    listing = run_quietly(
        ["ps", *selection, "-ww", "-o", "pid=,ppid=,stat=,tty=,command="],
        silent_one_is_ok=among is not None,
    )
    last_process_id: int | None = None
    listed_process_ids: set[int] = set()
    for line in listing.splitlines():
        row = PS_ROW_PATTERN.fullmatch(line)
        # 0 for a line that is not a row: ps lists no process 0 either.
        process_id = int(row.group("pid")) if row is not None else 0
        if row is None or process_id == 0 or process_id in listed_process_ids:
            # Not a row: the rest of the previous command line, whose
            # argument holds a newline (ps prints it as is). Joined to that
            # command; never a process. A remainder can only pass as a row
            # by naming a process id ps has not listed yet, which takes a
            # crafted argument.
            if last_process_id in processes:
                previous = processes[last_process_id]
                processes[last_process_id] = dataclasses.replace(
                    previous, command=f"{previous.command} {line.strip()}".strip()
                )
            continue
        last_process_id = process_id
        listed_process_ids.add(process_id)
        if row.group("state").startswith("Z"):
            continue
        parent_text = row.group("ppid")
        terminal = row.group("tty")
        command = row.group("command") or ""
        # macOS's ps has no session column that holds the id ("sess" prints
        # 0), but getsid answers for any process it is allowed to ask about.
        session_id: int | None
        try:
            session_id = os.getsid(process_id)
        except ProcessLookupError:
            continue  # It exited while this looked.
        except PermissionError:
            session_id = None  # Unknown, like an unreadable working directory.
        processes[process_id] = RunningProcess(
            command=command.strip(),
            working_directory=directories.get(process_id, ""),
            parent_process_id=int(parent_text),
            # ps shows "??" (macOS) or "?" for a process with no terminal.
            has_terminal=terminal.strip("?") != "",
            session_id=session_id,
        )
    return processes


def workspace_pattern(workspace: Path) -> re.Pattern[str]:
    """What names ``workspace``, or a path under it, in a path or command line.

    Both spellings of the workspace count (on macOS /tmp is a link to
    /private/tmp, and the kernel reports the latter). A spelling counts only
    as a whole path: at the start, or after a space, ``=`` or a quote, and
    followed by ``/``, a space, a quote or the end.
    """
    roots = sorted({str(workspace), str(workspace.resolve())})
    return re.compile(
        "|".join(rf"(?<![^\s='\"]){re.escape(root)}(?=[/\s'\"]|$)" for root in roots)
    )


def this_process_and_its_ancestors(running: dict[int, RunningProcess]) -> set[int]:
    """Ship's own process and every process above it, up to the first one.

    Whatever started ship (a shell whose command names the workspace, say)
    must never be what it stops.
    """
    chain = {os.getpid()}
    process_id = os.getppid()
    while process_id > 0 and process_id not in chain:
        chain.add(process_id)
        parent = running.get(process_id)
        if parent is None:
            break
        process_id = parent.parent_process_id
    return chain


def running_processes(
    among: Collection[int] | None = None,
) -> dict[int, RunningProcess]:
    """Every live process, or with ``among`` only those of these still running.

    From /proc where there is one, else from ps and lsof.
    """
    if (PROC / "self" / "cwd").exists():
        return processes_from_proc(among)
    return processes_from_ps(among)


def processes_in(
    workspace: Path, running: dict[int, RunningProcess] | None = None
) -> dict[int, RunningProcess]:
    """Every live process running from inside ``workspace``, but ship's own line.

    A process is inside when its working directory, or a path on its command
    line, is the workspace or under it. Ship's process and its ancestors are
    left out. Read from ``running``, a listing of every live process, when
    given; else the machine is listed.
    """
    inside = workspace_pattern(workspace)
    if running is None:
        running = running_processes()
    ancestors = this_process_and_its_ancestors(running)
    return {
        process_id: process
        for process_id, process in running.items()
        if process_id not in ancestors
        and (inside.match(process.working_directory) or inside.search(process.command))
    }


def signal_each(process_ids: Iterable[int], signal_number: int) -> set[int]:
    """Send ``signal_number`` to each process; one that has exited is passed over.

    Returns:
        The processes this user is not allowed to signal.
    """
    refused: set[int] = set()
    for process_id in process_ids:
        try:
            os.kill(process_id, signal_number)
        except ProcessLookupError:
            continue
        except PermissionError:
            refused.add(process_id)
    return refused


def stop_found_processes(
    workspace: Path, found: dict[int, RunningProcess], ship_session: int
) -> tuple[set[int], set[int]]:
    """Ask ``found`` to stop, kill what does not, and wait for them to go.

    A process with a terminal in a session other than ``ship_session`` is
    left alone. Each process is announced, as stopped or left.

    Returns:
        The processes this user is not allowed to signal, and those left
        alone for their terminals.
    """
    held_by_other_terminals = {
        process_id
        for process_id, process in found.items()
        if process.has_terminal and process.session_id != ship_session
    }
    for process_id, process in found.items():
        action = "leaving" if process_id in held_by_other_terminals else "stopping"
        announce(
            f"{action} {process_id}, still running in {workspace}: {process.command}"
        )
    refused = signal_each(found.keys() - held_by_other_terminals, signal.SIGTERM)

    def still_running() -> dict[int, RunningProcess]:
        # Only what was found, by process id: listing every process again at
        # each look takes seconds apiece on a busy machine (issue #296). A
        # found process ps (or /proc) still lists is still running, wherever
        # it now is: a process id is handed out again only after the system
        # has gone through the rest, tens of thousands of processes, which
        # does not happen in the few minutes the cleanup takes at most
        # (STOP_SWEEPS waits of up to STOP_GIVE_UP_SECONDS). The command line
        # is not compared as well: a process may rewrite its own, and would
        # then be taken for gone and never killed.
        return running_processes(found)

    def stoppable_are_gone() -> bool:
        return still_running().keys() <= refused | held_by_other_terminals

    def kill_the_rest() -> None:
        refused.update(
            signal_each(
                still_running().keys() - held_by_other_terminals, signal.SIGKILL
            )
        )

    wait_until_gone(stoppable_are_gone, kill_the_rest)
    return refused, held_by_other_terminals


def stop_processes_in(workspace: Path) -> None:
    """Stop every process still running from inside ``workspace``.

    Stopping the gate's process group is not enough: Playwright starts each
    webServer (the dev server) detached, in a process group of its own, and
    stops it itself, so when Playwright is killed first the server outlives
    the ship, reparented to launchd (issue #31). Anything still running from
    the workspace is asked to stop, then killed; a process with a terminal
    in another session (someone's shell, cd'd into the workspace) is left
    alone and reported.

    After each wait the machine is listed again, since a process can start
    inside the workspace while ship waits (one started by a process that is
    shutting down), and anything new is stopped in turn (issue #298). That
    is done up to STOP_SWEEPS times; whatever started after the last is
    reported with the rest that are still running.

    Raises:
        ShipError: some are still running, named with their command lines.
    """
    ship_session = os.getsid(0)
    handled: set[int] = set()
    refused: set[int] = set()
    held_by_other_terminals: set[int] = set()
    running = running_processes()
    inside = processes_in(workspace, running)
    for _ in range(STOP_SWEEPS):
        found = {
            process_id: process
            for process_id, process in inside.items()
            if process_id not in handled
        }
        if not found:
            break
        handled.update(found)
        refused_now, held_now = stop_found_processes(workspace, found, ship_session)
        refused |= refused_now
        held_by_other_terminals |= held_now
        running = running_processes()
        inside = processes_in(workspace, running)
    # A handled process still listed is still running, even when nothing in
    # the listing names the workspace any more (lsof no longer reporting its
    # working directory, say).
    survivors = {
        process_id: process
        for process_id, process in running.items()
        if process_id in handled or process_id in inside
    }
    if survivors:
        raise ShipError(
            "still running: "
            + "; ".join(
                f"{process_id} {process.command}"
                + (" (another user's)" if process_id in refused else "")
                + (
                    " (it has a terminal)"
                    if process_id in held_by_other_terminals
                    else ""
                )
                for process_id, process in survivors.items()
            )
        )


def deploy_run_state(run_id: str, app: Path) -> tuple[str, str]:
    """Ask GitHub where the Deploy run stands.

    Returns:
        The run's status ("completed", "in_progress", ...) and its conclusion
        ("success", "failure", ...; empty until it has completed).

    Raises:
        ShipError: the request failed.
    """
    state = run_quietly(
        [
            "gh",
            "run",
            "view",
            run_id,
            "--json",
            "status,conclusion",
            "--jq",
            '.status + " " + .conclusion',
        ],
        cwd=app,
    )
    status, _, conclusion = state.partition(" ")
    return status, conclusion


def error_messages_in(failed_log: str) -> list[str]:
    """Pick deploy.sh's error messages out of a failed job's log.

    Each message is its ``[ERROR]`` line and the lines after it up to the next
    tagged line, since deploy.sh's recovery instructions run on after the
    first line. The job and step prefixes, timestamps and colour codes that
    the log adds are dropped.

    Returns:
        One entry per ``[ERROR]`` line, in log order; empty when there is none.
    """
    messages: list[str] = []
    in_error = False
    for raw_line in failed_log.splitlines():
        line = TERMINAL_COLOUR.sub("", raw_line)
        line = LOG_LINE_PREFIX.sub("", line, count=1).rstrip()
        if line.startswith(ERROR_TAG):
            messages.append(line)
            in_error = True
        elif line.startswith(LOG_LINE_TAGS):
            in_error = False
        elif in_error:
            messages[-1] += "\n" + line
    return [message.rstrip() for message in messages]


def fetch_failed_log(run_id: str, app: Path) -> str:
    """Fetch the log of the job that failed, waiting for it if it lags the run.

    Like the green run's log, it can be missing for a while after the run
    ends: asked for up to LOG_ATTEMPTS times, LOG_RETRY_SECONDS apart, until a
    request succeeds and returns something.

    Returns:
        The log; empty when every request succeeded but found nothing.

    Raises:
        ShipError: the last request failed.
    """
    failed_command = ["gh", "run", "view", run_id, "--log-failed"]
    for _ in range(LOG_ATTEMPTS - 1):
        # A request that fails is asked again; the last attempt, below, raises.
        with contextlib.suppress(ShipError):
            failed_log = run_quietly(failed_command, cwd=app)
            if failed_log:
                return failed_log
        time.sleep(LOG_RETRY_SECONDS)
    return run_quietly(failed_command, cwd=app)


def failed_run_report(run_id: str, app: Path) -> str:
    """Say why a Deploy run failed, from the log of the job that failed.

    Returns:
        deploy.sh's error messages, or where to read the run when its failed
        log held none or could not be fetched.
    """
    try:
        run_address = run_quietly(
            ["gh", "run", "view", run_id, "--json", "url", "--jq", ".url"], cwd=app
        )
    except ShipError:
        run_address = f"gh run view {run_id} --log-failed"
    try:
        messages = error_messages_in(fetch_failed_log(run_id, app))
    except ShipError as failure:
        return f"its failed log could not be fetched ({failure}); see {run_address}"
    if not messages:
        return f"its failed log held no {ERROR_TAG} lines; see {run_address}"
    return "deploy.sh reported:\n" + "\n".join(
        textwrap.indent(message, "  ") for message in messages
    )


def watch_deploy_to_its_end(run_id: str, app: Path) -> None:
    """Watch the Deploy run until it ends green, riding out failed requests.

    ``gh run watch --exit-status`` exits non-zero both when the run fails and
    when one of its own requests to GitHub fails (issue #33), so after a
    non-zero exit the run's state says which: concluded, or still going. Up
    to POLL_FAILURE_LIMIT such breaks are waited out, the wait doubling from
    POLL_RETRY_SECONDS, before the ship gives up following.

    Raises:
        ShipError: the run concluded other than green.
        LostTrackOfDeploy: following broke off more than POLL_FAILURE_LIMIT
            times.
    """
    # Counted over the whole follow, not reset between failures: a watch that
    # ran for ten minutes before failing still counts one.
    failed_polls = 0
    while True:
        watched = subprocess.run(
            ["gh", "run", "watch", run_id, "--exit-status", "--interval", "30"],
            cwd=app,
            check=False,
        )
        if watched.returncode == 0:
            return
        try:
            status, conclusion = deploy_run_state(run_id, app)
        except ShipError as failure:
            poll_failure = str(failure)
        else:
            if status == "completed":
                if conclusion == "success":
                    return
                raise ShipError(
                    f"Deploy run {run_id} did not finish green (it concluded "
                    f"{conclusion or 'without a conclusion'}); "
                    f"{failed_run_report(run_id, app)}"
                )
            poll_failure = (
                f"gh run watch exited {shell_status(watched.returncode)} with the run "
                f"still {status}"
            )
        failed_polls += 1
        if failed_polls > POLL_FAILURE_LIMIT:
            raise LostTrackOfDeploy(
                f"lost track of Deploy run {run_id}: following it broke off "
                f"{failed_polls} times before the run ended (last: {poll_failure}). "
                "This is not a failed deploy; the run may still be going. Check it "
                f"with gh run view {run_id}"
            )
        wait = POLL_RETRY_SECONDS * 2 ** (failed_polls - 1)
        announce(
            f"could not follow Deploy run {run_id} ({poll_failure}); "
            f"trying again in {wait} s ({failed_polls} of {POLL_FAILURE_LIMIT})"
        )
        time.sleep(wait)


def follow_deploy(run_id: str, app: Path) -> str:
    """Follow the Deploy run to its end and say what it did.

    Returns:
        DEPLOYED or ALREADY_LIVE.

    Raises:
        ShipError: the run failed, or stood down because main moved on.
        LostTrackOfDeploy: GitHub stopped answering while it was followed.
    """
    announce(f"following Deploy run {run_id}")
    watch_deploy_to_its_end(run_id, app)
    for attempt in range(LOG_ATTEMPTS):
        try:
            log = run_quietly(["gh", "run", "view", run_id, "--log"], cwd=app)
        except ShipError:
            log = ""
        for outcome in (DEPLOYED, ALREADY_LIVE):
            if outcome in log:
                return outcome
        if STOOD_DOWN in log:
            moved = re.search(r"main moved past \S+ to \S+[^\n]*", log)
            raise ShipError(
                f"Deploy stood down: {moved.group(0) if moved else 'main moved on'}; "
                "run ./run ship again to deploy the new head"
            )
        if attempt < LOG_ATTEMPTS - 1:
            time.sleep(LOG_RETRY_SECONDS)
    raise ShipError(
        f"Deploy run {run_id} finished green, but its log says neither what it "
        "deployed nor why not"
    )


def raise_interrupted(signal_number: int, frame: object) -> None:
    """Signal handler: turn SIGTERM or SIGHUP into Interrupted, so cleanup runs."""
    raise Interrupted(signal.Signals(signal_number).name)


def clean_up(steps: Sequence[tuple[str, Callable[[], None]]]) -> list[str]:
    """Run every cleanup step, each on its own, with interrupts held off.

    Returns:
        What could not be removed, empty when everything was.
    """
    held = {
        number: signal.signal(number, signal.SIG_IGN)
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    }
    left_behind: list[str] = []
    try:
        for description, step in steps:
            try:
                step()
            except (ShipError, OSError) as failure:
                left_behind.append(f"{description}: {failure}")
    finally:
        for number, handler in held.items():
            signal.signal(number, handler)
    return left_behind


def ship(
    *,
    repository_root: Path,
    canon_checkout: Path,
    deploy: bool = True,
    ref: str | None = None,
    regate: bool = False,
    temporary_parent: Path = DEFAULT_TEMPORARY_PARENT,
) -> int:
    """Gate and deploy the head of main; see the module docstring.

    Args:
        repository_root: A checkout of this repository (any branch, any state).
        canon_checkout: A clone of smarks/tarmar-canon (any branch, any state).
        deploy: False to stop after the gate, which then records but does not
            start Deploy.
        ref: A commit on one of origin's branches to gate instead of main's
            head; only with ``deploy`` False.
        regate: True to run the gate even when a record could be reused.
        temporary_parent: Where to make the temporary directory.

    Returns:
        A process exit status (see the module docstring).
    """
    workspace = Path(tempfile.mkdtemp(prefix=WORKSPACE_PREFIX, dir=temporary_parent))
    lock_file = (workspace / LOCK_NAME).open("w")
    fcntl.flock(lock_file, fcntl.LOCK_EX)
    app = workspace / "app"
    canon = workspace / "canon"
    kept_e2e_output = repository_root.resolve() / KEPT_E2E_OUTPUT
    run_id = ""
    gate_passed = False
    status = EXIT_NOT_DEPLOYED
    previous = {
        number: signal.signal(number, raise_interrupted)
        for number in (signal.SIGTERM, signal.SIGHUP)
    }
    try:
        for repository in (repository_root, canon_checkout):
            remove_stale_worktrees(repository)
        if deploy:
            run_quietly(["gh", "auth", "status"])
        if ref is not None and deploy:
            raise ShipError("a commit other than main's head is gated, never deployed")
        commit_sha = (
            head_of_main(repository_root)
            if ref is None
            else commit_on_origin_branch(repository_root, ref)
        )
        canon_sha = head_of_main(canon_checkout)
        announce(
            f"{'shipping' if deploy else 'gating'} {commit_sha} with canon {canon_sha}"
        )
        scratch = workspace / "tmp"
        scratch.mkdir()
        bytecode_cache = workspace / BYTECODE_CACHE_FOLDER
        provisioning = provisioning_environment(
            dict(os.environ), scratch=scratch, bytecode_cache=bytecode_cache
        )
        # main's head may already hold a tree a fresh gate passed, on itself
        # or on the head of the pull request it merged (issue #488).
        reusable = (
            find_reusable_record(
                repository_root,
                commit_sha,
                canon_sha,
                gate.build_step_environment(base=provisioning),
            )
            if deploy and ref is None and not regate
            else None
        )
        if reusable is not None:
            candidate, record = reusable
            announce(f"reusing {candidate}'s gate record for {commit_sha}")
            run_id = deploy_reused_record(
                repository_root, commit_sha, candidate, record
            )
            followed_from = repository_root
        else:
            add_worktree(repository_root, app, commit_sha)
            add_worktree(canon_checkout, canon, canon_sha)
            run_step(["uv", "sync", "--locked"], cwd=app, environment=provisioning)
            run_step(
                ["npm", "ci", "--prefer-offline", "--no-audit", "--no-fund"],
                cwd=app,
                environment=provisioning,
            )
            run_id = run_gate(
                app,
                gate_environment(
                    dict(os.environ),
                    canon=canon,
                    scratch=scratch,
                    bytecode_cache=bytecode_cache,
                    kept_e2e_output=kept_e2e_output,
                    deploy=deploy,
                ),
                deploy=deploy,
            )
            gate_passed = True
            followed_from = app
        if not deploy:
            announce(f"rehearsal passed: gate recorded {commit_sha}; nothing deployed")
            status = EXIT_LIVE
        else:
            outcome = follow_deploy(run_id, followed_from)
            announce(
                f"{commit_sha} is live"
                if outcome == DEPLOYED
                else f"{commit_sha} was already live; Deploy run {run_id} had nothing to change"
            )
            status = EXIT_LIVE
    except LostTrackOfDeploy as failure:
        announce(f"stopped: {failure}")
        status = EXIT_DEPLOY_UNKNOWN
    except ShipError as failure:
        announce(f"stopped: {failure}")
        status = EXIT_NOT_DEPLOYED
    except (KeyboardInterrupt, Interrupted) as interruption:
        announce(f"interrupted ({interruption or 'Ctrl-C'})")
        if run_id:
            announce(
                f"Deploy run {run_id} was already started and carries on without this"
            )
        status = EXIT_INTERRUPTED
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
        left_behind = clean_up(
            [
                # First, so nothing is left running in the folders removed next.
                ("processes", lambda: stop_processes_in(workspace)),
                ("app worktree", lambda: remove_worktree(repository_root, app)),
                ("canon worktree", lambda: remove_worktree(canon_checkout, canon)),
                ("lock", lock_file.close),
                ("workspace", lambda: shutil.rmtree(workspace)),
                # A pass leaves no failure to look into.
                *(
                    [("browser output", lambda: shutil.rmtree(kept_e2e_output))]
                    if gate_passed and kept_e2e_output.exists()
                    else []
                ),
            ]
        )
    if left_behind:
        for leftover in left_behind:
            announce(f"left behind: {leftover}")
        return EXIT_LEFT_BEHIND if status == EXIT_LIVE else status
    announce(f"removed {workspace}")
    return status


def main(argv: Sequence[str]) -> int:
    """Entry point.

    Args:
        argv: Arguments after the program name: nothing, ``--regate``,
            ``--rehearse``, or ``--rehearse --ref COMMIT``.

    Returns:
        A process exit status.
    """
    rehearse = bool(argv) and argv[0] == "--rehearse"
    ref = argv[2] if len(argv) == 3 and argv[1] == "--ref" else None
    if not (
        argv in ([], ["--regate"], ["--rehearse"])
        or (rehearse and ref is not None and not ref.startswith("-"))
    ):
        print(USAGE)
        return 2
    canon_checkout = Path(os.environ.get(CANON_DIR_ENV) or DEFAULT_CANON_CHECKOUT)
    if not (canon_checkout / ".git").exists():
        print(
            f"[ship] no canon checkout at {canon_checkout}; clone smarks/tarmar-canon "
            f"there or set {CANON_DIR_ENV}"
        )
        return 2
    return ship(
        repository_root=REPOSITORY_ROOT,
        canon_checkout=canon_checkout,
        deploy=not rehearse,
        ref=ref,
        regate=argv == ["--regate"],
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
