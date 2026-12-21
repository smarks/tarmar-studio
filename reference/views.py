import logging
import re

from django.http import FileResponse, Http404, HttpRequest
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_safe
from django.views.generic import TemplateView

from accounts.wording import InvitationWords, pages_words
from common.breadcrumbs import BreadcrumbMixin, step, trail
from common.mixins import ActivePageMixin
from reference.books import book_file, books_for
from reference.paths import PathOutsideRoot, file_inside, page_markdown_file
from reference.rendering import render_reference_markdown
from reference.tables import annotate_tables
from reference.wording import pages_words as reference_pages_words
from ruins.table_rolls import table_page_slug_for_reference_path

logger = logging.getLogger(__name__)


class ReferenceView(BreadcrumbMixin, ActivePageMixin, TemplateView):
    template_name = "reference/reference.html"
    active_page = "reference"

    def get_context_data(self, **kwargs):
        context = self._page_context(super().get_context_data(**kwargs))
        # The trail names the page being read (issue #339, item 28). It is set
        # here, once the page is known: BreadcrumbMixin builds its trail before
        # this view has looked the page up, so it could only ever say
        # "Reference".
        context["breadcrumb"] = self._page_breadcrumb(context)
        return context

    def _page_breadcrumb(self, context):
        """Reference alone on the overview; Reference › the page everywhere else."""
        if self.kwargs.get("path") is None:
            return trail(step("Reference"))
        return trail(
            step("Reference", reverse("reference:index")),
            step(context["current_title"]),
        )

    def _page_context(self, context):
        """The page's navigation, title and rendered content, added to ``context``."""

        # Import navigation config
        from .nav import (
            OVERVIEW_PAGE,
            REFERENCE_NAV,
            is_dm_only_path,
            process_nav_items,
            sees_dm_material,
        )

        # Get the path from URL
        path = self.kwargs.get("path", OVERVIEW_PAGE)

        # No invitation to play unless a page is served, at the end.
        context["invitation"] = None

        # Filter nav for DM-only sections
        is_dm = sees_dm_material(self.request.user)

        # Process nav items once - get both filtered nav and title lookup
        nav_items, title_map = process_nav_items(REFERENCE_NAV, is_dm)
        context["nav"] = nav_items

        # Check if trying to access DM-only content without permission. Gated by
        # the dm-rules/ path convention OR an explicit dm_only nav flag (so a
        # sensitive page placed outside dm-rules/ is still protected, not just
        # hidden from the sidebar).
        if is_dm_only_path(path) and not is_dm:
            context["content"] = (
                "<p>You do not have permission to view this content.</p>"
            )
            context["current_title"] = "Access Denied"
            context["current_path"] = path
            return context

        # Read and render markdown file. The dm-rules/ prefix maps to the canon
        # directory, which may live outside CONTENT_DIR (issue #917).
        # Path traversal protection: page_markdown_file refuses any ".."
        # segment, and file_inside refuses a file whose real path (symlinks
        # followed) leaves the root its prefix mapped to (the canon or the
        # content directory). The URL path is the reader's to set, so it is
        # held to that directory before anything reads the filesystem.
        try:
            unresolved_file, content_root = page_markdown_file(path)
            md_file = file_inside(content_root, unresolved_file)
        except ValueError:
            logger.warning("Rejected reference path-traversal attempt: path=%r", path)
            context["content"] = "<p>Content not found.</p>"
            context["current_title"] = "Not Found"
            context["current_path"] = path
            return context

        # Default-deny: only serve pages explicitly published in REFERENCE_NAV
        # (title_map holds every nav path visible to this user). A markdown file
        # that exists under content/ but isn't in the nav — e.g. an unreferenced
        # draft — must not be readable by guessing its slug.
        if path not in title_map:
            context["content"] = "<p>Content not found.</p>"
            context["current_title"] = "Not Found"
            context["current_path"] = path
            return context

        page_served = False
        if md_file.exists():
            try:
                cleaned = render_reference_markdown(md_file.read_text())
                # Tag tables with their column count and each cell with its
                # column name, so the stylesheet can restack a too-wide table
                # into labelled blocks rather than hiding columns behind a
                # scrollbar. Applied after sanitization since these attributes
                # are ours, not user content.
                context["content"] = annotate_tables(cleaned)
                page_served = True
            except Exception:
                logger.exception("Error rendering reference content: %s", path)
                context["content"] = "<p>Error rendering content.</p>"
        else:
            context["content"] = "<p>Content not found.</p>"

        context["current_title"] = title_map.get(path, "Reference")
        context["current_path"] = path
        context["table_roller_url"] = (
            _table_roller_url(path) if md_file.exists() else None
        )
        context["invitation"] = self._invitation(page_served)
        if page_served and path == OVERVIEW_PAGE:
            context.update(self._books_context())

        return context

    def _books_context(self) -> dict[str, object]:
        """The books the overview offers this reader, and the words around them.

        The overview alone lists the canon's books (issue #425), each as a
        link to :func:`book_download`. A reader offered none gets no block at
        all, so neither ``books`` nor its words reach the template.

        Returns:
            ``books`` and ``books_words``, or nothing when there are no books.
        """
        books = books_for(self.request.user)
        if not books:
            return {}
        return {"books": books, "books_words": reference_pages_words().books}

    def _invitation(self, page_served: bool) -> InvitationWords | None:
        """The invitation to play that ends a page, for a visitor it is for.

        Spencer's flow (issue #312) sends the curious to the compendium, and
        a reader who decides to play needs the way in where the reading ends:
        the same invitation the home page extends, under every page the
        reference serves. A signed-in visitor has no use for it. A visitor
        refused a page, or told there is no such page, is not offered it
        either: under "You do not have permission to view this content" it
        would read as the way to get that permission, which it is not.

        Args:
            page_served: The page was found and its content rendered.

        Returns:
            The invitation's words (``[invitation]`` in
            ``config/accounts-pages.toml``), or ``None`` for no invitation.
        """
        if not page_served or self.request.user.is_authenticated:
            return None
        return pages_words().invitation


