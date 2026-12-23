"""How the battle log reads to a player (tarmar-studio #205).

The engine writes each figure's decision as the AI's working: "Forecast —
Ulfa chooses ATTACK (j): Strike Ravan: Saber at 1 hex, d20 +3 vs TN 15 —
P(hit) 0.450 (9 of 20 faces) x 5.350 expected damage ... = 2.408". That
message stays the event's own, stored as the engine wrote it, and the Games
Master's battle report reads it so. What a reader of the battle page sees
first is a line of play built here from the decision's payload, in the
configured words (``config/battle-rulings.toml``'s ``[battle_log.options]``,
one line per option, keyed by the engine's name for it): "Ulfa decides to
attack". It says what the figure means to do, never what it did: the dice and
the engine's lines beneath it say that, so a decision never reads as a second
act. The working sits behind the AI's scoring switch (``battle/_event.html``,
``battle.js``'s ``SCORING_PREFERENCE_KEY``), off until a reader asks.

A phase banner reads the same way: "Phase 5: Actions" on screen, and the
engine's detail ("— adjusted-DEX order, high to low") behind the same switch.
A banner for a phase in which nothing happened is not shown at all: a line
filed between turns (phase 0) or the battle's verdict (filed under the last
phase, ``battle.services.VERDICT_KEYS``) is not the phase's doing. The
classic engine's "— Turn 4 —", which it writes as the last line of turn 3, is
not shown either: the log's own heading already marks every turn that has a
line in it (``battle/_turn_group.html``).

The figure aimed at is named as its roster row is named now: the payload
carries only its id. The deciding figure is named as the engine named it, the
event's ``actor``; after a rename the two can differ, which is accepted. A hex
a spell is aimed at is told as it was when the choice was made, from where the
caster then stood.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from string import Formatter

from tarmar_engine import actions
from tarmar_engine import policy as tarmar_policy
from tarmar_engine.classic.narrative import narrate_turn
from tarmar_engine.classic.options import CATALOG as CLASSIC_CATALOG
from tarmar_engine.classic.options import Option as ClassicOption
from tarmar_engine.spells import Spell

from common.helpers import database_integer

from .magic_rules import loaded_spell
from .models import Battle, BattleCombatant, BattleEvent
from .profiles import EVENTS_SO_FAR_KEY
from .roll_lines import found_no_way_in, tell_in_full
from .roll_outcomes import mark_outcomes
from .services import VERDICT_KEYS
from .turn_menu import AIMED_AT_KEY
from .wording import words

logger = logging.getLogger(__name__)

#: The warnings this process has already logged, each as its message and the
#: value it names. Every full render of a log reads every decision again (the
#: battle page, the GM chat's Battle tab, the whole-log view), so a gap in the
#: words is reported once per process, not once per render.
REPORTED_WARNINGS: set[tuple[str, str]] = set()

#: What the Tarmar engine's ``begin_phase`` writes between a phase's name and
#: its detail: "Phase 5: Actions — adjusted-DEX order, high to low".
PHASE_DETAIL_SEPARATOR = " — "

#: The decision payload's key for the option chosen, and the chosen option's
#: keys this module reads (``tarmar_engine.policy.Candidate.to_payload``).
CHOSEN_KEY = "chosen"
OPTION_NAME_KEY = "name"
TARGET_ID_KEY = "target_id"
SPELL_KEY_KEY = "spell_key"

#: The names an option's line may fill (``BattleLogWords.options``).
NAME_PLACEHOLDER = "name"
TARGET_PLACEHOLDER = "target"
SPELL_PLACEHOLDER = "spell"

#: The options that cast a spell, as each engine names them: their lines say on
#: whom or where (:func:`_cast_line`).
CAST_NAMES: frozenset[str] = frozenset(
    {
        *(actions.option_name(letter) for letter in actions.CAST_OPTIONS),
        CLASSIC_CATALOG.spec(ClassicOption.CAST).name,
    }
)

#: What opens the tail an engine adds to an option's name for a variant of
#: it: "CAST SPELL (PUSH 2 MANA)", "MOVE (YIELD: MOVE IN FINAL MOVEMENT)".
VARIANT_OPENING = "("


def chosen_option_names() -> frozenset[str]:
    """Every option's name either rules profile can choose, from the engines.

    The keys ``[battle_log.options]`` must hold: the Tarmar engine's lettered
    options it carries out, its move variants, magic actions, grapple
    choices and the Runaway anchor, and every option in the classic
    catalog. A test holds the shipped file to this set, so an option an
    engine adds later fails it until it has a line.

    Returns:
        The names, as the engines print them.
    """
    tarmar = {actions.ALL_OPTIONS[letter] for letter in actions.IMPLEMENTED}
    for table in (
        actions.MOVE_VARIANTS,
        actions.MAGIC_ACTIONS,
        actions.GRAPPLED_ACTIONS,
        actions.GRAPPLED_EXTRA_ACTIONS,
        actions.GRAPPLER_ACTIONS,
    ):
        tarmar.update(table.values())
    tarmar.add(actions.option_name(tarmar_policy.ANCHOR_OPTION))
    classic = {CLASSIC_CATALOG.spec(key).name for key in CLASSIC_CATALOG.keys()}
    return frozenset(tarmar | classic)


@dataclass(frozen=True)
class ChosenOption:
    """Which option a candidate's printed name is, and what follows it."""

    #: The option's name among ``keys``, or None for one it does not hold.
    key: str | None
    #: What the name carries after the option's own: a classic cast's or an
    #: anchor's spell, a craft's working; "" when only a variant mark follows.
    named: str


