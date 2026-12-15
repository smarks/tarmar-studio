"""Every link in the rules opens a page, at the section it names.

Rules pages are served at ``<reference>/<path>/``, so a relative link resolves
as if the page were a directory: from ``characters/derived-pools/``,
``../combat/x`` is ``characters/combat/x``, a page that does not exist
(issue #295). And a section link (``attack-rolls#natural-rolls``) lands on
its section only when the heading it names carries that id (issue #294).
Both are checked here against what the reader gets: each page rendered as the
reference view renders it, each link resolved against the page's served URL
through the site's own URL configuration.

The same sweep reads the Game Master's pages: every page only a DM may open,
the loaded canon's (``TARMAR_CANON_DIR``) included, held to what a DM can
open, where a link may also open one of the site's DM tools (``/tarmar/gm/``).
The canon's documents that no page serves (``author/``, ``guides/``, its
README and prompt text) are read too, for their same-page links: each must
name a heading's id or an anchor the document writes. The cosmology notes
link ``#the-dragons`` above ``## 5. The dragons``, whose id is
``5-the-dragons``; the link lands because the notes write
``<a id="the-dragons">`` there, which the reference sanitizer would strip but
no page serves them through it (tarmar-canon#9).
"""

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urljoin, urlsplit

import pytest
from django.urls import Resolver404, resolve, reverse

from common.roles import DM
from reference.nav import REFERENCE_NAV, is_dm_only_path, process_nav_items
from reference.paths import (
    CANON_AUTHOR_DIR_NAME,
    CANON_GUIDES_DIR_NAME,
    CANON_LABEL,
    CONTENT_DIR,
    DM_RULES_DIR,
    PUBLIC_RULES_DIR,
    is_canon_non_page,
    page_markdown_file,
)
from reference.rendering import (
    HEADING_TAGS,
    markdown_with_heading_ids,
    render_model_markdown,
    render_reference_markdown,
)

#: The reference URL pattern a rules page is served by (``reference/urls.py``).
PAGE_URL_NAME = "reference:view"

#: Who a sweep reads the pages as, named in its failure messages.
PLAYER_READER = "a player"
DM_READER = f"a {DM}"


class PageAnchors(HTMLParser):
    """The link targets, heading ids and every element id in a page's HTML.

    ``element_ids`` holds every ``id`` and every ``<a name>``: a fragment
    lands on either.
    """

    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []
        self.heading_ids: set[str] = set()
        self.element_ids: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "a" and attributes.get("href"):
            self.hrefs.append(str(attributes["href"]))
        if tag == "a" and attributes.get("name"):
            self.element_ids.add(str(attributes["name"]))
        if attributes.get("id"):
            self.element_ids.add(str(attributes["id"]))
            if tag in HEADING_TAGS:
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


def pages_openable_by(is_dm: bool) -> set[str]:
    """Every page path the reference view serves to a DM or to a player."""
    _nav, titles = process_nav_items(REFERENCE_NAV, is_dm=is_dm)
    return {
        page_path for page_path in titles if page_markdown_file(page_path)[0].is_file()
    }


def pages_a_player_can_open() -> set[str]:
    """Every page path the reference view serves to a player."""
    return pages_openable_by(is_dm=False)


def pages_a_dm_can_open() -> set[str]:
    """Every page path the reference view serves to a DM."""
    return pages_openable_by(is_dm=True)


def dm_pages() -> list[str]:
    """The page path of every page only a DM may open, the canon's included."""
    return sorted(
        page_path for page_path in pages_a_dm_can_open() if is_dm_only_path(page_path)
    )


@dataclass(frozen=True)
class LinkTarget:
    """Where a link on a rules page goes, read as a browser reads it.

    ``page_path`` is the reference page it opens, or None when its URL is not
    a reference page; ``fragment`` is the section it names, empty for none;
    ``view_name`` is the URL pattern it resolves to, None when it resolves to
    nothing on this site.
    """

    url: str
    page_path: str | None
    fragment: str
    view_name: str | None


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
        return LinkTarget(
            url=url, page_path=None, fragment=parts.fragment, view_name=None
        )
    target_page = match.kwargs.get("path") if match.view_name == PAGE_URL_NAME else None
    return LinkTarget(
        url=url,
        page_path=target_page,
        fragment=parts.fragment,
        view_name=match.view_name,
    )


def every_rules_link(page_paths: list[str]) -> list[tuple[str, str, LinkTarget]]:
    """``(page, href, target)`` for each link on this site in ``page_paths``."""
    found: list[tuple[str, str, LinkTarget]] = []
    for page_path in page_paths:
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
        view_name=PAGE_URL_NAME,
    )


def test_every_link_in_the_public_rules_opens_a_page_a_player_can_open():
    links = every_rules_link(public_rules_pages())
    openable = pages_a_player_can_open()

    broken = [
        f"{page}: {href} -> {target.url}"
        for page, href, target in links
        if target.page_path not in openable
    ]

    assert links, "the sweep found no links to check"
    assert broken == []


