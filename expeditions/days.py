"""Days in the wilderness, and the encounter checks each day added rolls
(issue #427).

The count is the Game Master's tally. It goes up a day at a time ("+1 day")
or is set outright; a day added by mistake is taken back by Undo, which is
why there is no button for a day fewer (Spencer, 2026-12-23).

**The checks** (Spencer, 2026-12-23: "a check twice a day, once for
daytime, once in the evening. If there is an encounter, there should be
another check for follow-up encounters"). Each day added rolls the
terrain's check by day, then its check in the evening, on the site's
roller. Each that meets something stands an encounter exactly as "Roll
encounter" rolls one (:func:`expeditions.encounters.roll_encounter_on`),
for the expedition's terrain and dated by its day, and then rolls the
follow-up check once, which stands a second encounter if it meets
something and calls for no further follow-up. Days added several at once
are checked one by one, every check a line under the count's own line in
the log, "no encounter" included, saying what was rolled and which faces
mean each outcome (:func:`check_line`, #549). The dice and the faces that mean an
encounter are the loaded canon's (:mod:`expeditions.encounter_checks`), so
where the canon has no page of checks, or none for the terrain, no die is
rolled and the log and the days panel say why: a day is never checked at a
chance of the code's own.

**No terrain, no day** (Spencer, 2026-12-24, #490: 36 days were added to an
expedition with no terrain, and not one was checked). A new expedition
starts on :data:`expeditions.models.STARTING_TERRAIN`; on one with no
terrain all the same, "+1 day" and a count set higher are refused until a
terrain is set. A count set lower is taken: it adds no day.

**Undo.** The count's line is undoable. It keeps the encounter lines its
checks wrote (:data:`PAYLOAD_STOOD`), and undoing it takes those encounters
back with the day, after the question every line that stood figures asks
(:func:`expeditions.undo.offer`).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from common.prose_list import listed_in_words
from common.rolling import Roller, RollRecord, roll_payload
from encounters.generation import TERRAINS
from ruins.tables import face_runs

from .dice import dice_in_words
from .encounter_checks import (
    BY_DAY,
    FOLLOW_UP,
    IN_THE_EVENING,
    Check,
    TerrainChecks,
    load_checks,
)
from .encounters import PAYLOAD_ROLLS, roll_encounter_on
from .events import record_event
from .models import (
    KIND_DAYS,
    KIND_TERRAIN_SET,
    MAX_DAYS_IN_WILDERNESS,
    Expedition,
    ExpeditionEvent,
)
from .panels import DAYS_PANELS
from .services import (
    PAYLOAD_AFTER,
    PAYLOAD_BEFORE,
    ExpeditionRefusal,
    MovedOn,
    days_out_of_range,
    locked,
    refuse_unless_seen,
)
from .wording import DayEncountersWords, words

#: What one press of "+1 day" adds, and the one step the count takes.
DAY_STEP = 1
#: The most days one change may add while each is checked: each may stand
#: encounters, and a mistyped count would otherwise stand hundreds in one
#: request. Not a rule of the game; a day count set further without checks
#: (no checks for the terrain) is not held to it.
MAX_DAYS_CHECKED_AT_ONCE = 30
#: What a check's die is for, as its record says, by the check.
CHECK_PURPOSES: dict[str, str] = {
    BY_DAY: "day's encounter check by day",
    IN_THE_EVENING: "day's encounter check in the evening",
    FOLLOW_UP: "day's follow-up encounter check",
}
#: The key of a count's line that holds the encounter lines its checks
#: wrote, by their primary keys, for Undo to take back with it.
PAYLOAD_STOOD = "stood"
#: And the key that says of each roll, in order, whether it met something.
PAYLOAD_MET = "met"


def _faces_in_words(faces: Iterable[int], said: DayEncountersWords) -> str:
    """Faces of a die as a sentence names them: "1–3, 5 or 9–10"."""
    return listed_in_words(
        [
            str(first)
            if first == last
            else said.faces_run.format(first=first, last=last)
            for first, last in face_runs(faces)
        ],
        and_word=said.faces_or_word,
    )


def _odds(check: Check, said: DayEncountersWords) -> str:
    """One check as the days panel's sentence words it."""
    dice = dice_in_words(check.dice)
    if not check.encounter_faces:
        return said.odds_never.format(dice=dice)
    return said.odds.format(
        dice=dice, faces=_faces_in_words(check.encounter_faces, said)
    )


