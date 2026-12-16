"""Which rolls of the battle log succeeded, and who won initiative (#363).

A roll somebody can win or lose ends in its outcome word: "... = 11 vs INT 9
(need 9 or less) — failure". The log prints that word green and bold where
the roll succeeded for the figure that made it, red and bold where it failed
(``battle/_event.html``); the word stays, so colour is never the only signal.
A roll nobody wins or loses (damage, the fumble table, healing, a working's
magnitude) is left plain. The lines that say what a blow, a grapple, a cast or
a completed working came to are marked as their rolls are, so a reader who has
switched the dice off still sees it. A choice the board overtook before the
figure could act on it, a blow with a weapon too long for hand-to-hand among
them (#369), is marked as lost where its line says so.

The outcome is read from the event's stored payload, never from its sentence:
``purpose`` says what the roll was for and ``outcome`` how it came out, as the
Tarmar engine's ``emit_roll`` writes them, and a cast's line says whether it
succeeded in ``success``. Where the sentence prints the outcome decides only
which word is coloured, never whether it is green or red. An event without them
is plain, so a roll saved before outcomes were stored stays as it was. Nothing
here asks which rules profile wrote an event: one that carries the two keys is
marked, and where its sentence does not tell it, the word follows it.

The line after a Tarmar roll says in prose what came of it ("Wulf has no
retreat hex but keeps their feet") and carries the roll's two keys. The words
that tell it are configured for each purpose, won and lost
(``[battle_log.told_won]`` and ``[battle_log.told_lost]``).

A classic battle's line carries an ``outcome`` and no ``purpose``, since its
engine says how the roll came out and not what it was for (tarmar-studio #371).
Its sentence tells the outcome in prose, so the words to mark are configured
for each outcome (``[battle_log.classic_outcomes]``). A classic line saved
before its engine said so holds neither key and stays plain.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from tarmar_engine import actions

from .models import BattleCombatant, BattleEvent
from .true_magic_narration import WORKING
from .wording import words

#: The payload keys an outcome is read from: what a roll was for, how it came
#: out and its total, as the engine's ``emit_roll`` writes them; on the line
#: that says what a blow did, the number of the attack roll behind it; on the
#: line of a cast or a completed working, whether it succeeded, and that it was
#: a working; and on the "Movement order" line, the figures in the order they
#: move.
PURPOSE_KEY = "purpose"
OUTCOME_KEY = "outcome"
TOTAL_KEY = "total"
ATTACK_ROLL_KEY = "attack_roll"
CAST_SUCCEEDED_KEY = "success"
ORDER_KEY = "order"
#: On the line of a choice the engine refused as the figure acted, why: one of
#: the values :data:`REFUSAL_WORDS` names.
REFUSED_KEY = "stale_choice_refused"
#: On the line of a STEP INSIDE that came to nothing, why: one of the values
#: :data:`STEP_INSIDE_REFUSALS` names.
STEP_INSIDE_REFUSED_KEY = "step_inside_refused"
#: On the line of what a STEP INSIDE came to, whether the figure got in.
STEPPED_INSIDE_KEY = "stepped_inside"

#: The purposes of the rolls this module names.
ATTACK_PURPOSE = "attack"
INITIATIVE_PURPOSE = "initiative"

#: The outcome of a roll that kept hold of something: a grapple, a pushed
#: spell, a craft through a hit, a debt, an anchored Runaway.
HELD = "held"

#: What stands between a sentence and the outcome after it: on a roll, and on
#: the line that says what a blow did ("... vs TN 14): hit").
ROLL_SEPARATOR = " — "
BLOW_SEPARATOR = ": "

#: For each purpose whose roll succeeds or fails, the outcomes that are a
#: success for the figure that rolled. Any other outcome of that purpose is a
#: failure: a control roll's and a concentration roll's failures are named by
#: the canon ("Minor deviation", "Runaway"), so they cannot be listed. A
#: purpose missing here is a roll nobody wins or loses. The words are the
#: engine's, in ``tarmar_engine.engine`` and ``tarmar_rules.combat``.
WINNING_OUTCOMES: Mapping[str, frozenset[str]] = {
    ATTACK_PURPOSE: frozenset({"hit", "critical", "severe critical"}),
    "confirm": frozenset({"severe critical confirmed"}),
    "grapple attempt": frozenset({HELD, "natural 20, the hold takes"}),
    "escape": frozenset({"struggles free", "breaks away"}),
    "retreat save": frozenset({"keeps their feet"}),
    "survival": frozenset({"clings to life"}),
    "draw dagger": frozenset({"draws it"}),
    "casting": frozenset({"success"}),
    "spell aim": frozenset({"on target"}),
    "control": frozenset({HELD}),
    "concentration": frozenset({HELD}),
    "debt": frozenset({HELD}),
    "anchor": frozenset({HELD}),
    "counter": frozenset({"gets through", "counters"}),
}

#: The engine's word for how a cast came out, by whether it succeeded: its
#: casting roll's outcome, and what its cast line says.
CAST_WORDS: Mapping[bool, str] = {True: "success", False: "failure"}

#: The verb of the engine's grapple lines that says how each stored outcome
#: came out. A grapple's line says it in prose ("Wulf fails to grapple Sara"),
#: and stores the outcome of the attempt's roll under a blow's words.
GRAPPLE_VERBS: Mapping[str, str] = {
    "critical grapple": "grapples",
    "hit": "holds",
    "miss": "fails",
    "fumble": "fumbles",
}

#: The words of the engine's STEP INSIDE line that say what it came to, by
#: whether the figure got inside (#369).
STEP_INSIDE_WORDS: Mapping[bool, str] = {True: "steps inside", False: "is stopped"}

#: For each reason a STEP INSIDE comes to nothing as the figure acts, its turn
#: lost with it, the words of the engine's line that say so (#369).
STEP_INSIDE_REFUSALS: Mapping[str, str] = {
    "no_target": "no one",
    "out_of_reach": "too far",
    "already_inside": "already",
    "not_longer": "cannot",
}

#: For each reason the engine refuses a choice the board has changed under,
#: the turn lost with it, the words of its line that say so.
REFUSAL_WORDS: Mapping[str, str] = {
    actions.REFUSED_WHILE_HELD: "cannot",
    actions.REFUSED_WHILE_HOLDING: "cannot",
    actions.REFUSED_SHOT_IN_HAND_TO_HAND: "cannot",
    actions.REFUSED_LONG_WEAPON_IN_HAND_TO_HAND: "loses the attack",
    actions.REFUSED_WEAPON_LOST: "loses the attack",
}

#: The outcomes of a grapple that take hold.
GRAPPLES_HELD = frozenset({"critical grapple", "hit"})

#: The outcomes the classic engine stores for a roll that succeeded for the
#: figure that made it; "misses" and "failure" are its others. The words are
#: ``tarmar_engine.classic.log_line``'s.
CLASSIC_WINS = frozenset({"hits", "success"})

#: A figure's side as the classic engine prints it after the name, "(red)",
#: and not the roll's own brackets, "(needed 12 or less, rolled 15)".
SIDE_IN_BRACKETS = r"\((?!needed -?\d)[^)]*\)"

#: The names of a battle's figures, as its lines may print them.
type Names = Collection[str]


@dataclass(frozen=True)
class MarkedOutcome:
    """A log line split at its outcome word, for the word to be marked."""

    #: The line up to the word.
    before: str
    #: The outcome word, the only part that is coloured.
    word: str
    #: Whether the roll succeeded for the figure that made it.
    won: bool
    #: What the line says after the word.
    after: str = ""


def _judged(message: str, separator: str, outcome: str, purpose: str) -> MarkedOutcome:
    """``message`` split at ``outcome``, judged as a roll for ``purpose``.

    Args:
        message: The line.
        separator: What stands before the outcome where the line does not
            already end in it.
        outcome: The stored outcome.
        purpose: A key of :data:`WINNING_OUTCOMES`.
    """
    sentence = message.removesuffix(f"{separator}{outcome}")
    return MarkedOutcome(
        before=f"{sentence}{separator}",
        word=outcome,
        won=outcome in WINNING_OUTCOMES[purpose],
    )


def _places(message: str, word: str, start: int = 0) -> list[int]:
    """Where ``word`` stands by itself in ``message``, from ``start`` on."""
    pattern = re.compile(rf"\b{re.escape(word)}\b")
    return [place.start() for place in pattern.finditer(message, start)]


def _split_at(message: str, place: int, word: str, won: bool) -> MarkedOutcome:
    """``message`` split at the ``word`` that stands at ``place``."""
    return MarkedOutcome(message[:place], word, won, message[place + len(word) :])


def _added(message: str, word: str, won: bool) -> MarkedOutcome:
    """``message`` followed by ``word``, for a sentence that does not hold it."""
    return MarkedOutcome(f"{message}{ROLL_SEPARATOR}", word, won)


def _marked_verb(event: BattleEvent, verb: str, won: bool) -> MarkedOutcome:
    """The line of what a figure did, split at its verb.

    The verb is the first after the name of the figure that acted, which
    opens the line: the other's name follows it, and either name may hold the
    same word ("Wulf grapples and holds Who holds").
    """
    named = len(event.actor) if event.message.startswith(event.actor) else 0
    places = _places(event.message, verb, named)
    if not places:
        return _added(event.message, verb, won)
    return _split_at(event.message, places[0], verb, won)


def _grapple_outcome(event: BattleEvent, outcome: str) -> MarkedOutcome:
    """A grapple's line split at the verb that says how it came out."""
    return _marked_verb(event, GRAPPLE_VERBS[outcome], outcome in GRAPPLES_HELD)


