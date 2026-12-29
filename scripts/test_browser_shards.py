"""How the browser suite is dealt out to CI's shards (issue #603)."""

import json
import subprocess
from pathlib import Path

import browser_shards
import pytest
from playwright_report import PLAYWRIGHT_REPORT_ENV

SERIAL_SPEC = "test.describe.configure({ mode: 'serial' });\n"


def spec(file: str, title: str, project: str = "chromium") -> dict[str, object]:
    return {"title": title, "file": file, "tests": [{"projectName": project}]}


def listing(root: str, files: dict[str, list[str]]) -> dict[str, object]:
    """A ``--list`` report of ``files``, each with its test titles."""
    return {
        "config": {"rootDir": root},
        "errors": [],
        "suites": [
            {"title": file, "specs": [spec(file, title) for title in titles]}
            for file, titles in files.items()
        ],
    }


SUITE = {
    "a.spec.js": ["a1", "a2", "a3"],
    "s.spec.js": ["s1", "s2", "s3", "s4"],
    "z.spec.js": ["z1", "z2", "z3", "z4", "z5"],
}


def hands(total: int, serial: set[str]) -> list[list[str]]:
    tests = browser_shards.listed_tests(listing("/e2e", SUITE))
    return [
        browser_shards.deal(tests, serial, f"{current}/{total}")
        for current in range(1, total + 1)
    ]


@pytest.mark.parametrize("total", [1, 2, 3, 6, 20])
def test_every_test_is_dealt_exactly_once(total: int) -> None:
    whole = [test.line for test in browser_shards.listed_tests(listing("", SUITE))]
    dealt = [line for hand in hands(total, {"s.spec.js"}) for line in hand]
    assert sorted(dealt) == sorted(whole)


def test_neighbouring_tests_go_to_different_shards() -> None:
    first, second, third = hands(3, set())
    assert [line.split()[-1] for line in first] == ["a1", "s1", "s4", "z3"]
    assert [line.split()[-1] for line in second] == ["a2", "s2", "z1", "z4"]
    assert [line.split()[-1] for line in third] == ["a3", "s3", "z2", "z5"]


def test_a_serial_file_is_kept_whole() -> None:
    holding = [
        [line.split()[-1] for line in hand if "s.spec.js" in line]
        for hand in hands(3, {"s.spec.js"})
    ]
    assert sorted(holding) == [[], [], ["s1", "s2", "s3", "s4"]]


@pytest.mark.parametrize(
    "source",
    [
        SERIAL_SPEC,
        'test.describe.configure({ timeout: 5, mode: "serial" });',
        "test.describe.serial('in order', () => {});",
        "test.describe.configure({ timeout: minutes(3), mode: 'serial' });",
        "test.describe.configure({\n  // one GM (the fake's)\n  mode: 'serial',\n});",
        "test.describe.configure({ mode: `serial` });",
    ],
)
def test_serial_mode_is_read_from_the_source(source: str) -> None:
    assert browser_shards.runs_in_series(source)


@pytest.mark.parametrize(
    "source",
    [
        "test.describe.configure({ mode: 'parallel' });",
        "// this save is serial\ntest.describe('x', () => {});",
    ],
)
def test_other_sources_are_not_serial(source: str) -> None:
    assert not browser_shards.runs_in_series(source)


def test_a_line_names_the_project_file_describes_and_title() -> None:
    report = {
        "suites": [
            {
                "title": "a.spec.js",
                "suites": [
                    {"title": "Saving", "specs": [spec("a.spec.js", "keeps > all")]}
                ],
            }
        ]
    }
    (test,) = browser_shards.listed_tests(report)
    assert test.line == "[chromium] › a.spec.js › Saving › keeps > all"


def test_an_untitled_describe_is_left_out_of_the_line() -> None:
    untitled = {"title": "", "specs": [spec("a.spec.js", "saves")]}
    report = {"suites": [{"title": "a.spec.js", "suites": [untitled]}]}
    (test,) = browser_shards.listed_tests(report)
    assert test.line == "[chromium] › a.spec.js › saves"


@pytest.mark.parametrize("title", ["a › b", "a\nb", " a", "a "])
def test_a_title_a_test_list_cannot_hold_is_refused(title: str) -> None:
    with pytest.raises(ValueError, match="a.spec.js"):
        browser_shards.listed_tests(listing("", {"a.spec.js": [title]}))


def fake_listing(monkeypatch, returncode: int, report: dict[str, object]) -> list:
    """Stand in for Playwright's listing, which writes ``report``."""
    commands = []

    def fake_run(command, **options):
        commands.append(command)
        Path(options["env"][PLAYWRIGHT_REPORT_ENV]).write_text(json.dumps(report))
        return subprocess.CompletedProcess(command, returncode, "out\n", "log\n")

    monkeypatch.setattr(browser_shards.subprocess, "run", fake_run)
    return commands


def test_a_failed_listing_is_raised_with_what_it_said(monkeypatch) -> None:
    fake_listing(
        monkeypatch,
        1,
        {"suites": [], "errors": [{"message": "SyntaxError: broken spec"}]},
    )
    with pytest.raises(RuntimeError, match="(?s)out.*log.*SyntaxError: broken spec"):
        browser_shards.list_suite()


def test_a_shard_is_written_as_a_test_list(monkeypatch, tmp_path: Path) -> None:
    for file in SUITE:
        (tmp_path / file).write_text(SERIAL_SPEC if file == "s.spec.js" else "")
    commands = fake_listing(monkeypatch, 0, listing(str(tmp_path), SUITE))
    hand = tmp_path / "hand.txt"

    dealt = browser_shards.write_shard_list("1/2", hand)

    assert commands == [["npx", "playwright", "test", "--list", "--reporter=json"]]
    lines = hand.read_text().splitlines()
    assert dealt == len(lines)
    # a1, a3, then z1, z3, z5; the serial file is the fourth unit, shard 2's.
    assert [line.split()[-1] for line in lines] == ["a1", "a3", "z1", "z3", "z5"]
