"""Unit tests for the JS e2e coverage hook's pass/fail decisions.

The hook used to swallow e2e failures: a non-zero `npx playwright test` was
reported as "no data collected" and the hook exited 0. These tests pin down
which outcomes fail the hook and which are tolerated.
"""

import json
import subprocess
from pathlib import Path

import pytest
import update_js_coverage_threshold as hook

PASSING_OUTPUT = "Running 6 tests using 1 worker\n\n  6 passed (4.2s)\n"


def make_run(returncode: int = 0, output: str = PASSING_OUTPUT, dealt: int = 6):
    return hook.PlaywrightRun(returncode=returncode, output=output, dealt=dealt)


def stub_hook(monkeypatch, *, run, coverage=None, threshold=45):
    """Stand in for the suite, nyc and package.json.

    Returns:
        The shard each run of the suite was asked for, in order.
    """
    shards_run = []

    def run_e2e_tests(shard=None):
        shards_run.append(shard)
        return run

    monkeypatch.setattr(hook, "run_e2e_tests", run_e2e_tests)
    monkeypatch.setattr(hook, "get_reported_coverage", lambda: coverage)
    monkeypatch.setattr(hook, "get_current_threshold", lambda _path: threshold)
    return shards_run


def test_test_count_parses_playwright_header():
    assert make_run().test_count == 6
    assert make_run(output="Running 1 test using 1 worker\n").test_count == 1


def test_test_count_is_none_when_playwright_never_started():
    assert make_run(output="Error: no tests found\n").test_count is None


def test_failing_suite_fails_the_hook_and_prints_output(monkeypatch, capsys):
    failure = "Running 6 tests using 1 worker\n\n  1 failed\n  5 passed\n"
    stub_hook(monkeypatch, run=make_run(returncode=1, output=failure))

    assert hook.main() == 1

    printed = capsys.readouterr().out
    assert "1 failed" in printed  # the captured suite output, not swallowed
    assert "exited 1" in printed


def test_the_failed_tests_are_printed_last(monkeypatch, capsys):
    """After the test servers' log, whose end the gate used to repeat (#376)."""
    stub_hook(
        monkeypatch,
        run=hook.PlaywrightRun(
            returncode=1,
            output='  1 failed\n[WebServer] "GET /tarmar/ HTTP/1.1" 200\n',
            failures=("FAILED a.spec.js:32 retries", "  trace: none kept"),
        ),
    )

    assert hook.main() == 1

    printed = capsys.readouterr().out
    assert printed.endswith("FAILED a.spec.js:32 retries\n  trace: none kept\n")


@pytest.mark.parametrize("returncode", [0, 1])
def test_the_report_is_asked_for_read_and_not_left_behind(monkeypatch, returncode):
    reports = []

    def fake_run(command, **options):
        if command[:3] != ["npx", "playwright", "test"]:
            return None
        assert "--reporter=list,json" in command
        report = Path(options["env"][hook.PLAYWRIGHT_REPORT_ENV])
        report.write_text(
            json.dumps(
                {
                    "config": {"rootDir": "/checkout/e2e"},
                    "suites": [],
                    "errors": [{"message": "Error: the seeding failed"}],
                }
            )
        )
        reports.append(report)
        return subprocess.CompletedProcess(command, returncode, "out\n", "log\n")

    monkeypatch.setattr(hook.subprocess, "run", fake_run)

    run = hook.run_e2e_tests()

    assert run.output == "out\nlog\n"
    told = ("Outside any test:", "  Error: the seeding failed")
    assert run.failures == (told if returncode else ())
    (report,) = reports
    assert not report.parent.exists()


def test_suite_that_never_ran_is_tolerated_but_loud(monkeypatch, capsys):
    stub_hook(monkeypatch, run=make_run(output="Error: no tests found\n"))

    assert hook.main() == 0

    printed = capsys.readouterr().out
    assert "WARNING" in printed
    assert "no tests running" in printed


def test_missing_coverage_after_a_real_run_fails_the_hook(monkeypatch, capsys):
    stub_hook(monkeypatch, run=make_run(), coverage=None)

    assert hook.main() == 1
    assert "instrumentation is broken" in capsys.readouterr().out


