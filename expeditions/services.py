"""What the adventure dashboard does, for whoever may do it (issue #427).

Every function here that changes anything takes the acting account and
refuses one that is not a Game Master or an admin (:func:`require_game_master`),
so a caller that forgot the view's gate still cannot reach it. Where a
character service asks who is asking, it is told the account's own
``can_manage_users``, never a literal.

A character is changed only through :mod:`characters.services`, the same
functions the sheet's controls call, so a wound, a save or a death recorded
here lands in the record the sheet reads. Each change writes one line to the
expedition's log in the same transaction; the notes alone write none, being
the Game Master's own scratch, saved every time their box is left.

Nothing here runs for a GET: the readers (:func:`member_rows`,
:func:`live_party`) lock and write nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Exists, OuterRef, Q, QuerySet
from django.utils import timezone

from battle.models import Battle
from characters import services as character_services
from characters.embedding import embedded_sheet_address
from characters.models import Character, CurrentCondition, characters_visible_to
from parties.models import Party, PartyMembership, live_parties, seat_character
from parties.refusal_words import refusal_words as parties_refusal_words

from .events import record_event
from .forms import ExpeditionFieldsForm
from .models import (
    EVENT_SEQUENCE,
    KIND_COMBAT_ENDED,
    KIND_DAYS,
    KIND_DEATH,
    KIND_ENDED,
    KIND_FIGHT_CLOSED,
    KIND_MEMBER_ADDED,
    KIND_MEMBER_REMOVED,
    KIND_PARTY_CHOSEN,
    KIND_POOLS,
    KIND_RENAMED,
    KIND_REOPENED,
    KIND_REVIVE,
    KIND_STARTED,
    KIND_SURVIVAL_SAVE,
    KIND_TURN,
    MAX_DAYS_IN_WILDERNESS,
    Expedition,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    Seat,
)
from .panels import ACTION_PANELS
from .seating import let_go_of_responses, member_ref, seat_ref
from .wording import words

#: The damage columns a pool set's payload records, before and after.
POOL_DAMAGE_FIELDS: tuple[str, ...] = ("fatigue_damage", "body_damage")

#: The keys of an event's payload.
PAYLOAD_CHARACTER = "character_id"
PAYLOAD_BEFORE = "before"
PAYLOAD_AFTER = "after"


class ExpeditionRefusal(Exception):
    """A request the dashboard refuses, in words its asker may read."""


#: What an expedition keeps of each character its delete took
#: (``Expedition.characters_deleted_with_it``): which, and the moment the
#: character's record says it was deleted.
TAKEN_CHARACTER = "character"
TAKEN_AT = "deleted_at"


#: What a seat keeps of the pools a fight found (``Seat.started_pools``).
STARTED_FATIGUE = "fatigue"
STARTED_BODY = "body"
#: In an event's payload: the characters whose fight the change closed.
PAYLOAD_CLOSED = "fights_closed"
#: On a line about one figure standing on the dashboard: which.
PAYLOAD_FIGURE = "figure_id"
#: On a survival save's line: whether the save was made. One that was not is
#: a death, and its line cannot be undone.
PAYLOAD_SAVED = "saved"
#: On a character's survival save's line, beside what the record held of the
#: last save's pools before and after: when that save was. ``None`` for none,
#: and for one of no known time; a line older than this keeps neither.
PAYLOAD_SAVED_AT_BEFORE = "saved_at_before"
PAYLOAD_SAVED_AT_AFTER = "saved_at_after"
#: On a line of several saves accepted together: a mark they share, so that
#: Undo takes them back together (:mod:`expeditions.undo`).
PAYLOAD_SAVED_TOGETHER = "saved_together"
#: On a line that moved somebody's pools: the last survival save their record
#: held before the change, and after it (:func:`save_on_record`), for Undo to
#: put back. A line older than this keeps neither.
PAYLOAD_LAST_SAVE_BEFORE = "last_save_before"
PAYLOAD_LAST_SAVE_AFTER = "last_save_after"
#: What each of those holds.
LAST_SAVE_POOLS = "pools"
LAST_SAVE_AT = "at"


class NotAMember(LookupError):
    """The character named is not a current member of the expedition's party.

    Answered as "not found": the dashboard never confirms to one expedition
    that a character of another party, or of none, exists.
    """


def require_game_master(actor: Any) -> None:
    """Refuse anyone who is not a Game Master or an admin.

    Args:
        actor: The account asking.

    Raises:
        PermissionDenied: ``actor`` has no ``can_manage_users``.
    """
    if not getattr(actor, "can_manage_users", False):
        raise PermissionDenied(words().refusals.game_master_only)


def live_party(expedition: Expedition) -> Party | None:
    """The expedition's party, or ``None`` when it is gone or disbanded."""
    party = expedition.party
    if party is None or party.is_deleted:
        return None
    return party


def places_in_the_party(expedition: Expedition) -> QuerySet[PartyMembership]:
    """The living rows of the expedition's roster, in its order: each of a
    character who has not been deleted, in a party that stands."""
    party = live_party(expedition)
    if party is None:
        return PartyMembership.objects.none()
    return party.memberships.filter(character__is_deleted=False)


def standing_figures(expedition: Expedition) -> QuerySet[ExpeditionFigure]:
    """Every figure standing in an encounter that has not been cleared."""
    return expedition.figures.filter(encounter__cleared_at__isnull=True)


def saved_seats_at_the_table(expedition: Expedition) -> QuerySet[Seat]:
    """The saved seats of those at the table now: the one reading of them.

    A member may leave on the party's own page, which the table hears
    nothing of, and their seat and its pairings stand until the next change
    takes them (:func:`expeditions.combat.clear_departed`). That change takes
    them before it looks at anything else, so whatever draws a control, or
    decides anything, from a seat reads it here, or from a pairing in
    :func:`pairings_at_the_table`: read off ``expedition.seats`` it would
    offer what every press then refuses.

    A seat is made only for someone in the party, so one older than its
    member's place in it is from before they left and were added again, and
    is read as gone too.
    """
    return expedition.seats.filter(
        Q(figure__in=standing_figures(expedition))
        | Q(
            Exists(
                places_in_the_party(expedition).filter(
                    character_id=OuterRef("member_id"),
                    added_at__lte=OuterRef("created_at"),
                )
            )
        )
    )


