#!/usr/bin/env python
"""The local gate: run every suite a deploy depends on, then record the commit.

Nothing checks a commit between merge and production (issue #576). Both GitHub
workflows are off for billing, Jest runs nowhere at all, and the commit hook's
Playwright step is routinely skipped with ``SKIP=playwright-e2e``, so "green"
means whatever the committer happened to run. ``./run gate`` runs the whole set
on one machine in one pass and, when every step passes, records the commit the
suites ran on as a git note under ``refs/notes/gate``, pushed to origin.

That note is the contract with ``deploy.sh``: it fetches the same ref on
datahorde and refuses to deploy an ``origin/main`` commit that has no note
unless it is given ``--force``. A note on a commit therefore has to mean that
every step below passed on that exact tree, which is why the gate refuses to
record a dirty working tree, and refuses again if HEAD moved or the tree was
touched while the suites ran.

The suites run in two modes (issue #920). The first is the checkout as it
stands: whatever canon it holds, or the one the caller's ``TARMAR_CANON_DIR``
names, passed through unchanged so an external canon can be gated. The second
always sets ``TARMAR_CANON_DIR`` to ``reference/default_canon``, the stand-in
canon the public repository ships, so a commit is recorded only if the
configuration a checkout without the private canon runs in passes too. Ruff,
pyright and the migration check do not read the canon and run once. So does the
guide check, in the first mode: ``build/`` holds only the player-facing guides,
the same under any canon, and under the Tarmar canon it also checks the Game
Master's guides in that canon's ``guides/`` (issue #921). Since #921 the
checkout holds no canon, so the first mode gates the Tarmar canon only when the
caller's ``TARMAR_CANON_DIR`` names it. pytest, Jest and Playwright run again
on a second e2e port. Each pass's steps are named for the canon it serves
("pytest (Tarmar canon)", then "pytest (default canon)"), and the opening line
says which port serves which canon, both from the one label each step carries
(issue #10). There is no way to skip the second mode: a note must not mean
less on one machine than on another.

The note also names the tree the commit holds, the versions of Python, node,
Postgres and pango the suites ran on (``toolchain:``), and whether the checkout
was a fresh worktree (``worktree:``), read before the first step: a record is
fit for ship to reuse only for the same tree, machine and toolchain, and only
from a fresh worktree (issue #488).

The note names the canon the first mode ran against and, when that canon is a
git checkout of its own (the Tarmar canon, cloned from ``smarks/tarmar-canon``),
the commit it was at (``canon-commit:``); a canon checkout with uncommitted
changes is refused like a dirty tree. ``--check`` accepts only a note whose
first mode ran the Tarmar canon, since production serves that one, and
``deploy.sh`` compares ``canon-commit:`` with the canon it pulls.

Why a git note rather than a file or a tag: ``deploy.sh`` must not trust
anything in the working tree on the host (a stale or hand-edited file would
wave a deploy through), a note is keyed by commit so it cannot drift onto the
wrong SHA, and one ref holds every record instead of leaving a tag per commit
in every clone at roughly fifty merges a day.

Run it as ``./run gate`` (the wrapper sets the Homebrew dylib path weasyprint
needs on macOS); running this file directly builds the same environment.
"""

import argparse
import codecs
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import platform
import re
import select
import socket
import subprocess
import sys
import time
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

# Run from anywhere: the repo root has to go on sys.path before this file can
# import from it, the same bootstrap scripts/build_guides.py does. A spec that
# imports this file as scripts.gate has only the repo root there, so scripts/
# goes on too, last, for the siblings this file imports by their own names.
SCRIPTS_DIR = Path(__file__).resolve().parent
REPOSITORY_ROOT = SCRIPTS_DIR.parent
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.append(str(SCRIPTS_DIR))

from exit_status import shell_status  # noqa: E402

from reference.paths import (  # noqa: E402
    CANON_DIR_ENV,
    CANON_LABELS,
    DEFAULT_CANON_DIR,
    DEFAULT_CANON_NAME,
    TARMAR_CANON_NAME,
    resolve_canon,
)

RUN_SCRIPT = REPOSITORY_ROOT / "run"

# refs/notes/gate holds the records; `git notes --ref=gate` names the same ref.
NOTES_REF_NAME = "gate"
GATE_NOTES_REF = f"refs/notes/{NOTES_REF_NAME}"
DEFAULT_REMOTE = "origin"
# The workflow a passing gate starts, and the branch it deploys (Spencer,
# 2026-10-10). Deploy no longer starts on every push to main: it refused each
# one, because the merge commit had no record yet, and showed red on every
# merge. Now the gate that writes the record starts it.
# By file, which a rename of the workflow's display name does not break.
DEPLOY_WORKFLOW = "deploy.yml"
DEPLOY_BRANCH = "main"

# Playwright defaults to port 8000, which is also the dev server's. The gate
# takes a port of its own so a dev server left running does not answer the
# suite's requests, and so a gate run and a hand-run suite do not collide.
# Since #966 this is where the search for a free port begins (E2E_PORT_SPAN).
DEFAULT_E2E_PORT = "8390"

# The second mode's browser suite gets a port of its own as well. Playwright
# starts a fake Ollama at the app's port + 1000, so a port is only free when
# neither it nor its +1000 is in use by the other mode.
DEFAULT_CANON_E2E_PORT = "8391"
FAKE_OLLAMA_PORT_OFFSET = 1000

# Two sessions' gates on the same fixed ports tested each other's code
# (issue #966): Playwright reused the other worktree's dev server. A port the
# caller does not name is picked free instead, from this many ports upward of
# DEFAULT_E2E_PORT. The search starts at an offset derived from the checkout's
# path, so two worktrees starting at once do not reach for the same pair, and
# moves upward past any port, or +1000 port, that something is listening on.
E2E_PORT_SPAN = 200

# The variable that tells the browser suite which port to serve the app on.
E2E_PORT_ENV = "E2E_PORT"

# The pytest marker of the tests only Postgres can run. Every other pytest run
# leaves them out (pyproject.toml's addopts); the gate runs them in a step of
# their own, on this machine's Postgres (issue #436).
POSTGRES_MARKER = "postgres"
POSTGRES_STEP_NAME = f"pytest ({POSTGRES_MARKER})"

# Where that step finds Postgres. Homebrew's postgresql@16 listens on the /tmp
# socket, where peer authentication needs no password. Another server is
# named in this variable, but only a local one is accepted: pytest makes and
# drops its test database there, and runs every migration in it. Local means
# a socket directory or one of LOCAL_POSTGRES_HOSTS, written out: an empty
# host leaves libpq to choose, and so does a query parameter (``host=``,
# ``hostaddr=``, ``service=``), which dj-database-url hands on as an option
# that wins over the host. Only POSTGRES_URL_QUERY_ALLOWED may be given.
GATE_POSTGRES_URL_ENV = "TARMAR_GATE_POSTGRES_URL"
DEFAULT_GATE_POSTGRES_URL = "postgres://%2Ftmp/postgres"
LOCAL_POSTGRES_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
POSTGRES_URL_QUERY_ALLOWED = frozenset({"sslmode"})
# One socket directory, nothing after it: libpq reads a comma in the host as
# a list and tries each, so ``/tmp,192.168.4.163`` reached the second over TCP
# (#436 review).
POSTGRES_SOCKET_DIRECTORY = re.compile(r"/[^,\s]*")
# The schemes dj-database-url reads as Postgres.
POSTGRES_URL_SCHEMES = frozenset({"postgres", "postgresql", "pgsql"})

# The only variables of the caller's that the gate's steps see, each when it
# is set, whoever starts the gate, ./run ship or a hand (issue #488). Anything
# else in the caller's shell could change what the suites test without the
# record saying so: PYTEST_ADDOPTS with a -k, DATABASE_URL, RULES_DIR,
# TARMAR_DOTENV_PATH, CI. A record says so in ``environment: allowlisted``.
# The shell's basics, where gh keeps its settings, and the gate's own
# Postgres; ``./run`` adds the Homebrew library path. uv's cache and
# Playwright's browsers live under HOME.
CALLER_ENVIRONMENT_NAMES = (
    "PATH",
    "HOME",
    "USER",
    "LANG",
    "TERM",
    "GH_HOST",
    "GH_CONFIG_DIR",
    GATE_POSTGRES_URL_ENV,
)
# Sign-ins. The gate pushes its record to origin with git over ssh, which may
# need the ssh agent; gh's tokens start Deploy, and without them gh signs in
# from its own settings. Ship gives neither to provisioning, nor gh's tokens
# to a rehearsal.
GIT_SIGN_IN_NAMES = ("SSH_AUTH_SOCK",)
GH_SIGN_IN_NAMES = ("GH_TOKEN", "GITHUB_TOKEN")
# Where Playwright keeps a failed test's trace (playwright.config.js).
E2E_OUTPUT_DIR_ENV = "E2E_OUTPUT_DIR"
# Where Python keeps compiled bytecode. Ship points it outside the app
# worktree: the gate's own imports, and its loading of ./run, would otherwise
# leave __pycache__ folders there before it reads whether the worktree is
# fresh; caching itself stays on for the suites and the dev servers.
BYTECODE_CACHE_ENV = "PYTHONPYCACHEPREFIX"
GATE_ENVIRONMENT_NAMES = (
    *CALLER_ENVIRONMENT_NAMES,
    *GIT_SIGN_IN_NAMES,
    *GH_SIGN_IN_NAMES,
    CANON_DIR_ENV,
    "TMPDIR",
    E2E_OUTPUT_DIR_ENV,
    BYTECODE_CACHE_ENV,
)
ENVIRONMENT_ALLOWLISTED = "allowlisted"

# The variables by which libpq picks a server other than the URL's; the
# Postgres step runs without them, so only the URL the gate checked decides
# (#436 review: PGHOSTADDR sent a /tmp socket URL to TCP).
POSTGRES_SERVER_VARIABLES = ("PGHOST", "PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE")