def _cast_outcome(message: str, payload: Mapping[str, object]) -> MarkedOutcome:
    """A cast's line, or a completed working's, split at its outcome.

    A cast's is the engine's line and its word. A working's is this app's
    (``battle.true_magic_narration``), whose words are configured beside its
    sentences; one stored before those were written is still the engine's.
    The last place the word stands is the one marked, since a figure's and a
    spell's names come before it. A line that holds none of the words (a
    sentence reworded since) takes the likeliest after it.
    """
    succeeded = bool(payload[CAST_SUCCEEDED_KEY])
    spoken = [CAST_WORDS[succeeded]]
    if payload.get(WORKING):
        said = words().true_magic_log
        spoken.insert(0, said.completed_word if succeeded else said.failed_word)
    for word in spoken:
        places = _places(message, word)
        if places:
            return _split_at(message, places[-1], word, succeeded)
    return _added(message, spoken[0], succeeded)


def _without_figures(message: str, names: Names, *, sided: bool) -> str:
    """``message`` with its figures blanked out, each place keeping its length.

    The classic engine prints a teamed figure as its name and its side in
    brackets, "Wulf (Red)", a teamless one by its name alone, and the name
    that opens the line with a capital.

    Args:
        message: The line.
        names: The names the line may print.
        sided: Whether to blank only a figure printed with its side.
    """
    # The longest first, so a name is not cut where a shorter one begins it.
    ordered = sorted(filter(None, names), key=len, reverse=True)
    if not ordered:
        return message
    anywhere = "|".join(re.escape(name) for name in ordered)
    opening = "|".join(re.escape(name[0].upper() + name[1:]) for name in ordered)
    side = f" {SIDE_IN_BRACKETS}" if sided else f"(?: {SIDE_IN_BRACKETS})?"
    return re.sub(
        rf"(?:^(?:{opening})|(?<!\w)(?:{anywhere}))(?!\w){side}",
        lambda figure: "\0" * len(figure.group()),
        message,
    )


