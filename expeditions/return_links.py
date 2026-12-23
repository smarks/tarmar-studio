"""The way back to an expedition's dashboard (:mod:`common.return_links`).

The party panel's "Create a character" sends the Game Master to the character
creator and then to the new character's sheet. The way back from there takes
the new character with it: a form that posts to
:func:`expeditions.views.party_add_return`, which adds it to the party through
the same service, and so the same gate, as the panel's own Add.
"""

from __future__ import annotations

from typing import Any

from django.urls import ResolverMatch, reverse

from characters.models import Character
from common.return_links import ReturnLink, register_return_link
from parties.pickers import addable_rows

from . import services
from .models import Expedition
from .wording import words

DASHBOARD_VIEW = "expeditions:dashboard"


def dashboard_return_link(
    url: str, match: ResolverMatch, user: Any, subject: Any
) -> ReturnLink | None:
    """The way back to a dashboard, taking ``subject`` into the party with it.

    The action is offered only where the panel's own Add would take the
    character: to a Game Master, for an expedition under way whose party
    stands, and a character the party page's rule lets them add that is not
    a member yet.

    Args:
        url: The dashboard's address.
        match: How the resolver read it; its ``pk`` is the expedition's.
        user: Who is asking.
        subject: The character just made or edited, or ``None``.

    Returns:
        The way back, or ``None`` for an expedition that is not there.
    """
    expedition = (
        Expedition.objects.filter(pk=match.kwargs.get("pk"), is_deleted=False)
        .select_related("party")
        .first()
    )
    if expedition is None:
        return None
    said = words().return_link
    party = services.roster_party(expedition)
    takes_character = (
        isinstance(subject, Character)
        and getattr(user, "can_manage_users", False)
        and party is not None
        and addable_rows(user, party).filter(pk=subject.pk).exists()
    )
    if not takes_character:
        return ReturnLink(url=url, label=said.back, note=said.note)
    return ReturnLink(
        url=url,
        label=said.back,
        note=said.note,
        action_url=reverse("expeditions:party_add_return", args=[expedition.pk]),
        action_label=said.add.format(name=subject.name),
    )


register_return_link(DASHBOARD_VIEW, dashboard_return_link)