# The database the step's URL names, one per run: two gates at once take two
# browser ports, so a name made from the first keeps their test databases
# apart. pytest makes ``test_<name>`` and drops it; the named one need not
# exist.
GATE_DATABASE_PREFIX = "gate_"

# How to start the Postgres the gate expects, for a run that finds none.
START_POSTGRES_HINT = "brew services start postgresql@16"

# ``canon-commit:`` for a canon that is not a git checkout of its own.
CANON_COMMIT_NONE = "none"

# A record's fields, by the key each line starts with. deploy.sh reads
# ``canon:`` and ``canon-commit:``; ship reads the rest before it reuses a
# record (issue #488). A record ship derives for a merge from its pull
# request's head adds ``reused-from:`` and ``reused:``.
RECORD_GATE = "gate"
GATE_PASS = "pass"
RECORD_COMMIT = "commit"
RECORD_TREE = "tree"
RECORD_RECORDED = "recorded"
RECORD_HOST = "host"
RECORD_TOOLCHAIN = "toolchain"
RECORD_WORKTREE = "worktree"
RECORD_ENVIRONMENT = "environment"
RECORD_CANON = "canon"
RECORD_CANON_DIR = "canon-dir"
RECORD_CANON_COMMIT = "canon-commit"
RECORD_E2E_PORT = "e2e-port"
RECORD_DEFAULT_CANON_E2E_PORT = "default-canon-e2e-port"
RECORD_STEPS = "steps"
RECORD_REUSED_FROM = "reused-from"
RECORD_REUSED = "reused"
RECORD_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

# Every ``git status`` the gate reads lists untracked files, whatever the
# checkout's ``status.showUntrackedFiles`` says: set to ``no``, it would hide
# an untracked file from the dirty-tree check and the freshness read alike.
UNTRACKED_FILES_SHOWN = "--untracked-files=normal"

# ``worktree:`` in a record says whether the checkout held anything a record
# cannot capture. Fresh means a linked worktree holding no .env, with
# TARMAR_DOTENV_PATH unset, nothing ignored by git but what ``uv sync`` and
# ``npm ci`` make, and what they made still exactly what uv.lock and
# package-lock.json name; anything else is used. settings.py loads that .env
# (or the file the variable names) for the browser suite's dev server, and
# pytest loads every plugin installed, so a record from a used checkout may
# have tested settings or packages no other machine has. Only a fresh record
# is fit for ship to reuse (issue #488).
#
# ``./run``'s shebang is ``uv run``, which syncs the virtual environment with
# the caller's whole shell before the gate starts, so before the allowlist
# below applies: a UV_ variable there can change what it installs. The check
# that the virtual environment still matches uv.lock, run under the
# allowlist, is what catches anything that sync added or changed.
WORKTREE_FRESH = "fresh"
WORKTREE_USED = "used"
DOTENV_FILE_NAME = ".env"
DOTENV_PATH_ENV = "TARMAR_DOTENV_PATH"
# npm writes what it installed to node_modules/.package-lock.json, in
# package-lock.json's own form. ``npm ls --all`` is no check here: it compares
# node_modules with package.json's ranges, so it passes after package-lock.json
# moves to another version in range, and passes with an extra package in
# node_modules (both tried with npm 11).
NODE_PACKAGES_FOLDER = "node_modules"
NODE_MANIFEST_NAME = "package.json"
NODE_LOCKFILE_NAME = "package-lock.json"
NODE_INSTALLED_LOCKFILE_NAME = ".package-lock.json"
NODE_LOCKFILE_PACKAGES = "packages"
NODE_LOCKFILE_OPTIONAL = "optional"
# The lockfile's own fields, which npm copies into its record of the install.
NODE_LOCKFILE_HEADER = ("name", "version", "lockfileVersion", "requires")
# The root entry's fields, which npm ci copies from package.json.
NODE_ROOT_FIELDS = (
    "name",
    "version",
    "dependencies",
    "devDependencies",
    "optionalDependencies",
    "peerDependencies",
)
# What an entry requires; the root's devDependencies are installed too.
NODE_REQUIRED_FIELDS = ("dependencies", "optionalDependencies", "peerDependencies")
NODE_ROOT_ONLY_REQUIRED_FIELD = "devDependencies"
NODE_PEER_FIELD = "peerDependencies"
NODE_PEER_META_FIELD = "peerDependenciesMeta"
NODE_LIBC_OS = "linux"
# Python's names for this machine, as npm's os and cpu fields spell them.
NODE_OS_NAMES = {"darwin": "darwin", "linux": "linux", "win32": "win32"}
NODE_CPU_NAMES = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64"}
# ``git status --porcelain --ignored`` lines a fresh worktree may show, by
# name: what ``uv sync --locked`` and ``npm ci`` leave, and nothing else.
FRESH_WORKTREE_IGNORED = frozenset({"!! .venv/", f"!! {NODE_PACKAGES_FOLDER}/"})
# How ship provisions a worktree's virtual environment.
UV_SYNC_LOCKED = ("uv", "sync", "--locked")
# Exits 0 only when the virtual environment holds exactly the distributions
# uv.lock names for the groups UV_SYNC_LOCKED installs, nothing more; it
# changes nothing and fetches nothing. It reads installed distributions, so a
# loose module or .pth file in site-packages with no distribution of its own
# is not seen.
UV_SYNC_CHECK = (*UV_SYNC_LOCKED, "--exact", "--check", "--offline", "-q")

# ``toolchain:`` in a record: the versions of what the suites ran on, read the
# same way wherever a record is made or compared. Each is read with its own
# command: Python as a fresh ``uv sync --locked`` picks it, and only when the
# checkout's ``uv run`` runs that one; pango through ``uv run`` as weasyprint
# loads it. A version that cannot be read is written as TOOLCHAIN_UNKNOWN, and
# a record holding it is never reused.
TOOLCHAIN_UNKNOWN = "unknown"
PYTHON_LABEL = "python"
TOOLCHAIN_TIMEOUT_SECONDS = 60
# One line: the version, then the interpreter's own installation, which a
# virtual environment shares with the interpreter it was made from.
PYTHON_IDENTITY_CODE = (
    "import os, platform, sys; "
    "print(platform.python_version(), os.path.realpath(sys.base_prefix))"
)
PANGO_VERSION_CODE = (
    "from weasyprint.text.ffi import pango; version = pango.pango_version(); "
    "print(f'{version // 10000}.{version // 100 % 100}.{version % 100}')"
)
# The database psql connects to for the server's version: one every server
# has, whichever database the gate's Postgres URL names.
POSTGRES_MAINTENANCE_DATABASE = "postgres"
POSTGRES_VERSION_QUERY = "show server_version"

# How much of a failing step's output its failure report repeats (issue #36).
# A step's whole output still goes to the terminal or log as it runs; the
# report repeats the end of it beside the exit code, because that is where a
# check says what failed. A canon loader's refusal under makemigrations is
# five lines (SystemCheckError, a blank, ERRORS:, the error naming the file
# and the key, its HINT); forty leaves room for pytest's short summary or
# Playwright's list of failures below a traceback.
FAILED_STEP_TAIL_LINES = 40

# Every step writes into the gate's pipe (issue #36), and Python block-buffers
# stdout to a pipe while stderr stays line-buffered, so a Python step's output
# would arrive late and out of order. Unbuffered, it arrives as written.
UNBUFFERED_PYTHON = {"PYTHONUNBUFFERED": "1"}

# A step's output is read until every process holding the pipe has closed it,
# so that what its children print while they shut down (after Ctrl-C, say)
# still comes through. A process the step left running in the background
# holds the pipe too, and would keep the gate waiting for as long as it runs.
# So once the step itself has exited, the gate stops reading when the pipe has
# been quiet this long, whoever still holds it.
STRAY_OUTPUT_GRACE_SECONDS = 2.0
# A leftover process that keeps printing never lets the pipe go quiet, so
# reading also stops this long after the step exited, whatever still arrives.
STRAY_OUTPUT_CAP_SECONDS = 30.0
# While the step runs and prints nothing, how often the gate looks up from
# the pipe to see whether it has exited. It waits in select() between looks.
STEP_EXIT_CHECK_SECONDS = 0.5
# The most one read takes from the pipe.
OUTPUT_READ_BYTES = 65536


class GateError(Exception):
    """A gate run could not be completed or recorded."""


@dataclass(frozen=True)
class GateStep:
    """One check in the gate, and the environment it needs."""

    name: str
    command: list[str]
    environment: dict[str, str] = field(default_factory=dict)
    # The canon directory ``TARMAR_CANON_DIR`` names for this step, or None to
    # leave the variable unset. Kept apart from ``environment`` so the base
    # environment stays built in one place, by ``build_step_environment``.
    canon_dir: Path | None = None
    # The canon this step's pass serves, as ``reference.paths.CANON_LABELS``
    # words it, or None for a step that does not read the canon. The step's
    # name and the opening line's port header are both made from it (#10).
    canon_label: str | None = None
    # Variables the step runs without, whatever the base environment holds.
    unset: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if E2E_PORT_ENV in self.environment and self.canon_label is None:
            raise ValueError(
                f"step {self.name!r} serves the browser suite on a port but "
                "names no canon, so the gate could not say which canon that "
                "port serves (issue #10)"
            )


@dataclass(frozen=True)
class StepResult:
    """How one gate step ended."""

    step: GateStep
    # As a shell reports it: 128 + N for a step that signal N ended (#287).
    returncode: int
    seconds: float
    # The last FAILED_STEP_TAIL_LINES lines the step printed, stdout and
    # stderr together, without their line endings.
    output_tail: tuple[str, ...] = ()

    @property
    def passed(self) -> bool:
        """Whether the step exited zero."""
        return self.returncode == 0


def claimed_ports(e2e_port: str) -> tuple[int, int]:
    """The ports one Playwright run listens on: the app's and the fake Ollama's."""
    return int(e2e_port), int(e2e_port) + FAKE_OLLAMA_PORT_OFFSET