def _told_in(
    message: str, spoken: Sequence[str], otherwise: str, won: bool, names: Names
) -> MarkedOutcome:
    """A line split at the word of its own sentence that tells its outcome.

    The word is the first of ``spoken`` that the line holds outside its
    figures, since a player names a figure and may call it "Lady misses". A
    figure called "misses" and no more hides the verb with itself ("Wulf
    swings a Dagger at misses — and misses"): then the last place of any of
    the words is marked, the verb following the names in most such lines. A
    line that holds none of them has ``otherwise`` added after it.

    Args:
        message: The line.
        spoken: The words the line may tell it in, in the order to look.
        otherwise: The word for a line that tells it in none.
        won: Whether the roll succeeded for the figure that made it.
        names: The names the line may print.
    """
    searched = _without_figures(message, names, sided=False)
    for word in spoken:
        places = _places(searched, word)
        if places:
            return _split_at(message, places[0], word, won)
    searched = _without_figures(message, names, sided=True)
    hidden = [(place, word) for word in spoken for place in _places(searched, word)]
    if hidden:
        return _split_at(message, *max(hidden), won)
    return _added(message, otherwise, won)


def _classic_outcome(message: str, outcome: str, names: Names) -> MarkedOutcome:
    """A classic line split at the word it tells ``outcome`` in, a key of
    ``[battle_log.classic_outcomes]`` (:func:`_told_in`)."""
    spoken = words().battle_log.classic_outcomes[outcome]
    return _told_in(message, spoken, spoken[0], outcome in CLASSIC_WINS, names)


