"""The way back to the battle setup and to a battle (:mod:`common.return_links`).

The setup sends its Game Master to make or edit a character (issue #270) and
a battle's lobby sends a player to make one; each page they land on offers
the way back, in these words.
"""

from __future__ import annotations

from typing import Any

from django.urls import ResolverMatch

from common.return_links import ReturnLink, register_return_link

from .refusal_words import refusal_words

SETUP_VIEW = "battle:setup"
BATTLE_VIEW = "battle:detail"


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


register_return_link(SETUP_VIEW, setup_return_link)
register_return_link(BATTLE_VIEW, battle_return_link)
