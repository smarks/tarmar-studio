"""What a failed Playwright run has to say: each test, its assertion, its trace.

The run's own output ends with the test servers' request log, so a failure
report that repeats the end of it names neither the test nor the assertion
(tarmar-studio #376). Playwright's JSON report has both, and where it left the
trace; these lines are written from that and printed last.
"""

import json
import re
import shlex
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Where Playwright's json reporter writes; with it unset the report is printed.
PLAYWRIGHT_REPORT_ENV = "PLAYWRIGHT_JSON_OUTPUT_FILE"
# The status Playwright gives a test that failed and was not meant to. One that
# failed and then passed on a retry is "flaky", and does not fail the run.
UNEXPECTED_STATUS = "unexpected"
TRACE_ATTACHMENT = "trace"
# What Playwright puts between a file, its describes and a test's title.
TITLE_SEPARATOR = "\u203a"
# The assertion's message goes on into the log of what was tried, which the
# trace shows better.
CALL_LOG_HEADING = "Call log:"
COLOUR_CODES = re.compile(r"\x1b\[[0-9;]*m")

# The lines have to fit the end of a step's output that the gate repeats
# (gate.FAILED_STEP_TAIL_LINES), however many tests failed.
DETAILED_FAILURES = 3
MESSAGE_LINES = 5
NAMED_FAILURES = 5


@dataclass(frozen=True)
class FailedTest:
    """One test that failed, as the report tells it."""

    title: str
    # The spec file and line of the assertion, or of the test when the report
    # gives the assertion no place.
    where: str
    message: tuple[str, ...]
    # One for each browser context the test used.
    traces: tuple[str, ...]


def message_lines(message: str) -> tuple[str, ...]:
    """An assertion's message: no colours, no blank lines and no call log."""
    said = COLOUR_CODES.sub("", message).split(CALL_LOG_HEADING)[0]
    lines = (line.strip() for line in said.splitlines())
    return tuple(line for line in lines if line)[:MESSAGE_LINES]


def specs(
    suites: list[dict[str, Any]], parents: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], dict[str, Any]]]:
    """Every spec under ``suites``, with the titles of the suites it is in."""
    for suite in suites:
        titles = (*parents, suite["title"])
        for spec in suite.get("specs", []):
            yield titles, spec
        yield from specs(suite.get("suites", []), titles)


def _relative(path: str, root: Path) -> str:
    """``path`` as it is read from ``root``, or as it stands when outside it."""
    place = Path(path)
    return str(place.relative_to(root)) if place.is_relative_to(root) else path


def failed_tests(report: dict[str, Any]) -> list[FailedTest]:
    """The tests that failed the run, in the report's order.

    Args:
        report: Playwright's JSON report.

    Returns:
        One entry for each failed test, from its last attempt.
    """
    root = Path(report["config"]["rootDir"])
    failures = []
    for titles, spec in specs(report["suites"]):
        for test in spec["tests"]:
            if test["status"] != UNEXPECTED_STATUS:
                continue
            # A test stopped before it ran has no result to read.
            result = test["results"][-1] if test["results"] else {}
            errors = result.get("errors", [])
            error = errors[0] if errors else {}
            location = error.get("location")
            where = (
                f"{_relative(location['file'], root)}:{location['line']}"
                if location
                else f"{spec['file']}:{spec['line']}"
            )
            traces = tuple(
                attachment["path"]
                for attachment in result.get("attachments", [])
                if attachment["name"] == TRACE_ATTACHMENT and "path" in attachment
            )
            # The outermost suite is the file, which ``where`` gives.
            failures.append(
                FailedTest(
                    title=f" {TITLE_SEPARATOR} ".join((*titles[1:], spec["title"])),
                    where=where,
                    message=message_lines(error.get("message", "it gave no error")),
                    traces=traces,
                )
            )
    return failures


def run_errors(report: dict[str, Any]) -> list[tuple[str, ...]]:
    """What stopped the run outside any test, such as its global setup."""
    return [
        message_lines(error.get("message", "")) for error in report.get("errors", [])
    ]


def trace_line(traces: tuple[str, ...]) -> str:
    """Where a failed test's recordings are, and how to open one."""
    if not traces:
        return "  trace: none kept"
    first, *others = traces
    beside = f" (and {len(others)} more beside it)" if others else ""
    return f"  trace: npx playwright show-trace {shlex.quote(first)}{beside}"


def failure_lines(report_path: Path) -> list[str]:
    """What to print last about a failed run.

    Args:
        report_path: Where Playwright was told to write its JSON report.

    Returns:
        Each failed test with its assertion and its trace, the first few in
        full and the rest by name; or why there is none to name.
    """
    if not report_path.is_file():
        return ["Playwright wrote no report: it stopped before any test ran"]
    report = json.loads(report_path.read_text(encoding="utf-8"))
    lines = [
        line
        for message in run_errors(report)[:1]
        for line in ("Outside any test:", *(f"  {said}" for said in message))
    ]
    failures = failed_tests(report)
    for failure in failures[:DETAILED_FAILURES]:
        lines.append(f"FAILED {failure.where} {failure.title}")
        lines.extend(f"  {said}" for said in failure.message)
        lines.append(trace_line(failure.traces))
    others = failures[DETAILED_FAILURES:]
    lines.extend(
        f"FAILED {failure.where} {failure.title}" for failure in others[:NAMED_FAILURES]
    )
    if len(others) > NAMED_FAILURES:
        lines.append(f"and {len(others) - NAMED_FAILURES} more")
    return lines or ["Playwright named no failed test; its output is above"]