def markup_left_as_text(markdown_text: str) -> list[str]:
    """Each line of a page that renders as its own markup instead of a list or link.

    A list with no blank line before it is read as part of the paragraph above,
    its hyphens and numbers printed; ``[[page]]`` is Obsidian's link, which the
    site does not read.
    """
    html = render_reference_markdown(markdown_text)
    run_on = [
        line
        for paragraph in re.findall(r"<p>(.*?)</p>", html, re.DOTALL)
        for line in paragraph.splitlines()[1:]
        if re.match(r"(?:[-*]|\d+\.) ", line)
    ]
    return run_on + re.findall(r"\[\[[^\]]*\]\]", html)


def test_a_list_without_a_blank_line_and_a_wiki_link_are_caught():
    assert markup_left_as_text("Roll:\n- high\n- low") == ["- high", "- low"]
    assert markup_left_as_text("See [[attack-rolls]].") == ["[[attack-rolls]]"]
    assert markup_left_as_text("Roll:\n\n- high\n- low") == []


def test_no_public_rules_page_prints_its_own_markup():
    failures = {
        str(path.relative_to(PUBLIC_RULES_DIR)): left
        for path in sorted(PUBLIC_RULES_DIR.rglob("*.md"))
        if (left := markup_left_as_text(path.read_text()))
    }
    assert failures == {}


def section_link_failures(
    links: list[tuple[str, str, LinkTarget]], openable: set[str], reader: str
) -> list[str]:
    """Why each section link in ``links`` does not land on its section.

    Only the pages in ``openable``, those ``reader`` can open, are rendered: a
    section link to any other page has no heading to land on, and says so.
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
                f"{page}: {href} -> {target.url} opens no page {reader} can open"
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

    failures = section_link_failures(
        [(page, href, target)], pages_a_player_can_open(), PLAYER_READER
    )

    assert failures == [
        f"{page}: {href} -> {target.url} opens no page a player can open"
    ]


def test_every_section_link_in_the_public_rules_names_a_heading_on_its_page():
    links = [
        (page, href, target)
        for page, href, target in every_rules_link(public_rules_pages())
        if target.fragment
    ]

    failures = section_link_failures(links, pages_a_player_can_open(), PLAYER_READER)

    assert links, "the sweep found no section links to check"
    assert any(page == target.page_path for page, _href, target in links), (
        "the sweep found no same-page section links to check"
    )
    assert failures == []


def test_the_dm_sweep_reads_the_landing_page_and_the_loaded_canon():
    pages = dm_pages()

    assert "dm-rules" in pages
    assert any(
        page_markdown_file(page_path)[1] == DM_RULES_DIR for page_path in pages
    ), f"the sweep read no page of the {CANON_LABEL} at {DM_RULES_DIR}"
    assert not any(page_path.startswith("public-rules/") for page_path in pages)


def opens_no_page_for(target: LinkTarget, openable: set[str]) -> bool:
    """Whether ``target`` resolves to nothing, or to a page outside ``openable``.

    A link to one of the site's other views, such as a DM tool, opens a page.
    """
    if target.view_name is None:
        return True
    return target.view_name == PAGE_URL_NAME and target.page_path not in openable


def test_a_link_to_a_dm_tool_opens_a_page_and_a_link_to_nowhere_does_not():
    openable = pages_a_dm_can_open()
    tool = target_of("dm-rules/gm-tools", "/tarmar/gm/")
    nowhere = target_of("dm-rules/gm-tools", "/tarmar/no-such-tool/")
    assert tool is not None and nowhere is not None

    assert tool.view_name not in (None, PAGE_URL_NAME)
    assert not opens_no_page_for(tool, openable)
    assert opens_no_page_for(nowhere, openable)


def test_every_link_in_the_dm_pages_opens_a_page_a_dm_can_open():
    links = every_rules_link(dm_pages())
    openable = pages_a_dm_can_open()

    broken = [
        f"{page}: {href} -> {target.url}"
        for page, href, target in links
        if opens_no_page_for(target, openable)
    ]

    assert links, "the sweep found no links to check"
    assert broken == [], (
        f"links in the {CANON_LABEL} at {DM_RULES_DIR} that open no page "
        f"{DM_READER} can open:\n" + "\n".join(broken)
    )


def test_a_section_link_without_its_heading_number_is_caught():
    # The tarmar-canon#9 shape, with no anchor to land on: the id keeps the number.
    assert anchors_of(render_reference_markdown("## 5. The dragons")).heading_ids == {
        "5-the-dragons"
    }
    page = "dm-rules"
    href = "#the-dragons"
    target = target_of(page, href)
    assert target is not None

    failures = section_link_failures(
        [(page, href, target)], pages_a_dm_can_open(), DM_READER
    )

    assert failures == [f"{page}: {href} -> no heading #the-dragons on {page}"]


def section_links_to_a_heading(
    links: list[tuple[str, str, LinkTarget]],
) -> list[tuple[str, str, LinkTarget]]:
    """The links in ``links`` that name a section of a rules page.

    A fragment on a link to one of the site's other views (a DM tool's
    ``/tarmar/gm/#x``) names no rules heading, so it is left out; a fragment
    on a link that resolves to nothing stays in, to be reported.
    """
    return [
        (page, href, target)
        for page, href, target in links
        if target.fragment and target.view_name in (None, PAGE_URL_NAME)
    ]


def test_a_dm_tool_link_with_a_fragment_is_not_read_as_a_rules_section():
    page = "dm-rules/gm-tools"
    hrefs = ("/tarmar/gm/#x", "#the-dragons", "/tarmar/no-such-tool/#x", "/tarmar/gm/")
    links = [(page, href, target_of(page, href)) for href in hrefs]
    resolved = [(page, href, target) for page, href, target in links if target]

    kept = section_links_to_a_heading(resolved)

    assert [href for _page, href, _target in kept] == [
        "#the-dragons",
        "/tarmar/no-such-tool/#x",
    ]


def test_every_section_link_in_the_dm_pages_names_a_heading_on_its_page():
    links = section_links_to_a_heading(every_rules_link(dm_pages()))

    failures = section_link_failures(links, pages_a_dm_can_open(), DM_READER)

    assert links, "the sweep found no section links to check"
    assert any(page == target.page_path for page, _href, target in links), (
        "the sweep found no same-page section links to check"
    )
    assert failures == [], (
        f"section links in the {CANON_LABEL} at {DM_RULES_DIR} that land on "
        "no heading:\n" + "\n".join(failures)
    )


def canon_documents() -> list[Path]:
    """Every markdown file in the loaded canon that is not a served page."""
    return sorted(
        markdown_file
        for markdown_file in DM_RULES_DIR.rglob("*.md")
        if is_canon_non_page(
            PurePosixPath(markdown_file.relative_to(DM_RULES_DIR).as_posix())
        )
    )


def document_anchors(markdown_text: str) -> PageAnchors:
    """The links and ids of a document no page serves, read before sanitizing.

    An anchor the document writes itself (``<a id="page-dm-rules"></a>``, as
    the generated guides do) counts, as it does wherever the document is read;
    a heading's id is the one the reference pages give it.
    """
    return anchors_of(markdown_with_heading_ids(markdown_text))


def same_page_hrefs(anchors: PageAnchors) -> list[str]:
    """The ``#fragment`` links among ``anchors``' links."""
    return [href for href in anchors.hrefs if href.startswith("#")]


