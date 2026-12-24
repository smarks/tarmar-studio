"""How a finished battle came out: who won, and what put each loser down
(tarmar-studio #366).

A figure can be out of the fight with most of its Body left: a Runaway knocks
its caster unconscious the moment the mana is gone. The gauges cannot say so,
so the page says it in a sentence, built here from what is stored, never read
back out of the log's own sentences.

Who won is the board's state, the one the roster is drawn from: whoever is
still conscious, standing or lying (tarmar-studio #390). What put a figure
down is the log's. The Tarmar engine writes a fall straight after the event
that brought it on, and a death straight after the failed save or the drain
that killed, so the event before each is its cause: damage names its attack
or casting roll, which the attack's or the cast's own line names too. Where the log does not say (a classic battle's log
is text alone, a figure came down by a Game Master's hand), the sentence gives
the figure's state and no cause.

The log keeps the name a figure had when a line was written, and names change
hands: a figure may be renamed, and another take its old name, while the fight
goes on or after it. So no name is looked up among the names of today. Each
turn's initiative ties the names of that turn to ids, and a line is read
through its own turn's.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from django.db.models import Q
from tarmar_engine.engine import SURVIVAL_SAVER_KEY
from tarmar_engine.state import CASTER_POOLS

from . import profiles, viewmodel
from .log_lines import spell_name
from .models import Battle, BattleCombatant, BattleEvent
from .profiles import SURVIVAL_ROLL_PURPOSE
from .roll_outcomes import (
    ATTACK_ROLL_KEY,
    ORDER_KEY,
    PURPOSE_KEY,
    initiative_rolls,
)
from .services import RESNAPSHOT_KEY, surrendered
from .wording import listed, words

#: The payload keys a cause is read from, as the engine writes them: on a fall
#: and on damage, the rolls behind it; on damage, who took it; on a blow's line
#: its weapon, and on a cast's its casting roll; on a Runaway's lines, which of
#: them it is, its spell, and whom it was caught from; on a pool spent, how
#: much and on what.
CHAIN_KEY = "chain"
UNCONSCIOUS_KEY = "unconscious"
TARGET_KEY = "target"
WEAPON_KEY = "weapon"
CASTING_ROLL_KEY = "casting_roll"
SPELL_KEY = "spell"
RUNAWAY_BEGINS_KEY = "runaway_begins"
RUNAWAY_DRAIN_KEY = "runaway_drain"
RUNAWAY_DEATH_KEY = "runaway_death"
CAUGHT_FROM_KEY = "caught_from"
COST_KEY = "cost"
REASON_KEY = "reason"

#: The events that say a figure fell, died or had its pools replaced, and that
#: a Runaway began.
MARKS = (
    Q(event_type=BattleEvent.DEATH)
    | Q(**{f"payload__{UNCONSCIOUS_KEY}": True})
    | Q(**{f"payload__{RUNAWAY_BEGINS_KEY}": True})
    | Q(payload__has_key=RESNAPSHOT_KEY)
)


@dataclass(frozen=True)
class BattleResult:
    """A finished battle's outcome, in sentences."""

    #: Who won, or that nobody did.
    headline: str
    #: One sentence for each figure down, in roster order, then one for each
    #: that surrendered, in the order they did.
    fallen: tuple[str, ...]


def result_of(battle: Battle) -> BattleResult | None:
    """How ``battle`` came out, or None while it is still being fought.

    Args:
        battle: The battle, as it is stored.

    Returns:
        The headline and a sentence for each fallen figure; None for a battle
        that is not over, or that has no board to read.
    """
    if not battle.is_over:
        return None
    figures = profiles.view_of(battle)["combatants"]
    if not figures:
        return None
    record = _Record(battle, figures)
    return BattleResult(
        headline=_headline(battle, list(filter(viewmodel.is_conscious, figures))),
        fallen=tuple(
            _fallen_line(figure, record)
            for figure in figures
            if not viewmodel.is_conscious(figure)
        )
        + tuple(surrender_lines(battle)),
    )


def surrender_lines(battle: Battle, *, team: str | None = None) -> list[str]:
    """A sentence for each figure that surrendered, in the order they did.

    A figure that surrenders leaves the board, so no reader of the board finds
    it there (tarmar-studio #411).

    Args:
        battle: The battle.
        team: Only this team's figures; None for everyone's.
    """
    return [
        words().battle_result.surrendered.format(name=row.display_name)
        for row in _gone(battle)
        if team is None or row.team == team
    ]