def port_listening(port: int) -> bool:
    """Whether something accepts connections on ``port`` at 127.0.0.1.

    That is what Playwright asks before it reuses a server, so it is the
    question that decides whether a run would test another checkout's code.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def busy_ports(e2e_ports: Sequence[str]) -> list[int]:
    """Every port these Playwright runs would claim that is already taken.

    Args:
        e2e_ports: The app ports; each also claims its fake Ollama's.

    Returns:
        The taken ports, app and fake Ollama alike, in order.
    """
    return [
        port
        for e2e_port in e2e_ports
        for port in claimed_ports(e2e_port)
        if port_listening(port)
    ]


def first_e2e_port_for(repository_root: Path) -> int:
    """Where this checkout's search for free ports starts (issue #966).

    The same checkout starts at the same port each run, and two checkouts
    usually start at different ones, so two gates begun together seldom
    probe the same pair.
    """
    digest = hashlib.sha256(str(repository_root.resolve()).encode()).digest()
    return int(DEFAULT_E2E_PORT) + int.from_bytes(digest[:4], "big") % E2E_PORT_SPAN


def choose_e2e_ports(
    repository_root: Path,
    *,
    e2e_port: str | None,
    default_canon_e2e_port: str | None,
) -> tuple[str, str]:
    """The two modes' browser ports: as the caller named them, or free ones.

    A port the caller names is kept as given; :func:`run_gate` refuses it if
    it is taken. A port the caller leaves out is the first in the span,
    upward of :func:`first_e2e_port_for` and wrapping round, whose app and
    fake Ollama ports are both free and claimed by neither the other mode
    nor each other.

    Args:
        repository_root: The checkout being gated.
        e2e_port: The first mode's port, or None to pick one.
        default_canon_e2e_port: The second mode's port, or None to pick one.

    Returns:
        ``(e2e_port, default_canon_e2e_port)``.

    Raises:
        GateError: No free port was left in the span.
    """
    taken = {
        port
        for named in (e2e_port, default_canon_e2e_port)
        if named is not None
        for port in claimed_ports(named)
    }
    base = int(DEFAULT_E2E_PORT)
    start = first_e2e_port_for(repository_root) - base
    candidates = (
        base + (start + step) % E2E_PORT_SPAN for step in range(E2E_PORT_SPAN)
    )

    def free_port() -> str:
        """The next candidate no other run listens on and neither mode claims."""
        for candidate in candidates:
            ports = claimed_ports(str(candidate))
            if taken.isdisjoint(ports) and not any(map(port_listening, ports)):
                taken.update(ports)
                return str(candidate)
        raise GateError(
            f"no free e2e port from {base} to {base + E2E_PORT_SPAN - 1} (with "
            f"its + {FAKE_OLLAMA_PORT_OFFSET} free too); name one with "
            "--e2e-port / --default-canon-e2e-port"
        )

    first = e2e_port if e2e_port is not None else free_port()
    second = (
        default_canon_e2e_port if default_canon_e2e_port is not None else free_port()
    )
    return first, second


def gate_steps(
    *,
    e2e_port: str,
    default_canon_e2e_port: str,
    canon_name: str,
    postgres_url: str,
) -> list[GateStep]:
    """Every check a deploy depends on, in the order the gate runs them.

    The order is the cheapest first: a formatting slip should not cost the
    twenty minutes the browser suite takes before it is reported. The suites
    that read the canon (pytest, Jest, Playwright) come around a second time,
    last, against the default canon.

    Args:
        e2e_port: Port the Playwright suite serves the app on.
        default_canon_e2e_port: Port for the default-canon Playwright run.
        canon_name: The canon the first mode serves, as
            ``reference.paths.resolve_canon`` names it.
        postgres_url: The Postgres the tests only it can run are run on; the
            database it names is replaced by this run's own.

    Returns:
        The steps, in running order.

    Raises:
        GateError: The two ports, or their fake Ollama ports, would collide,
            or ``postgres_url`` names a server on another machine.
    """
    refuse_a_remote_postgres(postgres_url)
    run_postgres_url = urlsplit(postgres_url)._replace(
        path=f"/{GATE_DATABASE_PREFIX}{e2e_port}"
    )
    claimed_ports = [
        int(port) + offset
        for port in (e2e_port, default_canon_e2e_port)
        for offset in (0, FAKE_OLLAMA_PORT_OFFSET)
    ]
    if len(set(claimed_ports)) != len(claimed_ports):
        raise GateError(
            f"e2e ports {e2e_port} and {default_canon_e2e_port} collide (each "
            f"also claims its port + {FAKE_OLLAMA_PORT_OFFSET} for the fake Ollama)"
        )
    steps_that_run_once = [
        GateStep("ruff", ["uv", "run", "ruff", "check", "."]),
        GateStep("ruff format", ["uv", "run", "ruff", "format", "--check", "."]),
        GateStep("pyright", ["uv", "run", "pyright"]),
        GateStep(
            "makemigrations",
            [
                "uv",
                "run",
                "python",
                "manage.py",
                "makemigrations",
                "--check",
                "--dry-run",
            ],
            # DEBUG=true lets settings boot without a production .env, exactly
            # as the commit hook and deploy.sh run this check.
            {"DEBUG": "true"},
        ),
        # Once, in the first mode: build/ is the same under any canon, and a
        # Tarmar canon there brings its own guides/ into the check (#921).
        GateStep(
            "build_guides",
            ["uv", "run", "python", "scripts/build_guides.py", "--check"],
        ),
        # Once: the tests only Postgres can run read no canon. Serial and
        # without coverage, so the step is the few tests it selects and not a
        # second run of the suite (#404). --isolated runs them in an
        # environment of their own, so the prod group's packages never land
        # in the checkout's .venv, which the suites run from (#436 review).
        GateStep(
            POSTGRES_STEP_NAME,
            [
                "uv",
                "run",
                "--isolated",
                "--locked",
                "--group",
                "prod",
                "pytest",
                "-q",
                "-n0",
                "--no-cov",
                "-m",
                POSTGRES_MARKER,
            ],
            {"DATABASE_URL": run_postgres_url.geturl()},
            unset=POSTGRES_SERVER_VARIABLES,
        ),
    ]
    return [
        *steps_that_run_once,
        *suite_steps(
            e2e_port=e2e_port, canon_dir=None, canon_label=CANON_LABELS[canon_name]
        ),
        # DEFAULT_CANON_DIR is absolute: the suites start servers and child
        # processes in other working directories.
        *suite_steps(
            e2e_port=default_canon_e2e_port,
            canon_dir=DEFAULT_CANON_DIR,
            canon_label=CANON_LABELS[DEFAULT_CANON_NAME],
        ),
    ]


def gate_postgres_url(environment: dict[str, str]) -> str:
    """The Postgres the gate's Postgres step runs on, from ``environment``."""
    return environment.get(GATE_POSTGRES_URL_ENV) or DEFAULT_GATE_POSTGRES_URL


def refuse_a_remote_postgres(postgres_url: str) -> None:
    """Refuse a Postgres on another machine for the gate's Postgres step.

    Args:
        postgres_url: The ``DATABASE_URL`` the step would run with.

    Raises:
        GateError: It names no Postgres, its host is neither one socket
            directory nor this machine written out, or a query parameter could
            choose another server, or it cannot be read as one host and one
            port (a bracketed host list, or a list of ports).
    """
    try:
        parts = urlsplit(postgres_url)
        # Read only to refuse what urlsplit cannot parse, a port list among it.
        _port = parts.port
    except ValueError as unreadable:
        raise GateError(
            f"{GATE_POSTGRES_URL_ENV} cannot be read as one Postgres on one port "
            f"({unreadable}); the gate makes and drops a test database, so it "
            "must name exactly one"
        ) from unreadable
    if parts.scheme not in POSTGRES_URL_SCHEMES:
        raise GateError(
            f"{GATE_POSTGRES_URL_ENV} is a {parts.scheme or 'schemeless'} URL; "
            f"only {', '.join(sorted(POSTGRES_URL_SCHEMES))} name a Postgres"
        )
    host = unquote(parts.hostname or "")
    if (
        not POSTGRES_SOCKET_DIRECTORY.fullmatch(host)
        and host not in LOCAL_POSTGRES_HOSTS
    ):
        raise GateError(
            f"{GATE_POSTGRES_URL_ENV} names a Postgres on {host or 'no host'}; "
            "the gate makes and drops a test database, so only a socket "
            "directory or this machine by name will do"
        )
    unexpected = sorted(
        {name for name, _value in parse_qsl(parts.query, keep_blank_values=True)}
        - POSTGRES_URL_QUERY_ALLOWED
    )
    if unexpected:
        raise GateError(
            f"{GATE_POSTGRES_URL_ENV} gives {', '.join(unexpected)}, which could "
            f"choose another server; only {', '.join(sorted(POSTGRES_URL_QUERY_ALLOWED))} "
            "may be given"
        )


def postgres_refusal(step: GateStep, pg_isready: str = "pg_isready") -> str:
    """Why the Postgres step cannot run, or ``""`` when Postgres answers.

    Asked before the first step, so a run with no Postgres stops at once and
    says how to start it, rather than after the suites with psycopg's error.

    Args:
        step: The Postgres step, whose ``DATABASE_URL`` names the server.
        pg_isready: The command that asks.

    Returns:
        The reason, or ``""``.
    """
    parts = urlsplit(step.environment["DATABASE_URL"])
    host = unquote(parts.hostname or "")
    question = [pg_isready, f"--host={host}", "--timeout=5"]
    if parts.port is not None:
        question.append(f"--port={parts.port}")
    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in POSTGRES_SERVER_VARIABLES
    }
    try:
        answered = subprocess.run(
            question, env=environment, capture_output=True, text=True, check=False
        )
    except FileNotFoundError:
        return f"{pg_isready} is not installed, so no Postgres can be asked"
    if answered.returncode == 0:
        return ""
    return (
        f"no Postgres answers at {host} ({answered.stdout.strip()}); start it "
        f"with `{START_POSTGRES_HINT}`"
    )