def chosen_option(printed: str, keys: Iterable[str]) -> ChosenOption:
    """Read an option's printed name as one of ``keys`` and what follows it.

    The engines decorate a name: "CAST SPELL (PUSH 2 MANA)", "MOVE (SPRINT)
    (YIELD: MOVE IN FINAL MOVEMENT)", a classic "CAST SPELL Fireball", an
    "Anchor Ravan's Fireball". The longest key the name begins with, as a
    whole word and in any case, is the option; so "MOVE (SPRINT)" is not
    read as "MOVE".

    Args:
        printed: The candidate's ``name``.
        keys: The option names to read it as.

    Returns:
        The option and what the name names after it.
    """
    upper = printed.upper()
    matches = [key for key in keys if upper == key or upper.startswith(f"{key} ")]
    if not matches:
        return ChosenOption(key=None, named="")
    key = max(matches, key=len)
    rest = printed[len(key) :].strip()
    if rest.startswith(VARIANT_OPENING):
        rest = ""
    return ChosenOption(key=key, named=rest.split(f" {VARIANT_OPENING}", 1)[0].strip())


def _combatant_id(target_id: object) -> int | None:
    """A payload's target as a ``BattleCombatant`` pk, in either profile.

    The Tarmar profile numbers its figures; the classic profile gives each a
    string ``uid``, which is the combatant's pk written as text
    (``battle.classic_adaptation.classic_figure``).
    """
    if isinstance(target_id, bool):
        return None
    if isinstance(target_id, int):
        return target_id
    if isinstance(target_id, str):
        try:
            return database_integer(target_id)
        except ValueError:
            return None
    return None


def _warn_once(message: str, value: str) -> None:
    """Log ``message`` about ``value`` unless this process already has.

    Args:
        message: The warning, with one ``%r`` for ``value``.
        value: What it names: an option's printed name, a spell's key.
    """
    if (message, value) in REPORTED_WARNINGS:
        return
    REPORTED_WARNINGS.add((message, value))
    logger.warning(message, value)


def spell_name(spell_key: str) -> str | None:
    """The name of the spell or working a log line's key names, or None
    (:func:`_spell_of`)."""
    spell = _spell_of(spell_key)
    return spell.name if spell is not None else None


def _spell_of(spell_key: str, *, named: bool = False) -> Spell | None:
    """The spell or working a log line's key names, or None.

    Read under the loaded canon. A key the canon no longer holds (a battle
    fought under an earlier one) names nothing, so a line that would name the
    spell says what it can without it, and the gap is reported, unless the
    line has the spell ``named`` already, as a classic one always does.
    """
    try:
        return loaded_spell(spell_key)
    except KeyError:
        if not named:
            _warn_once(
                "The battle log names no spell for key %r: the loaded canon does "
                "not hold it",
                spell_key,
            )
        return None


def _cast_line(
    actor: str, spell: str, target: str | None, aimed_at: str, *, on_a_friend: bool
) -> str | None:
    """A cast's line, for one that says on whom or where, or None.

    Args:
        actor: The caster's name.
        spell: The spell's.
        target: The name of the figure it names, if it names one.
        aimed_at: Where the hex is that it is aimed at
            (``DescribedCandidate.aimed_at``), or "".
        on_a_friend: Whether the spell goes on the caster or a friend beside
            them; stored before the menu named one, it was the caster's own
            (:func:`battle.turn_menu.naming_the_caster`).
    """
    said = words().battle_log
    if aimed_at:
        return said.cast_aimed.format(name=actor, spell=spell, at=aimed_at)
    if target == actor or (on_a_friend and target is None):
        return said.cast_on_themselves.format(name=actor, spell=spell)
    if target is None:
        return None
    sentence = said.cast_on if on_a_friend else said.cast_at
    return sentence.format(name=actor, spell=spell, target=target)


