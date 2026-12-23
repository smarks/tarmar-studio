"""Unit tests for the guide generator's pure transforms and leak check."""

import re

import build_guides
import pytest

from reference import leak_rules


def test_demote_headings_adds_one_level():
    source = "# Title\n\ntext\n\n## Sub\n"
    result = build_guides.demote_headings(source)
    assert "## Title" in result
    assert "### Sub" in result


def test_demote_headings_caps_at_six_and_skips_code_fences():
    source = "###### Deep\n\n```\n# not a heading\n```\n"
    result = build_guides.demote_headings(source)
    assert "###### Deep" in result  # capped, not seven hashes
    assert "# not a heading" in result  # untouched inside fence


def test_clean_links_strips_site_links_and_images():
    source = "See [Dragons](/tarmar/reference/the-world-of-tarmar/dragons/) now.\n"
    assert build_guides.clean_links(source) == "See Dragons now."


def test_clean_links_converts_images_and_keeps_external():
    source = "![World Map](/static/x.png)\n[site](https://example.com)\n"
    result = build_guides.clean_links(source)
    assert "*(image: World Map)*" in result
    assert "[site](https://example.com)" in result  # external link preserved


def test_clean_links_drops_draft_notes():
    assert build_guides.clean_links("*Draft — first pass.*\nkeep\n").strip() == "keep"


# Made-up terms: the real list is the Tarmar canon's, and names its secrets.
MADE_UP_TERMS = """\
# a comment, and a blank line below

Quorvex
Glimmering Accord
match-case: the Lattice
lantern
allow: Lantern of the Seven Fords
"""


def made_up_rules() -> leak_rules.LeakRules:
    return leak_rules.parse_forbidden_terms(MADE_UP_TERMS)


def test_find_leaks_detects_forbidden_terms():
    leaks = leak_rules.find_leaks(
        "The quorvex is real; so is the Glimmering Accord.", made_up_rules()
    )
    assert leaks == ["Quorvex", "Glimmering Accord"]


def test_find_leaks_matches_whole_words_only():
    assert leak_rules.find_leaks("Quorvexian lanterns", made_up_rules()) == []


def test_a_match_case_term_matches_only_as_written():
    assert leak_rules.find_leaks("the lattice of vines", made_up_rules()) == []
    assert leak_rules.find_leaks("the Lattice wakes", made_up_rules()) == [
        "the Lattice"
    ]


def test_find_leaks_allows_the_phrase_but_flags_the_bare_term():
    rules = made_up_rules()
    assert leak_rules.find_leaks("the Lantern of the Seven Fords", rules) == []
    assert leak_rules.find_leaks("a lantern installed after", rules) == ["lantern"]


def test_find_leaks_clean_text_passes():
    rules = made_up_rules()
    assert leak_rules.find_leaks("The dragons watched and took no side.", rules) == []


def test_no_term_list_means_no_terms(tmp_path):
    rules = leak_rules.load_forbidden_terms(tmp_path / "forbidden-terms.txt")
    assert rules == leak_rules.LeakRules()
    assert leak_rules.find_leaks("Quorvex", rules) == []


def test_the_term_list_is_read_from_the_canons_author_notes(tmp_path):
    term_file = tmp_path / "forbidden-terms.txt"
    term_file.write_text(MADE_UP_TERMS, encoding="utf-8")
    assert leak_rules.load_forbidden_terms(term_file) == made_up_rules()
    assert leak_rules.FORBIDDEN_TERMS_FILE == (
        build_guides.DM_RULES_DIR / "author" / "forbidden-terms.txt"
    )


def test_collect_pages_resolves_paths_and_inherits_guides():
    nav = [
        {
            "title": "Public Rules",
            "slug": "public-rules",
            "guides": ["players_guide"],
            "children": [
                {"title": "Combat", "slug": "combat"},
                {"title": "Magic", "slug": "magic", "guides": ["gms_guide"]},
            ],
        }
    ]
    pages = {p.path: p for p in build_guides.collect_pages(nav)}
    assert pages["public-rules/combat"].guides == ["players_guide"]  # inherited
    assert pages["public-rules/magic"].guides == ["gms_guide"]  # overridden


# --- Who each guide is for, and where it is written (issue #921) ---


def test_only_the_tarmar_canon_builds_the_private_guides():
    assert build_guides.builds_private_guides("tarmar") is True
    assert build_guides.builds_private_guides("default") is False