def _needed(check: Check, said: DayEncountersWords) -> str:
    """Which faces of a check's die mean an encounter and which mean none."""
    if not check.encounter_faces:
        return said.needed_never
    if not check.no_encounter_faces:
        return said.needed_always
    return said.needed.format(
        encounter=_faces_in_words(check.encounter_faces, said),
        none=_faces_in_words(check.no_encounter_faces, said),
    )


def _check_name(check: Check, said: DayEncountersWords) -> str:
    """What the log calls a check."""
    return {
        BY_DAY: said.check_by_day,
        IN_THE_EVENING: said.check_in_the_evening,
        FOLLOW_UP: said.check_follow_up,
    }[check.kind]


def check_line(check: Check, day: int, face: int) -> str:
    """The log's line for a check rolled: the die, what it showed, how that
    came out, and which faces mean each outcome (Spencer, 2026-12-26, #549).

    Args:
        check: The check.
        day: The day it was rolled for.
        face: What the die showed.

    Raises:
        ValueError: ``face`` is not a face of the check's die.
    """
    said = words().day_encounters
    line = said.log_encounter if check.meets(face) else said.log_none
    return line.format(
        day=day,
        check=_check_name(check, said),
        dice=dice_in_words(check.dice),
        roll=face,
        needed=_needed(check, said),
    )


def how_days_are_checked(
    expedition: Expedition,
) -> tuple[TerrainChecks | None, str]:
    """The checks a day added to ``expedition`` rolls, and the days panel's
    sentence saying so.

    Reads only.

    Returns:
        The terrain's checks and the sentence naming their odds; or ``None``
        and why no day is checked: the loaded canon has no page of checks,
        the expedition has no terrain (so no day may be added at all), or
        the page has none for it.

    Raises:
        ValueError: The loaded canon's page is wrong
            (:func:`expeditions.encounter_checks.load_checks`).
    """
    said = words().day_encounters
    by_terrain = load_checks()
    if by_terrain is None:
        return None, said.no_table
    if has_no_terrain(expedition):
        return None, said.no_terrain
    checks = by_terrain.get(expedition.terrain)
    if checks is None:
        return None, said.no_table_here.format(terrain=expedition.terrain)
    return checks, said.checked.format(
        terrain=expedition.terrain,
        by_day=_odds(checks.by_day, said),
        in_the_evening=_odds(checks.in_the_evening, said),
        follow_up=_odds(checks.follow_up, said),
    )


@dataclass(frozen=True)
class DaysControls:
    """Why each of the days panel's controls is switched off, or ``""`` where
    it is on (Spencer, 2026-12-24, #490: no control is enabled unless pressing
    it is a valid choice, and one that is off says why where it stands).

    The page draws each control from these, and ``expedition.js`` works the
    count's and the terrain's out again as they are typed or chosen, from the
    sentences below. The server refuses or answers the same cases itself,
    since a page can be stale (:func:`step_days`, :func:`set_days`,
    :func:`set_terrain`).

    Attributes:
        more: Why "+1 day" is off: the count is at the most it holds, or the
            expedition has no terrain.
        count_same: Why "Set" is off while its box holds the count, as it
            does when drawn.
        count_invalid: Why it is off while the box holds no count it takes.
        count_no_terrain: Why it is off while the box holds a count higher
            than the count on an expedition with no terrain; ``""`` where
            there is a terrain.
        count_too_many: Why it is off while the box holds a count more than
            :attr:`most_added` above the count; ``""`` where days added are
            not checked, and so may be added any number at once.
        most_added: The most days set at once past the count while each is
            checked (:data:`MAX_DAYS_CHECKED_AT_ONCE`), or ``None`` where days
            added are not checked.
        terrain_same: Why "Set terrain" is off while the list shows the
            terrain set, as it does when drawn; ``""`` where none is set.
        terrain_choose: Why it is off while the list shows no terrain.
    """

    more: str
    count_same: str
    count_invalid: str
    count_no_terrain: str
    count_too_many: str
    most_added: int | None
    terrain_same: str
    terrain_choose: str

    @property
    def terrain(self) -> str:
        """Why "Set terrain" is off as the panel is drawn."""
        return self.terrain_same or self.terrain_choose


