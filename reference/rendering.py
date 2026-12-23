"""The one markdown-to-safe-HTML pipeline for reference content.

Extracted from ``reference.views`` (issue #276) so the hook generator can
render hook prose exactly the way the reference pages render it: markdown
with tables, sanitized by bleach against the same allowlists. The reference
view layers ``reference.tables.annotate_tables`` on top for its responsive
tables; callers without tables don't need it.
"""

from html.parser import HTMLParser
from typing import Any

import bleach
import markdown
from markdown.extensions.toc import slugify

#: Every heading level. A reference page's headings carry ids (issue #294).
HEADING_TAGS: tuple[str, ...] = ("h1", "h2", "h3", "h4", "h5", "h6")

# Allowed HTML tags and attributes for sanitizing markdown output
ALLOWED_TAGS = [
    *HEADING_TAGS,
    "p",
    "br",
    "hr",
    "strong",
    "em",
    "u",
    "s",
    "code",
    "pre",
    "a",
    "img",
    "ul",
    "ol",
    "li",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
    "blockquote",
]
# Safe protocols for URLs (prevents javascript: XSS)
ALLOWED_PROTOCOLS = ["http", "https", "mailto"]
ALLOWED_ATTRIBUTES = {
    "a": ["href", "title"],
    "img": ["src", "alt", "title"],
    "th": ["colspan", "rowspan"],
    "td": ["colspan", "rowspan"],
    # The section links the rules pages carry (``#natural-rolls``) land on
    # these, so the id has to survive the sanitizer (issue #294).
    **{heading: ["id"] for heading in HEADING_TAGS},
}

#: The markdown extension every renderer here uses for tables.
TABLES_EXTENSION = "tables"

#: The markdown extension that gives each heading an id: the slug of its
#: text, ``## STR and Damage`` becoming ``id="str-and-damage"``, which is the
#: form the rules pages' section links are written in (issue #294).
HEADING_ID_EXTENSION = "toc"
#: What joins the words of a heading's id.
HEADING_ID_SEPARATOR = "-"
#: Only the ids are wanted: an empty marker stops the extension replacing a
#: ``[TOC]`` paragraph with a table of contents. The slug function and its
#: separator are named, not left to the extension's defaults, so
#: :func:`heading_id` is the same function by construction.
HEADING_ID_EXTENSION_CONFIG: dict[str, dict[str, Any]] = {
    HEADING_ID_EXTENSION: {
        "marker": "",
        "slugify": slugify,
        "separator": HEADING_ID_SEPARATOR,
    }
}


def heading_id(heading_text: str) -> str:
    """The id :func:`render_reference_markdown` gives a heading of this text.

    For a link built outside the page, such as the hook generator's link to
    its hook's section. The text is the heading's as it reads, with no
    inline markdown; a second heading with the same text on one page gets a
    numbered id, which this cannot know.
    """
    return slugify(heading_text, HEADING_ID_SEPARATOR)


def _heading_id_renderer() -> markdown.Markdown:
    """A markdown renderer with tables and the reference pages' heading ids."""
    return markdown.Markdown(
        extensions=[TABLES_EXTENSION, HEADING_ID_EXTENSION],
        extension_configs=HEADING_ID_EXTENSION_CONFIG,
    )


def heading_ids_in_order(markdown_text: str) -> list[str]:
    """The id :func:`render_reference_markdown` gives each heading, in order.

    Numbered ids for repeated headings included, which :func:`heading_id`
    cannot know. For placing an anchor at a heading a link names, outside the
    page (the generated guides, issue #314).

    Args:
        markdown_text: A page's markdown.

    Returns:
        One id per heading, top to bottom.
    """
    renderer = _heading_id_renderer()
    renderer.convert(markdown_text)
    ids: list[str] = []
    pending = list(getattr(renderer, "toc_tokens"))
    while pending:
        token = pending.pop(0)
        ids.append(token["id"])
        pending[:0] = token["children"]
    return ids


def markdown_with_heading_ids(markdown_text: str) -> str:
    """Render markdown to HTML with heading ids, before any sanitizing.

    The markdown step of :func:`render_reference_markdown`, for reading the
    anchors of a canon document no page serves (tarmar-canon#9); its output
    keeps whatever raw HTML the markdown holds, so it is never served.
    """
    return _heading_id_renderer().convert(markdown_text)


def render_reference_markdown(markdown_text: str) -> str:
    """Render markdown to HTML sanitized against the reference allowlists.

    Each heading gets an id, the slug of its text, so a link to
    ``page#section`` opens at that section.
    """
    return bleach.clean(
        markdown_with_heading_ids(markdown_text),
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        protocols=ALLOWED_PROTOCOLS,
    )


#: What model-written markdown may carry (issue #177): the reference
#: allowlist less images, and a link only to this site.
MODEL_ALLOWED_TAGS = [tag for tag in ALLOWED_TAGS if tag != "img"]


#: What a browser drops from an href before resolving it, so a check has to
#: drop it first: ``/<TAB>/evil.example`` is ``//evil.example`` to the browser.
_HREF_IGNORED_CHARACTERS = str.maketrans("", "", "\t\n\r")