def suite_steps(
    *, e2e_port: str, canon_dir: Path | None, canon_label: str
) -> list[GateStep]:
    """The three suites that read the canon, for one canon.

    Args:
        e2e_port: Port the Playwright suite serves the app on.
        canon_dir: The directory ``TARMAR_CANON_DIR`` names, or None for none.
        canon_label: The canon this pass serves, as ``CANON_LABELS`` words it:
            each step carries it and is named for it.

    Returns:
        The pytest, Jest and Playwright steps.
    """
    name_suffix = f" ({canon_label})"
    return [
        GateStep(
            f"pytest{name_suffix}",
            ["uv", "run", "pytest", "-q"],
            canon_dir=canon_dir,
            canon_label=canon_label,
        ),
        GateStep(
            f"jest{name_suffix}",
            ["npx", "jest"],
            canon_dir=canon_dir,
            canon_label=canon_label,
        ),
        GateStep(
            f"playwright{name_suffix}",
            # --check judges JS coverage against package.json's stored
            # threshold and never rewrites or stages it (issue #576).
            [
                "uv",
                "run",
                "python",
                "scripts/update_js_coverage_threshold.py",
                "--check",
            ],
            {E2E_PORT_ENV: e2e_port},
            canon_dir=canon_dir,
            canon_label=canon_label,
        ),
    ]


def e2e_ports_header(steps: Sequence[GateStep]) -> str:
    """Which port serves which canon, for the line that opens a gate run.

    Read from the browser steps themselves, from the label each one's name
    is made from, so the line cannot name a different canon from the step it
    describes (issue #10: it once called the Tarmar pass's port the default
    canon's).

    Args:
        steps: The gate's steps, in running order.

    Returns:
        e.g. ``"e2e ports 8390 for the Tarmar canon, 8391 for the default
        canon"``, or ``""`` when no step serves the browser suite.
    """
    ports = [
        f"{step.environment[E2E_PORT_ENV]} for the {step.canon_label}"
        for step in steps
        if E2E_PORT_ENV in step.environment
    ]
    if not ports:
        return ""
    return f"e2e ports {', '.join(ports)}"


def build_step_environment(
    *,
    debug: bool = False,
    canon_dir: Path | None = None,
    base: dict[str, str] | None = None,
) -> dict[str, str]:
    """The environment ``./run`` builds, loaded from the wrapper itself.

    ``run`` injects Homebrew's lib directory into ``DYLD_FALLBACK_LIBRARY_PATH``
    on macOS or weasyprint cannot dlopen libpango. Loading that function rather
    than copying it keeps one definition of the environment the suites get,
    whether they are started by ``./run gate`` or by this file directly. The
    wrapper has no ``.py`` suffix, hence the explicit loader.

    Only the caller's variables named in ``GATE_ENVIRONMENT_NAMES`` are
    kept, so nothing else in the caller's shell reaches a step (issue #488).

    ``TARMAR_CANON_DIR`` is set to ``canon_dir`` when one is given. Otherwise
    the caller's own value, if any, is left alone, so a canon that lives
    outside the checkout can be gated.

    Args:
        debug: Passed through to the wrapper's ``build_env``.
        canon_dir: The canon directory the steps should run against, or None
            to leave ``TARMAR_CANON_DIR`` as the caller has it.
        base: The environment to build on, or None for this process's. Only
            its ``GATE_ENVIRONMENT_NAMES`` are kept.

    Returns:
        The environment to hand each step.
    """
    caller = os.environ if base is None else base
    allowed = {name: caller[name] for name in GATE_ENVIRONMENT_NAMES if name in caller}
    loader = importlib.machinery.SourceFileLoader("tarmar_run_wrapper", str(RUN_SCRIPT))
    specification = importlib.util.spec_from_loader(loader.name, loader)
    if specification is None:
        raise GateError(f"could not load {RUN_SCRIPT}")
    wrapper = importlib.util.module_from_spec(specification)
    loader.exec_module(wrapper)
    environment: dict[str, str] = wrapper.build_env(debug=debug, base=allowed)
    if canon_dir is not None:
        environment[CANON_DIR_ENV] = str(canon_dir)
    return environment


