"""Unit tests for what a failed Playwright run is said to have failed on (#376)."""

import json
from pathlib import Path
from typing import Any

import gate
import playwright_report

ROOT = "/checkout/e2e"
# Shaped as Playwright 1.57 writes it, colours and call log included.
MESSAGE = (
    "Error: \x1b[2mexpect(\x1b[22m\x1b[31mlocator\x1b[39m\x1b[2m).\x1b[22mtoBeVisible"
    "\x1b[2m(\x1b[22m\x1b[2m)\x1b[22m failed\n\nLocator: locator('.notice')\n"
    "Expected: visible\nTimeout: 5000ms\nError: element(s) not found\n\n"
    "Call log:\n\x1b[2m  - waiting for locator('.notice')\x1b[22m\n"
)


def spec(
    title: str, *, status: str = "unexpected", trace: str | None = "/kept/trace.zip"
) -> dict[str, Any]:
    attachments = [{"name": "screenshot", "path": "/kept/page.png"}]
    if trace is not None:
        attachments.append({"name": "trace", "path": trace})
    failed = {
        "errors": [
            {"message": MESSAGE, "location": {"file": f"{ROOT}/a.spec.js", "line": 32}}
        ],
        "attachments": attachments,
    }
    passed: dict[str, Any] = {"errors": [], "attachments": []}
    results = {"expected": [passed], "flaky": [failed, passed], "skipped": []}
    return {
        "title": title,
        "file": "a.spec.js",
        "line": 15,
        "tests": [{"status": status, "results": results.get(status, [failed])}],
    }


def write_report(
    directory: Path, *specs: dict[str, Any], errors: tuple[str, ...] = ()
) -> Path:
    report = {
        "config": {"rootDir": ROOT},
        "suites": [
            {
                "title": "a.spec.js",
                "specs": [],
                "suites": [{"title": "A broken connection", "specs": list(specs)}],
            }
        ],
        "errors": [{"message": error} for error in errors],
    }
    path = directory / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


def test_a_failure_names_the_test_the_assertion_and_the_trace(tmp_path: Path) -> None:
    report = write_report(tmp_path, spec("passes", status="expected"), spec("retries"))

    assert playwright_report.failure_lines(report) == [
        "FAILED a.spec.js:32 A broken connection › retries",
        "  Error: expect(locator).toBeVisible() failed",
        "  Locator: locator('.notice')",
        "  Expected: visible",
        "  Timeout: 5000ms",
        "  Error: element(s) not found",
        "  trace: npx playwright show-trace /kept/trace.zip",
    ]


def test_a_failure_with_no_trace_says_so(tmp_path: Path) -> None:
    report = write_report(tmp_path, spec("retries", trace=None))

    assert playwright_report.failure_lines(report)[-1] == "  trace: none kept"


def test_a_test_of_two_browsers_says_it_kept_two_traces(tmp_path: Path) -> None:
    both = spec("hands over", trace="/kept/hands over/trace-1.zip")
    both["tests"][0]["results"][0]["attachments"].append(
        {"name": "trace", "path": "/kept/hands over/trace-2.zip"}
    )

    assert playwright_report.failure_lines(write_report(tmp_path, both))[-1] == (
        "  trace: npx playwright show-trace '/kept/hands over/trace-1.zip' "
        "(and 1 more beside it)"
    )


def test_a_test_that_passed_on_a_retry_or_was_skipped_is_not_a_failure(
    tmp_path: Path,
) -> None:
    report = write_report(
        tmp_path, spec("wobbles", status="flaky"), spec("waits", status="skipped")
    )

    assert playwright_report.failure_lines(report) == [
        "Playwright named no failed test; its output is above"
    ]


def test_a_test_stopped_before_it_ran_is_named_where_it_stands(tmp_path: Path) -> None:
    stopped = spec("never ran")
    stopped["tests"][0]["results"] = []

    lines = playwright_report.failure_lines(write_report(tmp_path, stopped))

    assert lines[0] == "FAILED a.spec.js:15 A broken connection › never ran"
    assert lines[1] == "  it gave no error"


def test_an_error_outside_any_test_is_told(tmp_path: Path) -> None:
    report = write_report(tmp_path, errors=("Error: the seeding failed\n",))

    assert playwright_report.failure_lines(report) == [
        "Outside any test:",
        "  Error: the seeding failed",
    ]


def test_no_report_is_told_as_a_run_that_never_started(tmp_path: Path) -> None:
    assert playwright_report.failure_lines(tmp_path / "absent.json") == [
        "Playwright wrote no report: it stopped before any test ran"
    ]


def test_many_failures_still_fit_what_the_gate_repeats(tmp_path: Path) -> None:
    long_error = "\n".join(f"line {number}" for number in range(20))
    report = write_report(
        tmp_path,
        *(spec(f"fails {number}") for number in range(30)),
        errors=(long_error,),
    )

    lines = playwright_report.failure_lines(report)

    # One line above them says the suite failed.
    assert len(lines) + 1 <= gate.FAILED_STEP_TAIL_LINES
    assert lines[-1] == "and 22 more"
    assert "fails 7" in lines[-2]