def decision_play_line(
    actor: str, chosen: Mapping[str, object], names: Mapping[int, str]
) -> str:
    """The line a decision reads as in play.

    Args:
        actor: The deciding figure's name, as the event names it.
        chosen: The decision payload's chosen option.
        names: The battle's figures' names by ``BattleCombatant`` pk.

    Returns:
        The option's configured line ("Ulfa decides to attack"), a cast's with
        the figure or the hex it names ("Ulfa decides to cast Heal on Bram"),
        or the generic one ("Ulfa decides to cast spell") for an option the
        configuration does not name, or whose line needs a target or a
        spell the decision does not carry. The generic line names the option
        as the configuration keys it, without an engine's decorations
        ("(PUSH 2 MANA)"), or as printed for an option it does not know.
    """
    said = words().battle_log
    printed = str(chosen.get(OPTION_NAME_KEY) or "")
    target_pk = _combatant_id(chosen.get(TARGET_ID_KEY))
    target = names.get(target_pk) if target_pk is not None else None
    option = chosen_option(printed, said.options)
    # A cast, an anchor and a craft print the spell after the option's name;
    # a cast stored before they did carries only its key. Whether the spell
    # goes on a friend, only the key says.
    spell_key = str(chosen.get(SPELL_KEY_KEY) or "")
    if option.key is None:
        _warn_once(
            "The battle log has no line for option %r: [battle_log.options] "
            "names none it begins with, so the generic line stands in",
            printed,
        )
    else:
        line = said.options[option.key]
        spell = _spell_of(spell_key, named=bool(option.named)) if spell_key else None
        named_spell = option.named or (spell.name if spell is not None else None)
        if option.key in CAST_NAMES and named_spell:
            cast = _cast_line(
                actor,
                named_spell,
                target,
                str(chosen.get(AIMED_AT_KEY) or ""),
                on_a_friend=spell is not None and spell.friend_beside,
            )
            if cast is not None:
                return cast
        filling = {
            NAME_PLACEHOLDER: actor,
            TARGET_PLACEHOLDER: target,
            SPELL_PLACEHOLDER: named_spell,
        }
        used = {
            placeholder
            for _text, placeholder, _spec, _conversion in Formatter().parse(line)
            if placeholder
        }
        if all(filling[placeholder] is not None for placeholder in used):
            return line.format(**filling)
    named_option = (option.key or printed).lower()
    if target is None:
        return said.decision.format(name=actor, option=named_option)
    return said.decision_aimed.format(name=actor, option=named_option, target=target)


def _phase_logged_something(events: Sequence[BattleEvent], index: int) -> bool:
    """Whether the phase ``events[index]`` opens logged anything of its own.

    The engine numbers every line a phase writes with that phase, so a line
    of the banner's turn and phase, before the turn's next banner, is the
    phase's. A line filed between turns (a Game Master's ruling, phase 0)
    is not, so a banner is shown or not the same way however much of the
    turn a page has drawn; nor is the battle's verdict, which is filed under
    the turn's last phase whichever phase the fight ended in.
    """
    banner = events[index]
    for later in events[index + 1 :]:
        if later.turn != banner.turn or later.event_type == BattleEvent.PHASE:
            return False
        if later.phase == banner.phase and not _is_verdict(later):
            return True
    return False


def _is_verdict(event: BattleEvent) -> bool:
    """Whether ``event`` is the battle's victory or stalemate line."""
    payload = event.payload or {}
    return any(key in payload for key in VERDICT_KEYS)


def _is_turn_marker(event: BattleEvent) -> bool:
    """Whether ``event`` is the classic engine's marker for the next turn.

    The classic runner ends each turn's lines with ``narrate_turn`` of the
    turn to come, so the marker is filed under the turn before the one it
    names; the log heads that turn's own group when its first line lands.
    """
    return event.event_type == BattleEvent.INFO and event.message == narrate_turn(
        event.turn + 1
    )


