"""Fixed-window rate-limit counters, atomic at the SQL level (issue #161).

Both of tarmar-studio's own rate limiters -- the passphrase gate
(``common.middleware.GateRateLimitMiddleware``) and the login throttle
(``accounts.views.LoginView``) -- used to keep their counters in
``CACHES["default"]`` (``DatabaseCache``). That backend inherits
``BaseCache.incr()``, which is get-then-set in Python: not atomic, so a
concurrent burst of requests can lose increments and undercount an attacker.
``origami_common.decorators.rate_limit`` had the same shape; the views'
``common.decorators.rate_limit`` counts here too since issue #320.

This module replaces the cache-based counter with ``common.models.
RateLimitCounter`` and does every increment/decrement through a single
``UPDATE ... SET count = count +/- 1`` (an ``F()`` expression), which the
database executes as one indivisible statement -- there's no read of the
current Python value for a second caller to race against.

The window is fixed, not rolling: ``expires_at`` is set once, when a window
opens (the first charge against a key, or the first charge after the
previous window elapsed), and every charge inside that window updates
``count`` alone. ``cache.set(key, value, window_seconds)`` -- the old
gate-limiter pattern -- pushes the expiry forward on every single call, so
a failure at t=290 relights the clock all the way out to t=590 instead of
the window closing at t=300. ``origami_common`` moved its decorator off
that pattern (#311) onto ``cache.add`` and ``cache.incr``, which still rolled
on ``DatabaseCache``, whose ``incr`` writes the count back with the cache's
default timeout, until 0.2.2 gave each window a key of its own (issue #320,
origami-common #3).
"""

from __future__ import annotations

import math
from datetime import timedelta

from django.db import transaction
from django.db.models import F
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.template.loader import render_to_string
from django.utils import timezone

from common.models import RateLimitCounter

# The guessing budget both of this project's own limiters allow. They guard
# the same kind of thing -- a secret an attacker can only find by trying
# spellings of it (the gate passphrase, a user's password) -- so they have
# always allowed the same ten tries in the same five minutes, and were fixed
# together when that window turned out to be rolling (issue #161). Declared
# here so the pair cannot drift apart by accident; either class may still set
# its own value deliberately by overriding the attribute.
GUESS_MAX_ATTEMPTS = 10
GUESS_WINDOW_SECONDS = 300

#: The header a 429 names its wait in, in whole seconds (RFC 9110 §10.2.3).
RETRY_AFTER_HEADER = "Retry-After"


def seconds_to_wait(key: str) -> int:
    """The wait a 429 refusing on ``key`` states: what is left of its window.

    Not the window's whole length: a client refused 290 s into a 300 s window
    is told 10, the time after which it is served (issue #322). Never less
    than one second, so a window that closed between the caller's count and
    this read still gives a wait a client can act on, and the page's minutes,
    rounded up from it, never read zero.

    Args:
        key: The counter the request was refused on.

    Returns:
        Whole seconds until the window closes, rounded up, and at least 1.
    """
    return max(1, seconds_until_window_closes(key))


def too_many_requests_json(message: str, wait_seconds: int) -> JsonResponse:
    """The 429 a JSON endpoint answers with, its wait in body and header.

    ``{"error": message, "retry_after": wait_seconds}`` with a
    ``Retry-After`` header saying the same, so a page can show the sentence
    and a client can wait exactly as long as it has to. The views' limiter
    (``common.decorators.rate_limit``) and the guest-battle limits
    (``battle.limits``) both answer through this.

    Args:
        message: The refusal the page shows.
        wait_seconds: Whole seconds until the request would be served.

    Returns:
        The 429.
    """
    response = JsonResponse({"error": message, "retry_after": wait_seconds}, status=429)
    response[RETRY_AFTER_HEADER] = str(wait_seconds)
    return response


def too_many_attempts(
    message: str,
    *,
    counter_key: str,
    headline: str,
    request: HttpRequest | None = None,
    hint: str = "",
    help_line: str = "",
) -> HttpResponse:
    """The 429 a spent guessing budget answers with.

    ``Retry-After`` carries the seconds left in the refusing window, so a
    client is told when the budget reopens rather than left to guess. It
    used to carry the window's whole length, however much of it had passed
    (issue #322).

    The body used to be that sentence and nothing else -- a bare
    ``HttpResponse``, so the browser drew it in Times New Roman on white with
    no header, no footer, no styling and no link anywhere (issue #697). A
    visitor who mistyped a password a few times was dropped out of the site:
    Back returned to a form that would refuse again, and nothing named the
    wait or pointed at the arena, which needs no account at all. It renders
    through ``templates/429.html`` now, the way the 403 page does, and the
    wait is stated in minutes.

    Args:
        message: What to say in the body.
        counter_key: The counter the request was refused on. What is left of
            its window is sent as ``Retry-After`` (:func:`seconds_to_wait`)
            and shown to the reader rounded up to whole minutes.
        headline: The line above the message, so the gate and the sign-in can
            each say what has stopped answering. Every caller's is wording
            from its own configuration table (``config/common-refusals.toml``
            for the gate and the sign-ins), so there is no default here.
        request: The request being refused, when there is one. Only a context
            for the template; the response is the same without it.
        hint: A line of help shown under the message, or empty for none. The
            gate passes one of ``settings.GATE_HINTS`` (issue #55): a visitor who
            spent ``GUESS_MAX_ATTEMPTS`` guesses on the riddle has not
            understood it, and the page that turns them away is the last
            chance to say so. The login limiter passes nothing; there is no
            hint to give about a password.
        help_line: A second line under the hint, as HTML or text, or empty for
            none. The pictured door passes the line naming where a shut-out
            visitor may write (``common.gate.gate_help_line``, issue #312);
            nobody else passes one.

    Returns:
        A 429 carrying the rendered page and a ``Retry-After`` header.
    """
    wait_seconds = seconds_to_wait(counter_key)
    wait_minutes = math.ceil(wait_seconds / 60)
    body = render_to_string(
        "429.html",
        {
            "message": message,
            "headline": headline,
            "wait_minutes": wait_minutes,
            "hint": hint,
            "help_line": help_line,
        },
        request=request,
    )
    response = HttpResponse(body, status=429)
    response[RETRY_AFTER_HEADER] = str(wait_seconds)
    return response


