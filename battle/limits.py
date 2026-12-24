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
  name. It counts only *unfinished*, undeleted battles from the last
  ``GUEST_LIVE_WINDOW_HOURS``, so it drains on its own: a guest who
  abandons three battles is not shut out of the arena forever, one who
  finishes their battles is never blocked at all, and one who deletes a
  battle has its place back at once (issue #396). Restoring a deleted
  battle that would count again is refused while the guest is at the cap
  (:func:`guest_restore_blocker`), so delete-and-restore is no way round it.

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

from django.db.models import QuerySet
from django.utils import timezone

from common.helpers import client_ip
from common.rate_limit import charge, current_count, seconds_to_wait

from .models import Battle, BattleDraft
from .refusal_words import refusal_words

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


def _battles_the_cap_would_count(guest_key: str, now: datetime) -> QuerySet[Battle]:
    """This guest's battles that count against the cap if they are undeleted.

    The one statement of which battles the cap counts, deleted or not: the
    count and the ``Retry-After`` read it with deleted battles left out, and
    a restore asks whether the battle being put back is among them.

    Args:
        guest_key: The guest session's key, not empty.
        now: The moment the count is taken at.

    Returns:
        The battles, deleted ones included.
    """
    return Battle.objects.filter(
        guest_key=guest_key,
        status__in=LIVE_STATUSES,
        created_at__gt=_live_window_start(now),
    )


def _live_battles_opened(guest_key: str, now: datetime) -> list[datetime]:
    """When each battle counted against this guest's live cap was opened.

    A deleted battle is not counted (issue #396): it is off every list, so a
    count that held it said "3 battles going" over a list showing fewer.

    Args:
        guest_key: The guest session's key; empty for no guest session.
        now: The moment the count is taken at.

    Returns:
        The counted battles' and drafts' creation times, oldest first.
    """
    if not guest_key:
        return []
    since = _live_window_start(now)
    battles = (
        _battles_the_cap_would_count(guest_key, now)
        .filter(is_deleted=False)
        .values_list("created_at", flat=True)
    )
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


@dataclass(frozen=True)
class RestoreBlock:
    """Which deleted battles a guest may not put back now, and why."""

    #: The cap's refusal: its sentence and its wait.
    refusal: CreationBlock
    #: The deleted battles the cap would count once restored.
    battle_ids: frozenset[int]

    def refuses(self, battle: Battle) -> bool:
        """Whether restoring ``battle`` is refused."""
        return battle.pk in self.battle_ids


def guest_restore_blocker(guest_key: str) -> RestoreBlock | None:
    """The deleted battles this guest may not restore right now, or ``None``.

    A battle the cap would count comes back as one more battle going, so
    while the guest is at the cap it is refused, with the cap's own sentence
    and wait. Any other deleted battle (finished, or older than the live
    window) comes back freely: it never counted. The rate does not apply; a
    restore opens nothing new. Read-only.

    Args:
        guest_key: The guest session's key; empty for no guest session.

    Returns:
        The refusal and the battles it covers, or ``None`` while the guest
        is under the cap.
    """
    if not guest_key:
        return None
    now = timezone.now()
    refusal = _cap_block(guest_key, now)
    if refusal is None:
        return None
    battle_ids = (
        _battles_the_cap_would_count(guest_key, now)
        .filter(is_deleted=True)
        .values_list("pk", flat=True)
    )
    return RestoreBlock(refusal=refusal, battle_ids=frozenset(battle_ids))


def _cap_block(guest_key: str, now: datetime | None = None) -> CreationBlock | None:
    """The live cap's refusal, or ``None`` while the guest is under it."""
    now = now or timezone.now()
    opened = _live_battles_opened(guest_key, now)
    if len(opened) >= GUEST_LIVE_BATTLE_CAP:
        return CreationBlock(
            sentence=refusal_words().limits.cap.format(cap=GUEST_LIVE_BATTLE_CAP),
            wait_seconds=_seconds_until_under_the_cap(opened, now),
        )
    return None


def _rate_block(request) -> CreationBlock | None:
    """The rate's refusal, or ``None`` while this address is under it."""
    rate_key = _rate_key(request)
    if current_count(rate_key) >= GUEST_BATTLES_PER_WINDOW:
        return CreationBlock(
            sentence=refusal_words().limits.rate.format(count=GUEST_BATTLES_PER_WINDOW),
            wait_seconds=seconds_to_wait(rate_key),
        )
    return None


def charge_guest_creation(request) -> None:
    """Count one guest battle against this IP's window."""
    charge(_rate_key(request), GUEST_BATTLE_WINDOW_SECONDS)
