"""What bounds a guest's writes to the arena (issue #305).

Battle creation used to be DM-only, so it was bounded by the account list.
Opening the arena makes it an unauthenticated write, and an unauthenticated
write needs its own ceiling. Two of them, because they stop different
things:

- **A rate**, per client IP: how fast new battles may be started from one
  place. This is the one that stops a script. It is a fixed window on
  ``common.rate_limit`` — the same atomic counter the passphrase gate and
  the login throttle use, so there is one rate-limit mechanism in the
  project rather than three.
- **A live cap**, per guest session: how many unfinished battles one
  visitor may have going at once. This is the one that stops the slow
  accumulation a rate limit permits, and it is what the issue asks for by
  name. It counts only *unfinished* battles from the last
  ``GUEST_LIVE_WINDOW_HOURS``, so it drains on its own: a guest who
  abandons three battles is not shut out of the arena forever, and one who
  finishes their battles is never blocked at all.

Both are asked as one question — :func:`guest_creation_blocker` — which
returns the sentence to show the visitor and how long until the limit lets
them through, or ``None``. The battle list renders the disabled button from
that same sentence and the create endpoint refuses on it, so what the page
says and what the server does cannot drift. The refusal's ``Retry-After`` is
the wait (issue #322): what is left of the rate's window, or the time until
the oldest battle counted against the cap leaves the live window.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.utils import timezone

from common.helpers import client_ip
from common.rate_limit import charge, current_count, seconds_to_wait

from .models import Battle, BattleDraft

#: How many battles one IP may start per window, and how long the window is.
GUEST_BATTLES_PER_WINDOW = 5
GUEST_BATTLE_WINDOW_SECONDS = 60 * 60

#: How many unfinished battles one guest session may hold, and how far back
#: "unfinished" is counted.
GUEST_LIVE_BATTLE_CAP = 3
GUEST_LIVE_WINDOW_HOURS = 24

#: The statuses that still count as a battle in progress.
LIVE_STATUSES = (
    Battle.STATUS_LOBBY,
    Battle.STATUS_SETUP,
    Battle.STATUS_PAUSED,
    Battle.STATUS_AWAITING,
)


#: The start of every guest-battle rate key; the client IP follows it. The
#: e2e suite resets its own worker's key between guest tests (issue #882).
GUEST_RATE_KEY_PREFIX = "rate_limit:guest-battle:"


def _rate_key(request) -> str:
    return f"{GUEST_RATE_KEY_PREFIX}{client_ip(request)}"


@dataclass(frozen=True)
class CreationBlock:
    """Why a guest may not open a battle now, and how long until they may."""

    #: The sentence the list page shows and the create endpoint refuses with.
    sentence: str
    #: Whole seconds until the limit lets the guest through, at least 1: the
    #: refusal's ``Retry-After``.
    wait_seconds: int


def _live_window_start(now: datetime) -> datetime:
    """The live window's open end: a battle counts if opened after it.

    After, not at: a battle opened exactly one window ago has left it, as a
    rate window closes at its ``expires_at`` (``common.rate_limit``), so the
    second a refusal names is the one the place is free (issue #322).
    """
    return now - timedelta(hours=GUEST_LIVE_WINDOW_HOURS)


def _live_battles_opened(guest_key: str, now: datetime) -> list[datetime]:
    """When each battle counted against this guest's live cap was opened.

    Args:
        guest_key: The guest session's key; empty for no guest session.
        now: The moment the count is taken at.

    Returns:
        The counted battles' and drafts' creation times, oldest first.
    """
    if not guest_key:
        return []
    since = _live_window_start(now)
    battles = Battle.objects.filter(
        guest_key=guest_key, status__in=LIVE_STATUSES, created_at__gt=since
    ).values_list("created_at", flat=True)
    drafts = BattleDraft.objects.filter(
        guest_key=guest_key, created_by__isnull=True, created_at__gt=since
    ).values_list("created_at", flat=True)
    return sorted([*battles, *drafts])


def _seconds_until_under_the_cap(opened: list[datetime], now: datetime) -> int:
    """How long until enough counted battles age out to free one place.

    Finishing a battle frees a place sooner; this is the wait with nothing
    done, which is what a client told to wait can count on.

    Args:
        opened: The counted battles' creation times, oldest first, at least
            :data:`GUEST_LIVE_BATTLE_CAP` of them.
        now: The moment the count was taken at.

    Returns:
        Whole seconds, rounded up and at least 1, until the count is one
        under the cap.
    """
    # Once this one leaves the window, GUEST_LIVE_BATTLE_CAP - 1 are left.
    last_to_leave = opened[len(opened) - GUEST_LIVE_BATTLE_CAP]
    leaves_at = last_to_leave + timedelta(hours=GUEST_LIVE_WINDOW_HOURS)
    return max(1, math.ceil((leaves_at - now).total_seconds()))


def guest_creation_blocker(request, guest_key: str) -> CreationBlock | None:
    """Why this guest may not open a new battle right now, or ``None``.

    Read-only — asking never charges anything. :func:`charge_guest_creation`
    is the write, and it happens once a battle actually opens. When both
    limits refuse, the one with the longer wait answers: the shorter would
    send the guest back to be refused by the other (issue #322).
    """
    blocks = [
        block
        for block in (_cap_block(guest_key), _rate_block(request))
        if block is not None
    ]
    return max(blocks, key=lambda block: block.wait_seconds, default=None)


def _cap_block(guest_key: str) -> CreationBlock | None:
    """The live cap's refusal, or ``None`` while the guest is under it."""
    now = timezone.now()
    opened = _live_battles_opened(guest_key, now)
    if len(opened) >= GUEST_LIVE_BATTLE_CAP:
        return CreationBlock(
            sentence=(
                f"You already have {GUEST_LIVE_BATTLE_CAP} battles going as a "
                "guest. Finish one — or sign in, and your battles are kept "
                "under your account instead of counted against this limit."
            ),
            wait_seconds=_seconds_until_under_the_cap(opened, now),
        )
    return None


def _rate_block(request) -> CreationBlock | None:
    """The rate's refusal, or ``None`` while this address is under it."""
    rate_key = _rate_key(request)
    if current_count(rate_key) >= GUEST_BATTLES_PER_WINDOW:
        return CreationBlock(
            sentence=(
                f"That is {GUEST_BATTLES_PER_WINDOW} new battles in an hour "
                "from this connection, which is as many as guests get. Try "
                "again later, or sign in."
            ),
            wait_seconds=seconds_to_wait(rate_key),
        )
    return None


def charge_guest_creation(request) -> None:
    """Count one guest battle against this IP's window."""
    charge(_rate_key(request), GUEST_BATTLE_WINDOW_SECONDS)