def git_output(repository_root: Path, *arguments: str) -> str:
    """Run git in ``repository_root`` and return its stdout, stripped.

    Args:
        repository_root: The checkout to run in.
        *arguments: Arguments after ``git``.

    Returns:
        The command's standard output with surrounding whitespace removed.

    Raises:
        subprocess.CalledProcessError: git exited non-zero.
    """
    completed = subprocess.run(
        ["git", "-C", str(repository_root), *arguments],
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip()


def head_commit_sha(repository_root: Path) -> str:
    """The full SHA of HEAD in ``repository_root``."""
    return git_output(repository_root, "rev-parse", "HEAD")


def uncommitted_changes(repository_root: Path) -> list[str]:
    """Porcelain lines for every changed, staged or untracked path.

    Ignored files are left out, so build artefacts the suites write do not
    count as a dirty tree.

    Args:
        repository_root: The checkout to inspect.

    Returns:
        One porcelain line per path, empty when the tree is clean.
    """
    porcelain = git_output(
        repository_root, "status", "--porcelain", UNTRACKED_FILES_SHOWN
    )
    return [line for line in porcelain.splitlines() if line.strip()]


def canon_checkout_root(canon_dir: Path) -> Path | None:
    """``canon_dir`` when it is the top of a git checkout of its own, else None.

    The default canon sits inside this repository, so it is not one: its
    commit is this checkout's, already in the note as ``commit:``.
    """
    completed = subprocess.run(
        ["git", "-C", str(canon_dir), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        return None
    top_level = Path(completed.stdout.strip()).resolve()
    return top_level if top_level == canon_dir.resolve() else None


def canon_commit_sha(canon_dir: Path) -> str:
    """The commit a canon checkout is at, or ``none`` when it is not one."""
    root = canon_checkout_root(canon_dir)
    if root is None:
        return CANON_COMMIT_NONE
    return git_output(root, "rev-parse", "HEAD")


def canon_uncommitted_changes(canon_dir: Path) -> list[str]:
    """``git status --porcelain`` lines of a canon checkout; none if not one."""
    root = canon_checkout_root(canon_dir)
    if root is None:
        return []
    return uncommitted_changes(root)


def this_host() -> str:
    """The machine's name, as a record's ``host:`` gives it."""
    return socket.gethostname()


def tree_sha(repository_root: Path, commit_sha: str) -> str:
    """The tree ``commit_sha`` holds."""
    return git_output(repository_root, "rev-parse", f"{commit_sha}^{{tree}}")


def worktree_freshness(
    repository_root: Path, environment: dict[str, str]
) -> tuple[str, list[str]]:
    """Whether the checkout is fresh, and why not when it is used.

    Args:
        repository_root: The checkout the suites are about to run in.
        environment: The environment they run with.

    Returns:
        ``WORKTREE_FRESH`` or ``WORKTREE_USED``, and each reason it is used.
    """
    reasons: list[str] = []
    dotenv = repository_root / DOTENV_FILE_NAME
    if dotenv.is_symlink() or dotenv.exists():
        reasons.append(f"it holds {DOTENV_FILE_NAME}")
    if environment.get(DOTENV_PATH_ENV):
        reasons.append(f"{DOTENV_PATH_ENV} is set")
    porcelain = git_output(
        repository_root, "status", "--porcelain", "--ignored", UNTRACKED_FILES_SHOWN
    )
    others = [
        line
        for line in porcelain.splitlines()
        if line.strip() and line not in FRESH_WORKTREE_IGNORED
    ]
    if others:
        reasons.append(f"git shows {', '.join(others)}")
    git_dir, common_dir = git_output(
        repository_root,
        "rev-parse",
        "--path-format=absolute",
        "--git-dir",
        "--git-common-dir",
    ).splitlines()
    if Path(git_dir).resolve() == Path(common_dir).resolve():
        reasons.append("it is a repository's main checkout, not a linked worktree")
    reasons += installation_differences(repository_root, environment)
    return (WORKTREE_USED if reasons else WORKTREE_FRESH), reasons


def installation_differences(
    repository_root: Path, environment: dict[str, str]
) -> list[str]:
    """How the installed packages differ from the lockfiles, if they do.

    Args:
        repository_root: The checkout the suites are about to run in.
        environment: The environment they run with.

    Returns:
        One reason for each of the virtual environment and node_modules that
        is not exactly what its lockfile names.
    """
    reasons = [python_installation_difference(repository_root, environment)]
    reasons.append(node_installation_difference(repository_root))
    return [reason for reason in reasons if reason]


def python_installation_difference(
    repository_root: Path, environment: dict[str, str]
) -> str:
    """Why the virtual environment is not what uv.lock names, or "" when it is."""
    try:
        completed = subprocess.run(
            [*UV_SYNC_CHECK, "--project", str(repository_root)],
            env=environment,
            capture_output=True,
            text=True,
            timeout=TOOLCHAIN_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as failure:
        return f"uv could not check its virtual environment: {type(failure).__name__}"
    if completed.returncode != 0:
        said = completed.stderr.strip().splitlines()
        return (
            "its virtual environment is not exactly what uv.lock names "
            f"(uv sync --check exit {completed.returncode}"
            + (f": {said[-1].strip()}" if said else "")
            + ")"
        )
    return ""


@dataclass(frozen=True)
class NodePlatform:
    """This machine as npm's os, cpu and libc fields name it."""

    os: str
    cpu: str
    libc: str


def this_node_platform() -> NodePlatform:
    """The platform npm installs for on this machine."""
    os_name = NODE_OS_NAMES.get(sys.platform, sys.platform)
    machine = platform.machine().lower()
    libc = ""
    if os_name == NODE_LIBC_OS:
        libc = "glibc" if platform.libc_ver()[0] == "glibc" else "musl"
    return NodePlatform(os_name, NODE_CPU_NAMES.get(machine, machine), libc)


def platform_allows(rules: object, value: str) -> bool:
    """Whether an os, cpu or libc field lets ``value`` in, as npm reads one.

    npm-install-checks' rule: a ``!name`` that matches shuts it out, and a
    list holding any plain name must hold ``value``.
    """
    if isinstance(rules, str):
        listed = [rules]
    elif isinstance(rules, list):
        listed = [str(rule) for rule in rules]
    else:
        # Absent, or of no shape npm reads: nothing rules this platform out,
        # so a missing entry is not let off on its account.
        return True
    if listed == ["any"]:
        return True
    negated = [rule[1:] for rule in listed if rule.startswith("!")]
    plain = [rule for rule in listed if not rule.startswith("!")]
    if value in negated:
        return False
    return value in plain or not plain


def runs_on(entry: dict, node_platform: NodePlatform) -> bool:
    """Whether npm installs a lockfile entry on ``node_platform``."""
    return (
        platform_allows(entry.get("os"), node_platform.os)
        and platform_allows(entry.get("cpu"), node_platform.cpu)
        and (
            node_platform.os != NODE_LIBC_OS
            or platform_allows(entry.get("libc"), node_platform.libc)
        )
    )


def required_names(entry: dict, *, root: bool) -> set[str]:
    """The packages a lockfile entry needs installed: peers marked optional not."""
    fields = (*NODE_REQUIRED_FIELDS, *((NODE_ROOT_ONLY_REQUIRED_FIELD,) * root))
    names = {name for field_name in fields for name in entry.get(field_name) or {}}
    optional_peers = {
        name
        for name, meta in (entry.get(NODE_PEER_META_FIELD) or {}).items()
        if isinstance(meta, dict) and meta.get(NODE_LOCKFILE_OPTIONAL)
    }
    others = {
        name
        for field_name in fields
        if field_name != NODE_PEER_FIELD
        for name in entry.get(field_name) or {}
    }
    return names - (optional_peers - others)


def resolved_location(packages: dict, dependent: str, name: str) -> str:
    """Where Node finds ``name`` from ``dependent``: the nearest node_modules up.

    Returns:
        The lockfile key, or "" when no entry holds it.
    """
    base = dependent
    while True:
        prefix = f"{base}/" if base else ""
        candidate = f"{prefix}{NODE_PACKAGES_FOLDER}/{name}"
        if candidate in packages:
            return candidate
        if not base:
            return ""
        base = base[: base.rfind(f"{NODE_PACKAGES_FOLDER}/")].rstrip("/")


def left_out_on(packages: dict, installed: dict, node_platform: NodePlatform) -> set:
    """The entries npm rightly leaves out of node_modules on ``node_platform``.

    An optional entry is left out when its os, cpu or libc rules this platform
    out, or when everything that requires it is left out itself (what a
    binding for another platform alone requires).
    """
    missing = {name for name in packages if name and name not in installed}
    dependents: dict[str, set[str]] = {name: set() for name in missing}
    for path, entry in packages.items():
        for required in required_names(entry, root=not path):
            location = resolved_location(packages, path, required)
            if location in dependents:
                dependents[location].add(path)
    optional = {name for name in missing if packages[name].get(NODE_LOCKFILE_OPTIONAL)}
    left_out = {name for name in optional if not runs_on(packages[name], node_platform)}
    grown = True
    while grown:
        grown = False
        for name in sorted(optional - left_out):
            if dependents[name] <= left_out:
                left_out.add(name)
                grown = True
    return left_out


def read_node_lockfile(path: Path) -> tuple[dict, dict[str, dict]]:
    """A lockfile and its packages, each entry checked to be a mapping.

    Raises:
        OSError: It cannot be read.
        ValueError: It is not JSON, or not of a lockfile's shape.
    """
    lockfile = json.loads(path.read_text(encoding="utf-8"))
    packages = (
        lockfile.get(NODE_LOCKFILE_PACKAGES) if isinstance(lockfile, dict) else None
    )
    if not isinstance(packages, dict) or not all(
        isinstance(entry, dict) for entry in packages.values()
    ):
        raise ValueError(f"{path.name} is not of a lockfile's shape")
    return lockfile, packages


def node_installation_difference(
    repository_root: Path, node_platform: NodePlatform | None = None
) -> str:
    """Why node_modules is not what package-lock.json names, or "" when it is.

    npm's record of what it installed must match package-lock.json entry for
    entry, but for those ``left_out_on`` names; package-lock.json's root entry
    must be package.json's; and the record must be newer than node_modules and
    every package folder in it, so a folder added or changed since, by hand or
    by another install, is caught. This is stricter than npm's own trust in
    its record, which looks at the folders' times alone.

    Args:
        repository_root: The checkout the suites are about to run in.
        node_platform: The platform to judge optional packages by, or None for
            this machine's.
    """
    node_platform = node_platform or this_node_platform()
    packages = repository_root / NODE_PACKAGES_FOLDER
    installed_lockfile = packages / NODE_INSTALLED_LOCKFILE_NAME
    lockfile_path = repository_root / NODE_LOCKFILE_NAME
    if not installed_lockfile.is_file() or not lockfile_path.is_file():
        return (
            f"{NODE_PACKAGES_FOLDER} holds no {NODE_INSTALLED_LOCKFILE_NAME} "
            f"to compare with {NODE_LOCKFILE_NAME}"
        )
    try:
        installed_header, installed = read_node_lockfile(installed_lockfile)
        locked_header, locked = read_node_lockfile(lockfile_path)
        manifest = json.loads(
            (repository_root / NODE_MANIFEST_NAME).read_text(encoding="utf-8")
        )
        if not isinstance(manifest, dict):
            raise ValueError(f"{NODE_MANIFEST_NAME} is not an object")
    except (OSError, ValueError) as failure:
        return f"its npm lockfiles could not be read: {failure}"
    root = locked.get("", {})
    if any(root.get(name) != manifest.get(name) for name in NODE_ROOT_FIELDS):
        return f"{NODE_LOCKFILE_NAME}'s root entry is not {NODE_MANIFEST_NAME}'s"
    if any(
        installed_header.get(name) != locked_header.get(name)
        for name in NODE_LOCKFILE_HEADER
    ):
        return f"{NODE_PACKAGES_FOLDER} was installed from another {NODE_LOCKFILE_NAME}"
    left_out = left_out_on(locked, installed, node_platform)
    differing = sorted(
        name
        for name in (set(locked) | set(installed)) - {""}
        if locked.get(name) != installed.get(name) and name not in left_out
    )
    if differing:
        return (
            f"{NODE_PACKAGES_FOLDER} is not what {NODE_LOCKFILE_NAME} names: "
            f"{', '.join(differing[:3])}"
        )
    written = installed_lockfile.stat().st_mtime_ns
    folders = {packages}
    for name in installed:
        folders |= {repository_root / name, (repository_root / name).parent}
    changed = sorted(
        str(folder.relative_to(repository_root))
        for folder in folders
        if not folder.is_dir() or folder.stat().st_mtime_ns > written
    )
    if changed:
        return (
            f"{NODE_PACKAGES_FOLDER} changed since npm recorded it: "
            f"{', '.join(changed[:3])}"
        )
    return ""


def toolchain_commands(
    repository_root: Path, postgres_url: str
) -> list[tuple[str, list[str]]]:
    """Each part of ``toolchain:`` and the command that prints its version.

    Args:
        repository_root: The checkout whose interpreter runs the suites.
        postgres_url: The Postgres the gate's Postgres step runs on.

    Returns:
        (label, command) pairs, in the order the line lists them after
        Python, which ``python_version`` reads.
    """
    server_url = urlsplit(postgres_url)._replace(
        path=f"/{POSTGRES_MAINTENANCE_DATABASE}"
    )
    return [
        ("node", ["node", "--version"]),
        ("postgres", ["psql", server_url.geturl(), "-XAtqc", POSTGRES_VERSION_QUERY]),
        ("pango", [*checkout_python(repository_root), "-c", PANGO_VERSION_CODE]),
    ]


def checkout_python(repository_root: Path) -> list[str]:
    """The command that runs the interpreter the suites run on, ``uv run``'s."""
    return ["uv", "run", "--no-sync", "--project", str(repository_root), "python"]


def python_version(repository_root: Path, environment: dict[str, str]) -> str:
    """The suites' Python, when it is the one a fresh ``uv sync --locked`` picks.

    Ship's worktree gets a fresh virtual environment, so a record made there
    names the interpreter uv picks for the project. A checkout's older
    environment may have been made from another, and then neither a record
    made in it nor a comparison read from it would say what a fresh worktree
    runs. The two are compared as interpreters, by version and installation,
    not by version alone.

    Args:
        repository_root: The checkout whose interpreter runs the suites.
        environment: The environment to ask uv in.

    Returns:
        The version, or ``TOOLCHAIN_UNKNOWN`` when either cannot be read or
        they are not the same interpreter.
    """
    found = tool_version(
        PYTHON_LABEL,
        ["uv", "python", "find", "--system", "--project", str(repository_root)],
        environment,
    )
    if found == TOOLCHAIN_UNKNOWN:
        return TOOLCHAIN_UNKNOWN
    picked = tool_version(
        PYTHON_LABEL, [found, "-c", PYTHON_IDENTITY_CODE], environment
    )
    running = tool_version(
        PYTHON_LABEL,
        [*checkout_python(repository_root), "-c", PYTHON_IDENTITY_CODE],
        environment,
    )
    if TOOLCHAIN_UNKNOWN in (picked, running):
        return TOOLCHAIN_UNKNOWN
    if picked != running:
        announce(
            f"toolchain: the checkout runs {PYTHON_LABEL} {running}, but a fresh "
            f"uv sync would pick {picked}"
        )
        return TOOLCHAIN_UNKNOWN
    return running.split(" ", 1)[0]


def tool_version(
    label: str, command: Sequence[str], environment: dict[str, str]
) -> str:
    """The first line ``command`` prints, or ``TOOLCHAIN_UNKNOWN`` with a warning.

    The warning names the part by ``label`` alone: a command can hold a
    Postgres URL.

    Args:
        label: The part of ``toolchain:`` the command reads.
        command: A command that prints a version.
        environment: The environment to run it with.

    Returns:
        The version, or ``TOOLCHAIN_UNKNOWN`` when the command is missing,
        fails, prints nothing or does not finish.
    """
    try:
        completed = subprocess.run(
            list(command),
            env=environment,
            capture_output=True,
            text=True,
            timeout=TOOLCHAIN_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as failure:
        announce(
            f"toolchain: {label}'s version could not be read: {type(failure).__name__}"
        )
        return TOOLCHAIN_UNKNOWN
    lines = completed.stdout.strip().splitlines()
    if completed.returncode != 0 or not lines:
        announce(
            f"toolchain: {label}'s version could not be read "
            f"(exit {completed.returncode})"
        )
        return TOOLCHAIN_UNKNOWN
    return lines[0].strip()


def read_toolchain(
    *, repository_root: Path, environment: dict[str, str], postgres_url: str
) -> str:
    """The ``toolchain:`` line for this machine and checkout.

    Ship computes its own line through this function too, so a record and the
    machine it would be reused on are compared the same way.

    Args:
        repository_root: The checkout whose interpreter runs the suites.
        environment: The environment the suites run with; libpq's own choice
            of server is left out, as the Postgres step leaves it out.
        postgres_url: The Postgres the gate's Postgres step runs on.

    Returns:
        ``python <version>, node <version>, postgres <version>, pango <version>``.
    """
    tool_environment = {
        name: value
        for name, value in environment.items()
        if name not in POSTGRES_SERVER_VARIABLES
    }
    parts = [(PYTHON_LABEL, python_version(repository_root, tool_environment))]
    parts += [
        (label, tool_version(label, command, tool_environment))
        for label, command in toolchain_commands(repository_root, postgres_url)
    ]
    return ", ".join(f"{label} {version}" for label, version in parts)


def parse_gate_record(record: str) -> dict[str, str]:
    """A note's ``key: value`` lines as a mapping."""
    fields: dict[str, str] = {}
    for line in record.splitlines():
        key, separator, value = line.partition(":")
        if separator:
            fields[key.strip()] = value.strip()
    return fields


def gate_note_body(
    *,
    commit_sha: str,
    tree: str,
    recorded_at: datetime,
    host: str,
    toolchain: str,
    worktree: str,
    canon_name: str,
    canon_dir: Path,
    canon_commit: str,
    e2e_port: str,
    default_canon_e2e_port: str,
    step_names: Sequence[str],
) -> str:
    """The text of the note recorded against a passing commit.

    Args:
        commit_sha: The commit every step ran on.
        tree: The tree that commit holds.
        recorded_at: When the run finished.
        host: The machine that ran the suites.
        toolchain: The versions of what they ran on (``read_toolchain``).
        worktree: ``WORKTREE_FRESH`` or ``WORKTREE_USED``.
        canon_name: Which canon the first mode ran against ("tarmar" or
            "default"), as ``reference.paths`` names it.
        canon_dir: That canon's directory.
        canon_commit: The commit that canon's own checkout was at, or
            ``none`` when it is not a checkout of its own.
        e2e_port: The port the browser suite used.
        default_canon_e2e_port: The port the default-canon browser run used.
        step_names: The steps that passed, in running order.

    Returns:
        A plain ``key: value`` block, one field per line.
    """
    return format_gate_record(
        [
            (RECORD_GATE, GATE_PASS),
            (RECORD_COMMIT, commit_sha),
            (RECORD_TREE, tree),
            (RECORD_RECORDED, format_record_time(recorded_at)),
            (RECORD_HOST, host),
            (RECORD_TOOLCHAIN, toolchain),
            (RECORD_WORKTREE, worktree),
            (RECORD_ENVIRONMENT, ENVIRONMENT_ALLOWLISTED),
            (RECORD_CANON, canon_name),
            (RECORD_CANON_DIR, str(canon_dir)),
            (RECORD_CANON_COMMIT, canon_commit),
            (RECORD_E2E_PORT, e2e_port),
            (RECORD_DEFAULT_CANON_E2E_PORT, default_canon_e2e_port),
            (RECORD_STEPS, format_step_names(step_names)),
        ]
    )


def format_gate_record(fields: Sequence[tuple[str, str]]) -> str:
    """A record's text: one ``key: value`` line per field, in order."""
    return "\n".join(f"{key}: {value}" for key, value in fields)


def format_record_time(moment: datetime) -> str:
    """A time as a record writes it, in UTC."""
    return moment.astimezone(UTC).strftime(RECORD_TIME_FORMAT)


def parse_record_time(text: str) -> datetime:
    """A record's time back as an aware datetime.

    Raises:
        ValueError: ``text`` is not a time as ``format_record_time`` writes it.
    """
    return datetime.strptime(text, RECORD_TIME_FORMAT).replace(tzinfo=UTC)


def format_step_names(step_names: Sequence[str]) -> str:
    """The ``steps:`` value for steps that passed, in running order."""
    return ", ".join(step_names)


def fetch_gate_notes(repository_root: Path, remote: str = DEFAULT_REMOTE) -> bool:
    """Bring the remote's gate notes into the local ref, if it has any.

    A plain ``git fetch`` does not carry ``refs/notes/*``, so both this and
    ``deploy.sh`` ask for the ref by name. A remote with no gate notes yet is
    not an error.

    Args:
        repository_root: The checkout to fetch into.
        remote: The remote to fetch from.

    Returns:
        Whether the ref was fetched.
    """
    completed = subprocess.run(
        [
            "git",
            "-C",
            str(repository_root),
            "fetch",
            "--quiet",
            remote,
            f"+{GATE_NOTES_REF}:{GATE_NOTES_REF}",
        ],
        capture_output=True,
        text=True,
    )
    return completed.returncode == 0


def write_gate_note(repository_root: Path, commit_sha: str, note_body: str) -> None:
    """Attach ``note_body`` to ``commit_sha``, replacing any earlier note.

    Args:
        repository_root: The checkout holding the commit.
        commit_sha: The commit the suites ran on.
        note_body: The record, as ``gate_note_body`` writes it.

    Raises:
        subprocess.CalledProcessError: git could not write the note.
    """
    git_output(
        repository_root,
        "notes",
        f"--ref={NOTES_REF_NAME}",
        "add",
        "--force",
        "--message",
        note_body,
        commit_sha,
    )


def read_gate_record(repository_root: Path, commit_sha: str) -> str | None:
    """The gate note on ``commit_sha``, or None when it has none.

    Args:
        repository_root: The checkout to read from.
        commit_sha: The commit to look up.

    Returns:
        The note's text, or None.
    """
    completed = subprocess.run(
        [
            "git",
            "-C",
            str(repository_root),
            "notes",
            f"--ref={NOTES_REF_NAME}",
            "show",
            commit_sha,
        ],
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        return None
    return completed.stdout.strip()


def push_gate_notes(
    repository_root: Path, remote: str = DEFAULT_REMOTE
) -> subprocess.CompletedProcess[str]:
    """Push the gate notes ref to ``remote``, without forcing.

    Args:
        repository_root: The checkout to push from.
        remote: The remote to push to.

    Returns:
        The completed push, for the caller to judge.
    """
    return subprocess.run(
        ["git", "-C", str(repository_root), "push", remote, GATE_NOTES_REF],
        capture_output=True,
        text=True,
    )


def record_passing_commit(
    repository_root: Path,
    commit_sha: str,
    note_body: str,
    *,
    push: bool = True,
    remote: str = DEFAULT_REMOTE,
) -> None:
    """Record ``commit_sha`` as having passed, and put the note on the remote.

    Args:
        repository_root: The checkout the suites ran in.
        commit_sha: The commit they ran on.
        note_body: The record, as ``gate_note_body`` writes it.
        push: Whether to push the ref. A local-only record is invisible to
            ``deploy.sh`` on the deploy host.
        remote: The remote to fetch from and push to.

    Raises:
        GateError: The note was written locally but could not be pushed.
    """
    if push:
        fetch_gate_notes(repository_root, remote)
    write_gate_note(repository_root, commit_sha, note_body)
    if not push:
        return
    pushed = push_gate_notes(repository_root, remote)
    if pushed.returncode != 0:
        # Another gate run moved the ref between the fetch and the push. Take
        # its version of the ref and put this note back on top: notes are keyed
        # by commit, so re-adding one loses none of the others.
        fetch_gate_notes(repository_root, remote)
        write_gate_note(repository_root, commit_sha, note_body)
        pushed = push_gate_notes(repository_root, remote)
    if pushed.returncode != 0:
        raise GateError(
            f"{commit_sha} is recorded locally but {GATE_NOTES_REF} would not "
            f"push to {remote}, so a deploy will not see it:\n"
            f"{pushed.stderr.strip()}"
        )


def remote_branch_head(
    repository_root: Path, remote: str = DEFAULT_REMOTE, branch: str = DEPLOY_BRANCH
) -> str | None:
    """The commit ``branch`` points at on ``remote`` now, or None if absent.

    Args:
        repository_root: The checkout to ask from.
        remote: The remote to ask.
        branch: The branch to look up.

    Returns:
        The full sha, or None when the remote has no such branch.

    Raises:
        subprocess.CalledProcessError: git could not reach the remote.
    """
    listed = git_output(repository_root, "ls-remote", remote, f"refs/heads/{branch}")
    return listed.split()[0] if listed else None


def dispatch_deploy_workflow(repository_root: Path, commit_sha: str) -> str:
    """Start the Deploy workflow on ``DEPLOY_BRANCH`` with gh, for ``commit_sha``.

    deploy.sh deploys whatever the branch points at when the run starts, which
    can be later than now: the run may wait behind another deploy. So it is
    told the commit this record vouches for (``--expect``), and stands down,
    green, if the branch has moved to a commit with no record of its own. gh
    picks the repository from the checkout's remote.

    Args:
        repository_root: The checkout to run gh in.
        commit_sha: The commit the record is for.

    Returns:
        What gh printed, which names the run it started.

    Raises:
        subprocess.CalledProcessError: gh refused or failed.
        FileNotFoundError: gh is not installed.
    """
    started = subprocess.run(
        [
            "gh",
            "workflow",
            "run",
            DEPLOY_WORKFLOW,
            "--ref",
            DEPLOY_BRANCH,
            "-f",
            f"command=--expect {commit_sha}",
        ],
        cwd=repository_root,
        capture_output=True,
        text=True,
        check=True,
    )
    return f"{started.stdout}{started.stderr}".strip()


def start_deploy_if_head(
    repository_root: Path, commit_sha: str, remote: str = DEFAULT_REMOTE
) -> str:
    """Start Deploy when ``commit_sha`` is still the head of the deploy branch.

    deploy.sh deploys whatever the branch points at, and refuses a commit with
    no record. So a pass on an older commit starts nothing: the newer commit's
    own gate run deploys it.

    Args:
        repository_root: The checkout the gate ran in.
        commit_sha: The commit just recorded.
        remote: The remote holding the branch.

    Returns:
        What happened, for the gate to announce.

    Raises:
        subprocess.CalledProcessError: git or gh failed.
        FileNotFoundError: gh is not installed.
    """
    head = remote_branch_head(repository_root, remote)
    if head != commit_sha:
        return (
            f"not deploying: {DEPLOY_BRANCH} is at {head or 'nothing'}, not "
            f"{commit_sha}; a gate run on that commit deploys it"
        )
    printed = dispatch_deploy_workflow(repository_root, commit_sha)
    started = f"started {DEPLOY_WORKFLOW} for {commit_sha}"
    return f"{started}: {printed}" if printed else started


def announce(message: str) -> None:
    """Print a gate progress line, flushed so it interleaves with the suites."""
    print(f"[gate] {message}", flush=True)


@dataclass
class StepOutput:
    """A step's output as read so far, echoed a line at a time.

    The state lives here rather than in :func:`echo_output`'s locals so a
    second call, after Ctrl-C interrupted the first, carries on where it
    stopped: a line half read, or lines read but not yet printed.
    """

    # The last FAILED_STEP_TAIL_LINES lines, without their endings.
    tail: deque[str] = field(
        default_factory=lambda: deque(maxlen=FAILED_STEP_TAIL_LINES)
    )
    # Whole lines read but not yet printed.
    waiting: deque[str] = field(default_factory=deque)
    # The start of a line whose end has not arrived yet.
    unfinished: str = ""
    decoder: codecs.IncrementalDecoder = field(
        default_factory=lambda: codecs.getincrementaldecoder("utf-8")(errors="replace")
    )

    def take(self, chunk: bytes) -> None:
        """Add what one read returned, printing each line it completes."""
        lines = (self.unfinished + self.decoder.decode(chunk)).split("\n")
        self.unfinished = lines.pop()
        self.waiting.extend(lines)
        self.print_waiting()

    def finish(self) -> None:
        """The pipe is done with: print whatever is left, ended or not."""
        last = self.unfinished + self.decoder.decode(b"", final=True)
        self.unfinished = ""
        if last:
            self.waiting.append(last)
        self.print_waiting()

    def print_waiting(self) -> None:
        """Print each line read and not yet printed, keeping it for the tail."""
        while self.waiting:
            line = self.waiting.popleft()
            self.tail.append(line.rstrip("\r"))
            print(line, flush=True)


def echo_output(process: subprocess.Popen[bytes], output: StepOutput) -> None:
    """Echo a step's output until the pipe closes, or the step is long gone.

    The trade-off, stated plainly: once the step itself has exited, what a
    process it left behind writes is read only while it keeps coming within
    :data:`STRAY_OUTPUT_GRACE_SECONDS` of the last output, and never past
    :data:`STRAY_OUTPUT_CAP_SECONDS` after the exit. Later output from such a
    process is not read or shown, and a process that keeps printing is cut
    off at the cap; in exchange, nothing the step leaves running can keep the
    gate waiting.

    Args:
        process: The step, with its stdout and stderr on one pipe.
        output: Where the output read so far is kept.
    """
    output.print_waiting()
    # stdout=PIPE always opens one; the assert narrows the type, as in
    # ship.run_gate.
    assert process.stdout is not None
    descriptor = process.stdout.fileno()
    exited_at: float | None = None
    while True:
        if exited_at is None and process.poll() is not None:
            exited_at = time.monotonic()
        if exited_at is None:
            timeout = STEP_EXIT_CHECK_SECONDS
        else:
            cap_left = STRAY_OUTPUT_CAP_SECONDS - (time.monotonic() - exited_at)
            if cap_left <= 0:
                # Something the step left running is still printing.
                break
            timeout = min(STRAY_OUTPUT_GRACE_SECONDS, cap_left)
        readable, _writable, _failed = select.select([descriptor], [], [], timeout)
        if not readable:
            if exited_at is not None:
                # Something the step left running still holds the pipe.
                break
            continue
        chunk = os.read(descriptor, OUTPUT_READ_BYTES)
        if not chunk:
            break
        output.take(chunk)
    output.finish()


def run_step(
    step: GateStep, *, repository_root: Path, environment: dict[str, str]
) -> StepResult:
    """Run one step to completion, echoing its output as it arrives.

    The step's stdout and stderr are read together, a line at a time, and
    every line is printed here, so the terminal or log still holds the whole
    of it; the last :data:`FAILED_STEP_TAIL_LINES` are kept as well, for the
    failure report to repeat (issue #36).

    Ctrl-C reaches the step's process group as well as the gate, so on an
    interruption the gate goes on reading until the step and everything
    sharing its output have closed it: their shutdown messages still reach
    the terminal, and none of them writes into a pipe nobody reads. A second
    interruption, or any other failure here, kills the step.

    The cost of not waiting on processes the step leaves running: after the
    step exits, their output is read only within
    :data:`STRAY_OUTPUT_GRACE_SECONDS` of quiet and at most
    :data:`STRAY_OUTPUT_CAP_SECONDS` in all (see :func:`echo_output`), so a
    leftover that prints later is not shown and one that keeps printing is
    cut off.

    Args:
        step: The step to run.
        repository_root: The checkout to run it in.
        environment: The base environment; the step's own entries win.

    Returns:
        How it ended, with the end of its output.
    """
    started = time.monotonic()
    output = StepOutput()
    with subprocess.Popen(
        step.command,
        cwd=repository_root,
        env=step_environment(step, environment),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    ) as process:
        try:
            try:
                echo_output(process, output)
            except KeyboardInterrupt:
                echo_output(process, output)
                raise
            process.wait()
        except BaseException:
            process.kill()
            raise
    return StepResult(
        step=step,
        returncode=shell_status(process.returncode),
        seconds=time.monotonic() - started,
        output_tail=tuple(output.tail),
    )


def step_environment(step: GateStep, environment: dict[str, str]) -> dict[str, str]:
    """The environment a step runs in.

    Args:
        step: The step.
        environment: The base environment.

    Returns:
        The base with the step's own entries winning and its ``unset`` names
        removed.
    """
    merged = {**environment, **UNBUFFERED_PYTHON, **step.environment}
    for name in step.unset:
        merged.pop(name, None)
    return merged


def failure_report(result: StepResult, commit_sha: str) -> list[str]:
    """What the gate says about a failed step: the exit and the output's end.

    Args:
        result: The failed step's result.
        commit_sha: The commit the gate was running on.

    Returns:
        The announced line, then the step's last output lines, indented.
    """
    summary = (
        f"{result.step.name} failed (exit {result.returncode}) after "
        f"{result.seconds:.0f}s; nothing recorded for {commit_sha}"
    )
    if not result.output_tail:
        return [f"{summary}; it printed nothing"]
    return [
        f"{summary}. The end of its output:",
        *(f"  {line}" for line in result.output_tail),
    ]


def refuse_busy_ports(e2e_ports: Sequence[str]) -> str:
    """Why these browser ports may not be used, or ``""`` when they may.

    A port something already listens on would have Playwright test that
    server's code instead of this checkout's (issue #966).
    """
    busy = busy_ports(e2e_ports)
    if not busy:
        return ""
    return (
        f"port {', '.join(str(port) for port in busy)} is already listening (another "
        "gate, suite or dev server holds it), and Playwright would test that "
        "server's code; stop it, or name free ports with --e2e-port / "
        "--default-canon-e2e-port, or leave them out to have free ones picked"
    )


def run_gate(
    *,
    repository_root: Path,
    push: bool,
    deploy: bool,
    e2e_port: str | None = None,
    default_canon_e2e_port: str | None = None,
    remote: str = DEFAULT_REMOTE,
) -> int:
    """Run every step and record the commit when they all pass.

    Args:
        repository_root: The checkout to gate.
        push: Whether to push the record to ``remote``.
        deploy: Whether to start the Deploy workflow once the record is
            pushed, when the commit is still the head of the deploy branch.
        e2e_port: Port for the Playwright suite, or None to pick a free one.
        default_canon_e2e_port: Port for the default-canon Playwright run, or
            None to pick a free one.
        remote: The remote holding the notes ref.

    Returns:
        A process exit status: 0 when the gate passed and was recorded.
    """
    commit_sha = head_commit_sha(repository_root)
    dirty_before = uncommitted_changes(repository_root)
    if dirty_before:
        announce(
            "refusing to run: the working tree has changes, so a passing run "
            "would say nothing about any commit. Commit or stash them first:"
        )
        for line in dirty_before:
            print(f"  {line}")
        return 1

    # The first mode's canon, which its steps are named for: whatever the
    # caller's TARMAR_CANON_DIR names, or the checkout's own.
    first_mode_environment = build_step_environment()
    canon_dir, canon_name = resolve_canon(
        environ=first_mode_environment,
        content_dir=repository_root / "reference" / "content",
    )
    postgres_url = gate_postgres_url(first_mode_environment)
    try:
        e2e_port, default_canon_e2e_port = choose_e2e_ports(
            repository_root,
            e2e_port=e2e_port,
            default_canon_e2e_port=default_canon_e2e_port,
        )
        steps = gate_steps(
            e2e_port=e2e_port,
            default_canon_e2e_port=default_canon_e2e_port,
            canon_name=canon_name,
            postgres_url=postgres_url,
        )
    except GateError as failure:
        announce(f"refusing to run: {failure}")
        return 1
    busy_refusal = refuse_busy_ports((e2e_port, default_canon_e2e_port))
    if busy_refusal:
        announce(f"refusing to run: {busy_refusal}")
        return 1
    for step in steps:
        if step.name == POSTGRES_STEP_NAME:
            refusal = postgres_refusal(step)
            if refusal:
                announce(f"refusing to run: {refusal}")
                return 1
    missing_canons = sorted(
        {
            step.canon_dir
            for step in steps
            if step.canon_dir is not None and not step.canon_dir.is_dir()
        }
    )
    if missing_canons:
        # Without this the suites would start and fail on the missing
        # directory only after the cheap steps and a long pytest run.
        announce(
            "refusing to run: the canon directory the second mode needs does "
            f"not exist: {', '.join(str(path) for path in missing_canons)}"
        )
        return 1
    # One environment per canon, each built by build_step_environment.
    environments: dict[Path | None, dict[str, str]] = {
        step_canon_dir: (
            first_mode_environment
            if step_canon_dir is None
            else build_step_environment(canon_dir=step_canon_dir)
        )
        for step_canon_dir in {step.canon_dir for step in steps}
    }
    # The note records the canon's commit, so that commit has to be what ran.
    canon_dirty_before = canon_uncommitted_changes(canon_dir)
    if canon_dirty_before:
        announce(
            f"refusing to run: the canon checkout {canon_dir} has changes, so a "
            "passing run would say nothing about any canon commit. Commit them "
            "there first:"
        )
        for line in canon_dirty_before:
            print(f"  {line}")
        return 1
    canon_commit = canon_commit_sha(canon_dir)
    # What the record says about the checkout and the machine, read before
    # the first step: the suites leave caches and coverage files behind.
    worktree, used_because = worktree_freshness(repository_root, first_mode_environment)
    announce(
        f"worktree: {worktree} ({'; '.join(used_because)})"
        if used_because
        else f"worktree: {worktree}"
    )
    toolchain = read_toolchain(
        repository_root=repository_root,
        environment=first_mode_environment,
        postgres_url=postgres_url,
    )
    announce(f"toolchain: {toolchain}")
    opening = f"gating {commit_sha} with {len(steps)} steps"
    ports_header = e2e_ports_header(steps)
    announce(f"{opening} ({ports_header})" if ports_header else opening)
    results: list[StepResult] = []
    for number, step in enumerate(steps, start=1):
        # A browser step starts long after the check above, time enough for
        # another run to take its port; ask again just before it starts.
        step_port = step.environment.get(E2E_PORT_ENV)
        busy_refusal = refuse_busy_ports((step_port,)) if step_port else ""
        if busy_refusal:
            announce(f"{step.name}: {busy_refusal}; nothing recorded for {commit_sha}")
            return 1
        announce(f"{number}/{len(steps)} {step.name}: {' '.join(step.command)}")
        result = run_step(
            step,
            repository_root=repository_root,
            environment=environments[step.canon_dir],
        )
        results.append(result)
        if not result.passed:
            summary, *output_tail = failure_report(result, commit_sha)
            announce(summary)
            for line in output_tail:
                print(line, flush=True)
            return result.returncode

    for result in results:
        announce(f"passed: {result.step.name} ({result.seconds:.0f}s)")

    # The suites are the evidence for this tree and no other, and they take
    # long enough for a commit or a stray edit to land while they run.
    if head_commit_sha(repository_root) != commit_sha:
        announce(
            f"HEAD moved while the suites ran; nothing recorded for {commit_sha}. "
            "Run the gate again on the commit you mean to deploy."
        )
        return 1
    dirty_after = uncommitted_changes(repository_root)
    if dirty_after:
        announce(
            f"the working tree changed while the suites ran; {commit_sha} not recorded:"
        )
        for line in dirty_after:
            print(f"  {line}")
        return 1

    if canon_commit_sha(canon_dir) != canon_commit or canon_uncommitted_changes(
        canon_dir
    ):
        announce(
            f"the canon checkout {canon_dir} changed while the suites ran; "
            f"{commit_sha} not recorded. Run the gate again."
        )
        return 1

    note_body = gate_note_body(
        commit_sha=commit_sha,
        tree=tree_sha(repository_root, commit_sha),
        recorded_at=datetime.now(UTC),
        host=this_host(),
        toolchain=toolchain,
        worktree=worktree,
        canon_name=canon_name,
        canon_dir=canon_dir,
        canon_commit=canon_commit,
        e2e_port=e2e_port,
        default_canon_e2e_port=default_canon_e2e_port,
        step_names=[step.name for step in steps],
    )
    try:
        record_passing_commit(
            repository_root, commit_sha, note_body, push=push, remote=remote
        )
    except (GateError, subprocess.CalledProcessError) as failure:
        announce(f"every step passed but the record failed: {failure}")
        return 1

    where = (
        f"{GATE_NOTES_REF} on {remote}" if push else f"{GATE_NOTES_REF} (local only)"
    )
    announce(f"all {len(steps)} steps passed; recorded {commit_sha} in {where}")
    if not (push and deploy):
        return 0
    # deploy.sh refuses a record whose first pass did not run the Tarmar canon,
    # so starting Deploy from one would only make a red run.
    if canon_name != TARMAR_CANON_NAME:
        announce(
            f"not deploying: this record ran the {canon_name} canon, and "
            "production needs a Tarmar-canon pass; run the gate with "
            "TARMAR_CANON_DIR set to a clone of smarks/tarmar-canon"
        )
        return 0
    try:
        announce(start_deploy_if_head(repository_root, commit_sha, remote))
    except subprocess.CalledProcessError as failure:
        announce(
            f"recorded, but the {DEPLOY_WORKFLOW} workflow did not start: "
            f"{(failure.stderr or '').strip() or failure}"
        )
        return 1
    except FileNotFoundError as failure:
        announce(
            f"recorded, but the {DEPLOY_WORKFLOW} workflow did not start: {failure}"
        )
        return 1
    return 0


def check_gate_record(
    *, repository_root: Path, commit: str, fetch: bool, remote: str = DEFAULT_REMOTE
) -> int:
    """Report whether a commit carries a gate record, the way a deploy asks.

    Args:
        repository_root: The checkout to read from.
        commit: A commit-ish to resolve and look up.
        fetch: Whether to refresh the notes ref from the remote first.
        remote: The remote holding the notes ref.

    Returns:
        A process exit status: 0 when a record exists and its first mode ran
        the Tarmar canon, the one production serves (issue #921). A record
        made without ``TARMAR_CANON_DIR`` ran the default canon twice.
    """
    commit_sha = git_output(repository_root, "rev-parse", commit)
    if fetch:
        fetch_gate_notes(repository_root, remote)
    record = read_gate_record(repository_root, commit_sha)
    if record is None:
        announce(f"no passing gate record for {commit_sha}. Run ./run gate on it.")
        return 1
    announce(f"gate record for {commit_sha}:")
    print(record)
    canon_name = parse_gate_record(record).get(RECORD_CANON)
    if canon_name != TARMAR_CANON_NAME:
        announce(
            f"the record for {commit_sha} ran against the {canon_name or 'unnamed'} "
            f"canon, not the Tarmar canon production serves. Run ./run gate again "
            f"with {CANON_DIR_ENV} set to a clone of smarks/tarmar-canon."
        )
        return 1
    return 0


def parse_arguments(argv: Sequence[str]) -> argparse.Namespace:
    """Parse the gate's command line.

    Args:
        argv: Arguments after the program name.

    Returns:
        The parsed options.
    """
    parser = argparse.ArgumentParser(
        prog="./run gate",
        description=(
            "Run ruff, pyright, the migration and guide checks, then pytest, "
            "Jest and Playwright twice (as the checkout stands, and against "
            "the default canon), and record the passing commit on "
            f"{GATE_NOTES_REF} for deploy.sh to read."
        ),
    )
    parser.add_argument(
        "--check",
        metavar="COMMIT",
        nargs="?",
        const="HEAD",
        help="Report whether COMMIT (default HEAD) has a record; run nothing.",
    )
    parser.add_argument(
        "--no-push",
        action="store_true",
        help="Record locally without pushing; a deploy host will not see it.",
    )
    parser.add_argument(
        "--no-deploy",
        action="store_true",
        help=(
            f"Record and push, but do not start the {DEPLOY_WORKFLOW} workflow "
            f"(by default it starts when the commit is the head of {DEPLOY_BRANCH})."
        ),
    )
    parser.add_argument(
        "--e2e-port",
        default=None,
        help=(
            "Port for the Playwright suite (default: a free one from "
            f"{DEFAULT_E2E_PORT} up, recorded in the note). Refused if taken."
        ),
    )
    parser.add_argument(
        "--default-canon-e2e-port",
        default=None,
        help=(
            "Port for the default-canon Playwright run (default: a free one, "
            "recorded in the note). Refused if taken."
        ),
    )
    return parser.parse_args(list(argv))


def main(argv: Sequence[str]) -> int:
    """Entry point.

    Args:
        argv: Arguments after the program name.

    Returns:
        A process exit status.
    """
    options = parse_arguments(argv)
    if options.check is not None:
        return check_gate_record(
            repository_root=REPOSITORY_ROOT,
            commit=options.check,
            fetch=not options.no_push,
        )
    return run_gate(
        repository_root=REPOSITORY_ROOT,
        e2e_port=options.e2e_port,
        default_canon_e2e_port=options.default_canon_e2e_port,
        push=not options.no_push,
        deploy=not options.no_deploy,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
