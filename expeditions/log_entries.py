"""A log line as the log shows it: one summary, its detail under it
(tarmar-studio #521).

An action's line is stored as it was written when it happened (its sentence
names the engine's option, ``ATTACK``, and under it come the engine's own
lines, the dice and the engine's summary of the blow side by side). Shown so,
one blow read as two. So the log draws it from what the line keeps: the
engine's summary of the action is the heading, in the log's configured
sentence, and every other line of the engine's (the dice, the damage, what a
fumble did) is the detail under it, the summary not printed twice.

This is done when the line is drawn, from the payload every action's line
has kept since the dashboard first resolved one, so the lines already
written, and still standing on live expeditions, read the same way; nothing
stored is rewritten. A line whose payload does not hold what is needed is
shown as it was stored.

An older line that set a blow's damage by hand keeps its own sentence as the
heading, and under it the blow played again is drawn as an action's line is:
its summary, with its dice under that.

Wherever else a line is named (what Undo would take back, the line an undo
writes, what the page's live status says) it is named by its heading, and
the combat workbench draws what the last action did the same way, less the
engine's asides (:func:`plain_entry_of`).

**Colour.** In the log, and only there, the words that say how a line came
out are coloured by what they mean for the party (Spencer, 2026-12-26, #551):
green for good, red for bad, blue for neither (:class:`Tone`). The words stay,
so the colour is never the only sign. :func:`coloured_entry_of` is
:func:`entry_of` with those words marked. What it goes by is the record:

* which side a figure is on, by whether its seat was a member's or a
  standing figure's, which the line has kept since the first one, so a
  member who has left and a figure since removed are still told apart;
* how a roll came out, by the outcome the engine stored with it, or by what
  the site's own line keeps (a save made or failed, a check's rolls);
* what came of it besides (a fumble's harm, a collapse, a wound that bleeds),
  by what the engine stored with the line that says so: a fumble's is the
  acting figure's, and the others the figure's that the damage before them
  was dealt to.

The words of a line are read only to find where the outcome stands in it. A
line that did not keep enough to say, or that does not hold the words, is
drawn plain, and so is a line that has been undone: what it says no longer
came to pass.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from tarmar_engine.state import CombatantState, WeaponState

from battle.battle_result import CHAIN_KEY, UNCONSCIOUS_KEY
from battle.models import BattleEvent
from battle.roll_lines import (
    ATTACK_ROLL_KEY,
    OUTCOME_KEY,
    OUTCOME_SEPARATOR,
    PURPOSE_KEY,
    TARGET_KEY,
)
from battle.roll_outcomes import ATTACK_PURPOSE, WINNING_OUTCOMES, marked_outcome
from characters.services import (
    MARKED_DEAD,
    SURVIVAL_SAVE_FAILED,
    SURVIVAL_SAVE_MADE,
)

from .combat import AT_A_TARGET, FUMBLE, TARGET_ID
from .days import checks_met
from .encounters import PAYLOAD_FIGURE
from .events import kind_sentence
from .models import (
    KIND_ACTION,
    KIND_DAMAGE_SET,
    KIND_DAYS,
    KIND_DEATH,
    KIND_SURVIVAL_SAVE,
    ExpeditionEvent,
)
from .resolve import PAYLOAD_ENGINE, PAYLOAD_SEATS, ROLL_STATED, ROLLS, SEAT_FIGURE
from .services import PAYLOAD_CHARACTER, PAYLOAD_SAVED
from .table import ENGINE_ACTOR, ENGINE_EVENT_TYPE, ENGINE_MESSAGE, ENGINE_PAYLOAD
from .wording import words

#: The engine's summary of what a figure did is its event of the kind
#: ``BattleEvent.ACTION``: an attack's outcome, a weapon readied or picked up.
#: The engine's summary of an attack restates the dice it faced, which the
#: roll line under it already shows: this clause, filled from the summary's
#: own payload, is left out of the heading (``TurnRunner.resolve_attack``).
ENGINE_DICE_CLAUSE = " (d20 {bonus:+d} vs TN {target_number})"
ENGINE_BONUS = "to_hit_bonus"
ENGINE_TARGET_NUMBER = "target_number"

#: What a roll's line says it was measured against, for one that must reach a
#: number and one that must not pass it (``TurnRunner.emit_roll``), and where
#: the roll's payload keeps the parts.
ENGINE_NEED = " vs {versus} {target_number} (need {target_number}+)"
ENGINE_NEED_UNDER = " vs {versus} {target_number} (need {target_number} or less)"
ENGINE_VERSUS = "versus"
ENGINE_ROLL_UNDER = "roll_under"

#: Where the engine names the weapon an action was made with.
ENGINE_WEAPON = "weapon"

#: The rolls an action's own figure makes, whose outcomes are coloured. The
#: engine names no figure on a roll but by its name, which two figures may
#: share; these it rolls for the figure taking the action and no other, among
#: the options the dashboard resolves. Any other roll's is left plain.
DRAW_PURPOSE = "draw dagger"
ACTING_PURPOSES = AT_A_TARGET | {FUMBLE, DRAW_PURPOSE}

#: The engine's words for how a survival save came out, by whether it was
#: made (``TurnRunner.survival_saves``).
ENGINE_SAVE_WORDS: Mapping[bool, str] = {True: "clings to life", False: "dies"}

#: The mark of the engine's line for a wound that bleeds
#: (``TurnRunner.resolve_attack``).
ENGINE_BLEEDING = "bleeding"
#: What the engine's lines say came to a figure, after its name: that it has
#: collapsed (``TurnRunner._fall_unconscious``), that it bleeds, and what a
#: fumble did to it or its weapon (``TurnRunner.apply_fumble``), which may be
#: two things. A fumble's words end the line or have its note after them, in
#: brackets, so a weapon's name that holds the same words is left plain unless
#: it has brackets of its own right after them, as no weapon of the rules has.
COLLAPSE_WORDS = re.compile(r"collapses unconscious$")
BLEEDING_WORDS = re.compile(r"is bleeding(?= \()")
FUMBLE_WORDS = re.compile(
    r"\b(?:stumbles and is off-balance|is off-balance|are off-balance"
    r"|drops their .+ and fights bare-handed|takes stress|breaks)(?= \(|$)"
)

#: What stands for an action's summary while its sentence is filled, to find
#: where the sentence puts it: no line can hold it, since PostgreSQL stores no
#: text with it.
_SUMMARY_PLACE = "\0"


class Tone(StrEnum):
    """What an outcome means for the party. The value is the class the log's
    colour is keyed on (``static/css/expedition.css``)."""

    GOOD = "good"
    BAD = "bad"
    NEUTRAL = "neutral"


@dataclass(frozen=True)
class Piece:
    """A run of a line's words, and its colour if it says how the line came
    out."""

    words: str
    tone: Tone | None = None


@dataclass(frozen=True)
class Coloured:
    """A line of the log in the pieces it is drawn in, in order."""

    pieces: tuple[Piece, ...]

    @property
    def text(self) -> str:
        """The line's words."""
        return "".join(piece.words for piece in self.pieces)