def _gone(battle: Battle) -> list[BattleCombatant]:
    """The figures that surrendered, in the order they did."""
    order = surrendered(battle)
    rows = battle.combatants.in_bulk(order) if order else {}
    return [rows[pk] for pk in order if pk in rows]


def _headline(battle: Battle, conscious: list[dict]) -> str:
    """Who won, from the figures still conscious, standing or lying."""
    said = words().battle_result
    names = listed([figure["name"] for figure in conscious])
    if battle.status == Battle.STATUS_STALEMATE:
        return said.stalemate.format(turns=battle.turns_without_progress, names=names)
    if not conscious:
        return said.draw
    if len(conscious) == 1 and not conscious[0]["team"]:
        return said.winner.format(name=names)
    return said.winning_team.format(team=conscious[0]["team"], names=names)


def _fallen_line(figure: dict, record: _Record) -> str:
    """One fallen figure's sentence: its state, and its cause where known."""
    said = words().battle_result
    state = viewmodel.state_word(
        figure["alive"], figure["conscious"], figure[viewmodel.POSTURE_KEY]
    )
    cause = record.cause_of(figure)
    if cause is None:
        return said.fallen.format(name=figure["name"], state=state)
    return said.fallen_because.format(name=figure["name"], state=state, cause=cause)