def current_count(key: str) -> int:
    """The live count for ``key``, or 0 if there is no open window.

    Read-only -- callers use this for the "already at the limit?" check
    that has to happen before deciding whether to charge anything.
    """
    now = timezone.now()
    counter = RateLimitCounter.objects.filter(key=key, expires_at__gt=now).first()
    return counter.count if counter is not None else 0


def seconds_until_window_closes(key: str) -> int:
    """Whole seconds until ``key``'s open window closes, or 0 with none open.

    Rounded up, so a client told to wait this long finds the window closed:
    what a ``Retry-After`` header has to say to be true.
    """
    now = timezone.now()
    counter = RateLimitCounter.objects.filter(key=key, expires_at__gt=now).first()
    if counter is None:
        return 0
    return math.ceil((counter.expires_at - now).total_seconds())


def charge(key: str, window_seconds: int) -> int:
    """Atomically add one to the fixed-window counter for ``key``.

    Returns the new count. If ``key`` has no open window (never charged, or
    its previous window has elapsed), this call opens a fresh one at count 1
    with a new ``window_seconds`` expiry; otherwise it adds one to the
    existing count and leaves the expiry alone.

    Two callers racing to open the very same window both have to be counted
    -- neither may silently clobber the other's charge. ``get_or_create()``
    is what makes that safe: it tries ``create()`` and, if a concurrent
    caller's row wins the race, catches the resulting ``IntegrityError`` and
    retries as a plain ``get()`` -- so exactly one row is ever created no
    matter how many callers arrive at once, and every caller that lost that
    race still holds a real row to increment via ``F()`` below, rather than
    a set of unconditional field values that would stomp back over it.
    ``select_for_update()`` additionally serializes the "is my row's window
    already closed?" check against any other writer, on backends that
    support row locks (a no-op on SQLite, the test database -- see
    characters/tests/test_locking.py for the project's existing note on
    that gap).
    """
    now = timezone.now()
    with transaction.atomic():
        counter, created = RateLimitCounter.objects.select_for_update().get_or_create(
            key=key,
            defaults={
                "count": 1,
                "expires_at": now + timedelta(seconds=window_seconds),
            },
        )
        if created:
            # Opportunistic cull, piggybacked on the one path that's already
            # paying for a write: unlike DatabaseCache (MAX_ENTRIES=20000,
            # culls itself), this table has no size cap of its own, so a
            # distributed guessing run leaving one expired row per attacker
            # IP would otherwise grow it forever. expires_at is indexed, so
            # this is a plain indexed range delete, not a table scan.
            RateLimitCounter.objects.filter(expires_at__lte=now).delete()
            return 1

        if counter.expires_at <= now:
            # The window we found is closed. Replace it with a fresh one
            # rather than adding to a count that belongs to a guessing run
            # that's already over.
            counter.count = 1
            counter.expires_at = now + timedelta(seconds=window_seconds)
            counter.save(update_fields=["count", "expires_at"])
            return 1

        RateLimitCounter.objects.filter(pk=key).update(count=F("count") + 1)
        return RateLimitCounter.objects.get(pk=key).count


def release(key: str) -> int:
    """Refund one charge against ``key`` (undo a ``charge()``).

    Used by the login limiter, which charges *before* checking the
    password and refunds the charge when the login turns out to be genuine
    -- a real login is not a guess, so it should not count toward the
    brute-force limit. Returns the count remaining; deletes the row and
    returns 0 once nothing is left charged in the window, so a clean login
    leaves no trace of one at all. Never extends or otherwise touches
    ``expires_at`` -- a refund must not affect the window's fixed close.

    A no-op (returns 0) if the window has already elapsed or the count is
    already 0 -- refunding into an expired or empty window has nothing to
    refund.
    """
    now = timezone.now()
    with transaction.atomic():
        updated = RateLimitCounter.objects.filter(
            key=key, expires_at__gt=now, count__gt=0
        ).update(count=F("count") - 1)
        if not updated:
            return 0
        remaining = RateLimitCounter.objects.get(pk=key).count
        if remaining <= 0:
            RateLimitCounter.objects.filter(pk=key).delete()
            return 0
        return remaining
