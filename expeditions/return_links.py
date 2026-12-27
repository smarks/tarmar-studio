"""The way back to an expedition's dashboard (:mod:`common.return_links`).

A character page reached with a dashboard as ``?next=`` names the dashboard
as the way back, in the dashboard's own words. The party panel's "Create a
character" no longer sends anybody there: it makes a character in place
(``expeditions.new_character``, Spencer, 2026-12-23), so the way back takes
nothing with it. The page of a live battle reached from a dashboard offers it
too (``battle.return_links``, issue #573).
"""

from __future__ import annotations

from typing import Any

from django.urls import ResolverMatch

from common.return_links import ReturnLink, register_return_link

from .models import Expedition
from .wording import words

DASHBOARD_VIEW = "expeditions:dashboard"


def dashboard_return_link(
    url: str, match: ResolverMatch, user: Any, subject: Any
) -> ReturnLink | None:
    """The way back to a dashboard.

    Args:
        url: The dashboard's address.
        match: How the resolver read it; its ``pk`` is the expedition's.
        user: Who is asking.
        subject: The character just made or edited, or ``None``.

    Returns:
        The way back, or ``None`` for an expedition that is not there, or for
        somebody who may not open a dashboard.
    """
    if not getattr(user, "can_manage_users", False):
        return None
    if not Expedition.objects.filter(
        pk=match.kwargs.get("pk"), is_deleted=False
    ).exists():
        return None
    said = words().return_link
    return ReturnLink(url=url, label=said.back, note=said.note)


register_return_link(DASHBOARD_VIEW, dashboard_return_link)