def pairings_at_the_table(expedition: Expedition) -> QuerySet[Pairing]:
    """The pairings whose two are both at the table now
    (:func:`saved_seats_at_the_table`)."""
    here = saved_seats_at_the_table(expedition)
    return expedition.pairings.filter(attacker__in=here, target__in=here)


def roster_party(expedition: Expedition) -> Party | None:
    """The party whose roster may be added to now, or ``None``.

    The one statement of "the expedition is under way and its party stands",
    which the panel's Add a character, its picker, the way back from a new
    character's sheet and the roster services all ask.
    """
    return live_party(expedition) if expedition.is_under_way else None


@dataclass(frozen=True)
class MemberRow:
    """One party member as the party panel draws them.

    Attributes:
        membership: The roster row.
        character: The member's character.
        shown: Whether more than the name is drawn. False for a character
            that was soft-deleted: every reader of the dashboard may see
            every other character, private ones included
            (:func:`characters.models.characters_visible_to`).
        condition: Where the injury table puts the character now, or ``None``
            while the pools are not known (an incomplete character).
        weapon_in_hand: The name of the weapon in hand, or ``""`` for none.
        carries_no_weapon: Whether the character has no weapon at all
            (``Character.carries_no_weapon``); false when not shown.
        saves_seen: For a member who owes a survival save, how many the log
            holds for them this turn, which the save's button sends back
            (:func:`saves_this_turn`); ``0`` for anyone else.
        battle: The live battle on the hex board that holds them
            (:func:`live_fights`), when they are shown; else ``None``.
        save_why_not: Why the save they owe cannot be rolled here
            (:func:`save_why_not`); else ``""``.
    """

    membership: PartyMembership
    character: Character
    shown: bool
    condition: CurrentCondition | None
    weapon_in_hand: str
    carries_no_weapon: bool
    saves_seen: int = 0
    battle: Battle | None = None
    save_why_not: str = ""

    @property
    def has_pools(self) -> bool:
        """Whether the character's pools are known, so they can be set."""
        return self.shown and self.condition is not None

    @property
    def editor_address(self) -> str:
        """The member's sheet as the dashboard's edit panel frames it (#427)."""
        return embedded_sheet_address(self.character.pk)

    @property
    def save_due(self) -> bool:
        """Whether the injury table has the character making survival saves."""
        return _owes_a_save(self.condition)


def _owes_a_save(condition: CurrentCondition | None) -> bool:
    """Whether the injury table has a character making survival saves."""
    return (
        condition is not None
        and condition.alive
        and condition.survival_save_penalty is not None
    )


def weapon_in_hand_name(character: Character) -> str:
    """The name of the weapon the character starts a fight with, the one its
    fighter's card shows (#525), or ``""`` for bare hands."""
    index = character.fight_weapon_index
    if index is None:
        return ""
    return character.equipment_rows[index].name


def live_fights(expedition: Expedition) -> dict[int, Battle]:
    """The live battle on the hex board that holds each character at the
    expedition's table, the party's members and the people standing, by the
    character's primary key
    (:func:`characters.services.live_fights_of`): one query for them all,
    which a page makes once and hands to each reader."""
    at_the_table = Q(
        pk__in=expedition.figures.filter(
            encounter__cleared_at__isnull=True, character__isnull=False
        ).values("character")
    )
    party = live_party(expedition)
    if party is not None:
        at_the_table |= Q(pk__in=party.memberships.values("character"))
    return character_services.live_fights_of(Character.objects.filter(at_the_table))


def save_why_not(character: Character | None, fights: Mapping[int, Battle]) -> str:
    """Why a survival save a fighter owes cannot be rolled on the dashboard,
    for its button to say: a live battle holds their character and rolls the
    save itself, the refusal the character's own service gives
    (:func:`characters.services.survival_save_refusal`). ``""`` when it can,
    as a monster's always can.

    Args:
        character: The fighter's character, or ``None`` for a monster.
        fights: The live battles holding those at the table
            (:func:`live_fights`).
    """
    if character is None or character.pk not in fights:
        return ""
    return character_services.survival_save_on_the_board(character.name)


def member_rows(
    expedition: Expedition, viewer: Any, fights: Mapping[int, Battle] | None = None
) -> list[MemberRow]:
    """The party's members, in roster order, as ``viewer`` may see them.

    Read from the party's own rows on every call, so a member added, removed
    or withdrawn on another page is here or gone at the next look.

    Args:
        expedition: The expedition.
        viewer: The account looking.
        fights: The live battles holding those at the table, when the caller
            has read them already (:func:`live_fights`).

    Returns:
        One row per member; none when the party is gone or disbanded.
    """
    party = live_party(expedition)
    if party is None:
        return []
    fights = live_fights(expedition) if fights is None else fights
    memberships = list(party.memberships.select_related("character", "character__user"))
    shown_ids = set(
        characters_visible_to(viewer)
        .filter(party_memberships__party=party)
        .values_list("pk", flat=True)
    )
    rows = []
    for membership in memberships:
        character = membership.character
        shown = character.pk in shown_ids
        condition = character.condition if shown else None
        owes_a_save = _owes_a_save(condition)
        rows.append(
            MemberRow(
                membership=membership,
                character=character,
                shown=shown,
                condition=condition,
                weapon_in_hand=weapon_in_hand_name(character) if shown else "",
                carries_no_weapon=shown and character.carries_no_weapon,
                saves_seen=(
                    saves_this_turn(expedition, character=character)
                    if owes_a_save
                    else 0
                ),
                battle=fights.get(character.pk) if shown else None,
                save_why_not=save_why_not(character, fights) if owes_a_save else "",
            )
        )
    return rows


def member_character(expedition: Expedition, character_id: int) -> Character:
    """The character, if it is a current member of the expedition's party.

    The one test every party-row endpoint makes first, so one expedition
    cannot reach another's characters, or a stranger's.

    Raises:
        NotAMember: The party is gone or disbanded, the character is not on
            its roster, or the character was soft-deleted.
    """
    party = live_party(expedition)
    if party is None:
        raise NotAMember
    membership = (
        party.memberships.filter(character_id=character_id, character__is_deleted=False)
        .select_related("character")
        .first()
    )
    if membership is None:
        raise NotAMember
    return membership.character


