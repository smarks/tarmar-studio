"""The tests only Postgres can run run somewhere that blocks a merge (#436).

Production runs Postgres and the everyday suite runs SQLite. A test that skips
on SQLite would run nowhere that blocks a merge, so the everyday run leaves
the marked tests out and CI and the gate each run them on Postgres. The
gate's half is in test_gate.py.
"""

import re
import shlex
import tomllib
from pathlib import Path
from typing import Any

import gate
import yaml

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
PYPROJECT_PATH = REPOSITORY_ROOT / "pyproject.toml"
WORKFLOW_PATH = REPOSITORY_ROOT / ".github" / "workflows" / "ci.yml"
TEST_SOURCE_PATTERNS = ("test_*.py", "tests.py")
SKIPPED_DIRECTORIES = {".venv", "node_modules", ".git"}

#: A skip that turns on the database: the skip #436 replaced with the marker.
SKIP_ON_THE_DATABASE = re.compile(r"skip(?:If|Unless|Test|if)?\([^)]*\bvendor\b")


def pytest_options() -> dict[str, Any]:
    """pyproject.toml's ``[tool.pytest.ini_options]``."""
    return tomllib.loads(PYPROJECT_PATH.read_text())["tool"]["pytest"]["ini_options"]


def selected_marker(arguments: list[str]) -> str:
    """The marker expression a pytest command line selects with ``-m``."""
    return arguments[arguments.index("-m") + 1]


def test_the_everyday_run_leaves_the_postgres_tests_out() -> None:
    options = pytest_options()
    assert selected_marker(shlex.split(options["addopts"])) == (
        f"not {gate.POSTGRES_MARKER}"
    )
    assert any(
        marker.startswith(f"{gate.POSTGRES_MARKER}:") for marker in options["markers"]
    )


def test_ci_runs_the_postgres_tests_alone_on_postgres() -> None:
    steps = yaml.safe_load(WORKFLOW_PATH.read_text())["jobs"]["test"]["steps"]
    [step] = [
        step for step in steps if f"-m {gate.POSTGRES_MARKER}" in step.get("run", "")
    ]
    assert step["env"]["DATABASE_URL"].startswith("postgres://")
    # Only where the job has root and a machine of its own (see the step).
    assert step["if"] == "runner.environment == 'github-hosted'"
    [pytest_line] = [line for line in step["run"].splitlines() if " pytest " in line]
    arguments = shlex.split(pytest_line)
    assert selected_marker(arguments) == gate.POSTGRES_MARKER
    assert {"-n0", "--no-cov"} <= set(arguments)
    assert arguments[:5] == ["uv", "run", "--locked", "--group", "prod"]


def test_no_test_skips_on_the_database_it_runs_on() -> None:
    """A test only Postgres can run carries the marker instead, so that the
    everyday run leaves it out and CI and the gate run it."""
    skipping = []
    for pattern in TEST_SOURCE_PATTERNS:
        for path in REPOSITORY_ROOT.rglob(pattern):
            if SKIPPED_DIRECTORIES & set(path.relative_to(REPOSITORY_ROOT).parts):
                continue
            # This file, whose last test holds the guard to examples of a skip.
            if path.resolve() == Path(__file__).resolve():
                continue
            if SKIP_ON_THE_DATABASE.search(path.read_text()):
                skipping.append(str(path.relative_to(REPOSITORY_ROOT)))
    assert skipping == []


def test_the_guard_finds_a_skip_on_the_database() -> None:
    assert SKIP_ON_THE_DATABASE.search(
        '@unittest.skipUnless(\n    connection.vendor == "postgresql", "no locks"\n)'
    )
    assert SKIP_ON_THE_DATABASE.search(
        '@pytest.mark.skipif(connection.vendor != "postgresql", reason="x")'
    )
    assert not SKIP_ON_THE_DATABASE.search('@skipUnless(CANON_NAME == "tarmar", "x")')