def _told_outcome(
    message: str, purpose: str, outcome: str, names: Names
) -> MarkedOutcome:
    """The line after a Tarmar roll split at the word it tells the outcome in.

    The engine stores the roll's purpose and outcome beside the sentence that
    says what came of it ("Wulf has no retreat hex but keeps their feet"). The
    words are configured for each purpose, won and lost; after them the
    outcome itself is looked for, since a canon names its own failures
    ("Wulf's pushed Heal: Minor deviation").

    Args:
        message: The line.
        purpose: A key of :data:`WINNING_OUTCOMES`.
        outcome: The stored outcome.
        names: The names the line may print.
    """
    log = words().battle_log
    won = outcome in WINNING_OUTCOMES[purpose]
    told = log.told_won if won else log.told_lost
    return _told_in(message, [*told.get(purpose, ()), outcome], outcome, won, names)


def _refusal_outcome(
    message: str, reason: str, words_by_reason: Mapping[str, str], names: Names
) -> MarkedOutcome | None:
    """The line of a refused choice, split at the words that say it is lost.

    They are looked for outside the figures' names, since a player names a
    figure and may call it "Cannot"; where a figure called by the very words
    hides them, the last place they stand is marked. A line that holds none of
    them, or a reason this module does not know, is plain: it says what
    happened in its own words, and nothing is added to it.

    Args:
        message: The line.
        reason: Why the engine refused the choice.
        words_by_reason: For each reason, the words of its line that say so.
        names: The names the line may print.
    """
    words_of_loss = words_by_reason.get(reason)
    if not words_of_loss:
        return None
    places = _places(
        _without_figures(message, names, sided=False), words_of_loss
    ) or _places(message, words_of_loss)
    if not places:
        return None
    return _split_at(message, places[-1], words_of_loss, won=False)


def _tells_a_classic_outcome(payload: Mapping[str, object]) -> bool:
    """Whether ``payload`` is a classic line's that tells of a roll.

    The classic engine stores how the roll came out and nothing of what it was
    for. An outcome with no words configured is not one it writes.
    """
    return (
        PURPOSE_KEY not in payload
        and ATTACK_ROLL_KEY not in payload
        and payload.get(OUTCOME_KEY) in words().battle_log.classic_outcomes
    )


def _is_marked_in_its_sentence(event: BattleEvent) -> bool:
    """Whether ``event`` is marked at a word looked for past the names in its
    sentence: a classic line that tells of a roll, the line after a Tarmar
    roll that says what came of it, or a choice refused as the figure acted."""
    payload = event.payload or {}
    if payload.get(REFUSED_KEY) or payload.get(STEP_INSIDE_REFUSED_KEY):
        return True
    if _tells_a_classic_outcome(payload):
        return True
    return (
        event.event_type != BattleEvent.ROLL
        and OUTCOME_KEY in payload
        and payload.get(PURPOSE_KEY) in WINNING_OUTCOMES
    )


def marked_outcome(event: BattleEvent, names: Names = ()) -> MarkedOutcome | None:
    """The outcome ``event`` carries, or None for a line with none to mark.

    A roll's line carries one, and so do the lines that say what came of it
    and stay on screen while the dice are hidden: what a blow did ("Wulf
    attacks Sara with Saber ...: hit"), what a grapple did ("Wulf fails to
    grapple Sara"), how a cast or a completed working came out, and what came
    of any other roll ("Wulf struggles free of Sara"). So does the line of a
    choice refused as the figure acted ("loses the attack chosen", "is too far
    from Sara to step inside"), and of a figure that got inside a longer
    weapon or was stopped outside it. A classic line tells of its roll and
    what came of it in one.

    Args:
        event: The event, saved or not.
        names: The names of the battle's figures, which a line in prose may
            print.

    Returns:
        The line split at its outcome word; None where the payload holds no
        outcome, or the roll is one nobody wins or loses.
    """
    payload = event.payload or {}
    if payload.get(REFUSED_KEY):
        return _refusal_outcome(
            event.message, payload[REFUSED_KEY], REFUSAL_WORDS, names
        )
    if payload.get(STEP_INSIDE_REFUSED_KEY):
        return _refusal_outcome(
            event.message, payload[STEP_INSIDE_REFUSED_KEY], STEP_INSIDE_REFUSALS, names
        )
    if payload.get(STEPPED_INSIDE_KEY) is not None:
        got_in = bool(payload[STEPPED_INSIDE_KEY])
        return _marked_verb(event, STEP_INSIDE_WORDS[got_in], got_in)
    if (
        event.event_type == BattleEvent.ACTION
        and payload.get(CAST_SUCCEEDED_KEY) is not None
    ):
        return _cast_outcome(event.message, payload)
    outcome = payload.get(OUTCOME_KEY)
    if not outcome:
        return None
    if payload.get(PURPOSE_KEY) in WINNING_OUTCOMES:
        purpose = payload[PURPOSE_KEY]
        if event.event_type == BattleEvent.ROLL:
            return _judged(event.message, ROLL_SEPARATOR, outcome, purpose)
        return _told_outcome(event.message, purpose, outcome, names)
    if _tells_a_classic_outcome(payload):
        return _classic_outcome(event.message, outcome, names)
    if ATTACK_ROLL_KEY not in payload:
        return None
    if event.message.endswith(f"{BLOW_SEPARATOR}{outcome}"):
        return _judged(event.message, BLOW_SEPARATOR, outcome, ATTACK_PURPOSE)
    if outcome in GRAPPLE_VERBS:
        return _grapple_outcome(event, outcome)
    return None