def require_on_roster(expedition: Expedition, character_id: int) -> None:
    """Refuse a character who is not on the expedition's party roster.

    Unlike :func:`member_character`, a soft-deleted member still counts: they
    keep their place on the roster, and their card is still drawn.

    Raises:
        NotAMember: The party is gone or disbanded, or the character is not
            on its roster.
    """
    party = live_party(expedition)
    if (
        party is None
        or not party.memberships.filter(character_id=character_id).exists()
    ):
        raise NotAMember


@contextmanager
def locked(
    expedition_id: int, actor: Any, *, under_way: bool = True, is_deleted: bool = False
) -> Iterator[Expedition]:
    """Lock an expedition's row for one change by a Game Master.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        under_way: Whether the change needs an expedition not yet ended.
        is_deleted: The soft-delete state the row must be in.

    Yields:
        The locked expedition, inside a transaction.

    Raises:
        PermissionDenied: ``actor`` is not a Game Master or an admin.
        Expedition.DoesNotExist: No such expedition in that state.
        ExpeditionRefusal: The expedition has ended and ``under_way`` is set.
    """
    require_game_master(actor)
    with transaction.atomic():
        expedition = Expedition.objects.select_for_update().get(
            pk=expedition_id, is_deleted=is_deleted
        )
        if under_way and not expedition.is_under_way:
            raise ExpeditionRefusal(words().refusals.ended)
        yield expedition


def lock_everybody(expedition: Expedition, also: Iterable[int] = ()) -> None:
    """Lock the record of every character an expedition has: its party's
    members, whoever has a seat at its table and the people it stood.

    For a change that may write to more than one of them, before it reads or
    writes any (:func:`characters.services.lock_characters` says why): two
    expeditions can share characters. One that writes to a single character
    needs none of this.

    Args:
        expedition: The expedition, its row locked by the caller.
        also: Other characters the change may write to: those its line of
            the log is about, who may have left since.
    """
    character_services.lock_characters(
        {
            *also,
            *PartyMembership.objects.filter(party=expedition.party_id).values_list(
                "character", flat=True
            ),
            *expedition.seats.filter(member__isnull=False).values_list(
                "member", flat=True
            ),
            *expedition.figures.filter(character__isnull=False).values_list(
                "character", flat=True
            ),
        }
    )


def create_expedition(actor: Any, name: str, party: Party | None) -> Expedition:
    """Start an expedition for ``party``, or for a new party of its name.

    Args:
        actor: The Game Master starting it, who owns a party made here.
        name: The expedition's name.
        party: An existing party that is not disbanded, or ``None`` to form
            one named ``name``.

    Returns:
        The new expedition, its first log line written.

    Raises:
        PermissionDenied: ``actor`` is not a Game Master or an admin.
        ExpeditionRefusal: ``party`` was disbanded.
    """
    require_game_master(actor)
    if party is not None and party.is_deleted:
        raise ExpeditionRefusal(words().refusals.unknown_party)
    with transaction.atomic():
        if party is None:
            party = Party.objects.create(name=name, owner=actor)
        expedition = Expedition.objects.create(name=name, party=party, created_by=actor)
        record_event(expedition, KIND_STARTED, actor=actor)
    return expedition


def choose_party(expedition_id: int, actor: Any, party_id: int) -> ExpeditionEvent:
    """Give an expedition whose party is gone another party.

    Only one whose party no longer exists: a party that stands is the
    expedition's, and a disbanded one is restored, not replaced.

    Raises:
        ExpeditionRefusal: The expedition still has a party, or there is no
            such party that is not disbanded.
    """
    # combat.py reads this module as it loads, so it is read here.
    from .combat import clear_departed

    with locked(expedition_id, actor) as expedition:
        if expedition.party_id is not None:
            raise ExpeditionRefusal(words().refusals.has_party)
        party = live_parties().filter(pk=party_id).first()
        if party is None:
            raise ExpeditionRefusal(words().refusals.unknown_party)
        # The party that is gone took its members from the table, though some
        # of them may be in this one.
        clear_departed(expedition, actor)
        expedition.party = party
        expedition.save(update_fields=["party", "updated_at"])
        return record_event(
            expedition, KIND_PARTY_CHOSEN, actor=actor, party=party.name
        )


def end_expedition(expedition_id: int, actor: Any) -> ExpeditionEvent:
    """End an expedition: it stays as a record and takes no more changes.

    Every fight still open on its table is closed first, each writing its
    one line in its character's history. The turn and the initiative stay as
    they were left, so a fight under way goes on if the expedition is
    reopened; until then none is on
    (:func:`expeditions.initiative.fight_is_on`).
    """
    with locked(expedition_id, actor) as expedition:
        lock_everybody(expedition)
        closed = close_fights(expedition, actor, open_fights(expedition))
        expedition.ended_at = timezone.now()
        expedition.save(update_fields=["ended_at", "updated_at"])
        return record_event(
            expedition, KIND_ENDED, actor=actor, payload={PAYLOAD_CLOSED: closed}
        )


def reopen_expedition(expedition_id: int, actor: Any) -> ExpeditionEvent:
    """Reopen an expedition that was ended, so it takes changes again.

    The way back from End. Nothing of the record is changed but the end
    itself: the log keeps the line that ended it and gains one for this.

    Raises:
        ExpeditionRefusal: The expedition is under way already.
    """
    with locked(expedition_id, actor, under_way=False) as expedition:
        if expedition.is_under_way:
            raise ExpeditionRefusal(words().refusals.not_ended)
        expedition.ended_at = None
        expedition.save(update_fields=["ended_at", "updated_at"])
        return record_event(expedition, KIND_REOPENED, actor=actor)


