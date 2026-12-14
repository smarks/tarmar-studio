"""Who plays each combatant: a person, or the AI (#308, #337).

Before #308, control was a side effect. A combatant was played by a human
when ``is_open_seat`` was true *and* somebody had claimed the seat;
everything else fell through to the AI, and clearing ``player`` was also how
a figure was handed back. #308 made it a setting with two levels, a
battle-wide default and a per-combatant override that could "follow the
battle". Spencer's play-test of 2026-12-11 (#337) asked what "Follow the
battle" meant, and ruled the two levels out: **every combatant has exactly
one designated player, a person or the AI**, and nothing battle-wide.

So a combatant row holds one of two modes:

* :data:`AUTOMATIC` — the AI decides. The only control is *Advance turn*.
* :data:`MANUAL` — the combatant's **owner** decides, and the turn stops at
  its decision point until they have said what it does.

``Battle.control_mode`` and ``BattleDraft.control_mode`` are still columns
for one release, unwritten, because a blue/green deploy runs the old release
against the migrated database for a while (see the models). For that while
the old release can still write a row that follows its battle, so
:func:`effective_mode` reads the battle's column behind an empty row.

**Owner** is the other half of the answer, and it is deliberately wider than
"the player in the seat". A seated player or guest owns their own combatant.
Everything else in the battle — a generated fighter, a beast, a saved
character the DM mustered — is owned by whoever runs the battle, which
since #305 is its creator (account or guest) as well as any DM. That is what
makes a fully manual battle playable at all: without it, "manual" for an
unseated figure would name an owner who does not exist.

A setup's roster line says who will play it before the battle exists, as one
of :data:`PLAYS_CHOICES` under :data:`PLAYS_KEY`; ``battle.services``
compiles those into the rows' modes and seats when the battle is created.
"""

from __future__ import annotations

from django.utils.text import capfirst

from .refusal_words import refusal_words
from .refusals import BattleRefusal
from .wording import words

#: The AI decides this combatant's action.
AUTOMATIC = "automatic"
#: This combatant's owner states its action at each decision point.
MANUAL = "manual"

#: The two modes, for the model fields. The pages name a combatant's player
#: from configuration (``[control]`` in ``config/battle-rulings.toml``).
MODE_CHOICES = [
    (AUTOMATIC, "Automatic — the AI plays it"),
    (MANUAL, "Manual — its owner plays it"),
]

MODES = {AUTOMATIC, MANUAL}

#: A setup roster line's key for who will play it (#337).
PLAYS_KEY = "plays"
#: The AI plays the line's figure: :data:`AUTOMATIC`.
PLAYS_AI = "ai"
#: Whoever runs the battle plays it by hand, nobody seated in it.
PLAYS_RUNNER = "runner"
#: A saved character's owner sits in it and plays it by hand.
PLAYS_OWNER = "owner"
#: Every value :data:`PLAYS_KEY` may hold.
PLAYS_CHOICES = (PLAYS_AI, PLAYS_RUNNER, PLAYS_OWNER)


def clean_combatant_mode(value) -> str:
    """The combatant mode ``value`` names.

    Raises:
        BattleRefusal: for anything outside :data:`MODES`. The empty string
            that once meant "follow the battle" is refused with the rest
            (#337): there is no battle to follow.
    """
    mode = str(value or "").strip()
    if mode not in MODES:
        raise BattleRefusal(refusal_words().control.combatant_mode)
    return mode


def effective_mode(battle, combatant) -> str:
    """The mode this combatant plays under.

    The row's own mode: every combatant has one designated player (#337).
    Kept as the one place the rule lives, so the callers that ask it need
    not know there was ever another level.

    The battle's mode stands behind an empty row for one release only. While
    blue and green run side by side, the old release still writes ``""``
    ("follow the battle") and the battle's column; a battle the new release
    makes leaves that column at its automatic default and writes every row.
    The release that drops ``Battle.control_mode`` removes this fallback, and
    re-runs migration 0023's fill first so no empty row is left behind.

    Args:
        battle: The combatant's battle.
        combatant: The combatant.

    Returns:
        :data:`AUTOMATIC` or :data:`MANUAL`.
    """
    return combatant.control_mode or battle.control_mode


def is_manual(battle, combatant) -> bool:
    """True when this combatant waits for a person at its decision point."""
    return effective_mode(battle, combatant) == MANUAL


