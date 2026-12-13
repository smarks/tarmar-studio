"""Template tag: load autosave.js, and keep the page out of the browser's cache.

An autosave page shows what the server holds, field by field, and changes it
as the player edits (issue #289). A browser that steps back to such a page
without asking the server shows the page as it was first sent, from its HTTP
cache, with the values the player has since saved over. ``Cache-Control:
no-store`` makes it ask; :class:`common.middleware.AutosavePageNoStoreMiddleware`
sends it on every page this tag is used in.

The tag is the one way a template loads autosave.js, so a new autosave page
gets the header without anyone remembering it.
(``common/tests/test_autosave_pages.py`` holds every template to that.)
"""

from __future__ import annotations

from django import template
from django.core.exceptions import ImproperlyConfigured
from django.templatetags.static import static
from django.utils.html import format_html
from django.utils.safestring import SafeString

register = template.Library()

#: The script the tag loads, as ``{% static %}`` names it.
AUTOSAVE_SCRIPT = "js/autosave.js"
#: The request attribute the tag sets for the middleware to read.
AUTOSAVE_PAGE_ATTRIBUTE = "shows_autosave_fields"


@register.simple_tag(takes_context=True)
def autosave_script(context: template.Context) -> SafeString:
    """The ``<script>`` tag for autosave.js; marks the request as an autosave page.

    Args:
        context: The template context; its ``request`` is marked so the
            response goes out with ``no-store``.

    Returns:
        ``<script src="…/js/autosave.js"></script>``.

    Raises:
        ImproperlyConfigured: The context has no request. The page would go
            out without ``no-store``, and a browser stepping back to it would
            show values the player has since saved over; so it is not
            rendered at all.
    """
    request = context.get("request")
    if request is None:
        raise ImproperlyConfigured(
            "{% autosave_script %} needs the request in the template context, "
            "to mark the page no-store; render the page with its request."
        )
    setattr(request, AUTOSAVE_PAGE_ATTRIBUTE, True)
    return format_html('<script src="{}"></script>', static(AUTOSAVE_SCRIPT))