def retire_generated(
    character_id: int, *, leaving: Collection[int] = ()
) -> datetime | None:
    """Soft-delete a person's generated character when their figure goes.

    Only while it is still what the dashboard made: never played, in no
    party, seated in no battle, and standing as a figure nowhere else.
    Otherwise somebody has taken it up, and it is left alone. A soft delete,
    the sheet's own (:func:`characters.services.soft_delete`): it can be
    restored.

    The character's row is locked from the check to the delete. A party add
    locks it too (:func:`parties.models.seat_character`), so the two cannot
    cross: one waits and then sees what the other did.

    Args:
        character_id: The generated character.
        leaving: The figures going now, which do not count as "standing
            elsewhere": an encounter cleared and an expedition deleted keep
            their figures' rows, where a figure removed is already gone.

    Returns:
        When the character was deleted, as its record now says
        (``deleted_at``); ``None`` when it was left alone.
    """
    character = (
        Character.objects.select_for_update()
        .filter(pk=character_id, is_deleted=False)
        .first()
    )
    if (
        character is None
        or character.is_played
        or character.party_memberships.exists()
        or character.battle_combatants.exists()
        or ExpeditionFigure.objects.filter(
            character=character, encounter__cleared_at__isnull=True
        )
        .exclude(pk__in=leaving)
        .exists()
    ):
        return None
    character_services.soft_delete(character)
    return character.deleted_at


def retire_people(figures: Iterable[ExpeditionFigure]) -> dict[int, datetime]:
    """Retire the generated character of each person among figures that are
    leaving the dashboard together (:func:`retire_generated`).

    Args:
        figures: The figures leaving: an encounter's when it is cleared, an
            expedition's when it is deleted.

    Returns:
        When each character deleted was deleted, by its primary key, in the
        keys' order.
    """
    people = sorted(
        (figure for figure in figures if figure.character_id is not None),
        key=lambda figure: figure.character_id,
    )
    leaving = [figure.pk for figure in people]
    retired: dict[int, datetime] = {}
    for figure in people:
        deleted_at = retire_generated(figure.character_id, leaving=leaving)
        if deleted_at is not None:
            retired[figure.character_id] = deleted_at
    return retired


def close_fight(expedition: Expedition, seat: Seat, actor: Any) -> int | None:
    """Close the fight this table opened for a seat's character.

    A fight opens for a character the first time an action here hurts them
    (:mod:`expeditions.resolve`), and the seat keeps the pools it found.
    Closing writes the fight's one line in the character's history, through
    :func:`characters.services.record_fight` exactly as a board fight closes,
    and forgets those pools. A character deleted by now is sent nothing.
    One dead by now takes no line either, and that is the record's own
    doing: it takes a fight's report for the dead as nothing, and holds its
    own lines for the death.

    Returns:
        The character whose fight was open, or ``None`` when none was.
    """
    started = seat.started_pools
    if started is None:
        return None
    seat.started_pools = None
    seat.save(update_fields=["started_pools"])
    character = seat.figure.character if seat.figure is not None else seat.member
    assert character is not None, "a fight opens only for a character"
    if not character.is_deleted:
        character_services.record_fight(
            character_services.FightReport(
                character_id=character.pk,
                fight=expedition.name,
                turn=expedition.turn,
                closes=character_services.FIGHT_ENDED,
                started_fatigue=started[STARTED_FATIGUE],
                started_body=started[STARTED_BODY],
                author=actor.username,
            )
        )
    return character.pk


def close_fights(
    expedition: Expedition,
    actor: Any,
    seats: Iterable[Seat],
    *,
    reason: str = "",
) -> list[int]:
    """Close every open fight among some seats (:func:`close_fight`).

    Args:
        expedition: The expedition, its row locked by the caller.
        actor: The account whose change closes them.
        seats: The seats to close.
        reason: Why, in the log's words; each fight closed then writes a
            line of its own. Left empty by a caller whose own line says it.

    Returns:
        The characters whose fights were closed, in the seats' order.
    """
    closed = []
    for seat in seats:
        name = seat.figure.display_name if seat.figure is not None else None
        if name is None and seat.member is not None:
            name = seat.member.name
        character_id = close_fight(expedition, seat, actor)
        if character_id is None:
            continue
        closed.append(character_id)
        if reason:
            record_event(
                expedition,
                KIND_FIGHT_CLOSED,
                actor=actor,
                payload={PAYLOAD_CLOSED: [character_id]},
                name=name,
                reason=reason,
            )
    return closed


def leave_table(
    expedition: Expedition,
    actor: Any,
    fighters: Collection[str],
    *,
    reason: str = "",
) -> list[int]:
    """Take some fighters from the combat table: the one way anyone leaves
    it. Their open fights close, their seats go, with their pairings and the
    stances they held, and every combat workbench aimed at one of them lets
    go of the response chosen for them, so that one who comes back is asked
    for it anew (issue #546).

    Whoever takes a figure or a member away calls this first: deleting the
    figure alone would take the seat and leave the rest.

    Args:
        expedition: The expedition, its row locked by the caller.
        actor: The account whose change takes them away.
        fighters: Who leaves, as the page names them
            (:func:`expeditions.seating.seat_ref`); they may have no seat.
        reason: Why their fights close (:func:`close_fights`).

    Returns:
        The characters whose fights were closed, in the seats' order.
    """
    seats = [
        seat
        for seat in expedition.seats.select_related("member", "figure__character")
        if seat_ref(seat) in fighters
    ]
    closed = close_fights(expedition, actor, seats, reason=reason)
    let_go_of_responses(expedition.pk, fighters)
    expedition.seats.filter(pk__in=[seat.pk for seat in seats]).delete()
    return closed


def open_fights(expedition: Expedition) -> Any:
    """The seats of an expedition whose character has a fight open."""
    return expedition.seats.filter(started_pools__isnull=False).select_related(
        "member", "figure__character"
    )


def delete_expedition(expedition_id: int, actor: Any) -> None:
    """Soft-delete an expedition, under way or ended; restore puts it back.

    The people standing on its dashboard go with it, each generated
    character nobody has taken up soft-deleted
    (:func:`retire_generated`). Which ones, and the moment each record says
    it was deleted, is kept on the expedition for the restore.
    """
    with locked(expedition_id, actor, under_way=False) as expedition:
        lock_everybody(expedition)
        # Each fight still open writes its line while its character is there
        # to take it.
        close_fights(expedition, actor, open_fights(expedition))
        expedition.is_deleted = True
        expedition.deleted_at = timezone.now()
        retired = retire_people(standing_figures(expedition))
        expedition.characters_deleted_with_it = [
            {TAKEN_CHARACTER: character_id, TAKEN_AT: deleted_at.isoformat()}
            for character_id, deleted_at in retired.items()
        ]
        expedition.save(
            update_fields=[
                "is_deleted",
                "deleted_at",
                "characters_deleted_with_it",
                "updated_at",
            ]
        )