def seat_holder_label(combatant) -> str:
    """What to call the person sitting in this combatant's seat, or ``""``.

    Empty means nobody is sitting in it — which is not the same as nobody
    owning it (see :func:`owner_label`).
    """
    # Imported here, not at the top: battle.models imports this module for
    # its mode constants, and battle.access imports battle.models, so a
    # module-level import would be a cycle.
    from .access import seat_is_held

    if not seat_is_held(combatant):
        return ""
    # Held, by an account (named) or else by a guest. The caller selects
    # ``player`` related where it matters; a guest's seat has none to fetch.
    holder = combatant.player
    return holder.username if holder is not None else words().control.guest_owner


def owner_label(battle, combatant) -> str:
    """Who decides for this combatant when it is manual.

    The seat's holder if there is one; otherwise whoever runs the battle —
    its creator, named if they have an account and called a guest if they
    do not.
    """
    seated = seat_holder_label(combatant)
    if seated:
        return seated
    if battle.created_by_id is not None:
        return battle.created_by.username
    return words().control.guest_owner


def ai_choice_label() -> str:
    """The AI as a player menu offers it: ``[control] ai_owner``, capitalised
    to open the menu's line ("The AI"). The setup page's "Played by" menus
    (#338) and the battle page's player menus (#337) both read it here."""
    return capfirst(words().control.ai_owner)


def you_choice_label() -> str:
    """The reader as a player menu offers them: ``[control] you``, capitalised
    to open the menu's line ("You"). Read by both pages' menus, as
    :func:`ai_choice_label` is."""
    return capfirst(words().control.you)


def person_label(battle, combatant, *, viewer_is_person: bool) -> str:
    """The person a figure's player menu offers, as one viewer reads it (#337).

    The one :func:`owner_label` names, who plays the figure when it is
    manual: :func:`you_choice_label` to that person; their name, as it is
    spelt, to anyone else.

    Args:
        battle: The battle.
        combatant: The figure.
        viewer_is_person: Whether the viewer is the one ``owner_label`` names.

    Returns:
        The words for the menu's person choice.
    """
    if viewer_is_person:
        return you_choice_label()
    return owner_label(battle, combatant)


def controller_label(battle, combatant) -> str:
    """Who decides for this combatant right now — a person, or the AI."""
    if is_manual(battle, combatant):
        return owner_label(battle, combatant)
    return words().control.ai_owner


def mode_line(battle, combatant) -> str:
    """The roster card's one line about control, computed server-side.

    The repo convention is that the server works out display and the
    browser only shows it, so the sentence lives here rather than in
    ``battle.js``.

    A held seat names its holder whichever the mode (#252): a seat no longer
    implies play by hand, so a figure the AI plays under an automatic battle
    may still be somebody's, and a Game Master reading the card should see
    whose.
    """
    said = words().control
    if is_manual(battle, combatant):
        return said.manual_line.format(owner=owner_label(battle, combatant))
    holder = seat_holder_label(combatant)
    if holder:
        return said.automatic_seated_line.format(ai=said.ai_owner, holder=holder)
    return said.automatic_line.format(ai=said.ai_owner)


def own_control_line(battle, combatant) -> str:
    """The roster card's line for a figure the viewer plays (#136, #252).

    :func:`mode_line` with the viewer named as ``[control] you`` where it
    would name them: as the one who plays it by hand, or as the holder of a
    seat the AI is playing. The page shows it in place of :func:`mode_line`
    on the viewer's own figure.
    """
    said = words().control
    if is_manual(battle, combatant):
        return said.manual_line.format(owner=said.you)
    if seat_holder_label(combatant):
        return said.automatic_seated_line.format(ai=said.ai_owner, holder=said.you)
    return said.automatic_line.format(ai=said.ai_owner)


def combatant_change_message(battle, combatant, mode: str) -> str:
    """The log line for a change to who plays one combatant.

    It names the person or the AI who now decides the figure's next move,
    which is the whole reason the change goes in the log.
    """
    said = words().control
    name = combatant.display_name
    if mode == MANUAL:
        return said.played_by_hand.format(
            name=name, decided_by=controller_label(battle, combatant)
        )
    return said.hands_to_ai.format(name=name, ai=said.ai_owner)