def _table_roller_url(path: str) -> str | None:
    """The table roller for a GM-tools page, when it has one (issue #809).

    Only reached for a page the reader may see, and every page with a roller
    sits under dm-rules/, so the Roll control shows to Game Masters alone.
    """
    slug = table_page_slug_for_reference_path(path)
    if slug is None:
        return None
    return reverse("table_rolls:roll", args=[slug])


def _extract_snippet(content, query, context_chars=100):
    """Extract a snippet around the first match with context."""
    # Remove markdown formatting for cleaner snippets
    clean = re.sub(r"[#*_`\[\]]", "", content)
    clean = re.sub(r"\n+", " ", clean)
    clean = re.sub(r"\s+", " ", clean).strip()

    idx = clean.lower().find(query.lower())
    if idx == -1:
        # Query matched title but not content - show beginning
        return clean[:200] + "..." if len(clean) > 200 else clean

    start = max(0, idx - context_chars)
    end = min(len(clean), idx + len(query) + context_chars)

    snippet = clean[start:end]
    if start > 0:
        snippet = "..." + snippet
    if end < len(clean):
        snippet = snippet + "..."

    return snippet


def _search_content(query, is_dm):
    """Search all markdown files for query. Returns list of {path, title, snippet}.

    Reads from the in-memory index built at app startup (see
    `reference.search_index`) instead of walking the filesystem per request.
    DM-only filtering happens here so the index is shared across users.
    """
    from .nav import is_dm_only_path
    from .search_index import get_index, get_raw_content

    results = []
    query_lower = query.lower()
    for path_str, (title, normalized_content) in get_index().items():
        # Same DM-only gate as ReferenceView, so a sensitive page placed
        # outside dm-rules/ is hidden from players in search too, not just
        # protected on direct access (issue #166).
        if is_dm_only_path(path_str) and not is_dm:
            continue

        if query_lower not in title.lower() and query_lower not in normalized_content:
            continue

        raw = get_raw_content(path_str) or ""
        results.append(
            {
                "path": path_str,
                "title": title,
                "snippet": _extract_snippet(raw, query),
            }
        )

    # Path breaks ties between equal titles ("Runaway", "Magic"), so their
    # order is stated here rather than inherited from the filesystem walk.
    results.sort(key=lambda result: (result["title"].lower(), result["path"]))
    return results


def _search_breadcrumb():
    """Tarmar > Reference > Search — both render branches share it."""
    return trail(
        step("Reference", reverse("reference:index")),
        step("Search"),
    )


def search(request):
    """Search reference content."""
    from .nav import REFERENCE_NAV, process_nav_items, sees_dm_material

    query = request.GET.get("q", "").strip()

    # Filter nav for sidebar
    is_dm = sees_dm_material(request.user)
    nav_items, _ = process_nav_items(REFERENCE_NAV, is_dm)

    if not query or len(query) < 2:
        return render(
            request,
            "reference/search.html",
            {
                "results": [],
                "query": query,
                "nav": nav_items,
                "breadcrumb": _search_breadcrumb(),
                "message": "Enter at least 2 characters to search." if query else None,
            },
        )

    results = _search_content(query, is_dm)
    return render(
        request,
        "reference/search.html",
        {
            "results": results,
            "query": query,
            "nav": nav_items,
            "breadcrumb": _search_breadcrumb(),
        },
    )


@require_safe
@cache_control(private=True)
def book_download(request: HttpRequest, slug: str) -> FileResponse:
    """Serve one of the canon's books as a PDF, read in the browser (issue #425).

    A book the reader may not have is answered exactly as one that does not
    exist, so a Game-Master-only book's slug tells a player nothing. Every
    book is marked private, so no shared cache keeps a Game Master's copy to
    hand to someone else.

    Args:
        request: The GET or HEAD request.
        slug: The book's slug in the canon's manifest.

    Returns:
        The PDF, inline, named ``<slug>.pdf``.

    Raises:
        Http404: No book the reader may have has ``slug``, or its file has
            gone from the canon's ``books/`` since the manifest was loaded.
    """
    book = next((book for book in books_for(request.user) if book.slug == slug), None)
    if book is None:
        raise Http404
    try:
        pdf = book_file(book).open("rb")
    except (PathOutsideRoot, FileNotFoundError):
        logger.exception("Book %r cannot be served from the canon's books/", slug)
        raise Http404 from None
    return FileResponse(pdf, content_type="application/pdf", filename=f"{slug}.pdf")