def has_no_terrain(expedition: Expedition) -> bool:
    """Whether the expedition has no terrain to check days in, so no day may
    be added until one is set: a row written some other way than a new
    expedition's (``Expedition.terrain``, #490). The page reads the same off
    the terrain its days form shows (``seen_terrain``), which every press is
    held to."""
    return not expedition.terrain


def days_controls(expedition: Expedition) -> DaysControls:
    """Why each of the days panel's controls is off as it is drawn.

    Reads only.

    Raises:
        ValueError: The loaded canon's page of checks is wrong
            (:func:`how_days_are_checked`).
    """
    said = words().days_panel
    no_terrain = words().day_encounters.no_terrain
    checks, _why_not = how_days_are_checked(expedition)
    # Where days added are checked, no more may be set at once than may each
    # be checked; where they are not, any count may.
    most_added = MAX_DAYS_CHECKED_AT_ONCE if checks is not None else None
    days = expedition.days_in_wilderness
    if days >= MAX_DAYS_IN_WILDERNESS:
        more = said.more_at_most.format(maximum=MAX_DAYS_IN_WILDERNESS)
    elif has_no_terrain(expedition):
        more = no_terrain
    else:
        more = ""
    return DaysControls(
        more=more,
        count_same=said.set_same.format(days=days),
        count_invalid=said.set_invalid.format(maximum=MAX_DAYS_IN_WILDERNESS),
        count_no_terrain=no_terrain if has_no_terrain(expedition) else "",
        count_too_many=(
            words().day_encounters.too_many.format(maximum=most_added)
            if most_added is not None
            else ""
        ),
        most_added=most_added,
        terrain_same=(
            ""
            if has_no_terrain(expedition)
            else said.terrain_same.format(terrain=expedition.terrain)
        ),
        terrain_choose=said.terrain_choose,
    )


def check_note(expedition: Expedition) -> str:
    """The days panel's sentence on the checks (:func:`how_days_are_checked`)."""
    return how_days_are_checked(expedition)[1]


def _write_days(
    expedition: Expedition, actor: Any, after: int
) -> ExpeditionEvent | None:
    """Set a locked expedition's day count, check each day added, and write
    the change's log line.

    Returns:
        The log line, or ``None`` when ``after`` is the count the expedition
        already holds: nothing changed, so nothing is written.

    Raises:
        ExpeditionRefusal: ``after`` is below 0 or above
            :data:`expeditions.models.MAX_DAYS_IN_WILDERNESS`, adds a day to
            an expedition with no terrain, or adds more than
            :data:`MAX_DAYS_CHECKED_AT_ONCE` days that would each be checked.
    """
    before = expedition.days_in_wilderness
    if not 0 <= after <= MAX_DAYS_IN_WILDERNESS:
        raise days_out_of_range()
    if after == before:
        return None
    said = words().day_encounters
    if after > before and has_no_terrain(expedition):
        raise ExpeditionRefusal(said.no_terrain)
    checks, why_not = how_days_are_checked(expedition)
    added = range(before + 1, after + 1)
    if checks is not None and len(added) > MAX_DAYS_CHECKED_AT_ONCE:
        raise ExpeditionRefusal(said.too_many.format(maximum=MAX_DAYS_CHECKED_AT_ONCE))
    payload: dict[str, Any] = {PAYLOAD_BEFORE: before, PAYLOAD_AFTER: after}
    lines: list[str] = []
    if added and checks is None:
        lines.append(why_not)
    elif added and checks is not None:
        rolls: list[RollRecord] = []
        roller = Roller(on_roll=rolls.append)
        stood: list[int] = []
        came_to: list[bool] = []

        def met(check: Check, day: int) -> bool:
            """Roll one check, write its line, and stand what it meets."""
            face = roller.roll(check.dice, purpose=CHECK_PURPOSES[check.kind]).total
            lines.append(check_line(check, day, face))
            meets = check.meets(face)
            came_to.append(meets)
            if meets:
                stood.append(
                    roll_encounter_on(expedition, actor, expedition.terrain).pk
                )
            return meets

        for day in added:
            # The encounters a day meets are dated by that day.
            expedition.days_in_wilderness = day
            for check in (checks.by_day, checks.in_the_evening):
                if met(check, day):
                    met(checks.follow_up, day)
        payload[PAYLOAD_ROLLS] = roll_payload(rolls)
        payload[PAYLOAD_STOOD] = stood
        payload[PAYLOAD_MET] = came_to
    expedition.days_in_wilderness = after
    expedition.save(update_fields=["days_in_wilderness", "updated_at"])
    return record_event(
        expedition,
        KIND_DAYS,
        actor=actor,
        payload=payload,
        lines=lines,
        before=before,
        after=after,
    )