def test_private_guides_go_to_the_canon_and_public_ones_to_build():
    by_key = {spec.key: spec for spec in build_guides.NAV_GUIDES}
    assert build_guides.output_path_for(by_key["players_guide"]) == (
        build_guides.BUILD_DIR / "tarmar_players_guide.md"
    )
    assert build_guides.output_path_for(by_key["the_world_of_tarmar"]) == (
        build_guides.BUILD_DIR / "the_world_of_tarmar.md"
    )
    assert build_guides.output_path_for(by_key["gms_guide"]) == (
        build_guides.CANON_GUIDES_DIR / "tarmar_gms_guide.md"
    )
    assert build_guides.CANON_GUIDES_DIR == build_guides.DM_RULES_DIR / "guides"
    assert build_guides.COSMOLOGY_SOURCE == (
        build_guides.DM_RULES_DIR / "author" / "cosmology-notes.md"
    )


def test_without_the_private_guides_only_build_is_written():
    rendered = build_guides.generate_all(include_private=False)
    assert [path for path, _content, _result in rendered] == [
        build_guides.BUILD_DIR / "tarmar_players_guide.md",
        build_guides.BUILD_DIR / "the_world_of_tarmar.md",
    ]


def test_a_player_facing_guide_refuses_a_canon_page():
    spec = build_guides.GuideSpec(
        key="players_guide",
        title="T",
        blurb="",
        output_name="t.md",
        leak_check=True,
    )
    page = build_guides.Page(
        path="dm-rules/the-world",
        title="The World",
        guides=["players_guide"],
        dm_only=True,
    )
    try:
        build_guides.build_nav_guide(spec, [page])
    except ValueError as error:
        assert "dm-rules/the-world" in str(error)
    else:
        raise AssertionError("a canon page reached a player-facing guide")


def test_the_committed_build_is_current_under_whatever_canon_is_loaded(capsys):
    # build/ no longer depends on the canon, so this holds under both.
    assert build_guides.main(check_only=True) == 0
    output = capsys.readouterr().out
    if build_guides.CANON_NAME == "default":
        assert "skipped" in output
        assert "tarmar_gms_guide.md" not in output
    else:
        assert str(build_guides.CANON_GUIDES_DIR / "tarmar_gms_guide.md") in output


# --- Links between pages, inside one guide (issue #314) ---
# Made-up pages: a guide's real pages are the content tree's and the canon's.

IN_DOCUMENT_LINK = re.compile(r"\]\(#([^)\s]+)\)")
WRITTEN_ANCHOR = re.compile(r'<a id="([^"]+)"></a>')


def test_a_page_relative_link_resolves_as_the_served_page_does():
    target = build_guides.page_relative_target
    page = "rules/combat/moves"
    assert target(page, "../turns") == build_guides.PageLink("rules/combat/turns", "")
    assert target(page, "rolls#the-ladder") == build_guides.PageLink(
        "rules/combat/moves/rolls", "the-ladder"
    )
    assert target(page, "../../lore#a") == build_guides.PageLink("rules/lore", "a")
    assert target(page, "#here") == build_guides.PageLink(page, "here")


def test_links_into_the_guide_open_its_sections_and_others_keep_their_text():
    members = {"rules/a", "rules/b", "rules/b/c"}
    source = (
        "See [B](../b), [the ladder](../b#the-ladder), [C](c), "
        "[here](#below), [gone](../elsewhere), "
        "[site](/tarmar/reference/x/), [web](https://example.com) "
        "and ![map](../b/map.png).\n"
    )
    result = build_guides.rewrite_page_links(source, "rules/b", members)
    page_b = build_guides.anchor_for("rules/b")
    assert f"[B](#{page_b})" in result
    assert f"[the ladder](#{page_b}--the-ladder)" in result
    assert f"[C](#{build_guides.anchor_for('rules/b/c')})" in result
    assert f"[here](#{page_b}--below)" in result
    assert "[gone]" not in result and " gone," in result
    assert "[site](/tarmar/reference/x/)" in result  # clean_links's to strip
    assert "[web](https://example.com)" in result
    assert "![map](../b/map.png)" in result  # an image is not a link


def test_a_section_anchor_goes_above_the_heading_the_site_gives_that_id():
    # The reference renderer reads no fences, so the fenced # line is a heading
    # to it, and the second Moves is moves_1 there.
    source = (
        "# Top\n\n## Moves\n\n```\n## not a heading\n```\n\n"
        "### Moves\n\ntext\n\n## Last\n"
    )
    result = build_guides.mark_sections(source, "rules/a", {"moves_1", "last"})
    lines = result.splitlines()
    second_moves = lines.index("### Moves")
    assert lines[second_moves - 2] == build_guides.anchor_line(
        build_guides.section_anchor_for("rules/a", "moves_1")
    )
    last = lines.index("## Last")
    assert lines[last - 2] == build_guides.anchor_line(
        build_guides.section_anchor_for("rules/a", "last")
    )
    assert len(WRITTEN_ANCHOR.findall(result)) == 2


def test_a_link_to_a_section_the_page_lacks_stops_the_build():
    with pytest.raises(ValueError) as refusal:
        build_guides.mark_sections("# Top\n", "rules/a", {"no-such-heading"})
    # Counts only: the page may be the canon's.
    assert "1 linked section" in str(refusal.value)
    assert "no-such-heading" not in str(refusal.value)
    assert "rules/a" not in str(refusal.value)