def test_coverage_drop_fails_the_hook(monkeypatch, capsys):
    stub_hook(monkeypatch, run=make_run(), coverage=30, threshold=45)

    assert hook.main() == 1
    assert "JS coverage dropped: 30% < 45%" in capsys.readouterr().out


def test_unchanged_coverage_passes(monkeypatch, capsys):
    stub_hook(monkeypatch, run=make_run(), coverage=45, threshold=45)

    assert hook.main() == 0

    printed = capsys.readouterr().out
    assert "6 test(s) ran" in printed
    assert "JS coverage unchanged at 45%" in printed


def test_coverage_increase_is_reported_without_writing_files_in_ci(monkeypatch, capsys):
    monkeypatch.setattr(hook, "IS_CI", True)
    stub_hook(monkeypatch, run=make_run(), coverage=60, threshold=45)

    assert hook.main() == 0
    assert "JS coverage increased: 45% -> 60%" in capsys.readouterr().out


def test_check_mode_reports_a_rise_without_writing_outside_ci(monkeypatch, capsys):
    monkeypatch.setattr(hook, "IS_CI", False)
    stub_hook(monkeypatch, run=make_run(), coverage=60, threshold=45)
    written = []
    monkeypatch.setattr(
        hook, "update_threshold", lambda *arguments: written.append(arguments)
    )

    assert hook.main(check_only=True) == 0
    assert written == []
    assert "JS coverage increased: 45% -> 60%" in capsys.readouterr().out


# --- Hysteresis: the ratchet tolerates +/-1pt measurement jitter ---
#
# The e2e JS coverage metric jitters +/-1pt run to run (which code paths the
# suite happens to exercise shifts slightly). A high-water-mark gate on a
# jittery metric produced routine spurious failures (issue #278): a run that
# measured one point under the threshold failed CI even though nothing
# regressed. These tests pin down the fix:
#   - a 1pt dip is tolerated (jitter passes)
#   - a 2+pt drop still fails (a real regression still fails)
#   - the auto-raise stores (measured - 1), never the measured value itself,
#     so a single lucky run can never set an unreachable bar
#   - the threshold never lowers


def test_one_point_dip_is_tolerated_as_jitter(monkeypatch, capsys):
    stub_hook(monkeypatch, run=make_run(), coverage=44, threshold=45)

    assert hook.main() == 0

    printed = capsys.readouterr().out
    assert "dropped" not in printed


def test_two_point_drop_still_fails_the_hook(monkeypatch, capsys):
    stub_hook(monkeypatch, run=make_run(), coverage=43, threshold=45)

    assert hook.main() == 1
    assert "JS coverage dropped: 43% < 45%" in capsys.readouterr().out


def test_ratchet_raises_to_measured_minus_one_not_the_measured_value(
    monkeypatch, capsys
):
    monkeypatch.setattr(hook, "IS_CI", False)
    recorded = {}
    monkeypatch.setattr(
        hook,
        "update_threshold",
        lambda path, value: recorded.setdefault("value", value) or True,
    )
    monkeypatch.setattr(hook.subprocess, "run", lambda *args, **kwargs: None)
    stub_hook(monkeypatch, run=make_run(), coverage=50, threshold=45)

    assert hook.main() == 0
    assert recorded["value"] == 49  # measured (50) - 1pt hysteresis, not 50
    assert "45% -> 49%" in capsys.readouterr().out


def test_ratchet_does_not_raise_when_measured_minus_one_would_not_exceed_current(
    monkeypatch, capsys
):
    """A run that's only 1pt above the current threshold can't clear the
    hysteresis band -- raising would set threshold == measured, recreating
    the unreachable-bar bug. The threshold must stay put."""
    monkeypatch.setattr(hook, "IS_CI", False)
    monkeypatch.setattr(
        hook,
        "update_threshold",
        lambda path, value: (_ for _ in ()).throw(
            AssertionError("update_threshold should not be called")
        ),
    )
    stub_hook(monkeypatch, run=make_run(), coverage=46, threshold=45)

    assert hook.main() == 0
    assert "45%" in capsys.readouterr().out