def checks_met(event: ExpeditionEvent) -> tuple[bool | None, ...]:
    """Whether each check a count's line rolled met something, in the order
    they were rolled; ``None`` for one the line does not say of, and nothing
    for a line that rolled none.

    A line written before it kept this (#551) still says most of it. A day's
    two checks are each followed by a follow-up if they met something, and
    only then. The encounters left over are the follow-ups', which says how
    each came out when none did or all did.
    """
    rolls = event.payload.get(PAYLOAD_ROLLS) or []
    if PAYLOAD_MET in event.payload:
        return tuple(event.payload[PAYLOAD_MET])
    follow_ups = [roll["purpose"] == CHECK_PURPOSES[FOLLOW_UP] for roll in rolls]
    by_follow_ups = len(event.payload.get(PAYLOAD_STOOD) or []) - sum(follow_ups)
    follow_up_met = {0: False, sum(follow_ups): True}.get(by_follow_ups)
    return tuple(
        follow_up_met if is_follow_up else followed
        for is_follow_up, followed in zip(
            follow_ups, [*follow_ups[1:], False], strict=False
        )
    )


def stood_any(event: ExpeditionEvent) -> bool:
    """Whether a count's line stood an encounter, so its answer draws the
    figures again."""
    return bool(event.payload.get(PAYLOAD_STOOD))


class ChangedSince(MovedOn):
    """What a days panel change was asked from is no longer the record's:
    another tab changed it, or the same press was sent again after its
    answer was lost. Nothing is changed, and no day is checked twice or in a
    terrain the page never showed. One of the dashboard's refusals of a
    page gone stale (:class:`expeditions.services.MovedOn`): the days panel
    is drawn again."""


class CountChangedSince(ChangedSince):
    """The count the change was asked from is no longer the record's."""


class TerrainChangedSince(ChangedSince):
    """The terrain the change was asked from is no longer the record's."""


#: What :func:`_held_to_what_was_seen` is handed for a count it is not
#: asked about: setting the terrain is asked from the terrain alone.
_COUNT_NOT_ASKED: Any = object()


def _held_to_what_was_seen(
    expedition: Expedition,
    *,
    seen_terrain: object,
    seen_days: object = _COUNT_NOT_ASKED,
) -> None:
    """Refuse a change asked from a count or a terrain the locked row no
    longer holds, by the dashboard's one guard against a stale page
    (:func:`expeditions.services.refuse_unless_seen`).

    Raises:
        ExpeditionRefusal: The page said nothing of the count, when it is
            asked about, or of the terrain.
        CountChangedSince: ``seen_days`` is asked about and is not the count.
        TerrainChangedSince: ``seen_terrain`` is not the terrain.
    """
    said = words().days_panel
    if seen_days is not _COUNT_NOT_ASKED:
        refuse_unless_seen(
            seen_days,
            expedition.days_in_wilderness,
            said.changed_since.format(days=expedition.days_in_wilderness),
            DAYS_PANELS,
            refusal=CountChangedSince,
        )
    refuse_unless_seen(
        seen_terrain,
        expedition.terrain,
        said.terrain_changed_since,
        DAYS_PANELS,
        refusal=TerrainChangedSince,
    )


