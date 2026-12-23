"""One press makes a character for the party (issue #427).

Spencer, 2026-12-23: "The Create a Character button should automatically
generate a random character and put it in the party." So the party panel's
button no longer sends the Game Master to the character creator. It rolls a
character as the dashboard rolls a person (:func:`battle.generation
.generate_character`), with an archetype drawn with the site's dice, and puts
it in the party through the party page's own add
(:func:`parties.models.seat_character`). The character is the Game Master's,
a real record with its own name and no battle's name in front of it, and its
card is a member's card like any other.

Every die is kept in the log line's payload: the archetype's, each
attribute's, and the name's. Undo takes the member out of the party and
retires the character by the rule a generated person is retired by
(:func:`expeditions.services.retire_generated`), and asks first
(:func:`expeditions.undo.offer`).
"""

from __future__ import annotations

from typing import Any

from battle.generation import ARCHETYPES, generate_character
from common.rolling import Roller, RollerDraws, RollRecord, roll_payload
from parties.models import seat_character

from .encounters import PAYLOAD_ROLLS, PERSON_NAME_PURPOSE
from .events import record_event
from .models import KIND_CHARACTER_CREATED, ExpeditionEvent
from .services import PAYLOAD_CHARACTER, locked, party_to_change

#: What the die that picks the archetype is for, as its record says.
ARCHETYPE_PURPOSE = "archetype"
#: The payload's keys for the archetype drawn and the name the character
#: was given.
PAYLOAD_ARCHETYPE = "archetype"
PAYLOAD_NAME = "name"
#: What goes in front of the generated name: nothing. A battle's generated
#: fighters carry the battle's name; a character made for the party is a
#: character of its own (Spencer's ask).
NO_NAME_PREFIX = ""
#: Which of its archetype the character is among those made at once: the
#: first, for the weapon skill the generator gives a first fighter.
FIRST_OF_ITS_ARCHETYPE = 0


def create_character(expedition_id: int, actor: Any) -> ExpeditionEvent:
    """Make a character at random and put it in the expedition's party.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change, whose character it becomes.

    Returns:
        The log line, its payload holding the character and every die.

    Raises:
        ExpeditionRefusal: The expedition has ended, or its party is gone
            or disbanded; nothing is made.
        PermissionDenied: ``actor`` is not a Game Master or an admin.
    """
    with locked(expedition_id, actor) as expedition:
        party = party_to_change(expedition)
        rolls: list[RollRecord] = []
        roller = Roller(on_roll=rolls.append)
        archetype = RollerDraws(roller, purpose=ARCHETYPE_PURPOSE).choice(ARCHETYPES)
        made = generate_character(
            actor,
            NO_NAME_PREFIX,
            FIRST_OF_ITS_ARCHETYPE,
            archetypes=(archetype,),
            rng=RollerDraws(roller, purpose=PERSON_NAME_PURPOSE),
            # Not the name of anybody in the party already.
            used_names=set(party.memberships.values_list("character__name", flat=True)),
            stats_roller=roller,
        )
        character, _created = seat_character(party, made.character.pk, by=actor)
        return record_event(
            expedition,
            KIND_CHARACTER_CREATED,
            actor=actor,
            payload={
                PAYLOAD_CHARACTER: character.pk,
                PAYLOAD_ARCHETYPE: archetype,
                PAYLOAD_NAME: character.name,
                PAYLOAD_ROLLS: roll_payload(rolls),
            },
            name=character.name,
            archetype=archetype,
        )
