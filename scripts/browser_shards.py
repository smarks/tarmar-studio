"""Which browser tests each of CI's shards runs (tarmar-studio #603).

Playwright's ``--shard=I/N`` hands a shard one unbroken stretch of the suite in
file order, so slow specs that sit side by side all land in the same shard.
Here the tests are dealt out in turn instead, and each shard is given its hand
as a ``--test-list`` file.
"""

import json
import os
import re
import subprocess
import tempfile
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from playwright_report import (
    PLAYWRIGHT_REPORT_ENV,
    TITLE_SEPARATOR,
    run_errors,
    specs,
)

# How a spec asks for its tests to run in series. Playwright's JSON listing
# does not say which do, so the source is read for it. Any ``mode: 'serial'``
# counts, wherever it stands: a false match only keeps a file whole.
SERIAL_SOURCE = re.compile(r"""\bmode\s*:\s*['"`]serial['"`]|\bdescribe\.serial\b""")


@dataclass(frozen=True)
class ListedTest:
    """One test as Playwright lists it."""

    # The spec file, relative to the test directory.
    file: str
    # The line of a test-list file that selects this test and no other.
    line: str


def list_suite() -> dict[str, Any]:
    """Playwright's JSON report of every test in the suite, none of them run.

    Raises:
        RuntimeError: The listing failed.
    """
    with tempfile.TemporaryDirectory() as report_directory:
        report_path = Path(report_directory) / "list.json"
        result = subprocess.run(
            ["npx", "playwright", "test", "--list", "--reporter=json"],
            capture_output=True,
            text=True,
            env={**os.environ, PLAYWRIGHT_REPORT_ENV: str(report_path)},
        )
        report = (
            json.loads(report_path.read_text(encoding="utf-8"))
            if report_path.is_file()
            else None
        )
    if result.returncode != 0 or report is None:
        # A spec that will not load is told of in the report, not on a stream.
        errors = run_errors(report) if report else []
        said = "\n".join(line for message in errors for line in message)
        raise RuntimeError(
            f"Playwright could not list the suite (exit {result.returncode}):\n"
            f"{result.stdout}{result.stderr}{said}"
        )
    return report


def listed_tests(report: dict[str, Any]) -> list[ListedTest]:
    """Every test in a listing, in its order, with its test-list line.

    Args:
        report: Playwright's JSON report of a ``--list`` run.

    Raises:
        ValueError: A title would not survive being read back from a test list,
            which would leave the test out of every shard.
    """
    tests = []
    for titles, spec in specs(report["suites"]):
        # The outermost suite is the file, which ``spec["file"]`` gives.
        # Playwright's own title path leaves out an untitled describe, so a
        # line that kept its empty title would match no test.
        names = (*(title for title in titles[1:] if title), spec["title"])
        for name in names:
            # Playwright splits a line on the separator and trims each part.
            if TITLE_SEPARATOR in name or "\n" in name or name != name.strip():
                raise ValueError(
                    f"{spec['file']}: the title {name!r} cannot be written to a "
                    f"test list; take out any {TITLE_SEPARATOR!r}, line break "
                    "or outer space"
                )
        for test in spec["tests"]:
            line = f" {TITLE_SEPARATOR} ".join(
                (f"[{test['projectName']}]", spec["file"], *names)
            )
            tests.append(ListedTest(file=spec["file"], line=line))
    return tests


def runs_in_series(source: str) -> bool:
    """Whether a spec file's source asks for serial mode anywhere in it."""
    return SERIAL_SOURCE.search(source) is not None


def deal(
    tests: list[ListedTest], serial_files: Collection[str], shard: str
) -> list[str]:
    """The test-list lines of one shard.

    Units are dealt to the shards in turn, in the listing's order. A unit is one
    test, or every test of a file that runs in series, since those lean on one
    another.

    Args:
        tests: The whole suite, in listed order.
        serial_files: The spec files that must be kept whole.
        shard: ``"I/N"``, the I-th of N shards.
    """
    current, total = (int(part) for part in shard.split("/"))
    units: dict[str, list[str]] = {}
    for test in tests:
        key = test.file if test.file in serial_files else test.line
        units.setdefault(key, []).append(test.line)
    return [
        line for unit in list(units.values())[current - 1 :: total] for line in unit
    ]


def write_shard_list(shard: str, path: Path) -> int:
    """List the suite and write one shard's tests to a test-list file.

    Args:
        shard: ``"I/N"``, the I-th of N shards.
        path: Where to write the file.

    Returns:
        How many tests the shard was dealt.
    """
    report = list_suite()
    tests = listed_tests(report)
    root = Path(report["config"]["rootDir"])
    serial_files = {
        file
        for file in {test.file for test in tests}
        if runs_in_series((root / file).read_text(encoding="utf-8"))
    }
    lines = deal(tests, serial_files, shard)
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    return len(lines)