@pytest.mark.parametrize(
    "source",
    [
        # A setext heading: the renderer reads it, the # pattern does not.
        "# Top\n\nAside\n-----\n\n## Moves\n",
        # A # with no space: the same.
        "# Top\n\n#Aside\n\n## Moves\n",
        # A # line the renderer does not read as a heading, inside an HTML
        # block, with a setext heading before it: the counts agree (three
        # headings, three # lines) and only the ids part, so a count alone
        # would put the anchor on the wrong heading.
        "# Top\n\nAside\n-----\n\n<div>\n# not\n</div>\n\n## Moves\n",
    ],
)
def test_headings_not_on_hash_lines_stop_the_build_rather_than_misplace(source):
    with pytest.raises(ValueError) as refusal:
        build_guides.mark_sections(source, "rules/a", {"moves"})
    message = str(refusal.value)
    assert "cannot place the section anchors" in message
    assert "moves" not in message
    assert "rules/a" not in message


def test_a_refused_page_is_named_by_its_guide_and_place_in_it(tmp_path, monkeypatch):
    """The refusal says where the build stopped, and nothing of the page."""
    pages = {
        "rules/one": "# One\n\nAll well.\n",
        "rules/two": "# Two\n\nSee [it](../one#no-such-heading).\n",
    }
    for path, body in pages.items():
        (tmp_path / f"{path.replace('/', '-')}.md").write_text(body)
    monkeypatch.setattr(
        build_guides,
        "page_markdown_file",
        lambda path: (tmp_path / f"{path.replace('/', '-')}.md", tmp_path),
    )
    spec = build_guides.GuideSpec(
        key="made_up", title="T", blurb="", output_name="t.md", leak_check=False
    )
    selected = [
        build_guides.Page(path=path, title=path, guides=["made_up"], dm_only=False)
        for path in pages
    ]
    with pytest.raises(ValueError) as refusal:
        build_guides.build_nav_guide(spec, selected)
    message = str(refusal.value)
    assert message.startswith("t.md, page 1 of 2: 1 linked section")
    assert "rules/" not in message
    assert "no-such-heading" not in message


def test_a_built_guide_links_between_its_pages_by_anchors_it_writes(
    tmp_path, monkeypatch
):
    pages = {
        "rules/one": "# One\n\nGo [on](../two#the-end) or [back](#start).\n\n## Start\n",
        "rules/two": "# Two\n\nSee [one](../one).\n\n## The End\n",
    }
    for path, body in pages.items():
        (tmp_path / f"{path.replace('/', '-')}.md").write_text(body)
    monkeypatch.setattr(
        build_guides,
        "page_markdown_file",
        lambda path: (tmp_path / f"{path.replace('/', '-')}.md", tmp_path),
    )
    spec = build_guides.GuideSpec(
        key="made_up", title="T", blurb="", output_name="t.md", leak_check=False
    )
    selected = [
        build_guides.Page(path=path, title=path, guides=["made_up"], dm_only=False)
        for path in pages
    ]
    document, _result = build_guides.build_nav_guide(spec, selected)
    assert_links_land_inside(document)
    assert f"[on](#{build_guides.section_anchor_for('rules/two', 'the-end')})" in (
        document
    )


def links_that_miss(document: str) -> tuple[int, int, int]:
    """How many links are left relative to a page, how many in-document
    links open no anchor the document writes, and how many anchors it writes
    more than once (a link to one of those opens the first). Counts only, so
    a failure on a private guide prints none of its text."""
    relative = sum(
        1
        for _text, href in build_guides.PAGE_RELATIVE_LINK_PATTERN.findall(document)
        if not href.startswith("#")
    )
    written = set(WRITTEN_ANCHOR.findall(document))
    unlanded = sum(
        1 for target in IN_DOCUMENT_LINK.findall(document) if target not in written
    )
    every_anchor = WRITTEN_ANCHOR.findall(document)
    return relative, unlanded, len(every_anchor) - len(set(every_anchor))


def assert_links_land_inside(document: str) -> None:
    """No link is left relative to a page, and every in-document link opens
    an anchor the document writes."""
    assert IN_DOCUMENT_LINK.search(document) is not None
    assert links_that_miss(document) == (0, 0, 0)


def test_an_anchor_written_twice_is_counted():
    twice = build_guides.anchor_line("page-x")
    assert links_that_miss(f"{twice}\n[x](#page-x)\n{twice}\n") == (0, 0, 1)


def test_every_guide_built_from_the_loaded_canon_links_only_inside_itself():
    for path, document, _result in build_guides.generate_all():
        assert links_that_miss(document) == (0, 0, 0), path.name
