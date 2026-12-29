"""Seating a figure for the dashboard's combat table (issue #427).

Every number the combat panel shows is the hex board's own: a figure is
seated by the board's seat functions (``battle.services.snapshot_character``
for a character, ``battle.adaptation.snapshot_beast`` for a monster, fed its
own stat block), and this module is the only place the dashboard does it.

The board seats a fighter for a fight that is beginning. The dashboard seats
one from its record at any moment, so four things the board has no need of
are set right here, each read from the record or asked of the engine, and
none a rule of this module's:

* a monster's wounds, which its figure keeps as the loss;
* a character dead on the record, whom the board's seat leaves alive;
* a figure whose pools the engine's own reactions call emptied, which is
  unconscious and down, where the board's seat for a beast is always
  conscious and for a character always standing;
* what the table alone knows of the figure (:data:`TABLE_STATE_FIELDS`),
  applied last.

A character that has been soft-deleted is not seated at all.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from tarmar_engine.state import CombatantState, WeaponState

from battle.adaptation import snapshot_beast
from battle.models import Battle
from battle.profiles import tarmar_engine_profile
from battle.services import snapshot_character
from bestiary.models import Beast
from characters.magic import battle_loadout
from characters.models import Character

from .figures import STAT_FIELDS
from .models import ExpeditionFigure, Seat, Workbench

# Read from here by whatever writes or reads a seat's table state.
from .payload_keys import TABLE_STATE_AFTER as TABLE_STATE_AFTER
from .payload_keys import TABLE_STATE_BEFORE as TABLE_STATE_BEFORE
from .wording import words

#: What a seat may keep of the table's own state, by the engine's field
#: names (``tarmar_engine.state.CombatantState``). The flags: the two
#: stances, being down, the penalty a fumble leaves on the next action, and
#: a last shot spent.
DEFENDING = "defending"
DODGING = "dodging"
PRONE = "prone"
OFF_BALANCE = "off_balance"
LAST_SHOT_SPENT = "last_shot_spent"
#: The stances that are a figure's action for the turn, held at any point of
#: it, and that answer a blow. It holds one of them at a time.
ACTION_STANCES: tuple[str, ...] = (DEFENDING, DODGING)
TABLE_STATE_FLAGS: tuple[str, ...] = (
    DEFENDING,
    DODGING,
    PRONE,
    OFF_BALANCE,
    LAST_SHOT_SPENT,
)
#: And what a figure holds once a fight has changed it from what its record
#: seats: the weapon in hand (a fumble drops one, breaks one, strains one),
#: the skill it is used at, the others carried, and the skill with each.
WEAPON = "weapon"
WEAPON_SKILL_LEVEL = "weapon_skill_level"
SPARE_WEAPONS = "spare_weapons"
WEAPON_SKILLS = "weapon_skills"
TABLE_STATE_ARMS: tuple[str, ...] = (
    WEAPON,
    WEAPON_SKILL_LEVEL,
    SPARE_WEAPONS,
    WEAPON_SKILLS,
)
TABLE_STATE_FIELDS: tuple[str, ...] = (*TABLE_STATE_FLAGS, *TABLE_STATE_ARMS)
#: Where a turn's line keeps each seat's table state before it and after, by
#: the seat's primary key as text.
TURN_TABLE_STATES = "table_states"
#: Where a line about one seat's table state alone keeps which seat, by its
#: primary key: a fighter made ready to shoot again.
SEAT_ID = "seat_id"


@dataclass(frozen=True)
class Answer:
    """A target's response as a combat workbench has it chosen, for the
    stance it becomes when the workbench's first die is held.

    Attributes:
        attacker: The fighter it answers, as the page names them.
        response: The response: ``"none"`` or a stance.
    """

    attacker: str
    response: str


class NotSeated(LookupError):
    """A seat whose fighter cannot be put at the table: a member or a person
    whose character has been deleted, or is not yet complete."""


def _beast_of(figure: ExpeditionFigure) -> Beast:
    """An unsaved beast holding a monster's own stat block, for the board's
    seat function, which reads attributes and never a primary key."""
    stats = figure.stats
    assert stats is not None, "a person is seated from their character"
    return Beast(name=figure.species, **{name: stats[name] for name in STAT_FIELDS})


def _seat_character(
    character: Character | None, combatant_id: int, name: str
) -> CombatantState:
    """A character seated as the board seats one, dead if the record says so.

    Raises:
        NotSeated: There is no such character any more, or it is incomplete.
    """
    if character is None or character.is_deleted or not character.is_complete:
        raise NotSeated(name)
    loadout = battle_loadout(character)
    seated = snapshot_character(
        character,
        combatant_id,
        display_name=name,
        archetype="",
        spells=loadout.spells,
        mana=loadout.mana,
    )
    seated.alive = character.is_alive
    return seated


def _seat_monster(figure: ExpeditionFigure, combatant_id: int) -> CombatantState:
    """A monster seated from its own stat block, as hurt as its figure says."""
    seated = snapshot_beast(
        _beast_of(figure), combatant_id, figure.display_name, (0, 0), 0
    )
    seated.fatigue = figure.current_fatigue
    seated.body = figure.current_body
    if figure.is_dead:
        seated.alive = False
        seated.conscious = False
    return seated


#: How the page names a fighter: a kind and a primary key.
MEMBER_REF = "member"
FIGURE_REF = "figure"


def member_ref(character_id: int) -> str:
    """How the page names a party member at the table."""
    return f"{MEMBER_REF}-{character_id}"


def figure_ref(figure_id: int) -> str:
    """How the page names a monster or a person at the table."""
    return f"{FIGURE_REF}-{figure_id}"


def seat_ref(seat: Seat) -> str:
    """How the page names a seat's fighter."""
    if seat.figure_id is not None:
        return figure_ref(seat.figure_id)
    assert seat.member_id is not None
    return member_ref(seat.member_id)


