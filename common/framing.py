"""Which of this site's pages may be framed, and by whom (issue #427).

Every page refuses to be framed: ``X-Frame-Options: DENY`` from Django's
``XFrameOptionsMiddleware``, restated as ``frame-ancestors 'none'`` in the
Content-Security-Policy (settings.py), and ``frame-src 'none'`` keeps every
page from framing anything. The adventure dashboard opens a member's sheet in
a panel, as a frame, and so two views loosen one directive each, for their own
answer only and only to this site's own origin:

- :func:`may_be_framed_by_own_pages` wraps a view whose page this site may
  frame: ``X-Frame-Options: SAMEORIGIN`` and ``frame-ancestors 'self'``.
- :func:`may_frame_own_pages` wraps a view whose page frames this site's own
  pages: ``frame-src 'self'``.

The policy is read from settings each time a wrapped view answers, so a test
that changes it (or the Report-Only switch, ``CSP_ENFORCED``) is obeyed, and
whichever header the site sends (enforced or Report-Only) is the one changed.
Nothing here changes who may open a page; that stays the view's own check.

Django 6's CSP modules are newer than the installed django-stubs, so their
imports carry the same ignore as settings.py's.
"""

from collections.abc import Callable

from django.conf import settings
from django.http import HttpResponseBase
from django.utils.csp import CSP  # type: ignore[reportMissingImports]
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.csp import (  # type: ignore[reportMissingImports]
    csp_override,
    csp_report_only_override,
)

#: The context name base.html reads: true on a page drawn to be framed, which
#: then leaves out the site's header, menu, breadcrumb and footer.
EMBEDDED_PAGE_CONTEXT = "embedded_page"
#: The directive that names who may frame a page.
FRAME_ANCESTORS = "frame-ancestors"
#: The directive that names what a page may frame.
FRAME_SOURCES = "frame-src"


def _with_own_origin[**Params, Response: HttpResponseBase](
    view: Callable[Params, Response], directive: str
) -> Callable[Params, Response]:
    """``view`` with ``directive`` set to this site's own origin in each policy
    the site sends, every other directive as settings has it.

    Args:
        view: The view to wrap.
        directive: The directive to set to ``'self'``.

    Returns:
        The wrapped view; ``view`` itself when the site sends no policy.
    """
    wrapped = view
    if settings.SECURE_CSP:
        wrapped = csp_override({**settings.SECURE_CSP, directive: [CSP.SELF]})(wrapped)
    if settings.SECURE_CSP_REPORT_ONLY:
        wrapped = csp_report_only_override(
            {**settings.SECURE_CSP_REPORT_ONLY, directive: [CSP.SELF]}
        )(wrapped)
    return wrapped


def may_be_framed_by_own_pages[**Params, Response: HttpResponseBase](
    view: Callable[Params, Response],
) -> Callable[Params, Response]:
    """Let this site's own pages, and no other, frame ``view``'s page.

    Args:
        view: The view whose answer may be framed.

    Returns:
        The wrapped view.
    """

    def framed(*args: Params.args, **kwargs: Params.kwargs) -> Response:
        return xframe_options_sameorigin(_with_own_origin(view, FRAME_ANCESTORS))(
            *args, **kwargs
        )

    return framed


def may_frame_own_pages[**Params, Response: HttpResponseBase](
    view: Callable[Params, Response],
) -> Callable[Params, Response]:
    """Let ``view``'s page frame this site's own pages, and no other's.

    Args:
        view: The view whose page holds the frame.

    Returns:
        The wrapped view.
    """

    def framing(*args: Params.args, **kwargs: Params.kwargs) -> Response:
        return _with_own_origin(view, FRAME_SOURCES)(*args, **kwargs)

    return framing