def initiative_rolls(events: Sequence[BattleEvent], index: int) -> dict[int, int]:
    """Whose each initiative roll of a turn is, given the line of its order.

    ``events[index]`` is the engine's "Movement order" line, which stores the
    figures' ids in the order they move. The rolls just before it name their
    figures only by the name each had then, which a rename can leave behind,
    so they are matched by place: the engine rolls for the figures in the
    order they were seated, which is the order of their ids. The match is
    checked against the totals: down the movement order they may never rise.

    Args:
        events: One battle's events, in the order they were logged.
        index: The place of a line that stores a movement order.

    Returns:
        Each figure's id with its roll's place in ``events``, in the order
        they move; empty where the order or a roll's total is not there, or
        the rolls are not all there or do not bear the order out.
    """
    order = events[index].payload[ORDER_KEY]
    if not order:
        return {}
    first = index - len(order)
    if first < 0:
        return {}
    rolls = events[first:index]
    if any(
        roll.turn != events[index].turn
        or (roll.payload or {}).get(PURPOSE_KEY) != INITIATIVE_PURPOSE
        for roll in rolls
    ):
        return {}
    seated = sorted(order)
    totals = [rolls[seated.index(figure)].payload.get(TOTAL_KEY) for figure in order]
    if None in totals or totals != sorted(totals, reverse=True):
        return {}
    return {figure: first + seated.index(figure) for figure in order}


def initiative_winner(events: Sequence[BattleEvent], index: int) -> int | None:
    """Where the initiative roll that won is, given the line of its order.

    The first to move won, whatever broke a tie (the higher adjusted DEX,
    then the lower id).

    Args:
        events: One battle's events, in the order they were logged.
        index: The place of a line that stores a movement order.

    Returns:
        The winning roll's place in ``events``; None where one figure rolled
        alone, or :func:`initiative_rolls` cannot tell whose the rolls are.
    """
    rolls = initiative_rolls(events, index)
    return next(iter(rolls.values())) if len(rolls) > 1 else None


def _figures_named(events: Sequence[BattleEvent]) -> set[str]:
    """The names the lines marked past them may print: the figures' own, and
    the actor each event was saved with, which a rename since leaves as the
    line has it.

    Args:
        events: One battle's events.

    Returns:
        The names; none, and nothing read, where no such line is among them.
    """
    if not any(_is_marked_in_its_sentence(event) for event in events):
        return set()
    roster = BattleCombatant.objects.filter(battle_id=events[0].battle_id)
    return {event.actor for event in events if event.actor} | set(
        roster.values_list("display_name", flat=True)
    )


def mark_outcomes(events: Sequence[BattleEvent]) -> None:
    """Give every event its ``outcome``, for ``battle/_event.html`` to mark.

    ``event.outcome`` is :func:`marked_outcome`'s answer, and on the roll that
    won initiative the configured words for winning it, so the line agrees
    with the "Movement order" line after it.

    Args:
        events: One battle's events, in the order they were logged.
    """
    names = _figures_named(events)
    for event in events:
        event.outcome = marked_outcome(event, names)
    for index, event in enumerate(events):
        if ORDER_KEY not in (event.payload or {}):
            continue
        winner = initiative_winner(events, index)
        if winner is not None:
            events[winner].outcome = MarkedOutcome(
                before=f"{events[winner].message}{ROLL_SEPARATOR}",
                word=words().battle_log.initiative_won,
                won=True,
            )