@dataclass(frozen=True)
class Fall:
    """How a fighter has fallen, if they have, as their cards say it.

    Attributes:
        state: The words for it: unconscious, dead, or ``""`` for neither.
        is_dead: Whether they are dead.
    """

    state: str
    is_dead: bool


def fall_of(figure: CombatantState) -> Fall:
    """How a seated figure has fallen, read off the figure the engine holds."""
    if figure.active:
        return Fall(state="", is_dead=False)
    if not figure.alive:
        return fall_of_the_dead()
    return Fall(state=words().combat_panel.unconscious, is_dead=False)


def fall_of_the_dead() -> Fall:
    """How the dead are said to have fallen."""
    return Fall(state=words().combat_panel.dead, is_dead=True)


def save_due(figure: CombatantState) -> bool:
    """Whether a seated figure owes a survival save now, by the engine's own
    rule (``TurnRunner.survival_saves``): alive, unconscious, and deep
    enough below nothing that its reactions name a penalty for the save."""
    return (
        figure.alive
        and not figure.conscious
        and tarmar_engine_profile().reactions.survival_save_penalty(figure) is not None
    )


def weapon_kept(weapon: WeaponState) -> dict[str, Any]:
    """A weapon as a seat keeps one: every field the engine holds of it."""
    return asdict(weapon)


def weapon_held(kept: Mapping[str, Any]) -> WeaponState:
    """The engine's weapon of one a seat kept (:func:`weapon_kept`)."""
    return WeaponState(**kept)


def apply_table_state(seated: CombatantState, table_state: Mapping[str, Any]) -> None:
    """Set on a seated figure what the table alone knows of it.

    Only :data:`TABLE_STATE_FIELDS` are read; anything else a row holds is
    passed over.
    """
    for name in TABLE_STATE_FLAGS:
        if name in table_state:
            setattr(seated, name, bool(table_state[name]))
    if WEAPON in table_state:
        seated.weapon = weapon_held(table_state[WEAPON])
    if WEAPON_SKILL_LEVEL in table_state:
        seated.weapon_skill_level = int(table_state[WEAPON_SKILL_LEVEL])
    if SPARE_WEAPONS in table_state:
        seated.spare_weapons = [
            weapon_held(spare) for spare in table_state[SPARE_WEAPONS]
        ]
    if WEAPON_SKILLS in table_state:
        seated.weapon_skills = {
            str(item): int(level) for item, level in table_state[WEAPON_SKILLS].items()
        }


def character_of(seat: Seat) -> Character | None:
    """The character a seat's fighter is, or ``None`` for a monster."""
    return seat.figure.character if seat.figure is not None else seat.member


def battles_holding(
    seat: Seat, fights: Mapping[int, tuple[Battle, ...]]
) -> tuple[Battle, ...]:
    """The live battles on the hex board that hold a seat's fighter, the
    oldest first: while one does, they can do nothing at this table. Never any
    for a monster.

    Args:
        seat: The seat.
        fights: The live battles holding those at the table
            (:func:`expeditions.services.live_fights`).
    """
    character = character_of(seat)
    return () if character is None else fights.get(character.pk, ())


def is_dead(seat: Seat) -> bool:
    """Whether a seat's fighter is dead, by its own record."""
    if seat.figure is not None and seat.figure.is_monster:
        return seat.figure.is_dead
    character = character_of(seat)
    return character is not None and not character.is_alive


def seat_name(seat: Seat) -> str:
    """What the table calls a seat's fighter: a member's own name, or a
    figure's name on the dashboard."""
    if seat.figure is not None:
        return seat.figure.display_name
    assert seat.member is not None
    return seat.member.name