def same_page_link_failures(document_name: str, anchors: PageAnchors) -> list[str]:
    """Each ``#fragment`` link in a document that names no id it carries.

    The fragment is percent-decoded first, as a browser decodes it.
    """
    return [
        f"{document_name}: {href} -> no heading or anchor {href} in it"
        for href in same_page_hrefs(anchors)
        if unquote(href[1:]) not in anchors.element_ids
    ]


def test_a_document_link_missing_its_heading_number_is_caught():
    markdown_text = (
        "- [Dragons](#the-dragons)\n- [Dragons](#5-the-dragons)\n"
        '- [Top](#page-top)\n\n<a id="page-top"></a>\n\n## 5. The dragons\n'
    )

    assert same_page_link_failures("notes.md", document_anchors(markdown_text)) == [
        "notes.md: #the-dragons -> no heading or anchor #the-dragons in it"
    ]


def test_a_document_link_lands_on_a_named_anchor_through_percent_encoding():
    markdown_text = (
        "- [Again](#d%C3%A9j%C3%A0-vu)\n- [Elsewhere](#d%C3%A9j%C3%A0)\n\n"
        '<a name="déjà-vu"></a>\n\n## Notes\n'
    )

    assert same_page_link_failures("notes.md", document_anchors(markdown_text)) == [
        "notes.md: #d%C3%A9j%C3%A0 -> no heading or anchor #d%C3%A9j%C3%A0 in it"
    ]


def test_every_same_page_link_in_the_canon_documents_names_an_id_in_them():
    links_checked = 0
    failures: list[str] = []
    for document in canon_documents():
        anchors = document_anchors(document.read_text())
        links_checked += len(same_page_hrefs(anchors))
        failures.extend(
            same_page_link_failures(
                document.relative_to(DM_RULES_DIR).as_posix(), anchors
            )
        )

    assert failures == [], (
        f"same-page links in the {CANON_LABEL}'s documents at "
        f"{DM_RULES_DIR} that land on nothing:\n" + "\n".join(failures)
    )
    holds_linked_documents = any(
        (DM_RULES_DIR / name).is_dir()
        for name in (CANON_AUTHOR_DIR_NAME, CANON_GUIDES_DIR_NAME)
    )
    if not holds_linked_documents:
        pytest.skip(
            f"the {CANON_LABEL} at {DM_RULES_DIR} has no {CANON_AUTHOR_DIR_NAME}/ "
            f"or {CANON_GUIDES_DIR_NAME}/, the documents that carry same-page "
            f"links; {links_checked} checked"
        )
    assert links_checked > 0, (
        f"the sweep found no same-page links in the {CANON_LABEL}'s "
        f"{CANON_AUTHOR_DIR_NAME}/ or {CANON_GUIDES_DIR_NAME}/ at {DM_RULES_DIR}"
    )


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