@dataclass(frozen=True)
class LogPhase:
    """One stretch of a turn as the log prints it (tarmar-studio #364)."""

    #: The banner that heads it ("Phase 5: Actions"), or None for lines no
    #: phase wrote: a Game Master's ruling filed between turns, the battle's
    #: verdict, and every line of a classic turn, whose engine has no phases.
    banner: BattleEvent | None
    #: Its lines, the newest first.
    lines: list[BattleEvent]


def phases_newest_first(events: Sequence[BattleEvent]) -> list[LogPhase]:
    """One turn's lines as the log prints them: the newest first.

    The phases run from the last to the first, and the lines of each from the
    last to the first, with the phase's banner still above its own lines, as
    the heading it is. Every line carries ``played``, its place in the turn as
    it was played, counted from 1 over the lines (a banner is a heading and
    has none), so the numbers count down the page and say which came first.

    Only the order shown is made here: the events themselves, and everything
    else that reads them, stay oldest first.

    Args:
        events: One turn's events from :func:`readable_log`, in log order.

    Returns:
        The turn's phases, newest first; none for no events.
    """
    phases: list[LogPhase] = []
    played = 0
    for event in events:
        if event.event_type == BattleEvent.PHASE:
            phases.append(LogPhase(banner=event, lines=[]))
            continue
        played += 1
        event.played = played
        banner = phases[-1].banner if phases else None
        strays = banner is not None and (
            event.phase != banner.phase or _is_verdict(event)
        )
        if not phases or strays:
            phases.append(LogPhase(banner=None, lines=[]))
        phases[-1].lines.insert(0, event)
    return phases[::-1]


def turn_so_far(battle: Battle) -> list[BattleEvent]:
    """What the turn has done before the pause, as the log shows it (#330).

    The events a waiting battle keeps beside its menu
    (:data:`~battle.profiles.EVENTS_SO_FAR_KEY`), each made an unsaved
    ``BattleEvent`` so the log's own shaping (:func:`readable_log`) and its
    one entry template read it as they read a saved line. They carry no
    ``sequence`` and no row id: they are not rows, and the rows the turn
    writes when it finishes replace them.

    Args:
        battle: The battle.

    Returns:
        The events to show, in the turn's order; none while nobody is
        awaited, or when the turn stopped before anything happened.
    """
    pending = battle.pending_input_json or {}
    return readable_log(
        [
            BattleEvent(battle=battle, **event)
            for event in pending.get(EVENTS_SO_FAR_KEY, [])
        ]
    )


def readable_log(events: Sequence[BattleEvent]) -> list[BattleEvent]:
    """``events`` as the log shows them: decisions read as play, phases bare.

    Each decision carries ``play_line``. Each phase banner carries
    ``play_line``, its name ("Phase 5: Actions"), and ``working_tail``, the
    engine's detail after it ("" when it has none). A roll carries its
    sentence (:func:`battle.roll_lines.tell_in_full`, tarmar-studio #410).
    Every event carries ``outcome``, the roll's outcome to mark or None
    (:func:`battle.roll_outcomes.mark_outcomes`, tarmar-studio #363). A banner
    for a phase in which nothing happened is left out, and so is the classic
    engine's turn marker, which repeats the next turn's heading. The names of
    the figures aimed at are read once, and only for a log with a line that
    needs them: every caller hands over one battle's events.

    Args:
        events: One battle's events, in log order.

    Returns:
        The events to show, in the same order.
    """
    # A turn whose only line is the marker keeps it, so no turn the log holds
    # is left without its heading.
    turns_with_play = {event.turn for event in events if not _is_turn_marker(event)}
    shown = [
        event
        for index, event in enumerate(events)
        if (event.turn not in turns_with_play or not _is_turn_marker(event))
        and (
            event.event_type != BattleEvent.PHASE
            or _phase_logged_something(events, index)
        )
    ]
    decisions = [event for event in shown if event.event_type == BattleEvent.DECISION]
    names: dict[int, str] = {}
    if decisions or any(found_no_way_in(event) for event in shown):
        names = dict(
            BattleCombatant.objects.filter(battle_id=shown[0].battle_id).values_list(
                "pk", "display_name"
            )
        )
    tell_in_full(shown, names, spell_name)
    mark_outcomes(shown)
    for event in shown:
        if event.event_type == BattleEvent.PHASE:
            head, separator, detail = event.message.partition(PHASE_DETAIL_SEPARATOR)
            event.play_line = head
            event.working_tail = f"{separator}{detail}"
    for event in decisions:
        event.play_line = decision_play_line(
            event.actor, (event.payload or {}).get(CHOSEN_KEY) or {}, names
        )
    return shown