# --- Flooring: the stored bar is one the measuring run cleared (issue #552) ---


def test_coverage_comes_from_the_json_summary_counts(tmp_path):
    summary = tmp_path / "coverage-summary.json"
    summary.write_text(
        json.dumps(
            {"total": {"statements": {"covered": 199, "total": 200, "pct": 99.5}}}
        )
    )
    assert hook.coverage_from_summary(summary) == 99.5
    assert hook.coverage_from_summary(tmp_path / "absent.json") is None


def test_text_summary_fallback_is_read_as_the_lowest_figure_it_can_mean():
    printed = "Statements   : 99.00% ( 198/200 )\n"
    assert hook.coverage_from_summary_text(printed) == pytest.approx(98.995)
    assert hook.coverage_from_summary_text("Statements : 45% ( 94/208 )") == 44.5
    assert hook.coverage_from_summary_text("nothing here") is None


def test_a_fractional_measurement_stores_the_floor_minus_hysteresis(
    monkeypatch, capsys
):
    """98.995% measured stores 97, not 98 and never 99."""
    monkeypatch.setattr(hook, "IS_CI", False)
    recorded = {}
    monkeypatch.setattr(
        hook,
        "update_threshold",
        lambda path, value: recorded.setdefault("value", value) or True,
    )
    monkeypatch.setattr(hook.subprocess, "run", lambda *args, **kwargs: None)
    stub_hook(monkeypatch, run=make_run(), coverage=98.995, threshold=45)

    assert hook.main() == 0
    assert recorded["value"] == 97
    assert "45% -> 97%" in capsys.readouterr().out


def test_ratchet_never_lowers_the_threshold(monkeypatch, capsys):
    """Coverage below the threshold, even within the jitter band, must never
    write a new (lower) value to package.json."""
    monkeypatch.setattr(hook, "IS_CI", False)
    monkeypatch.setattr(
        hook,
        "update_threshold",
        lambda path, value: (_ for _ in ()).throw(
            AssertionError("update_threshold should not be called")
        ),
    )
    stub_hook(monkeypatch, run=make_run(), coverage=44, threshold=45)

    assert hook.main() == 0


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("Statements   : 45.19% ( 94/208 )", 45.185),
        ("Statements : 45%", 44.5),
        ("Statements : 45.%", 44.5),
        ("Statements : 45.19", None),
        ("Branches : 45.19%", None),
    ],
)
def test_the_printed_statement_coverage_is_read_as_it_always_was(output, expected):
    reading = hook.coverage_from_summary_text(output)
    if expected is None:
        assert reading is None
    else:
        assert reading == pytest.approx(expected)


def test_the_statements_pattern_reads_nothing_from_a_long_run_of_digits():
    # The old pattern split a run of digits between "\d+" and "\d*": about 10 s
    # on this (measured on one machine, 2026-10-18).
    assert hook.coverage_from_summary_text("Statements : " + "1" * 55_000) is None


# A shard and the merged run (issue #492): CI runs the suite in shards that
# each check only that they wrote coverage, and judges the threshold once over
# what they all wrote.


def test_a_shard_is_passed_to_playwright_and_the_suite_alone_is_not() -> None:
    assert "--test-list=/tmp/hand.txt" in hook.playwright_command(Path("/tmp/hand.txt"))
    whole = hook.playwright_command(None)
    assert not any(part.startswith(("--shard", "--test-list")) for part in whole)


@pytest.mark.parametrize("shard", ["2/6", None])
def test_a_run_is_told_its_shard_and_its_hand(monkeypatch, shard):
    dealings, runs = [], []

    def write_shard_list(wanted, path):
        dealings.append((wanted, path))
        return 41

    def fake_run(command, **options):
        if command[:3] == ["npx", "playwright", "test"]:
            runs.append((command, options["env"]))
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setenv(hook.SHARD_ENV, "5/6")
    monkeypatch.setattr(hook, "write_shard_list", write_shard_list)
    monkeypatch.setattr(hook.subprocess, "run", fake_run)

    run = hook.run_e2e_tests(shard)

    ((command, environment),) = runs
    if shard is None:
        assert dealings == []
        assert run.dealt is None
        assert hook.SHARD_ENV not in environment
    else:
        ((wanted, path),) = dealings
        assert wanted == shard
        assert f"--test-list={path}" in command
        assert run.dealt == 41
        assert environment[hook.SHARD_ENV] == shard


