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

# One pattern, shared with e2e/reference-welcome-pages.spec.js, which reads the
# same file and tests each rendered block as this test tests each source line.
# ASCII semantics for \W, \d and \b match a JavaScript RegExp without the u
# flag, so the two catch the same lines.
VERSION_STAMP_PATTERN_FILE = Path(__file__).with_name("version_stamp_pattern.txt")
VERSION_STAMP = re.compile(
    VERSION_STAMP_PATTERN_FILE.read_text(encoding="utf-8").strip(),
    re.ASCII | re.IGNORECASE,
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


def test_the_pattern_catches_every_stamp_shape() -> None:
    for line in (
        "*Version 2001-02-03 04:05 EDT, committed to main as abc1234.*",
        "*Version 2001-02-03 04:05 EDT, merged to main as def5678 via PR #1.*",
        "Version 2001-02-03",
        "The text was merged to main as 0123456789abcdef.",
        "_Version 2001-02-03 04:05 EDT._",
        "Version: 2001-02-03",
        "*Updated 2001-02-03, commit abc1234.*",
        "**Last updated: 2001-02-03**",
    ):
        assert VERSION_STAMP.search(line), line


def test_the_pattern_allows_the_footer_and_ordinary_prose() -> None:
    footer = (REPO_ROOT / "templates" / "base.html").read_text(encoding="utf-8")
    assert "Version:" in footer
    assert not [line for line in footer.splitlines() if VERSION_STAMP.search(line)]
    for line in (
        "Every version of the rules is kept.",
        "Versions of the old map disagree about the coast.",
        "The guild merged to main street as the market opened.",
        "Roll 2d6 and add 3; on a 12 the blow lands for 1d8 damage.",
        "In the year 1204-05 the harbor was rebuilt over 30 days.",
        "Updated rules: a 2-handed weapon adds 1 to damage.",
        "Version 2 of the ward lasts 3 turns.",
    ):
        assert not VERSION_STAMP.search(line), line


def test_the_introduction_and_get_started_open_with_their_prose() -> None:
    for slug in ("introduction", "get-started"):
        page, _root = page_markdown_file(slug)
        lines = [line for line in page.read_text(encoding="utf-8").splitlines() if line]
        assert lines[0].startswith("# "), page
        assert not version_stamps(page), page


def test_no_public_file_carries_a_version_stamp() -> None:
    offenders = [hit for path in public_files() for hit in version_stamps(path)]
    assert offenders == [], (
        f"Public pages must not carry a developer version line: {offenders}"
    )
