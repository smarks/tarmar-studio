"""Every link in the public rules opens a page, at the section it names.

Rules pages are served at ``<reference>/<path>/``, so a relative link resolves
as if the page were a directory: from ``characters/derived-pools/``,
``../combat/x`` is ``characters/combat/x``, a page that does not exist
(issue #295). And a section link (``attack-rolls#natural-rolls``) lands on
its section only when the heading it names carries that id (issue #294).
Both are checked here against what the reader gets: each page rendered as the
reference view renders it, each link resolved against the page's served URL
through the site's own URL configuration.
"""

from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from django.urls import Resolver404, resolve, reverse

from reference.nav import REFERENCE_NAV, process_nav_items
from reference.paths import CONTENT_DIR, PUBLIC_RULES_DIR, page_markdown_file
from reference.rendering import (
    HEADING_TAGS,
    render_model_markdown,
    render_reference_markdown,
)

#: The reference URL pattern a rules page is served by (``reference/urls.py``).
PAGE_URL_NAME = "reference:view"


class PageAnchors(HTMLParser):
    """The link targets and heading ids in a page's rendered HTML."""

    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []
        self.heading_ids: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "a" and attributes.get("href"):
            self.hrefs.append(str(attributes["href"]))
        if tag in HEADING_TAGS and attributes.get("id"):
            self.heading_ids.add(str(attributes["id"]))


def anchors_of(html: str) -> PageAnchors:
    """Parse ``html`` for its links and heading ids."""
    anchors = PageAnchors()
    anchors.feed(html)
    anchors.close()
    return anchors


def rendered_page(page_path: str) -> PageAnchors:
    """The links and heading ids of a page, rendered as the reference view does."""
    markdown_file, _root = page_markdown_file(page_path)
    return anchors_of(render_reference_markdown(markdown_file.read_text()))


def public_rules_pages() -> list[str]:
    """The page path of every public rules markdown file."""
    return sorted(
        markdown_file.relative_to(CONTENT_DIR).with_suffix("").as_posix()
        for markdown_file in PUBLIC_RULES_DIR.rglob("*.md")
    )


def pages_a_player_can_open() -> set[str]:
    """Every page path the reference view serves to a player."""
    _nav, titles = process_nav_items(REFERENCE_NAV, is_dm=False)
    return {
        page_path for page_path in titles if page_markdown_file(page_path)[0].is_file()
    }


@dataclass(frozen=True)
class LinkTarget:
    """Where a link on a rules page goes, read as a browser reads it.

    ``page_path`` is the reference page it opens, or None when its URL is not
    a reference page; ``fragment`` is the section it names, empty for none.
    """

    url: str
    page_path: str | None
    fragment: str


def target_of(page_path: str, href: str) -> LinkTarget | None:
    """Resolve ``href`` from ``page_path``'s served URL; None for another site.

    A URL without its trailing slash counts as the one with it, as Django's
    ``APPEND_SLASH`` redirects it there.
    """
    url = urljoin(reverse(PAGE_URL_NAME, kwargs={"path": page_path}), href)
    parts = urlsplit(url)
    if parts.scheme or parts.netloc:
        return None
    path = parts.path if parts.path.endswith("/") else f"{parts.path}/"
    try:
        match = resolve(path)
    except Resolver404:
        return LinkTarget(url=url, page_path=None, fragment=parts.fragment)
    target_page = match.kwargs.get("path") if match.view_name == PAGE_URL_NAME else None
    return LinkTarget(url=url, page_path=target_page, fragment=parts.fragment)


def every_rules_link() -> list[tuple[str, str, LinkTarget]]:
    """``(page, href, target)`` for each link on this site in the public rules."""
    found: list[tuple[str, str, LinkTarget]] = []
    for page_path in public_rules_pages():
        for href in rendered_page(page_path).hrefs:
            target = target_of(page_path, href)
            if target is not None:
                found.append((page_path, href, target))
    return found


def test_a_link_one_level_short_is_caught():
    # The #295 link as it was: from characters/derived-pools/ it opens
    # characters/combat/..., which no player can open.
    target = target_of(
        "public-rules/characters/derived-pools", "../combat/action-options/attack-rolls"
    )

    assert target is not None
    assert (
        target.page_path == "public-rules/characters/combat/action-options/attack-rolls"
    )
    assert target.page_path not in pages_a_player_can_open()


def test_a_link_resolves_against_the_page_as_a_directory():
    target = target_of(
        "public-rules/combat/action-options/movement", "../attack-rolls#natural-rolls"
    )

    assert target == LinkTarget(
        url=reverse(
            PAGE_URL_NAME, kwargs={"path": "public-rules/combat/action-options"}
        )
        + "attack-rolls#natural-rolls",
        page_path="public-rules/combat/action-options/attack-rolls",
        fragment="natural-rolls",
    )


def test_every_link_in_the_public_rules_opens_a_page_a_player_can_open():
    links = every_rules_link()
    openable = pages_a_player_can_open()

    broken = [
        f"{page}: {href} -> {target.url}"
        for page, href, target in links
        if target.page_path not in openable
    ]

    assert links, "the sweep found no links to check"
    assert broken == []


def section_link_failures(
    links: list[tuple[str, str, LinkTarget]], openable: set[str]
) -> list[str]:
    """Why each section link in ``links`` does not land on its section.

    Only pages a player can open are rendered: a section link to any other
    page has no heading to land on, and says so.
    """
    heading_ids = {
        target.page_path: rendered_page(target.page_path).heading_ids
        for _page, _href, target in links
        if target.page_path in openable
    }
    failures: list[str] = []
    for page, href, target in links:
        if target.page_path is None or target.page_path not in heading_ids:
            failures.append(
                f"{page}: {href} -> {target.url} opens no page a player can open"
            )
        elif target.fragment not in heading_ids[target.page_path]:
            failures.append(
                f"{page}: {href} -> no heading #{target.fragment} on {target.page_path}"
            )
    return failures


def test_a_section_link_to_a_missing_page_is_reported_as_one():
    page = "public-rules/characters/derived-pools"
    href = "../combat/action-options/attack-rolls#natural-rolls"
    target = target_of(page, href)
    assert target is not None

    failures = section_link_failures([(page, href, target)], pages_a_player_can_open())

    assert failures == [
        f"{page}: {href} -> {target.url} opens no page a player can open"
    ]


def test_every_section_link_in_the_public_rules_names_a_heading_on_its_page():
    links = [
        (page, href, target)
        for page, href, target in every_rules_link()
        if target.fragment
    ]

    failures = section_link_failures(links, pages_a_player_can_open())

    assert links, "the sweep found no section links to check"
    assert any(page == target.page_path for page, _href, target in links), (
        "the sweep found no same-page section links to check"
    )
    assert failures == []


def test_reference_headings_carry_the_slug_of_their_text():
    anchors = anchors_of(
        render_reference_markdown("### STR and Damage\n\n## Injury Thresholds & Death")
    )

    assert anchors.heading_ids == {"str-and-damage", "injury-thresholds-death"}


def test_only_headings_keep_an_id_through_the_reference_sanitizer():
    html = render_reference_markdown('<p id="kept-out">text</p>\n\n# Kept')

    assert 'id="kept-out"' not in html
    assert '<h1 id="kept">Kept</h1>' in html


def test_model_written_markdown_keeps_no_heading_id():
    html = render_model_markdown('<h2 id="csrftoken">Shadow</h2>\n\n## Plain')

    assert "id=" not in html