def restore_expedition(expedition_id: int, actor: Any) -> None:
    """Bring a deleted expedition back as it was: with the people its
    delete took with it restored too.

    Only a character still deleted by that delete: one whose record says it
    was deleted at the very moment the expedition's delete wrote. A
    character brought back on its own sheet since, and deleted again there,
    was deleted by somebody's own hand and stays so.
    """
    with locked(expedition_id, actor, under_way=False, is_deleted=True) as expedition:
        taken = {
            entry[TAKEN_CHARACTER]: entry[TAKEN_AT]
            for entry in expedition.characters_deleted_with_it or []
        }
        still_as_taken = [
            character.pk
            for character in Character.objects.locked().filter(
                pk__in=list(taken), is_deleted=True
            )
            if character.deleted_at is not None
            and character.deleted_at.isoformat() == taken[character.pk]
        ]
        character_services.restore_deleted_all(
            Character.objects.filter(pk__in=still_as_taken)
        )
        expedition.is_deleted = False
        expedition.deleted_at = None
        expedition.characters_deleted_with_it = None
        expedition.save(
            update_fields=[
                "is_deleted",
                "deleted_at",
                "characters_deleted_with_it",
                "updated_at",
            ]
        )


def party_to_change(expedition: Expedition) -> Party:
    """The expedition's party, for a roster change.

    Raises:
        ExpeditionRefusal: The party is gone or disbanded.
    """
    party = roster_party(expedition)
    if party is None:
        raise ExpeditionRefusal(words().refusals.no_party)
    return party


def add_member(expedition_id: int, actor: Any, character_id: int) -> ExpeditionEvent:
    """Add a character to the expedition's party: a real party change.

    Through :func:`parties.models.seat_character`, the party page's own
    add, so what the dashboard adds is what the party page would, by the
    same rule and under the same lock on the character's row.

    Raises:
        Character.DoesNotExist: ``actor`` may not add that character, or
            there is none.
        ExpeditionRefusal: No party, or the character is already in it.
    """
    # combat.py reads this module as it loads, so it is read here.
    from .combat import clear_departed

    with locked(expedition_id, actor) as expedition:
        party = party_to_change(expedition)
        lock_everybody(expedition, [character_id])
        # Whoever left on another page leaves the table before they are back
        # in the party, when nothing would say they had been gone.
        clear_departed(expedition, actor)
        character, created = seat_character(party, character_id, by=actor)
        if not created:
            raise ExpeditionRefusal(
                words().refusals.already_member.format(name=character.name)
            )
        return record_event(
            expedition,
            KIND_MEMBER_ADDED,
            actor=actor,
            payload={PAYLOAD_CHARACTER: character.pk},
            name=character.name,
        )


def remove_member(expedition_id: int, actor: Any, character_id: int) -> ExpeditionEvent:
    """Take a character off the expedition's party: a real party change.

    A soft-deleted member's row is removed too, so the roster can be cleared
    of it.

    Raises:
        NotAMember: The character is not on the party's roster.
    """
    with locked(expedition_id, actor) as expedition:
        party = live_party(expedition)
        membership = (
            None
            if party is None
            else party.memberships.filter(character_id=character_id)
            .select_related("character")
            .first()
        )
        if membership is None:
            raise NotAMember
        name = membership.character.name
        closed = take_off_roster(expedition, actor, membership)
        return record_event(
            expedition,
            KIND_MEMBER_REMOVED,
            actor=actor,
            payload={PAYLOAD_CHARACTER: character_id, PAYLOAD_CLOSED: closed},
            name=name,
        )


def take_off_roster(
    expedition: Expedition, actor: Any, membership: PartyMembership
) -> list[int]:
    """Take a member off the party's roster: their fight closes as they
    leave, and their place at the table goes with them.

    Args:
        expedition: The expedition, its row locked by the caller.
        actor: The account making the change.
        membership: The member's row in the expedition's party.

    Returns:
        The characters whose fights were closed (:func:`leave_table`).
    """
    closed = leave_table(expedition, actor, [member_ref(membership.character_id)])
    membership.delete()
    return closed


def damage_columns(character: Character) -> dict[str, int]:
    """The character's pool damage, by column, for an event's payload."""
    return {name: getattr(character, name) for name in POOL_DAMAGE_FIELDS}


def set_member_pools(
    expedition_id: int,
    actor: Any,
    character_id: int,
    *,
    fatigue: int | None = None,
    body: int | None = None,
) -> ExpeditionEvent:
    """Set a member's current Fatigue and/or Body: the Game Master's override.

    Through :func:`characters.services.set_current_pools`, as the sheet's own
    control does, so the character's history gets the same line. The event's
    payload holds the damage columns before and after, for a later undo, both
    read from the row while the change holds it locked.

    Raises:
        NotAMember: The character is not a current member.
        CharacterChangeError: The character service's own refusal.
    """
    with locked(expedition_id, actor) as expedition:
        character = member_character(expedition, character_id)
        before: dict[str, int] = {}
        saved: dict[str, str | None] = {}

        def read_before(locked: Character) -> None:
            """Take the damage columns, and the last survival save, off the
            row the change has locked.

            The character service hands its authorize hook the locked row
            before anything is changed. Read any earlier, off the row
            :func:`member_character` fetched, and a wound written between
            that read and the lock would be missing from ``before``, so an
            undo would hand back the wrong pools.
            """
            before.update(damage_columns(locked))
            saved.update(save_on_record(locked))

        result = character_services.set_current_pools(
            character.pk,
            fatigue=fatigue,
            body=body,
            actor=actor,
            authorize=read_before,
            is_game_master=actor.can_manage_users,
        )
        return record_event(
            expedition,
            KIND_POOLS,
            actor=actor,
            payload={
                PAYLOAD_CHARACTER: character.pk,
                PAYLOAD_BEFORE: before,
                PAYLOAD_AFTER: damage_columns(result.character),
                **last_save_change(saved, result.character),
            },
            name=character.name,
            note=result.note,
        )


