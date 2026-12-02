"""No public page carries a developer version stamp in its prose (issue #197).

The Introduction opened with "Version <date>, committed to main as <commit>"
before its first sentence about the world, and Get Started with the same kind
of line naming a merge and a pull request. A first-time reader met a commit id
before the welcome. The build's version belongs in the site footer, which shows
it deliberately on every page from ``templates/base.html``; a page's own text
does not repeat it.

The sweep covers the same public files as the history-link check: the
reference pages, the default canon, the player-facing guides, the README and
the site's templates.
"""

import re
from pathlib import Path

from reference.paths import REPO_ROOT, page_markdown_file
from reference.tests.test_public_links import public_files

VERSION_STAMP = re.compile(
    r"^\W*Version \d{4}-\d{2}-\d{2}\b"
    r"|\b(?:committed|merged) to main as [0-9a-f]{7,40}\b",
    re.IGNORECASE,
)


def version_stamps(path: Path) -> list[str]:
    """``file:line`` for each line of ``path`` that carries a version stamp."""
    text = path.read_text(encoding="utf-8")
    relative = path.relative_to(REPO_ROOT)
    return [
        f"{relative}:{number}"
        for number, line in enumerate(text.splitlines(), start=1)
        if VERSION_STAMP.search(line)
    ]


def test_the_pattern_catches_both_stamp_shapes() -> None:
    for line in (
        "*Version 2001-02-03 04:05 EDT, committed to main as abc1234.*",
        "*Version 2001-02-03 04:05 EDT, merged to main as def5678 via PR #1.*",
        "Version 2001-02-03",
        "The text was merged to main as 0123456789abcdef.",
    ):
        assert VERSION_STAMP.search(line), line


def test_the_pattern_allows_the_footer_and_ordinary_prose() -> None:
    footer = (REPO_ROOT / "templates" / "base.html").read_text(encoding="utf-8")
    assert "Version:" in footer
    assert not VERSION_STAMP.search(footer)
    for line in (
        "Every version of the rules is kept.",
        "The guild merged to main street as the market opened.",
    ):
        assert not VERSION_STAMP.search(line), line


def test_the_introduction_and_get_started_open_with_their_prose() -> None:
    for slug in ("introduction", "get-started"):
        page, _root = page_markdown_file(slug)
        lines = [line for line in page.read_text(encoding="utf-8").splitlines() if line]
        assert lines[0].startswith("# "), page
        assert not version_stamps(page), page
        assert not lines[1].lstrip("*_").lower().startswith("version"), lines[1]


def test_no_public_file_carries_a_version_stamp() -> None:
    offenders = [hit for path in public_files() for hit in version_stamps(path)]
    assert offenders == [], (
        f"Public pages must not carry a developer version line: {offenders}"
    )