@dataclass(frozen=True)
class Detail[Line = str]:
    """One line under a log line's heading, and any lines under it."""

    text: Line
    under: tuple[Line, ...] = ()


@dataclass(frozen=True)
class LogEntry[Line = str]:
    """A log line as the log draws it. Each of its lines is its words, or its
    words with the outcomes marked (:class:`Coloured`).

    Attributes:
        heading: What happened, in one line.
        details: What is under it, one level in.
    """

    heading: Line
    details: tuple[Detail[Line], ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class _Blow:
    """An action's lines split into its summary, the engine's other lines,
    and the site's own after them."""

    summary: Coloured
    played: tuple[Coloured, ...]
    after: tuple[Coloured, ...]


@dataclass(frozen=True)
class _Sides:
    """Whether an action's figure, and its target, are of the party.

    ``None`` is a side the line did not keep, or a target there was none of.
    """

    acting: bool | None = None
    target: bool | None = None


def _uncoloured(line: str) -> Coloured:
    """A line with nothing in it marked."""
    return Coloured((Piece(line),))


def _marked_at(line: str, spans: Sequence[tuple[int, int]], tone: Tone) -> Coloured:
    """A line with what stands between each pair of places in it marked."""
    pieces = []
    reached = 0
    for start, end in spans:
        pieces += [Piece(line[reached:start]), Piece(line[start:end], tone)]
        reached = end
    pieces.append(Piece(line[reached:]))
    return Coloured(tuple(piece for piece in pieces if piece.words))


def _marked(line: str, place: int, outcome: str, tone: Tone) -> Coloured:
    """A line with the ``outcome`` that stands at ``place`` in it marked."""
    return _marked_at(line, [(place, place + len(outcome))], tone)


def _marked_where_said(
    line: str, outcome: str, tone: Tone, *, lead: str = "", last: bool = False
) -> Coloured:
    """A line with an outcome's words marked where they first stand in it as
    whole words, straight after ``lead``, or last; plain when it does not hold
    them."""
    places = [
        found.start(1)
        for found in re.finditer(
            rf"{re.escape(lead)}(?<!\w)({re.escape(outcome)})(?!\w)", line
        )
    ]
    if not places:
        return _uncoloured(line)
    return _marked(line, places[-1 if last else 0], outcome, tone)


def _in_the_party(seat: object) -> bool | None:
    """Whether a seat an action's line kept was a party member's, or ``None``
    when it does not say. A member's seat names no figure; a monster's and a
    person's name theirs."""
    if not isinstance(seat, Mapping) or SEAT_FIGURE not in seat:
        return None
    return seat[SEAT_FIGURE] is None


def _sides_of(event: ExpeditionEvent) -> _Sides:
    """Whose side an action's two figures were on, as its line kept them: the
    figure acting first (:data:`~expeditions.resolve.PAYLOAD_SEATS`)."""
    seats = event.payload.get(PAYLOAD_SEATS)
    if not isinstance(seats, list) or not seats:
        return _Sides()
    acting, *others = seats
    return _Sides(
        acting=_in_the_party(acting),
        target=_in_the_party(others[0]) if others else None,
    )


def _tone_of_a_blow(sides: _Sides) -> Tone | None:
    """What a blow that lands means for the party, and what it brings on the
    figure it lands on (a collapse, a wound that bleeds): the first two rows
    of :func:`_tone_of`'s table."""
    if sides.target is None:
        return None
    if sides.target:
        return Tone.BAD
    if sides.acting is None:
        return None
    return Tone.GOOD if sides.acting else Tone.NEUTRAL


def _tone_of_a_fumble(sides: _Sides) -> Tone | None:
    """What a fumble of the acting figure's means for the party, and what the
    fumble does."""
    if sides.acting is None:
        return None
    return Tone.BAD if sides.acting else Tone.GOOD


def _tone_of(purpose: str, outcome: str, sides: _Sides) -> Tone | None:
    """What the outcome of a roll of the acting figure's means for the party.

    ============================ =============== ===============
    outcome                      one of the party an enemy
    ============================ =============== ===============
    lands on the other side      good            bad
    lands on its own side        bad             neutral
    misses, or comes to nothing  neutral         neutral
    fumbles, and what that does  bad             good
    ============================ =============== ===============

    Returns:
        The tone; ``None`` when it turns on a side the line did not keep.
    """
    if FUMBLE in (purpose, outcome):
        return _tone_of_a_fumble(sides)
    if outcome not in WINNING_OUTCOMES[purpose]:
        return Tone.NEUTRAL
    if purpose in AT_A_TARGET:
        return _tone_of_a_blow(sides)
    # A dagger drawn is struck at nobody: good for its own side.
    if sides.acting is None:
        return None
    return Tone.GOOD if sides.acting else Tone.BAD


def _befell_the_target(
    before: Sequence[Mapping[str, Any]], payload: Mapping[str, Any]
) -> bool:
    """Whether what a line says came to a figure came to the action's target.

    The engine names the figure there by its name alone, which another may
    share. The damage it wrote straight before says by its id whom it was
    dealt to, and a collapse carries the same rolls as the damage it came of.

    Args:
        before: The engine's events before the line's, oldest first.
        payload: What the engine stored with the line.
    """
    for event in reversed(before):
        if event.get(ENGINE_EVENT_TYPE) != BattleEvent.DAMAGE:
            continue
        damage = event.get(ENGINE_PAYLOAD)
        if not isinstance(damage, Mapping) or damage.get(TARGET_KEY) != TARGET_ID:
            return False
        return CHAIN_KEY not in payload or damage.get(CHAIN_KEY) == payload[CHAIN_KEY]
    return False


def _what_befell(
    told: Sequence[Mapping[str, Any]], place: int, line: str, sides: _Sides
) -> Coloured:
    """A line of the engine's that says what came to a figure, with that
    marked: what its fumble did, that it has collapsed, that it bleeds. Any
    other is plain.

    Args:
        told: The engine's events for the action.
        place: Which of them the line is of.
        line: Its line.
        sides: Whose sides the action's figures are on.
    """
    payload = told[place].get(ENGINE_PAYLOAD)
    actor = told[place].get(ENGINE_ACTOR)
    if not isinstance(payload, Mapping) or not isinstance(actor, str):
        return _uncoloured(line)
    if FUMBLE in payload:
        said, tone = FUMBLE_WORDS, _tone_of_a_fumble(sides)
    elif payload.get(UNCONSCIOUS_KEY) and CHAIN_KEY in payload:
        said, tone = COLLAPSE_WORDS, _tone_of_a_blow(sides)
    elif payload.get(ENGINE_BLEEDING):
        said, tone = BLEEDING_WORDS, _tone_of_a_blow(sides)
    else:
        return _uncoloured(line)
    if FUMBLE not in payload and not _befell_the_target(told[:place], payload):
        return _uncoloured(line)
    # The figure's name opens the line, and may hold the same words.
    if tone is None or not line.startswith(actor):
        return _uncoloured(line)
    return _marked_at(
        line, [found.span() for found in said.finditer(line, len(actor))], tone
    )


def _engine_line(told: Mapping[str, Any], line: str, sides: _Sides) -> Coloured:
    """A line of the engine's with the outcome of its roll marked, if it has
    one.

    Args:
        told: The engine's event the line is of.
        line: Its line as the log draws it: the engine's own, or one with a
            stated roll's words in it or its restated dice taken out.
        sides: Whose sides the action's figures are on.
    """
    payload = told.get(ENGINE_PAYLOAD)
    if not isinstance(payload, Mapping):
        return _uncoloured(line)
    outcome = payload.get(OUTCOME_KEY)
    # What a blow came to carries its outcome and the number of its roll.
    purpose = payload.get(
        PURPOSE_KEY, ATTACK_PURPOSE if ATTACK_ROLL_KEY in payload else None
    )
    if not isinstance(outcome, str) or not isinstance(purpose, str):
        return _uncoloured(line)
    if purpose not in ACTING_PURPOSES:
        return _uncoloured(line)
    tone = _tone_of(purpose, outcome, sides)
    if tone is None:
        return _uncoloured(line)
    if told.get(ENGINE_EVENT_TYPE) == BattleEvent.ROLL:
        place = line.rfind(f"{OUTCOME_SEPARATOR}{outcome}")
        if place < 0:
            return _uncoloured(line)
        return _marked(line, place + len(OUTCOME_SEPARATOR), outcome, tone)
    # A line that says it in prose ("draws the Dagger") has its words found as
    # the battle log finds them. That adds the word to a line without it; the
    # log adds none.
    actor = told.get(ENGINE_ACTOR)
    said = marked_outcome(
        BattleEvent(
            event_type=told.get(ENGINE_EVENT_TYPE),
            actor=actor if isinstance(actor, str) else "",
            payload=payload,
            message=line,
        ),
        names=[actor] if isinstance(actor, str) else (),
    )
    if said is None or f"{said.before}{said.word}{said.after}" != line:
        return _uncoloured(line)
    return _marked(line, len(said.before), said.word, tone)


def _is_whole_number(value: object) -> bool:
    """Whether a value is a whole number, as the engine writes one (a bool
    is not, though Python counts it an int)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _plain(told: Mapping[str, Any]) -> str | None:
    """The engine's summary of an action, without the dice it restates; or
    ``None`` when what it keeps is not what the engine writes (a message
    that is not text, numbers that are not whole numbers), and the line is
    then drawn as it was stored."""
    message = told.get(ENGINE_MESSAGE)
    numbers = told.get(ENGINE_PAYLOAD) or {}
    if not isinstance(message, str) or not isinstance(numbers, Mapping):
        return None
    if ENGINE_BONUS not in numbers and ENGINE_TARGET_NUMBER not in numbers:
        return message
    bonus = numbers.get(ENGINE_BONUS)
    target_number = numbers.get(ENGINE_TARGET_NUMBER)
    if not (_is_whole_number(bonus) and _is_whole_number(target_number)):
        return None
    clause = ENGINE_DICE_CLAUSE.format(bonus=bonus, target_number=target_number)
    return message.replace(clause, "", 1)


def _summary(summaries: Sequence[Coloured], *, stated: bool) -> Coloured:
    """An action's one heading: the engine's summaries of it, joined, in the
    log's configured sentence. ``stated`` is as for :func:`_blow`."""
    log = words().log
    before, after = log.action_summary.format(
        summary=_SUMMARY_PLACE, stated=log.action_stated if stated else ""
    ).split(_SUMMARY_PLACE)
    pieces = [Piece(before)]
    for place, summary in enumerate(summaries):
        if place:
            pieces.append(Piece(log.action_summary_joiner))
        pieces.extend(summary.pieces)
    pieces.append(Piece(after))
    return Coloured(tuple(piece for piece in pieces if piece.words))


def _blow(
    told: object, lines: Sequence[str], sides: _Sides, *, stated: bool
) -> _Blow | None:
    """An action's lines as its summary and the rest, or ``None`` when the
    engine's events kept with them do not say which line is the summary.

    The lines are the engine's events' own, one an event in the engine's
    order (``expeditions.resolve.engine_lines``), with any of the site's
    after them. The summary is each event of the engine's that sums up what
    the figure did (a quick archer's two shots are two, joined); an option
    the engine answers with one event alone (Defend) has that one as its
    summary. ``stated`` is whether any of its dice were stated at the table,
    and ``sides`` whose sides its figures are on.
    """
    if (
        not isinstance(told, list)
        or not told
        or not all(isinstance(event, Mapping) for event in told)
        or len(lines) < len(told)
    ):
        return None
    places = [
        place
        for place, event in enumerate(told)
        if event.get(ENGINE_EVENT_TYPE) == BattleEvent.ACTION
    ]
    if not places and len(told) == 1:
        places = [0]
    # A summary is never a roll, so the line kept for it is the engine's own
    # word for word; one that is not means the lines are not the engine's.
    if not places or any(
        lines[place] != told[place].get(ENGINE_MESSAGE) for place in places
    ):
        return None
    summaries = [_plain(told[place]) for place in places]
    if any(summary is None for summary in summaries):
        return None
    return _Blow(
        summary=_summary(
            [
                _engine_line(told[place], summary, sides)
                for place, summary in zip(places, summaries, strict=True)
                if summary is not None
            ],
            stated=stated,
        ),
        played=tuple(
            _what_befell(told, place, line, sides)
            if event.get(ENGINE_EVENT_TYPE) == BattleEvent.STATUS
            else _engine_line(event, line, sides)
            for place, (event, line) in enumerate(zip(told, lines, strict=False))
            if place not in places
        ),
        after=tuple(_uncoloured(line) for line in lines[len(told) :]),
    )


def _flat[Line](lines: Sequence[Line]) -> tuple[Detail[Line], ...]:
    """Lines under a heading, none with lines of its own."""
    return tuple(Detail(line) for line in lines)


def _summed(blow: _Blow) -> LogEntry[Coloured]:
    """An action drawn as its summary, everything else under it."""
    return LogEntry(heading=blow.summary, details=_flat((*blow.played, *blow.after)))


def _each[Line, Drawn](
    entry: LogEntry[Line], drawn: Callable[[Line], Drawn]
) -> LogEntry[Drawn]:
    """An entry with each of its lines drawn another way."""
    return LogEntry(
        heading=drawn(entry.heading),
        details=tuple(
            Detail(drawn(detail.text), under=tuple(map(drawn, detail.under)))
            for detail in entry.details
        ),
    )


def _in_words(entry: LogEntry[Coloured]) -> LogEntry:
    """An entry's words alone, nothing marked."""
    return _each(entry, lambda line: line.text)


def _save(event: ExpeditionEvent) -> LogEntry[Coloured]:
    """A survival save's line. Made, it is good for one of the party and
    neither for an enemy; failed, it is a death."""
    made = event.payload.get(PAYLOAD_SAVED)
    party = _is_a_member_s(event)
    if not isinstance(made, bool) or party is None:
        return _as_written(event)
    if made:
        tone = Tone.GOOD if party else Tone.NEUTRAL
    else:
        tone = _tone_of_a_death(party)
    if PAYLOAD_CHARACTER in event.payload:
        # A member's or a person's: the line is their sheet's own.
        said = SURVIVAL_SAVE_MADE if made else SURVIVAL_SAVE_FAILED
    else:
        log = words().log
        said = log.save_made_outcome if made else log.save_failed_outcome
    return LogEntry(
        heading=_marked_where_said(event.message, said, tone, last=True),
        details=_flat(
            [
                _marked_where_said(line, ENGINE_SAVE_WORDS[made], tone, last=True)
                for line in event.lines
            ]
        ),
    )


def _is_a_member_s(event: ExpeditionEvent) -> bool | None:
    """Whether a line about one fighter is about a party member, or ``None``
    when it does not say. A monster's names its figure, and a person's that
    and their character; a member's names a character alone."""
    if event.payload.get(PAYLOAD_FIGURE) is not None:
        return False
    return True if event.payload.get(PAYLOAD_CHARACTER) is not None else None


def _tone_of_a_death(party: bool) -> Tone:
    """What a death means for the party: whether it was one of theirs."""
    return Tone.BAD if party else Tone.GOOD


def _before_the_note(kind: str) -> str:
    """What a kind's sentence puts straight before its note, after the name
    of the fighter it is about: where the note begins in a line, whatever the
    name before it holds."""
    name, note = "\0", "\1"
    before, _note, _after = (
        kind_sentence(kind).format(name=name, note=note).partition(note)
    )
    return before.rpartition(name)[2]


def _death(event: ExpeditionEvent) -> LogEntry[Coloured]:
    """The line of a fighter marked dead. The words are looked for where the
    note begins: the name before it, and the cause after, may hold them."""
    party = _is_a_member_s(event)
    entry = _as_written(event)
    if party is None:
        return entry
    # A member's or a person's: the note is their sheet's own.
    said = (
        MARKED_DEAD
        if PAYLOAD_CHARACTER in event.payload
        else words().log.marked_dead_outcome
    )
    return LogEntry(
        heading=_marked_where_said(
            event.message,
            said,
            _tone_of_a_death(party),
            lead=_before_the_note(event.kind),
        ),
        details=entry.details,
    )


def _days(event: ExpeditionEvent) -> LogEntry[Coloured]:
    """The day count's line, each check under it with how it came out: bad if
    it met something, neither if it met nothing."""
    met = checks_met(event)
    if len(met) != len(event.lines):
        return _as_written(event)
    said = words().day_encounters
    lines = []
    for line, meets in zip(event.lines, met, strict=True):
        if meets is None:
            lines.append(_uncoloured(line))
        elif meets:
            lines.append(_marked_where_said(line, said.encounter_outcome, Tone.BAD))
        else:
            lines.append(_marked_where_said(line, said.none_outcome, Tone.NEUTRAL))
    return LogEntry(heading=_uncoloured(event.message), details=_flat(lines))


def _action(event: ExpeditionEvent) -> LogEntry[Coloured]:
    """An action's line as its summary with the dice under it, or a setting
    of a blow's damage with the blow so drawn under it."""
    rolls = event.payload.get(ROLLS)
    stated = isinstance(rolls, list) and any(
        isinstance(roll, Mapping) and roll.get(ROLL_STATED) for roll in rolls
    )
    blow = _blow(
        event.payload.get(PAYLOAD_ENGINE), event.lines, _sides_of(event), stated=stated
    )
    if blow is None:
        return _as_written(event)
    if event.kind == KIND_ACTION:
        return _summed(blow)
    # A setting's own line after the engine's says which of the blow's dice
    # it set aside: under the setting, beside the blow.
    return LogEntry(
        heading=_uncoloured(event.message),
        details=(Detail(blow.summary, under=blow.played), *_flat(blow.after)),
    )


def _as_written(event: ExpeditionEvent) -> LogEntry[Coloured]:
    """A line as it was stored, nothing in it marked."""
    return LogEntry(
        heading=_uncoloured(event.message),
        details=_flat([_uncoloured(line) for line in event.lines]),
    )


#: How a kind of line is drawn; any other is drawn as it was written, and says
#: nothing that came out one way or another.
_DRAWN_BY_KIND: Mapping[str, Callable[[ExpeditionEvent], LogEntry[Coloured]]] = {
    KIND_ACTION: _action,
    KIND_DAMAGE_SET: _action,
    KIND_DAYS: _days,
    KIND_SURVIVAL_SAVE: _save,
    KIND_DEATH: _death,
}


def _drawn(event: ExpeditionEvent) -> LogEntry[Coloured]:
    """A line as the log draws it, its outcomes marked."""
    return _DRAWN_BY_KIND.get(event.kind, _as_written)(event)


def coloured_entry_of(event: ExpeditionEvent) -> LogEntry[Coloured]:
    """:func:`entry_of` with the words that say how the line came out marked
    for their colour, for the log alone. A line undone has none marked."""
    entry = _drawn(event)
    if event.undone_at is None:
        return entry
    return _each(entry, lambda line: _uncoloured(line.text))


def entry_of(event: ExpeditionEvent) -> LogEntry:
    """How the log draws a line, in words: an action's as its summary with
    the dice under it, a setting of a blow's damage with the blow so drawn
    under it, any other as it was written."""
    return _in_words(_drawn(event))


def names_among(
    figures: Collection[CombatantState], lying: Iterable[WeaponState]
) -> frozenset[str]:
    """What some fighters are called, and the weapons in their hands, carried
    by them and on the ground: the names :func:`plainly` keeps whole.

    Args:
        figures: The fighters, seated.
        lying: The weapons on the ground.
    """
    weapons = [
        *(weapon for one in figures for weapon in (one.weapon, *one.spare_weapons)),
        *lying,
    ]
    return frozenset(one.name for one in (*figures, *weapons) if one.name)


def plainly(line: str, names: Collection[str]) -> str:
    """One of the engine's lines without its asides: what it adds in brackets,
    which are numbers, the rule applied, or who is to settle it. The log keeps
    them; the combat workbench says what happened without them.

    Args:
        line: The line.
        names: What the fighters and the weapons it may name are called. A
            name is kept whole, whatever brackets it holds; only one inside an
            aside goes with it.
    """
    named = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
    kept = f"({named})" if named else "((?!))"
    aside = rf" \((?:{kept}|[^()])*\)"
    return re.sub(rf"{kept}|{aside}", lambda found: found[1] or "", line)


def bleeds(told: Iterable[Mapping[str, Any]]) -> bool:
    """Whether an action's events say that somebody bleeds: its cost is the
    Game Master's to settle, which the engine says in an aside (:func:`plainly`).

    Args:
        told: The engine's events for the action.
    """
    return any((one.get(ENGINE_PAYLOAD) or {}).get(ENGINE_BLEEDING) for one in told)


def plain_entry_of(event: ExpeditionEvent, names: Collection[str]) -> LogEntry:
    """:func:`entry_of` as the combat workbench says it: each of the engine's
    lines without its asides (:func:`plainly`), and each roll's without the
    number it was measured against, which is an aside too. How a roll was
    made (rolled here, or typed in) is the site's own word and stays.

    Args:
        event: An action's line, or a setting of a blow's damage.
        names: As :func:`plainly` takes them. The weapon the action was made
            with is added, which may have broken and be nobody's now.
    """
    told = event.payload.get(PAYLOAD_ENGINE)
    events = [
        (one, line)
        for one, line in zip(
            told if isinstance(told, list) else (), event.lines, strict=False
        )
        if isinstance(one, Mapping) and isinstance(one.get(ENGINE_PAYLOAD), Mapping)
    ]
    rolls = {
        line: _without_what_it_needed(one[ENGINE_PAYLOAD], line)
        for one, line in events
        if one.get(ENGINE_EVENT_TYPE) == BattleEvent.ROLL
    }
    used = {one[ENGINE_PAYLOAD].get(ENGINE_WEAPON) for one, _line in events}
    named = {*names, *(name for name in used if name and isinstance(name, str))}
    return _each(
        entry_of(event),
        lambda line: rolls[line] if line in rolls else plainly(line, named),
    )


def _without_what_it_needed(roll: Mapping[str, Any], line: str) -> str:
    """A roll's line without the clause that says what it was measured
    against, as the engine writes it (``TurnRunner.emit_roll``)."""
    number = roll.get(ENGINE_TARGET_NUMBER)
    need = ENGINE_NEED_UNDER if roll.get(ENGINE_ROLL_UNDER) else ENGINE_NEED
    clause = need.format(versus=roll.get(ENGINE_VERSUS), target_number=number)
    return line.replace(clause, "", 1)


def heading_of(event: ExpeditionEvent) -> str:
    """How a line is named wherever it is quoted (Undo, the line an undo
    writes, a confirmation, the page's live status): by the heading the log
    draws it with, so no kind of line is named one way there and another in
    the log."""
    return entry_of(event).heading


def said_together(*headings: str) -> str:
    """The headings of the lines one press wrote, as the page's live status
    says them; ``""`` among them, for a change that says nothing, is left out."""
    return words().log.headings_joiner.join(filter(None, headings))