def _close_member_s_fight(
    expedition: Expedition, actor: Any, character_id: int
) -> list[int]:
    """Close a member's open fight, if this table opened one for them."""
    return close_fights(
        expedition,
        actor,
        expedition.seats.filter(member_id=character_id).select_related("member"),
    )


def roll_member_survival_save(
    expedition_id: int, actor: Any, character_id: int, seen: SaveSeen
) -> ExpeditionEvent:
    """Roll a dying member's survival save: the server's one roll.

    Through :func:`characters.services.roll_survival_save` (Spencer's ruling:
    a survival save is rolled once, by code, and recorded). The line says
    whether the character lived.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        character_id: The member.
        seen: What the page that asked was showing
            (:func:`hold_to_the_save_seen`).

    Raises:
        NotAMember: The character is not a current member.
        MovedOn: The page has not seen the member's last save, or the turn
            has moved on.
        CharacterChangeError: No save is due, or the character is on a live
            board whose own turn rolls it.
    """
    with locked(expedition_id, actor) as expedition:
        character = member_character(expedition, character_id)
        hold_to_the_save_seen(
            expedition,
            seen,
            character.name,
            saves_this_turn(expedition, character=character),
        )
        return save_for_character(expedition, actor, character, name=character.name)


def save_for_character(
    expedition: Expedition,
    actor: Any,
    character: Character,
    *,
    name: str,
    payload: dict[str, Any] | None = None,
    accepted: character_services.AcceptedSave | None = None,
    still_as_shown: Callable[[Character], None] | None = None,
) -> ExpeditionEvent:
    """Make a character's survival save and write its line: a party
    member's, or a person's whose numbers are a character's.

    Called with the expedition's row locked, and what the page showed held
    to the record. The save is the record's own
    (:func:`characters.services.roll_survival_save`), by the rule the sheet
    rolls it by: on the dice the Game Master accepted
    (:mod:`expeditions.due`), or on one roll of the server's. A save failed
    is a death, and the dead take no fight line, so the character's open
    fight is closed first, while they live: in each of their seats, for a
    person who is one of the party too has two.

    The line keeps what the save left on the record and what was there
    before, so a save that was made can be taken back. One that was failed
    is written as a line that cannot be undone.

    Args:
        expedition: The expedition, its row locked.
        actor: The account making the change.
        character: The character who owes the save.
        name: What the table calls them.
        payload: What else the line keeps: the figure, for a person.
        accepted: The dice the Game Master accepted; rolled now when not
            given.
        still_as_shown: Called with the character's locked row before the
            save is made; raises to refuse one whose wounds are no longer
            those the dice were shown for. The sheet writes to that row
            without the expedition's lock.

    Raises:
        CharacterChangeError: No save is due, the dice cannot show the number
            accepted, or the character is on a live board whose own turn
            rolls it. No fight is closed.
    """
    closed = close_fights(
        expedition,
        actor,
        expedition.seats.filter(
            Q(member=character) | Q(figure__character=character)
        ).select_related("member", "figure__character"),
    )
    before: list[character_services.LastSave] = []

    def read_before(held: Character) -> None:
        """What the record holds of its last save, off the locked row."""
        if still_as_shown is not None:
            still_as_shown(held)
        before.append(character_services.last_save_of(held))

    result = character_services.roll_survival_save(
        character.pk,
        actor=actor,
        authorize=read_before,
        is_game_master=actor.can_manage_users,
        accepted=accepted,
    )
    survived = result.character.is_alive
    (saved_before,) = before
    return record_event(
        expedition,
        KIND_SURVIVAL_SAVE,
        actor=actor,
        final=not survived,
        payload={
            **(payload or {}),
            PAYLOAD_CHARACTER: character.pk,
            PAYLOAD_CLOSED: closed,
            PAYLOAD_SAVED: survived,
            **save_made(saved_before, result.character),
        },
        name=name,
        note=result.note,
    )


def last_save_at(record: character_services.HoldsLastSave) -> str | None:
    """When the last survival save on a character's or a monster's record
    was, as a line's payload keeps it."""
    saved_at = record.last_survival_save_at
    return None if saved_at is None else saved_at.isoformat()


def save_made(
    before: character_services.LastSave, record: character_services.HoldsLastSave
) -> dict[str, str | None]:
    """What a survival save's line keeps of the record it was written to: the
    save it held before, and the one it holds now."""
    return {
        PAYLOAD_BEFORE: before.pools,
        PAYLOAD_AFTER: record.last_survival_save_pools,
        PAYLOAD_SAVED_AT_BEFORE: None if before.at is None else before.at.isoformat(),
        PAYLOAD_SAVED_AT_AFTER: last_save_at(record),
    }


def save_on_record(record: character_services.HoldsLastSave) -> dict[str, str | None]:
    """The last survival save a record holds, as the line of a change to its
    pools keeps it (:data:`PAYLOAD_LAST_SAVE_BEFORE`)."""
    return {
        LAST_SAVE_POOLS: record.last_survival_save_pools,
        LAST_SAVE_AT: last_save_at(record),
    }


def last_save_change(
    before: Mapping[str, str | None], record: character_services.HoldsLastSave
) -> dict[str, Mapping[str, str | None]]:
    """What the line of a change to somebody's pools keeps of their last
    survival save.

    Args:
        before: The save their record held (:func:`save_on_record`).
        record: The record, changed.
    """
    return {
        PAYLOAD_LAST_SAVE_BEFORE: before,
        PAYLOAD_LAST_SAVE_AFTER: save_on_record(record),
    }


def saves_kept(
    lines: Iterable[Mapping[str, Any]],
) -> tuple[character_services.LastSave, ...]:
    """The last survival saves that held before some changes, for
    :func:`characters.services.put_back_last_save`.

    Args:
        lines: What the log keeps of each change: a line's payload, or one
            figure's part of a blow's. One written before lines kept the save
            says nothing.
    """
    return tuple(
        character_services.LastSave(
            kept[LAST_SAVE_POOLS],
            datetime.fromisoformat(kept[LAST_SAVE_AT]) if kept[LAST_SAVE_AT] else None,
        )
        for line in lines
        if (kept := line.get(PAYLOAD_LAST_SAVE_BEFORE))
    )