def test_a_shard_that_ran_other_than_it_was_dealt_fails(monkeypatch, capsys):
    stub_hook(monkeypatch, run=make_run(dealt=7), coverage=90)

    assert hook.main(shard="4/6") == 1
    assert "Shard 4/6 ran 6 tests of the 7 it was dealt" in capsys.readouterr().out


def test_a_shard_runs_its_share_and_leaves_the_threshold_to_the_merge(
    monkeypatch, capsys
):
    shards_run = stub_hook(monkeypatch, run=make_run(), coverage=30, threshold=45)

    assert hook.main(shard="2/6") == 0

    assert shards_run == ["2/6"]
    printed = capsys.readouterr().out
    assert "JS coverage of shard 2/6: 30.00%" in printed
    assert "dropped" not in printed


def test_a_shard_that_wrote_no_coverage_fails(monkeypatch, capsys):
    stub_hook(monkeypatch, run=make_run(), coverage=None)

    assert hook.main(shard="1/6") == 1
    assert "instrumentation is broken" in capsys.readouterr().out


def test_a_shard_that_ran_no_tests_fails(monkeypatch, capsys):
    stub_hook(monkeypatch, run=make_run(output="Error: no tests found\n"), coverage=90)

    assert hook.main(shard="6/6") == 1
    assert "Shard 6/6 ran no tests" in capsys.readouterr().out


def test_a_failing_shard_fails(monkeypatch, capsys):
    stub_hook(monkeypatch, run=make_run(returncode=1), coverage=90)

    assert hook.main(shard="3/6") == 1
    assert "exited 1" in capsys.readouterr().out


def test_the_merged_run_runs_no_tests_and_judges_the_threshold(monkeypatch, capsys):
    shards_run = stub_hook(monkeypatch, run=make_run(), coverage=30, threshold=45)

    assert hook.main(merged=True) == 1

    assert shards_run == []
    assert "JS coverage dropped: 30% < 45%" in capsys.readouterr().out


def test_the_merged_run_never_rewrites_the_threshold(monkeypatch, capsys):
    monkeypatch.setattr(hook, "IS_CI", False)
    stub_hook(monkeypatch, run=make_run(), coverage=60, threshold=45)
    written = []
    monkeypatch.setattr(
        hook, "update_threshold", lambda _path, threshold: written.append(threshold)
    )

    assert hook.main(merged=True) == 0
    assert written == []


def test_the_merged_run_fails_without_coverage_to_judge(monkeypatch, capsys):
    stub_hook(monkeypatch, run=make_run(), coverage=None)

    assert hook.main(merged=True) == 1
    assert "instrumentation is broken" in capsys.readouterr().out


def test_a_shard_and_a_merged_run_are_not_one_run():
    with pytest.raises(ValueError):
        hook.main(shard="1/6", merged=True)
    with pytest.raises(SystemExit):
        hook.parse_arguments(["--shard", "1/6", "--merged"])


@pytest.mark.parametrize("shard", ["1/6", "6/6", "12/12"])
def test_a_shard_is_read_as_i_of_n(shard):
    assert hook.parse_arguments(["--shard", shard]).shard == shard


@pytest.mark.parametrize("shard", ["0/6", "7/6", "1", "1/0", "a/b", "1/6/2"])
def test_a_shard_that_names_none_of_the_n_is_refused(shard):
    with pytest.raises(SystemExit):
        hook.parse_arguments(["--shard", shard])


def test_check_is_read_from_the_command_line():
    arguments = hook.parse_arguments(["--check"])
    assert (arguments.check, arguments.shard, arguments.merged) == (True, None, False)
