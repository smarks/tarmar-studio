#!/usr/bin/env python
"""Update JS e2e coverage threshold in package.json based on current coverage.

Three ways to run it:

* plain, or ``--check``: run the whole browser suite, then judge its coverage
  (``--check`` never rewrites the threshold; the gate passes it);
* ``--shard I/N``: run one of N shares of the suite, as each of CI's browser
  jobs does, and check only that the share ran and wrote coverage (issue #492).
  The tests are dealt to the shares in turn (``browser_shards``, issue #603);
* ``--merged``: run nothing, and judge the coverage the shards wrote, gathered
  into one folder, as CI's coverage job does. It never rewrites the threshold.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from browser_shards import write_shard_list
from coverage_ratchet import apply_ratchet, running_in_ci
from exit_status import shell_status
from playwright_report import PLAYWRIGHT_REPORT_ENV, failure_lines

IS_CI = running_in_ci()
# Tells e2e/coverage.js which shard is running: a run given a test list has no
# shard in Playwright's own config.
SHARD_ENV = "E2E_SHARD"


@dataclass(frozen=True)
class PlaywrightRun:
    """Outcome of one `npx playwright test` invocation."""

    returncode: int
    output: str
    # Each failed test, its assertion and where its trace is (issue #376).
    failures: tuple[str, ...] = ()
    # How many tests a shard was given to run; None for the whole suite.
    dealt: int | None = None

    @property
    def test_count(self) -> int | None:
        """Tests Playwright said it was running, or None if it never said."""
        match = re.search(r"Running (\d+) tests?", self.output)
        return int(match.group(1)) if match else None


def get_current_threshold(package_path: Path) -> int:
    """Extract current JS coverage threshold from package.json."""
    content = json.loads(package_path.read_text())
    return content.get("jsCoverageThreshold", 0)


def playwright_command(test_list: Path | None) -> list[str]:
    """The ``npx playwright test`` command line, for one shard or the suite.

    Args:
        test_list: The file naming a shard's tests, or None for every test.
    """
    command = ["npx", "playwright", "test", "--reporter=list,json"]
    if test_list is not None:
        command.append(f"--test-list={test_list}")
    return command


def run_e2e_tests(shard: str | None = None) -> PlaywrightRun:
    """Run the Playwright suite, or one shard of it, capturing its output.

    Args:
        shard: ``"I/N"`` for the I-th of N shares, or None for every test.
    """
    # Clean previous coverage data
    subprocess.run(["npx", "rimraf", ".nyc_output"], capture_output=True)

    with tempfile.TemporaryDirectory() as report_directory:
        report_path = Path(report_directory) / "report.json"
        environment = {**os.environ, PLAYWRIGHT_REPORT_ENV: str(report_path)}
        # One left in the caller's environment would name a whole run's files
        # after a shard.
        environment.pop(SHARD_ENV, None)
        test_list = dealt = None
        if shard is not None:
            environment[SHARD_ENV] = shard
            test_list = Path(report_directory) / "shard.txt"
            dealt = write_shard_list(shard, test_list)
        result = subprocess.run(
            playwright_command(test_list),
            capture_output=True,
            text=True,
            env=environment,
        )
        failures = failure_lines(report_path) if result.returncode != 0 else []
    return PlaywrightRun(
        returncode=result.returncode,
        output=result.stdout + result.stderr,
        failures=tuple(failures),
        dealt=dealt,
    )


def coverage_from_summary(summary_path: Path) -> float | None:
    """Exact statement coverage from nyc's json-summary report, if written.

    The counts are computed from, rather than read out of, ``pct``: istanbul
    stores that already truncated to two places, and the ratchet should judge
    the figure the run actually achieved (issue #552).
    """
    if not summary_path.is_file():
        return None
    statements = (
        json.loads(summary_path.read_text()).get("total", {}).get("statements", {})
    )
    covered, total = statements.get("covered"), statements.get("total")
    if covered is None or not total:
        return None
    return 100.0 * covered / total


def coverage_from_summary_text(output: str) -> float | None:
    """Statement coverage read back from nyc's text summary, never rounded up.

    The printed percentage is rounded for display, so "45.19%" guarantees only
    45.185%; the bottom of that interval is what the ratchet may rely on.
    """
    # Match "Statements   : 45.19% ( 94/208 )". The decimals sit inside the
    # optional group so a long run of digits is not read twice (issue #44).
    match = re.search(r"Statements\s+:\s+(\d+(?:\.\d*)?)%", output)
    if match is None:
        return None
    printed = match.group(1)
    _, _, decimals = printed.partition(".")
    return float(printed) - 0.5 * 10 ** -len(decimals)


def get_reported_coverage() -> float | None:
    """Statement coverage percentage from nyc, or None if nyc collected nothing."""
    with tempfile.TemporaryDirectory() as report_dir:
        summary_path = Path(report_dir) / "coverage-summary.json"
        report_result = subprocess.run(
            [
                "npx",
                "nyc",
                "report",
                "--reporter=text-summary",
                "--reporter=json-summary",
                f"--report-dir={report_dir}",
            ],
            capture_output=True,
            text=True,
        )

        output = report_result.stdout + report_result.stderr
        print(output)

        coverage = coverage_from_summary(summary_path)

    if coverage is None:
        coverage = coverage_from_summary_text(output)
    return coverage


def update_threshold(package_path: Path, new_threshold: int) -> bool:
    """Update the JS coverage threshold in package.json."""
    content = json.loads(package_path.read_text())
    if content.get("jsCoverageThreshold") != new_threshold:
        content["jsCoverageThreshold"] = new_threshold
        package_path.write_text(json.dumps(content, indent=2) + "\n")
        return True
    return False


def main(
    check_only: bool = False, shard: str | None = None, merged: bool = False
) -> int:
    """Run the e2e suite and judge its JS coverage against package.json.

    Args:
        check_only: Judge only; never rewrite or stage package.json. The
            commit hook and the gate pass ``--check`` (issue #576), so the
            threshold rises only when someone runs this script by hand.
        shard: ``"I/N"`` to run only that share of the suite and check that
            it wrote coverage, leaving the judging to a ``merged`` run.
        merged: Run no tests; judge the coverage already in ``.nyc_output``,
            as ``check_only`` does.
    """
    if shard is not None and merged:
        raise ValueError("a shard runs tests and a merged run runs none")
    package_path = Path(__file__).parent.parent / "package.json"

    current_threshold = get_current_threshold(package_path)

    if not merged:
        run = run_e2e_tests(shard)
        # Always echo the suite output. The hook is marked `verbose: true` in
        # .pre-commit-config.yaml so this reaches the CI log even when the
        # hook passes -- that test count is the only proof the suite ran.
        print(run.output)

        if run.returncode != 0:
            print(
                "E2E tests failed (npx playwright test exited "
                f"{shell_status(run.returncode)})"
            )
            # Last, because the gate's failure report repeats the end of a
            # step's output, and the output above ends with the servers' log.
            print("\n".join(run.failures))
            return 1

        # A shard is one of N that together must cover the suite, so one that
        # ran nothing, or other than what it was dealt, has lost some of its
        # share (issues #492, #603).
        if shard is not None and (not run.test_count or run.test_count != run.dealt):
            print(
                f"Shard {shard} ran {run.test_count or 'no'} tests of the "
                f"{run.dealt} it was dealt, so its share of the suite did not all run"
            )
            return 1

        # A run that never started a test tells us nothing about coverage.
        # Tolerate it -- a skipped suite is not a regression -- but say so
        # unmistakably.
        if not run.test_count:
            print(
                "JS coverage: WARNING - Playwright reported no tests running, so "
                "no coverage was collected and nothing was verified"
            )
            return 0

        print(f"E2E tests passed: {run.test_count} test(s) ran")

    actual_coverage = get_reported_coverage()

    if actual_coverage is None:
        # Tests ran, so instrumentation should have produced data. Missing data
        # here means the coverage pipeline is broken, not that work was skipped.
        ran = "the shards' tests" if merged else f"{run.test_count} test(s)"
        print(
            f"JS coverage: no data collected despite {ran} running -- coverage "
            "instrumentation is broken"
        )
        return 1

    if shard is not None:
        print(
            f"JS coverage of shard {shard}: {actual_coverage:.2f}%; the "
            "threshold is judged once every shard's coverage is gathered"
        )
        return 0

    # Hysteresis (issue #278): the e2e JS coverage metric jitters +/-1pt run
    # to run (which code paths the browser suite happens to exercise shifts
    # slightly). A plain high-water-mark gate on a jittery metric fails
    # routinely on no-op runs. So the ratchet tolerates a 1pt dip -- only a
    # genuine (2+pt) drop fails -- and never stores the measured value itself;
    # it stores (floor(measured) - 1pt), so a single lucky run can never set a
    # bar the very next average run can't clear. The floor matters for the same
    # reason it does in the pytest hook (issue #552): a measurement is
    # fractional, and rounding one up stores a bar the run itself missed.
    return apply_ratchet(
        label="JS coverage",
        current_threshold=current_threshold,
        actual_coverage=actual_coverage,
        in_ci=IS_CI or check_only or merged,
        write_threshold=lambda threshold: update_threshold(package_path, threshold),
        threshold_file=package_path,
        hysteresis_points=1,
    )


def parse_arguments(argv: list[str]) -> argparse.Namespace:
    """The command line: ``--check``, or ``--shard I/N``, or ``--merged``."""
    parser = argparse.ArgumentParser(
        description="Run the browser suite, or a shard of it, and judge its JS coverage."
    )
    parser.add_argument(
        "--check", action="store_true", help="judge only; never rewrite package.json"
    )
    one_part = parser.add_mutually_exclusive_group()
    one_part.add_argument(
        "--shard",
        type=shard_argument,
        help="I/N: run the I-th of N shares of the suite; judge nothing",
    )
    one_part.add_argument(
        "--merged",
        action="store_true",
        help="run nothing; judge the coverage already gathered in .nyc_output",
    )
    return parser.parse_args(argv)


def shard_argument(value: str) -> str:
    """``value`` when it names a shard: the I-th of N, written ``I/N``.

    Raises:
        argparse.ArgumentTypeError: It is not ``I/N`` with 1 <= I <= N.
    """
    match = re.fullmatch(r"([1-9]\d*)/([1-9]\d*)", value)
    if match is None or int(match.group(1)) > int(match.group(2)):
        raise argparse.ArgumentTypeError(f"{value!r} is not I/N with 1 <= I <= N")
    return value


if __name__ == "__main__":
    arguments = parse_arguments(sys.argv[1:])
    sys.exit(
        main(check_only=arguments.check, shard=arguments.shard, merged=arguments.merged)
    )