def mark_member_dead(
    expedition_id: int, actor: Any, character_id: int, cause: str
) -> ExpeditionEvent:
    """Record a member's death, with its cause.

    Raises:
        NotAMember: The character is not a current member.
        ExpeditionRefusal: No cause was given.
        CharacterChangeError: The character is already dead, or the cause is
            too long.
    """
    cause = cause.strip()
    if not cause:
        raise ExpeditionRefusal(words().refusals.cause_required)
    with locked(expedition_id, actor) as expedition:
        character = member_character(expedition, character_id)
        # The dead take no fight line, so the fight closes while they live.
        closed = _close_member_s_fight(expedition, actor, character.pk)
        result = character_services.mark_dead(
            character.pk,
            cause,
            actor=actor,
            is_game_master=actor.can_manage_users,
        )
        return record_event(
            expedition,
            KIND_DEATH,
            actor=actor,
            payload={PAYLOAD_CHARACTER: character.pk, PAYLOAD_CLOSED: closed},
            name=character.name,
            note=result.note,
        )


def revive_member(expedition_id: int, actor: Any, character_id: int) -> ExpeditionEvent:
    """Bring a dead member back to life.

    :func:`characters.services.revive` asks nobody who is asking (the
    sheet's view makes that check), so the gate on ``actor`` at the top of
    this function is the only one.

    Raises:
        PermissionDenied: ``actor`` is not a Game Master or an admin.
        NotAMember: The character is not a current member.
        CharacterChangeError: The character is alive.
    """
    with locked(expedition_id, actor) as expedition:
        character = member_character(expedition, character_id)
        result = character_services.revive(character.pk, actor=actor)
        return record_event(
            expedition,
            KIND_REVIVE,
            actor=actor,
            payload={PAYLOAD_CHARACTER: character.pk},
            name=character.name,
            note=result.note,
        )


#: The fields the dashboard saves one at a time (the autosave endpoint).
FIELD_NAME = "name"
FIELD_NOTES = "notes"
EDITABLE_FIELDS = (FIELD_NAME, FIELD_NOTES)


def days_out_of_range() -> ExpeditionRefusal:
    """The refusal of a day count that is no whole number the count holds."""
    return ExpeditionRefusal(
        words().refusals.days_out_of_range.format(maximum=MAX_DAYS_IN_WILDERNESS)
    )


class MovedOn(ExpeditionRefusal):
    """A press refused because its page no longer shows the record.

    Nothing is changed. The answer draws again the panels the press would
    have touched, so the page shows what is so and the next press is made
    knowingly: that serves the Game Master better than being told to reload.

    Attributes:
        panels: The panels to draw again (:mod:`expeditions.panels`).
    """

    def __init__(self, said: str, panels: tuple[str, ...]) -> None:
        super().__init__(said)
        self.panels = panels


@dataclass(frozen=True)
class Unchanged:
    """A press that asked for what the record already holds: nothing is
    written, and it is answered, not refused.

    Attributes:
        said: What the page says of it, beside the control pressed and in
            its live status.
    """

    said: str


@dataclass(frozen=True)
class SaveSeen:
    """What the page that asked for a survival save was showing.

    Attributes:
        turn: The turn of combat.
        saves: How many survival saves the log held for that fighter in
            that turn (:func:`saves_this_turn`).
    """

    turn: object
    saves: object


#: The lines that begin a turn's count of saves afresh: a turn begun, and
#: combat ended, which takes the turn count back to none.
_TURN_BOUNDARIES = (KIND_TURN, KIND_COMBAT_ENDED)


def turn_began(expedition: Expedition) -> int:
    """Where the turn the table is in began in the log: the sequence of the
    newest turn begun or combat ended, or 0 when there is neither."""
    return (
        expedition.events.filter(kind__in=_TURN_BOUNDARIES)
        .order_by(f"-{EVENT_SEQUENCE}")
        .values_list(EVENT_SEQUENCE, flat=True)
        .first()
    ) or 0


@dataclass(frozen=True)
class SavePeriod:
    """The turn or day a dying fighter owes one survival save in.

    Attributes:
        sequence: The log line it began with; 0 when no turn or day has
            begun.
        at: When it began; ``None`` when none has.
    """

    sequence: int
    at: datetime | None


def save_period(expedition: Expedition) -> SavePeriod:
    """Where the turn or the day the table is in began, whichever is later;
    neither, before the expedition's first of either.

    What begins one, and so asks the dying for another survival save, is
    ruled where the saves owed are read (:func:`expeditions.falls.saves_owed`).
    A turn begins with its line. Setting the count lower takes back every day
    above it, as if those had not been reached: so the day now shown began
    with the newest line that brought the count up to it or past it. A line
    undone brought it nowhere.
    """
    count = expedition.days_in_wilderness
    newest_first = expedition.events.filter(undone_at__isnull=True).order_by(
        f"-{EVENT_SEQUENCE}"
    )
    turn = newest_first.filter(kind=KIND_TURN).first()
    day = newest_first.filter(
        **{
            f"payload__{PAYLOAD_BEFORE}__lt": count,
            f"payload__{PAYLOAD_AFTER}__gte": count,
        },
        kind=KIND_DAYS,
    ).first()
    began = max(
        (line for line in (turn, day) if line is not None),
        key=lambda line: line.sequence,
        default=None,
    )
    if began is None:
        return SavePeriod(0, None)
    return SavePeriod(began.sequence, began.created_at)


def saves_this_turn(
    expedition: Expedition,
    *,
    character: Character | None = None,
    figure: ExpeditionFigure | None = None,
) -> int:
    """How many survival saves the log holds for one fighter this turn.

    A save taken back by Undo is still a line of the log, and is counted:
    this is a mark of what a page has seen, not a tally the rules read.

    Args:
        expedition: The expedition.
        character: A party member, or a person's character; or
        figure: A monster's figure. A person is counted by their character.

    Returns:
        The count of the fighter's save lines since the turn began: since
        the newest turn begun or combat ended, or in the whole log when
        there is neither.
    """
    saves = expedition.events.filter(
        kind=KIND_SURVIVAL_SAVE, **{f"{EVENT_SEQUENCE}__gt": turn_began(expedition)}
    )
    if character is not None:
        return saves.filter(**{f"payload__{PAYLOAD_CHARACTER}": character.pk}).count()
    assert figure is not None
    return saves.filter(**{f"payload__{PAYLOAD_FIGURE}": figure.pk}).count()