def _link_stays_on_this_site(tag: str, name: str, value: str) -> bool:
    """bleach's attribute filter for a model-written ``<a>``: ``title``
    always, ``href`` only when it is a path on this site.

    Read as a browser reads it: tabs and newlines dropped, then a backslash
    anywhere refused (browsers turn ``/\\evil.example`` into a host), then one
    leading slash and never two.
    """
    if name == "title":
        return True
    if name != "href":
        return False
    href = value.translate(_HREF_IGNORED_CHARACTERS).strip()
    if "\\" in href:
        return False
    return href.startswith("/") and not href.startswith("//")


MODEL_ALLOWED_ATTRIBUTES: dict[str, Any] = {
    # Nor a heading's id: model-written markdown is rendered without them,
    # and an id it wrote itself could shadow a name the page's script reads.
    **{
        tag: attributes
        for tag, attributes in ALLOWED_ATTRIBUTES.items()
        if tag != "img" and tag not in HEADING_TAGS
    },
    "a": _link_stays_on_this_site,
}


#: The elements the chat page's sanitizer lets through -- the ALLOWED_TAGS of
#: MARKDOWN_SANITIZE_CONFIG in ``static/js/chat.js`` (DOMPurify), spelled once
#: on this side and held equal to that list by ``gm/test_prompt_injection.py``.
#: Text reaches the screen only inside these; anything else is dropped whole,
#: contents included, so the reader of a proposal fails closed: an element
#: nobody thought of hides its text here as it does there.
CHAT_ALLOWED_TAGS: frozenset[str] = frozenset(
    {
        "p",
        "br",
        "hr",
        "strong",
        "em",
        "b",
        "i",
        "u",
        "s",
        "del",
        "code",
        "pre",
        "blockquote",
        "ul",
        "ol",
        "li",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "a",
        "table",
        "thead",
        "tbody",
        "tr",
        "th",
        "td",
        "span",
        "input",
    }
)

#: HTML's void elements: a ``<br/>`` is complete, while a self-closing
#: ``<script/>`` is, to a browser, an open script that swallows the rest.
VOID_ELEMENTS: frozenset[str] = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "source",
        "track",
        "wbr",
    }
)


class _VisibleTextParser(HTMLParser):
    """Collect the text a reader of the chat would see of an HTML fragment.

    Text counts only while every open element above it is in
    :data:`CHAT_ALLOWED_TAGS`; an element outside the list hides its whole
    subtree, and one left unclosed hides everything after it, as a browser's
    ``<script>`` or ``<plaintext>`` does. A self-closing tag that is not a
    void element opens, as in a browser. Tag names arrive lowercased;
    comments and attributes carry no text; entities are decoded by the parser
    (``convert_charrefs``), so the result is the characters on screen.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._open: list[str] = []
        self._hidden_depth = 0

    def _visible(self) -> bool:
        return self._hidden_depth == 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in VOID_ELEMENTS:
            self.parts.append(" ")
            return
        self._open.append(tag)
        if tag not in CHAT_ALLOWED_TAGS:
            self._hidden_depth += 1
        self.parts.append(" ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # ``<br/>`` is complete; ``<script/>`` opens and eats what follows.
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag not in self._open:
            return
        while self._open:
            closed = self._open.pop()
            if closed not in CHAT_ALLOWED_TAGS:
                self._hidden_depth -= 1
            if closed == tag:
                break
        self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self._visible():
            self.parts.append(data)


def visible_text_of_markdown(markdown_text: str) -> str:
    """What a reader sees of ``markdown_text``, and nothing they do not (#177).

    The one statement of what a reply "says": the markdown rendered as the
    page renders it, then read as the chat shows it: only text inside the
    elements the chat's sanitizer allows (:data:`CHAT_ALLOWED_TAGS`) counts,
    so a link's title, a reference definition, an HTML comment, and everything
    inside any other element -- a ``<script>``, an ``<svg>``, an ``<iframe>``,
    a made-up tag -- text a Game Master confirming a proposal never saw, are
    not in it. ``TurnPolicy.addresses`` reads a proposal
    through this when a bare affirmative answers it.

    Args:
        markdown_text: The reply as the model wrote it.

    Returns:
        The visible text, whitespace collapsed.
    """
    parser = _VisibleTextParser()
    parser.feed(markdown.markdown(markdown_text, extensions=[TABLES_EXTENSION]))
    parser.close()
    return " ".join("".join(parser.parts).split())


def render_model_markdown(markdown_text: str) -> str:
    """Render markdown a model wrote, keeping its images and links off other hosts.

    A model's reply can be steered by text a player wrote into a record
    (issue #177), and an image or a link in it is fetched or followed by the
    reader's browser from wherever its author pointed it: the image reports
    the reader's address to that server as it loads, the link carries the
    reader there. So no image at all, and a link only to a path on this site;
    the text of a dropped link stays. The page's Content-Security-Policy
    (``img-src 'self'``, issue #178) is the second wall behind this one.

    Args:
        markdown_text: The model's markdown, as it wrote it.

    Returns:
        Sanitized HTML.
    """
    # strip=True takes a disallowed tag out rather than showing it escaped,
    # so an image's address is not even printed as text.
    return bleach.clean(
        markdown.markdown(markdown_text, extensions=[TABLES_EXTENSION]),
        tags=MODEL_ALLOWED_TAGS,
        attributes=MODEL_ALLOWED_ATTRIBUTES,
        protocols=ALLOWED_PROTOCOLS,
        strip=True,
    )
