"""The dashboard's cards that are drawn again one at a time, and which of them
read the same character.

A character can hold more than one place on a dashboard: a member of the
party may also be a person met, standing in an encounter. An answer that draws
one card of theirs again draws every card that reads their record, and the
heading of each encounter they stand in, which counts its dead. This module is
the one place that says which those are.
"""

from collections.abc import Callable
from typing import Any

#: A member's row in the party panel.
MEMBER_CARD_TEMPLATE = "expeditions/_party_row.html"
#: A monster's card among the encounters.
FIGURE_CARD_TEMPLATE = "expeditions/_figure_card.html"
#: The same for a figure that is a person: their character's own figures.
PERSON_CARD_TEMPLATE = "expeditions/_person_card.html"
#: An encounter's heading.
ENCOUNTER_TITLE_TEMPLATE = "expeditions/_encounter_title.html"

#: One thing to draw: its name on the page (``data-expedition-card``), its
#: template and what the template needs beside the dashboard's context.
Card = tuple[str, str, dict[str, Any]]

#: How the cards to draw are found, given the dashboard's context as it now
#: stands: the card asked for and any that read the same record; empty when
#: the card asked for is no longer there.
CardFinder = Callable[[dict[str, Any]], list[Card]]


def member_card_name(character_id: int) -> str:
    """What the page calls a member's card."""
    return f"member-{character_id}"


def figure_card_name(figure_id: int) -> str:
    """What the page calls a figure's card."""
    return f"figure-{figure_id}"


def encounter_title_name(encounter_id: int) -> str:
    """What the page calls an encounter's heading."""
    return f"encounter-title-{encounter_id}"


def _member_row(context: dict[str, Any], character_id: int) -> Card | None:
    """A member's card, or ``None`` when the party panel has no row for them."""
    for row in context["members"]:
        if row.character.pk == character_id:
            name = member_card_name(character_id)
            return name, MEMBER_CARD_TEMPLATE, {"row": row}
    return None


def _character_cards(context: dict[str, Any], character_id: int) -> list[Card]:
    """Every card that reads a character's record: their row in the party, and
    each figure of theirs with the heading of its encounter.

    Args:
        context: The dashboard's context.
        character_id: The character.
    """
    member = _member_row(context, character_id)
    cards = [] if member is None else [member]
    seats = context["expedition"].figures.filter(
        character_id=character_id, encounter__cleared_at__isnull=True
    )
    # Asked first: the monsters are read only for somebody who stands there.
    if not seats.exists():
        return cards
    for group in context["encounter_groups"]():
        held = [
            card for card in group.cards if card.figure.character_id == character_id
        ]
        if not held:
            continue
        cards.extend(
            (
                figure_card_name(card.figure.pk),
                PERSON_CARD_TEMPLATE,
                {"card": card},
            )
            for card in held
        )
        title = encounter_title_name(group.encounter.pk)
        cards.append((title, ENCOUNTER_TITLE_TEMPLATE, {"group": group}))
    return cards


def member_cards(context: dict[str, Any], character_id: int) -> list[Card]:
    """What to draw for a change to a member (:data:`CardFinder`).

    Args:
        context: The dashboard's context.
        character_id: The member's character.
    """
    if _member_row(context, character_id) is None:
        return []
    return _character_cards(context, character_id)


def figure_cards(context: dict[str, Any], figure_id: int) -> list[Card]:
    """What to draw for a change to a figure (:data:`CardFinder`): a monster's
    card alone, or every card that reads a person's character.

    Args:
        context: The dashboard's context.
        figure_id: The figure.
    """
    for group in context["encounter_groups"]():
        for card in group.cards:
            if card.figure.pk != figure_id:
                continue
            if card.figure.is_monster:
                name = figure_card_name(figure_id)
                return [(name, FIGURE_CARD_TEMPLATE, {"card": card})]
            if card.figure.character_id is None:
                name = figure_card_name(figure_id)
                return [(name, PERSON_CARD_TEMPLATE, {"card": card})]
            return _character_cards(context, card.figure.character_id)
    return []