def step_days(
    expedition_id: int,
    actor: Any,
    step: int,
    *,
    seen_days: object,
    seen_terrain: object,
) -> ExpeditionEvent:
    """Count one day more, and check it.

    The step is taken from the count the locked row holds, and only when
    that is the count and the terrain the page showed, so a press sent
    twice, or from a tab gone stale, counts no second day and checks none
    in a terrain the page did not show.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        step: :data:`DAY_STEP`, the one step there is.
        seen_days: The count the page showed when the step was asked for.
        seen_terrain: The terrain it showed then.

    Returns:
        The log line the change wrote, its payload the count before and
        after, and the checks' dice and what they stood when the day was
        checked.

    Raises:
        ExpeditionRefusal: ``step`` is anything else, would take the count
            past the most it holds, the expedition has no terrain, or the
            page said nothing of what it showed.
        CountChangedSince: The count is no longer ``seen_days``.
        TerrainChangedSince: The terrain is no longer ``seen_terrain``.
    """
    if step != DAY_STEP:
        raise ExpeditionRefusal(words().day_encounters.step_unknown)
    with locked(expedition_id, actor) as expedition:
        _held_to_what_was_seen(
            expedition, seen_days=seen_days, seen_terrain=seen_terrain
        )
        event = _write_days(expedition, actor, expedition.days_in_wilderness + step)
        # A step is never no change: it is one day more.
        assert event is not None
        return event


def set_days(
    expedition_id: int,
    actor: Any,
    days: int,
    *,
    seen_days: object,
    seen_terrain: object,
) -> ExpeditionEvent | None:
    """Set the day count outright, checking each day it adds.

    A count set lower checks nothing: no day was added. As for a step, the
    count is set only from the count and the terrain the page showed
    (``seen_days``, ``seen_terrain``).

    Returns:
        The log line, or ``None`` when the count is ``days`` already: asking
        for what is so is no fault and no change, and writes nothing.

    Raises:
        ExpeditionRefusal: ``days`` is below 0 or above the most the count
            holds, is above the count on an expedition with no terrain, adds
            more days than may each be checked at once, or the page said
            nothing of what it showed.
        CountChangedSince: The count is no longer ``seen_days``.
        TerrainChangedSince: The terrain is no longer ``seen_terrain``.
    """
    with locked(expedition_id, actor) as expedition:
        _held_to_what_was_seen(
            expedition, seen_days=seen_days, seen_terrain=seen_terrain
        )
        return _write_days(expedition, actor, days)


def set_terrain(
    expedition_id: int, actor: Any, terrain: str, *, seen_terrain: object
) -> ExpeditionEvent | None:
    """Set the terrain the party is in, which the days added are checked in
    and the next encounter is rolled for, from the terrain the page showed
    (``seen_terrain``).

    Returns:
        The log line, its payload the terrain before and after, or ``None``
        when the terrain is ``terrain`` already: nothing changed, and
        nothing is written.

    Raises:
        ExpeditionRefusal: ``terrain`` is not one the tables have, or the
            page said nothing of the terrain it showed.
        TerrainChangedSince: The terrain is no longer ``seen_terrain``.
    """
    if terrain not in TERRAINS:
        raise ExpeditionRefusal(words().refusals.unknown_terrain)
    with locked(expedition_id, actor) as expedition:
        _held_to_what_was_seen(expedition, seen_terrain=seen_terrain)
        before = expedition.terrain
        if terrain == before:
            return None
        expedition.terrain = terrain
        expedition.save(update_fields=["terrain", "updated_at"])
        return record_event(
            expedition,
            KIND_TERRAIN_SET,
            actor=actor,
            payload={PAYLOAD_BEFORE: before, PAYLOAD_AFTER: terrain},
            terrain=terrain,
        )
