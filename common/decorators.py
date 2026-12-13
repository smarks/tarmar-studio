"""The decorators every app's views share.

Both are this project's own: :func:`internal_errors_logged` (issues #113,
#139) and :func:`rate_limit` (issue #320).

``rate_limit`` used to be ``origami_common.decorators.rate_limit``,
re-exported. That one counts in the cache, and on this site's cache, a
``DatabaseCache``, its counting did not hold. The version pinned until
#320 rewrote the count with ``cache.set(key, count + 1, window)`` on every
request, so the window rolled: steady use below the limit was refused once
its total passed the limit, until a whole window went by with no request.
origami-common 0.2.1 seeded the count with ``cache.add`` and bumped it with
``cache.incr``, which keeps the expiry only on backends with an ``incr`` of
their own. ``DatabaseCache`` inherits the base ``incr``, a read followed by a
``set`` with the cache's default timeout, so every request moved the expiry
five minutes out: a client refused after a burst stayed refused for five
minutes while ``Retry-After`` said one. 0.2.2 numbers its windows from the
clock and keys each on its own (origami-common #3), which holds on any
backend, and origami-auth's views count that way. Its count on
``DatabaseCache`` is still a read and a write, so two requests read at once
count as one (origami-common #1). This decorator counts in
:class:`common.models.RateLimitCounter` through :func:`common.rate_limit.charge`
instead, as the gate, the sign-in, the password reset and the guest battles
do: a fixed window opened by its first request, and one atomic ``UPDATE`` per
request on any backend.
"""

import functools
import logging
from collections.abc import Callable

from django.core.exceptions import BadRequest, PermissionDenied, SuspiciousOperation
from django.http import Http404, HttpRequest, HttpResponseBase, JsonResponse
from django.http.multipartparser import MultiPartParserError

from common.helpers import _json_error, client_ip, wants_json
from common.rate_limit import charge, seconds_until_window_closes
from common.refusal_words import refusal_words

__all__ = [
    "DJANGO_ANSWERED_EXCEPTIONS",
    "internal_errors_logged",
    "rate_limit",
    "rate_limit_key",
    "signed_in_rate_limit_key",
]


def signed_in_rate_limit_key(key_prefix: str, user_pk: int) -> str:
    """The counter key :func:`rate_limit` counts a signed-in account under.

    The one spelling of it, for :func:`rate_limit` itself and for a test or a
    browser spec that has to read or release an account's allowance (issue
    #174).

    Args:
        key_prefix: The bucket the view was decorated with.
        user_pk: The signed-in account's primary key.

    Returns:
        The key of the account's :class:`common.models.RateLimitCounter`.
    """
    return f"rate_limit:{key_prefix}:user_{user_pk}"


def rate_limit_key(key_prefix: str, request: HttpRequest) -> str:
    """The counter key ``request`` is counted under for ``key_prefix``.

    A signed-in account is counted as itself wherever it connects from; a
    visitor who is not signed in is counted by address, as
    :func:`common.helpers.client_ip` decides it.

    Args:
        key_prefix: The bucket the view was decorated with.
        request: The request being counted.

    Returns:
        The key of its :class:`common.models.RateLimitCounter`.
    """
    user_pk = request.user.pk if request.user.is_authenticated else None
    if user_pk is not None:
        return signed_in_rate_limit_key(key_prefix, user_pk)
    return f"rate_limit:{key_prefix}:ip_{client_ip(request)}"


def rate_limit(
    key_prefix: str, max_requests: int = 30, window_seconds: int = 60
) -> Callable[[Callable[..., HttpResponseBase]], Callable[..., HttpResponseBase]]:
    """Allow ``max_requests`` per fixed window, then answer 429 (issue #320).

    The window opens with the first request counted and closes
    ``window_seconds`` later, however steadily requests keep coming. Every
    request is charged before the view runs, in one atomic update, so two
    arriving together are both counted. A request past the allowance is
    answered as JSON, ``{"error": ..., "retry_after": seconds}``, with a
    ``Retry-After`` header; both give the seconds left until the window
    closes, so a client that waits that long is served.

    Args:
        key_prefix: The bucket, one per endpoint; see :func:`rate_limit_key`.
        max_requests: The allowance per window.
        window_seconds: The window's length.

    Returns:
        The decorator.
    """

    def decorate(
        view: Callable[..., HttpResponseBase],
    ) -> Callable[..., HttpResponseBase]:
        @functools.wraps(view)
        def limited(request: HttpRequest, *args, **kwargs) -> HttpResponseBase:
            key = rate_limit_key(key_prefix, request)
            if charge(key, window_seconds) <= max_requests:
                return view(request, *args, **kwargs)
            retry_after = seconds_until_window_closes(key)
            response = JsonResponse(
                {
                    "error": refusal_words().decorators.rate_limited,
                    "retry_after": retry_after,
                },
                status=429,
            )
            response["Retry-After"] = str(retry_after)
            return response

        return limited

    return decorate


#: The exceptions Django answers itself, each with a 4xx of its own
#: (``django.core.handlers.exception.response_for_exception``): a page that
#: is not there, a permission refused, a request it cannot read. None is the
#: server failing, so :func:`internal_errors_logged` lets them through.
DJANGO_ANSWERED_EXCEPTIONS = (
    Http404,
    PermissionDenied,
    MultiPartParserError,
    BadRequest,
    SuspiciousOperation,
)


def internal_errors_logged(
    *, json_only: bool = False
) -> Callable[[Callable[..., HttpResponseBase]], Callable[..., HttpResponseBase]]:
    """Keep an internal failure's text off the page (issues #13, #39, #113, #139).

    A view answers the refusals it knows -- a rule, a malformed request -- in
    their own words. Anything else it raises -- a ``ValueError`` from an
    internal check, a ``RuntimeError``, ``KeyError`` or ``TypeError`` from a
    service -- is the server failing, and its text is not the player's to
    read. A script caller gets ``refusal_words().decorators.request_failed``
    as JSON with status 500, the error logged with its traceback under the
    view's own module's logger, so the page's script always has an answer it
    can parse. A form post gets the error raised on, so Django logs it once
    with its traceback and renders the site's own error page. What Django
    answers itself (:data:`DJANGO_ANSWERED_EXCEPTIONS`, a 404 above all) goes
    on to Django either way.

    Args:
        json_only: The endpoint answers only JSON, so its error is JSON even
            for a post with no JSON body (a bodyless ``postWithCsrf``).

    Returns:
        The decorator.
    """

    def decorate(
        view: Callable[..., HttpResponseBase],
    ) -> Callable[..., HttpResponseBase]:
        logger = logging.getLogger(view.__module__)

        @functools.wraps(view)
        def guarded(request: HttpRequest, *args, **kwargs) -> HttpResponseBase:
            try:
                return view(request, *args, **kwargs)
            except DJANGO_ANSWERED_EXCEPTIONS:
                raise
            except Exception:  # noqa: BLE001 — logged with its traceback, never shown
                if not (json_only or wants_json(request)):
                    raise
                logger.exception("Endpoint %s failed", request.path)
                return _json_error(
                    refusal_words().decorators.request_failed, status=500
                )

        return guarded

    return decorate