def seated(
    seat: Seat,
    combatant_id: int,
    *,
    with_table_state: bool = True,
    pools_back: tuple[int, int] = (0, 0),
) -> CombatantState:
    """A seat's fighter as the engine holds one, read from the records now.

    Args:
        seat: The seat; one never saved will do, for a fighter who has none.
        combatant_id: The id the figure has on the table it is seated for.
        with_table_state: False seats the figure fresh from its record, as
            if the table knew nothing of it: what :func:`kept_after` holds
            a figure against.
        pools_back: Fatigue and Body taken from the record since, given back
            to the figure before anything is read off its pools: the fighter
            as they stood before a blow, which the damage set by hand plays
            again (:mod:`expeditions.damage_set`).

    Raises:
        NotSeated: The fighter's character is gone or incomplete.
    """
    name = seat_name(seat)
    if seat.figure is not None and seat.figure.is_monster:
        figure = _seat_monster(seat.figure, combatant_id)
    else:
        figure = _seat_character(character_of(seat), combatant_id, name)
    fatigue_back, body_back = pools_back
    if fatigue_back or body_back:
        figure.fatigue += fatigue_back
        figure.body += body_back
        # Read afresh off the pools given back, below, as the record's own
        # seating reads it off theirs.
        figure.conscious = figure.alive
    # A figure the engine's own reactions call emptied is unconscious, and an
    # unconscious figure is down, as the engine leaves one it fells.
    if figure.alive and tarmar_engine_profile().reactions.emptied_pools(figure):
        figure.conscious = False
    if with_table_state:
        apply_table_state(figure, seat.table_state)
    if not figure.active:
        figure.prone = True
        figure.defending = figure.dodging = False
    return figure


def kept_after(figure: CombatantState, fresh: CombatantState) -> dict[str, Any]:
    """What a seat keeps of a figure as the engine has left it.

    Only what the table alone knows: each of :data:`TABLE_STATE_FIELDS` in
    which the figure differs from the same fighter seated fresh from the
    record (``fresh``). So nothing a record holds is ever kept here: not a
    pool, and not being unconscious or down for want of one, which a figure
    healed later would otherwise be held to by a stale state.

    Args:
        figure: The figure as the engine has it now.
        fresh: The same fighter seated from the records as they now stand,
            with no table state (:func:`seated`).

    Returns:
        What to store as the seat's ``table_state``.
    """
    kept: dict[str, Any] = {
        name: True
        for name in TABLE_STATE_FLAGS
        if getattr(figure, name) and not getattr(fresh, name)
    }
    if figure.weapon != fresh.weapon:
        kept[WEAPON] = weapon_kept(figure.weapon)
    if figure.weapon_skill_level != fresh.weapon_skill_level:
        kept[WEAPON_SKILL_LEVEL] = figure.weapon_skill_level
    if figure.spare_weapons != fresh.spare_weapons:
        kept[SPARE_WEAPONS] = [weapon_kept(spare) for spare in figure.spare_weapons]
    if figure.weapon_skills != fresh.weapon_skills:
        kept[WEAPON_SKILLS] = dict(figure.weapon_skills)
    return kept


def stance_in(table_state: Mapping[str, Any]) -> str:
    """The stance a table state holds that answers a blow, one of
    :data:`ACTION_STANCES`, or ``""`` for neither."""
    return next((stance for stance in ACTION_STANCES if table_state.get(stance)), "")


def stance_held(seat: Seat) -> str:
    """The stance a seat's fighter holds that answers a blow:
    :data:`DEFENDING`, :data:`DODGING`, or ``""`` for neither."""
    return stance_in(seat.table_state)


def keep_table_state(
    seat: Seat,
    kept: dict[str, Any],
    *also: str,
    answer: Answer | None = None,
) -> None:
    """Write what a seat keeps of the table: the one way it is written.

    A response chosen on a combat workbench stands until the target's stance
    changes, by whatever path (their card, an action, an undo, a turn): the
    later act wins, and the workbench shows the stance held (issue #546).
    So every draft aimed at a fighter whose stance this changes lets go of
    its response. Called with the expedition's row locked.

    Args:
        seat: The seat, holding the table state it had until now.
        kept: The table state to keep.
        *also: The seat's other fields to save with it.
        answer: The response this change makes the target's stance, or
            hands back, when a workbench makes it: the drafts that chose it
            keep it, since the change is that choice and not a later act.
    """
    held = stance_held(seat)
    seat.table_state = kept
    seat.save(update_fields=["table_state", *also])
    if stance_held(seat) != held:
        let_go_of_responses(seat.expedition_id, [seat_ref(seat)], answer)


def let_go_of_responses(
    expedition_id: int, fighters: Collection[str], answer: Answer | None = None
) -> None:
    """Have every combat workbench aimed at one of some fighters, as the
    page names them, let go of the response chosen for them, but for one
    that chose ``answer`` (:func:`keep_table_state`)."""
    drafts = Workbench.objects.filter(expedition_id=expedition_id, target__in=fighters)
    if answer is not None:
        drafts = drafts.exclude(actor=answer.attacker, response=answer.response)
    drafts.update(response="")