class _Record:
    """What a battle's log holds about who fell, and why."""

    def __init__(self, battle: Battle, figures: list[dict]) -> None:
        """Read the falls and deaths, and the turns they happened in.

        Args:
            battle: The battle.
            figures: Its figures, as :func:`battle.profiles.view_of` gives
                them.
        """
        self.names: dict[int, str] = {
            figure["combatant_id"]: figure["name"] for figure in figures
        } | {row.pk: row.display_name for row in _gone(battle)}
        marks = list(battle.events.filter(MARKS).order_by(BattleEvent.SEQUENCE))
        # A spell that ends on an unconscious caster is marked so too; only
        # the fall itself carries the rolls behind it.
        falls = [
            mark
            for mark in marks
            if mark.payload.get(UNCONSCIOUS_KEY) and CHAIN_KEY in mark.payload
        ]
        deaths = [mark for mark in marks if mark.event_type == BattleEvent.DEATH]
        self.begun = [mark for mark in marks if mark.payload.get(RUNAWAY_BEGINS_KEY)]
        self.events: dict[int, BattleEvent] = {
            event.sequence: event
            for event in battle.events.filter(
                turn__in={mark.turn for mark in (*falls, *deaths, *self.begun)}
            ).order_by(BattleEvent.SEQUENCE)
        }
        #: For each of those turns, the figure each name was then.
        self.named_then = self._names_by_turn(list(self.events.values()))
        self.falls = self._latest(falls)
        self.deaths = self._latest(deaths)
        for mark in marks:
            for taken in mark.payload.get(RESNAPSHOT_KEY, []):
                # The pools a Game Master took from the records decide
                # whether a figure is down, whatever felled it before.
                if taken in self.falls and (self.falls[taken].sequence < mark.sequence):
                    del self.falls[taken]

    @staticmethod
    def _names_by_turn(events: list[BattleEvent]) -> dict[int, dict[str, int]]:
        """The figures that rolled initiative in each turn, by the name each
        rolled under; a turn whose rolls cannot be told apart is left out."""
        by_turn = {}
        for index, event in enumerate(events):
            if ORDER_KEY not in event.payload:
                continue
            rolls = initiative_rolls(events, index)
            named = {events[place].actor: pk for pk, place in rolls.items()}
            if rolls and len(named) == len(rolls):
                by_turn[event.turn] = named
        return by_turn

    def _latest(self, marks: list[BattleEvent]) -> dict[int, BattleEvent]:
        """The last of ``marks`` for each figure that can be told."""
        latest = {}
        for mark in marks:
            figure = self._figure_of(mark)
            if figure is not None:
                latest[figure] = mark
        return latest

    def _figure_of(self, mark: BattleEvent) -> int | None:
        """Whose fall or death ``mark`` is.

        The failed save or the damage before it says so by id. Otherwise its
        name does, if it rolled initiative that turn. A figure already down
        did not roll, and its Runaway goes on draining it: a death under a
        name nobody rolled with is the one figure's that was down by then and
        had such a Runaway, where there is only one.
        """
        before = self._before(mark)
        told = before.get(SURVIVAL_SAVER_KEY)
        if told is None and CHAIN_KEY in before:
            told = before.get(TARGET_KEY)
        if told in self.names:
            return told
        figure = self._named(mark)
        if figure is not None or not before.get(RUNAWAY_DEATH_KEY):
            return figure
        if mark.turn not in self.named_then:
            return None
        drained = {
            self._named(begins)
            for begins in self.begun
            if begins.sequence < mark.sequence
            and begins.payload.get(SPELL_KEY) == before.get(SPELL_KEY)
        }
        if None in drained:
            return None
        drained -= set(self.named_then[mark.turn].values())
        return next(iter(drained)) if len(drained) == 1 else None

    def _named(self, event: BattleEvent) -> int | None:
        """The figure ``event`` is the line of, by the names of its turn."""
        return self.named_then.get(event.turn, {}).get(event.actor)

    def _before(self, mark: BattleEvent) -> Mapping[str, Any]:
        """The payload of the event straight before ``mark``."""
        before = self.events.get(mark.sequence - 1)
        return before.payload if before is not None else {}

    def cause_of(self, figure: dict) -> str | None:
        """What put ``figure`` down, as a clause; None where the log does not
        say."""
        pk = figure["combatant_id"]
        fall = self.falls.get(pk)
        fell = self._fall_cause(pk, fall) if fall is not None else None
        if figure["alive"]:
            return fell
        death = self.deaths.get(pk)
        if death is None:
            return None
        payload = self._before(death)
        if payload.get(RUNAWAY_DEATH_KEY):
            return self._runaway_cause(pk, death, payload)
        if payload.get(PURPOSE_KEY) != SURVIVAL_ROLL_PURPOSE:
            return None
        said = words().battle_result
        if fell is None:
            return said.failed_save
        return said.failed_save_after.format(cause=fell)

    def _fall_cause(self, pk: int, fall: BattleEvent) -> str | None:
        """What knocked the figure unconscious."""
        payload = self._before(fall)
        if TARGET_KEY in payload and CHAIN_KEY in payload:
            return self._damage_cause(pk, self.events[fall.sequence - 1])
        if payload.get(RUNAWAY_DRAIN_KEY):
            return self._runaway_cause(pk, fall, payload)
        pool = next((pool for pool in CASTER_POOLS if pool in payload), None)
        if pool and COST_KEY in payload and REASON_KEY in payload:
            return words().battle_result.spent.format(
                cost=payload[COST_KEY], pool=pool, reason=payload[REASON_KEY]
            )
        return None

    def _damage_cause(self, pk: int, damage: BattleEvent) -> str | None:
        """The blow or the spell behind ``damage``, and whose it was: the
        fallen figure's own, where a Ball it threw burst on it too (#368)."""
        attacker = self._named(damage)
        roll = next(iter(damage.payload[CHAIN_KEY] or ()), None)
        if attacker not in self.names or roll is None:
            return None
        said = words().battle_result
        name = self.names[attacker]
        for event in self.events.values():
            if event.event_type != BattleEvent.ACTION:
                continue
            payload = event.payload
            if payload.get(ATTACK_ROLL_KEY) == roll and WEAPON_KEY in payload:
                return said.blow.format(name=name, weapon=payload[WEAPON_KEY])
            if payload.get(CASTING_ROLL_KEY) == roll:
                spell = spell_name(str(payload.get(SPELL_KEY)))
                if spell is None:
                    return None
                if attacker == pk:
                    return said.own_spell.format(spell=spell)
                return said.spell.format(name=name, spell=spell)
        return None

    def _runaway_cause(
        self, pk: int, mark: BattleEvent, payload: Mapping[str, Any]
    ) -> str | None:
        """The Runaway that drained the figure: its own, or one it caught."""
        begun = [
            begins
            for begins in self.begun
            if begins.sequence < mark.sequence and self._named(begins) == pk
        ]
        spell = spell_name(str(payload.get(SPELL_KEY)))
        if not begun or spell is None:
            return None
        said = words().battle_result
        caught_from = begun[-1].payload.get(CAUGHT_FROM_KEY)
        if caught_from is None:
            return said.own_runaway.format(spell=spell)
        if caught_from not in self.names:
            return None
        return said.caught_runaway.format(spell=spell, name=self.names[caught_from])