def saves_seen_of(expedition: Expedition, figure: ExpeditionFigure) -> int:
    """:func:`saves_this_turn` for a figure standing on the dashboard: by
    their character for a person, by the figure for a monster."""
    if figure.character is not None:
        return saves_this_turn(expedition, character=figure.character)
    return saves_this_turn(expedition, figure=figure)


def hold_to_the_save_seen(
    expedition: Expedition, seen: SaveSeen, name: str, saves_now: int
) -> None:
    """Refuse a survival save asked for from a page that has not seen the
    fighter's last one.

    The button is drawn in several places at once, and each roll can kill
    with no way back. One press of a page drawn before a save was rolled
    (in another tab, on another card, or by a second press of the same
    button before its answer came) would otherwise roll a second save
    nobody asked for. A Game Master who means a further save presses on a
    page that shows the first.

    Args:
        expedition: The expedition, its row locked.
        seen: What the page that asked was showing.
        name: Who owes the save, for the refusal.
        saves_now: The fighter's saves this turn, as the log now has them.

    Raises:
        ExpeditionRefusal: The page did not say what it showed.
        MovedOn: The turn has moved on, or a save has been rolled for the
            fighter, since the page was drawn. The party, the monsters, the
            combat table and the log are drawn again.
    """
    moved_on = words().refusals.save_moved_on.format(name=name)
    refuse_unless_seen(seen.turn, expedition.turn, moved_on, ACTION_PANELS)
    refuse_unless_seen(seen.saves, saves_now, moved_on, ACTION_PANELS)


def refuse_unless_seen(
    seen: object,
    showing: object,
    moved_on: str,
    redraw: tuple[str, ...],
    *,
    refusal: type[MovedOn] = MovedOn,
) -> None:
    """Refuse a change asked for from a page that no longer shows the record.

    The dashboard's one guard against a stale page: the turn, Undo, a
    stated die, Start over, a row's facts, a survival save, and the days
    panel's count and terrain all come through here.

    A press acts on what its page was showing: the turn, the day count, the
    dice held, the line Undo offered. A page drawn before another tab or
    another press moved the record on would otherwise do something its
    reader never saw: begin a turn twice over, count a day twice, take a
    total as the wrong die.

    Args:
        seen: What the page said it was showing, off the request.
        showing: What the record holds now, in the same shape.
        moved_on: The refusal's words when the two differ.
        redraw: The panels the press would have touched, which the answer
            draws again when the two differ.
        refusal: The kind of :class:`MovedOn` raised when they differ, for
            a caller that tells its own apart.

    Raises:
        ExpeditionRefusal: The page said nothing of what it showed. Nothing
            is drawn again: no page of the dashboard's own sends nothing.
        MovedOn: The record has moved on since the page was drawn.
    """
    if seen is None:
        raise ExpeditionRefusal(words().refusals.nothing_seen)
    # The same kind of thing as well as the same value: in Python True
    # equals 1 and so does 1.0, and neither is a count a page was shown.
    if type(seen) is not type(showing) or seen != showing:
        raise refusal(moved_on, redraw)


@dataclass(frozen=True)
class FieldSaved:
    """What saving one field left: the value as stored, and its log line.

    ``event`` is ``None`` where the change writes no line: the notes, and a
    name saved as it already was.
    """

    value: str
    event: ExpeditionEvent | None


def one_line_breaks(text: str) -> str:
    """``text`` with every line break written as a page's box writes it.

    A browser's box holds its line breaks as ``\\n`` whatever was sent to it,
    so a text stored any other way would never again match what the page
    says its box started from.
    """
    return text.replace("\r\n", "\n").replace("\r", "\n")


def update_field(
    expedition_id: int, actor: Any, field: str, value: str, *, was: str
) -> FieldSaved:
    """Save the expedition's name or its notes, as the dashboard's autosave asks.

    A rename writes a log line; the notes do not, being the Game Master's own
    scratch and saved every time the box is left.

    The save names the text its box started from (``was``). If the record
    holds something else by now (another tab, another Game Master), the save
    is refused: a page that has gone stale may not write its old text, with
    one change, over newer text it never showed.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        field: One of :data:`EDITABLE_FIELDS`.
        value: The new text.
        was: What the page's box held when the page drew it or last saved it.

    Returns:
        The value as stored and the log line, if the change wrote one. A
        name is stored trimmed; the notes as they were typed, their line
        breaks as a page writes them.

    Raises:
        ExpeditionRefusal: ``field`` is not one the dashboard saves; the
            record no longer holds ``was``; or the form refuses ``value`` (an
            empty name, a name of more than one line, a text too long), in
            the configured words.
    """
    if field not in EDITABLE_FIELDS:
        raise ExpeditionRefusal(parties_refusal_words().views.field_not_editable)
    with locked(expedition_id, actor) as expedition:
        before = getattr(expedition, field)
        # Both sides written the one way: the record may hold a text saved
        # somewhere that keeps a form's own line breaks (the admin stores
        # \r\n), and the page's box never does.
        if one_line_breaks(was) != one_line_breaks(before):
            raise ExpeditionRefusal(words().refusals.changed_elsewhere)
        data = {name: getattr(expedition, name) for name in EDITABLE_FIELDS}
        data[field] = one_line_breaks(value)
        form = ExpeditionFieldsForm(data, instance=expedition)
        if not form.is_valid():
            refusals = form.errors.get(field) or [
                refusal for found in form.errors.values() for refusal in found
            ]
            raise ExpeditionRefusal(refusals[0])
        form.save()
        after = getattr(expedition, field)
        event = None
        if field == FIELD_NAME and after != before:
            event = record_event(
                expedition,
                KIND_RENAMED,
                actor=actor,
                payload={PAYLOAD_BEFORE: before, PAYLOAD_AFTER: after},
                before=before,
                after=after,
            )
        return FieldSaved(value=after, event=event)
