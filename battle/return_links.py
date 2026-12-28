"""The way back to the battle setup and to a battle (:mod:`common.return_links`).

The setup sends its Game Master to make or edit a character (issue #270) and
a battle's lobby sends a player to make one; each page they land on offers
the way back, in these words.

And the way back from a battle to the adventure dashboard it was reached from
(issue #573). The dashboard's link names its expedition by id
(:func:`battle_address`), never an address, so nothing in it can send anybody
to another site; the battle's page and its forms keep it, and the dashboard's
own provider says whether the expedition is there and the viewer may open it.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from django.http import HttpRequest, QueryDict
from django.urls import ResolverMatch, reverse

from common.helpers import database_integer
from common.return_links import (
    ReturnLink,
    register_return_link,
    registered_return_link,
)

from .refusal_words import refusal_words

SETUP_VIEW = "battle:setup"
BATTLE_VIEW = "battle:detail"
#: The page a battle's :data:`EXPEDITION_PARAMETER` goes back to.
DASHBOARD_VIEW = "expeditions:dashboard"
#: What a battle's address names the expedition it was reached from by.
EXPEDITION_PARAMETER = "expedition"


def setup_return_link(
    url: str, _match: ResolverMatch, _user: Any, _subject: Any
) -> ReturnLink:
    """The way back to the battle setup."""
    words = refusal_words().return_link
    return ReturnLink(url=url, label=words.setup, note=words.setup_note)


def battle_return_link(
    url: str, _match: ResolverMatch, _user: Any, _subject: Any
) -> ReturnLink:
    """The way back to a battle, its lobby included."""
    words = refusal_words().return_link
    return ReturnLink(url=url, label=words.battle, note=words.battle_note)


def battle_address(
    battle_id: int, expedition_id: int | None = None, **query: str
) -> str:
    """The address of a battle's page.

    Args:
        battle_id: The battle's primary key.
        expedition_id: The expedition whose dashboard the page is reached
            from, which it then offers the way back to; ``None`` for none.
        **query: What else the address asks for.
    """
    asked = QueryDict(mutable=True)
    asked.update(query)
    if expedition_id is not None:
        asked[EXPEDITION_PARAMETER] = str(expedition_id)
    address = reverse(BATTLE_VIEW, args=[battle_id])
    return f"{address}?{asked.urlencode()}" if asked else address


def expedition_left(request: HttpRequest) -> int | None:
    """The expedition a request on a battle's page says it came from.

    The page's own address names it, and a form on the page sends that
    address as its ``next``. Whether there is such an expedition, and whether
    the viewer may open it, is :func:`dashboard_way_back`'s to say.

    Returns:
        The id named, or ``None`` when none is or it could be no row's.
    """
    named = request.GET.get(EXPEDITION_PARAMETER)
    if named is None:
        try:
            sent_from = urlsplit(request.POST.get("next", ""))
        except ValueError:
            return None
        named = QueryDict(sent_from.query).get(EXPEDITION_PARAMETER)
    try:
        return database_integer(named)
    except ValueError:
        return None


def dashboard_way_back(request: HttpRequest) -> ReturnLink | None:
    """The way back to the adventure dashboard a battle was reached from.

    Returns:
        The way back, or ``None`` when the request names no expedition, or
        one that is not there or whose dashboard the viewer may not open.
    """
    expedition_id = expedition_left(request)
    if expedition_id is None:
        return None
    return registered_return_link(
        reverse(DASHBOARD_VIEW, args=[expedition_id]), request.user
    )


register_return_link(SETUP_VIEW, setup_return_link)
register_return_link(BATTLE_VIEW, battle_return_link)
