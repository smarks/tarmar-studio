"""A roll's outcome word is marked as won or lost (tarmar-studio #363).

The outcome comes from the event's stored payload. These tests judge real
engine turns by their dice and hold the marks to that, hold the engine's own
vocabulary to the table that reads it, and pin which initiative roll won, what
stays plain, and the markup.

Run under fixed words (``rulings_words``), so each proves which sentence was
printed, not the shipped file's wording.
"""

import inspect
import re
from html import unescape

from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.urls import reverse
from tarmar_engine import actions
from tarmar_engine import engine as tarmar_engine_module
from tarmar_rules import combat as combat_rules

from battle.log_lines import readable_log
from battle.models import BattleEvent
from battle.persistence import CLASSIC_PROFILE
from battle.roll_outcomes import (
    ATTACK_PURPOSE,
    INITIATIVE_PURPOSE,
    ORDER_KEY,
    PURPOSE_KEY,
    REFUSAL_WORDS,
    REFUSED_KEY,
    STEP_INSIDE_REFUSALS,
    STEP_INSIDE_REFUSED_KEY,
    STEP_INSIDE_WORDS,
    STEPPED_INSIDE_KEY,
    WINNING_OUTCOMES,
    MarkedOutcome,
    mark_outcomes,
    marked_outcome,
)
from battle.services import (
    _catalog_weapon,
    advance_turn,
    create_battle,
    rename_combatant,
)
from battle.views import event_turns
from common.test_helpers import BaseTestCase

from .classic_engine import classic_engine_telling
from .engine_purposes import engine_purposes
from .rulings_words import with_fixed_words, with_shipped_words
from .test_dice_fidelity import make_runner
from .test_engine import (
    ScriptedRoller,
    SeededStubRoller,
    duel_state,
    events_of_type,
    run_one_turn,
)
from .test_event_partials import lines_played

#: The rolls nobody wins or loses. Initiative is won by the movement order,
#: not by an outcome of its own.
PLAIN_PURPOSES = frozenset(
    {
        INITIATIVE_PURPOSE,
        "fumble",
        "damage",
        "healing",
        "spell damage",
        "spell scatter",
        "working magnitude",
    }
)

#: What a failure of each purpose says in the engine, bands named by the canon
#: among them: "Minor deviation" stands for any label the engine was handed.
LOSING_OUTCOMES = {
    ATTACK_PURPOSE: ("miss", "fumble"),
    "confirm": ("not confirmed, ordinary critical",),
    "grapple attempt": ("slips free", "natural 1, fumbled"),
    "escape": ("still held", "still in"),
    "retreat save": ("falls",),
    "survival": ("dies",),
    "draw dagger": ("fumbles the draw",),
    "casting": ("failure",),
    "spell aim": ("misses",),
    "control": ("Minor deviation", "Runaway"),
    "concentration": ("Minor deviation", "Runaway"),
    "debt": ("failed",),
    "anchor": ("failed",),
    "counter": ("countered", "overcome"),
}

#: What the fixed words print for the initiative winner.
WINS_INITIATIVE = "battle_log.initiative_won"


def logged(
    event_type: str, message: str, payload: dict | None = None, *, turn: int = 1
) -> BattleEvent:
    """An event as the log reads one, never saved."""
    return BattleEvent(
        event_type=event_type, message=message, payload=payload or {}, turn=turn
    )


def rolled(purpose: str, outcome: str | None, *, total: int = 11) -> BattleEvent:
    """A roll's event, its message ending in the outcome as the engine's does."""
    message = f"Ulfa {purpose} 3d6: [5, 5, 1] = {total}"
    if outcome:
        message += f" — {outcome}"
    return logged(
        BattleEvent.ROLL,
        message,
        {"purpose": purpose, "outcome": outcome, "total": total},
    )


def initiative(
    *totals: int, order: list[int], turn: int = 1, named: str = "Figure"
) -> list[BattleEvent]:
    """The turn's initiative rolls, then the line of the movement order."""
    rolls = [
        logged(
            BattleEvent.ROLL,
            f"{named} initiative 1d6: [{total}] = {total}",
            {"purpose": INITIATIVE_PURPOSE, "outcome": None, "total": total},
            turn=turn,
        )
        for total in totals
    ]
    line = logged(
        BattleEvent.INFO, "Movement order: ...", {ORDER_KEY: order}, turn=turn
    )
    return [*rolls, line]


def winners(events: list[BattleEvent]) -> list[int]:
    """The places of the events marked as having won initiative."""
    mark_outcomes(events)
    return [
        place
        for place, event in enumerate(events)
        if event.outcome and event.outcome.word == WINS_INITIATIVE
    ]


def rendered(event: BattleEvent) -> str:
    """The event as the log prints it, whitespace squeezed."""
    return " ".join(render_to_string("battle/_event.html", {"event": event}).split())


def a_cast(
    seed: int, spell: str = "fire_missile", target_hex: tuple[int, int] | None = None
) -> list[dict]:
    """The events of one spell cast at a fighter, or at ``target_hex`` where
    one is given, its casting roll and its aim both as likely to fail as
    not."""
    state = duel_state()
    caster = state.by_id(1)
    caster.mana = 10
    caster.intelligence = caster.dexterity = 11
    caster.chosen_spell = spell
    if target_hex is None:
        caster.chosen_target = 2
    else:
        caster.chosen_letter, caster.chosen_target_hex = "h", target_hex
    runner, events = make_runner(state)
    runner.roller = SeededStubRoller(seed)
    runner.cast_spell(caster)
    return events


def succeeded_by_its_dice(payload: dict) -> bool:
    """Whether a roll met its target, judged from the dice it stored."""
    if payload["specification"] == "1d20" and payload["faces"][0] in (1, 20):
        return payload["faces"][0] == 20
    if payload["roll_under"]:
        return payload["total"] <= payload["target_number"]
    return payload["total"] >= payload["target_number"]


@with_fixed_words
class MarkedOutcomeTest(SimpleTestCase):
    def test_each_purposes_outcomes_are_won_or_lost(self):
        self.assertEqual(LOSING_OUTCOMES.keys(), WINNING_OUTCOMES.keys())
        for purpose, winning in WINNING_OUTCOMES.items():
            cases = [(outcome, True) for outcome in winning]
            cases += [(outcome, False) for outcome in LOSING_OUTCOMES[purpose]]
            for outcome, won in cases:
                with self.subTest(purpose=purpose, outcome=outcome):
                    marked = marked_outcome(rolled(purpose, outcome))
                    assert marked is not None
                    self.assertEqual(marked.word, outcome)
                    self.assertIs(marked.won, won)
                    self.assertEqual(
                        marked.before, f"Ulfa {purpose} 3d6: [5, 5, 1] = 11 — "
                    )

    def test_a_roll_nobody_wins_or_loses_is_plain(self):
        for purpose in PLAIN_PURPOSES:
            with self.subTest(purpose=purpose):
                self.assertIsNone(marked_outcome(rolled(purpose, "fumble")))

    def test_a_roll_saved_without_an_outcome_is_plain(self):
        """Its sentence is not read for one, however it ends."""
        event = rolled("casting", None)
        event.message += " — failure"
        self.assertIsNone(marked_outcome(event))
        del event.payload["outcome"]
        self.assertIsNone(marked_outcome(event))
        event.payload = None
        self.assertIsNone(marked_outcome(event))

    def test_the_line_that_says_what_a_blow_did_is_marked_as_its_roll_is(self):
        for outcome, won in (("hit", True), ("severe critical", True), ("miss", False)):
            with self.subTest(outcome=outcome):
                marked = marked_outcome(
                    logged(
                        BattleEvent.ACTION,
                        f"Ulfa attacks Ravan (d20 +3 vs TN 14): {outcome}",
                        {"attack_roll": 3, "outcome": outcome},
                    )
                )
                assert marked is not None
                self.assertEqual(
                    marked.before, "Ulfa attacks Ravan (d20 +3 vs TN 14): "
                )
                self.assertEqual((marked.word, marked.won), (outcome, won))

    def test_the_line_that_says_what_a_grapple_did_is_marked_at_its_verb(self):
        """Was: left plain, its outcome being told in prose. With the dice
        switched off that left a grapple's result with no mark at all.

        Each line is the engine's own, for each way an attempt comes out."""
        for faces, said, won in (
            ([[9]], "grapples and <strong>holds</strong> ", True),
            ([[20]], " <strong>grapples</strong> ", True),
            ([[8]], " <strong>fails</strong> to grapple ", False),
            ([[1], [2]], " <strong>fumbles</strong> the grapple ", False),
        ):
            with self.subTest(said=said):
                state = duel_state()
                state.by_id(1).chosen_target = 2
                # The way in "Entering Hand-to-Hand" asks for: a slower foe.
                state.by_id(2).movement_modifier = -1
                runner, events = make_runner(state)
                runner.roller = ScriptedRoller(faces)
                runner.attempt_grapple(state.by_id(1))
                (line,) = events_of_type(events, "action")
                marked = marked_outcome(
                    logged("action", line["message"], line["payload"])
                )
                assert marked is not None
                self.assertIs(marked.won, won)
                self.assertEqual(
                    marked.before + marked.word + marked.after, line["message"]
                )
                self.assertIn(
                    said,
                    f"{marked.before}<strong>{marked.word}</strong>{marked.after}",
                )

    def test_a_grapples_verb_is_found_between_the_two_names(self):
        """Either figure's name may hold the word. Was: the last place it
        stood, which is in the other figure's name."""
        for actor, message, outcome, before, word in (
            (
                "Wulf",
                "Wulf grapples and holds Who holds",
                "hit",
                "Wulf grapples and ",
                "holds",
            ),
            (
                "Who holds",
                "Who holds grapples and holds Wulf",
                "hit",
                "Who holds grapples and ",
                "holds",
            ),
            (
                "He who fails",
                "He who fails fails to grapple One fails",
                "miss",
                "He who fails ",
                "fails",
            ),
        ):
            with self.subTest(message=message):
                line = logged("action", message, {"outcome": outcome, "attack_roll": 3})
                line.actor = actor
                marked = marked_outcome(line)
                assert marked is not None
                self.assertEqual((marked.before, marked.word), (before, word))
                self.assertEqual(marked.before + marked.word + marked.after, message)

    def test_a_casts_line_is_marked_by_whether_it_stored_a_success(self):
        seen = set()
        for seed in range(40):
            events = a_cast(seed)
            (roll,) = [
                event["payload"]
                for event in events_of_type(events, "roll")
                if event["payload"]["purpose"] == "casting"
            ]
            (line,) = events_of_type(events, "action")
            marked = marked_outcome(logged("action", line["message"], line["payload"]))
            assert marked is not None
            with self.subTest(seed=seed, message=line["message"]):
                self.assertIs(marked.won, succeeded_by_its_dice(roll))
                self.assertEqual(marked.word, roll["outcome"])
                self.assertEqual(
                    marked.before + marked.word + marked.after, line["message"]
                )
            seen.add(marked.won)
        self.assertEqual(seen, {True, False})

    def test_a_casts_line_is_judged_by_its_payload_not_its_words(self):
        """The last place the word stands is the one marked: a figure's name
        comes before it. A sentence without it has it added."""
        payload = {"success": False, "casting_roll": 3}
        named = logged("action", "failure casts Dart: failure (no mana spent)", payload)
        marked = marked_outcome(named)
        assert marked is not None
        self.assertEqual(
            (marked.before, marked.word, marked.after, marked.won),
            ("failure casts Dart: ", "failure", " (no mana spent)", False),
        )
        other = marked_outcome(logged("action", "Ulfa casts Dart: success", payload))
        assert other is not None
        self.assertEqual(
            (other.before, other.word, other.after, other.won),
            ("Ulfa casts Dart: success — ", "failure", "", False),
        )

    def test_a_casts_line_that_stored_no_result_is_plain(self):
        for payload in ({}, {"spell": "dart"}, {"success": None}):
            with self.subTest(payload=payload):
                event = logged("action", "Ulfa casts Dart: failure", payload)
                self.assertIsNone(marked_outcome(event))

    def test_the_rest_of_a_line_follows_its_word_as_it_was(self):
        (shown,) = readable_log(
            [
                logged(
                    "action",
                    "Ulfa casts Dart: success (1 mana, 9 left)",
                    {"success": True},
                )
            ]
        )
        self.assertIn(
            'Dart: <strong class="event-outcome is-won">success</strong> (1 mana,',
            rendered(shown),
        )

    def test_an_outcome_of_no_roll_is_plain(self):
        """A line that stores an ``outcome`` but neither what was rolled nor
        the attack roll behind it is not judged as a blow."""
        event = logged(
            BattleEvent.STATUS, "The gate: miss", {"outcome": "miss", "gate": 4}
        )
        self.assertIsNone(marked_outcome(event))

    def test_an_event_with_an_outcome_is_marked_whatever_the_profile(self):
        """Nothing asks who wrote it: an ``info`` event in prose that carries
        the two keys prints the outcome after prose that does not tell it."""
        prose = "Ulfa swings at Ravan (needed 9 or less, rolled 12)."
        event = logged(
            BattleEvent.INFO, prose, {"purpose": ATTACK_PURPOSE, "outcome": "miss"}
        )
        event.outcome = marked_outcome(event)
        self.assertIn(
            f'{prose} — <strong class="event-outcome is-lost">miss</strong>',
            rendered(event),
        )

    def test_only_the_word_is_marked(self):
        (won,) = readable_log([rolled("casting", "success")])
        (lost,) = readable_log([rolled("control", "Minor deviation", total=14)])
        (plain,) = readable_log([rolled("damage", None)])
        self.assertIn(
            "Ulfa casting 3d6: [5, 5, 1] = 11 — "
            '<strong class="event-outcome is-won">success</strong>',
            rendered(won),
        )
        self.assertIn(
            '= 14 — <strong class="event-outcome is-lost">Minor deviation</strong>',
            rendered(lost),
        )
        self.assertNotIn("event-outcome", rendered(plain))

    def test_a_marked_line_is_escaped(self):
        event = rolled("casting", "success")
        event.message = event.message.replace("Ulfa", "<b>Ulfa</b>")
        (shown,) = readable_log([event])
        self.assertIn("&lt;b&gt;Ulfa&lt;/b&gt; casting", rendered(shown))


class EngineVocabularyTest(SimpleTestCase):
    """The table reads the engine's own words, so it is held to them."""

    def test_every_roll_the_engine_makes_is_won_or_lost_or_plain(self):
        """A roll an engine release adds fails here until it is placed."""
        # What a weapon is dropped for comes with a payload key, and is no roll.
        purposes = engine_purposes(tarmar_engine_module, without=("payload_key",))
        self.assertTrue(purposes)
        self.assertEqual(purposes, WINNING_OUTCOMES.keys() | PLAIN_PURPOSES)

    def test_every_winning_outcome_is_one_the_engine_writes(self):
        source = inspect.getsource(tarmar_engine_module) + inspect.getsource(
            combat_rules
        )
        for purpose, winning in WINNING_OUTCOMES.items():
            for outcome in winning:
                with self.subTest(purpose=purpose, outcome=outcome):
                    self.assertIn(f'"{outcome}"', source)

    def refusal(self, reason: str) -> dict:
        """The line the engine writes as it refuses a choice for ``reason``,
        the board having changed after the figure chose."""
        state = duel_state()
        actor, enemy = state.by_id(1), state.by_id(2)
        # Names holding the words themselves, which are not what is marked.
        actor.name, enemy.name = "Who cannot", "She loses the attack"
        actor.chosen_letter, actor.chosen_target = "j", 2
        if reason == actions.REFUSED_WHILE_HELD:
            actor.grappled_by, enemy.grappling = 2, 1
        elif reason == actions.REFUSED_WHILE_HOLDING:
            actor.grappling, enemy.grappled_by = 2, 1
        elif reason == actions.REFUSED_WEAPON_LOST:
            actor.weapon_lost_this_turn = "Great Sword"
        else:
            actor.hth_with, enemy.hth_with = [2], [1]
            actor.weapon = _catalog_weapon("great_sword")
            if reason == actions.REFUSED_SHOT_IN_HAND_TO_HAND:
                actor.weapon = _catalog_weapon("longbow")
                actor.chosen_letter = "l"
        runner, events = make_runner(state)
        runner.execute_action(actor)
        (line,) = (one for one in events if REFUSED_KEY in one["payload"])
        return line

    def test_a_choice_lost_as_the_figure_acts_is_marked_lost(self):
        """Each reason the engine gives, on the line it writes: a swing of a
        weapon too long for hand-to-hand among them (#369)."""
        reasons = {
            value for name, value in vars(actions).items() if name.startswith("REFUSED")
        }
        self.assertEqual(REFUSAL_WORDS.keys(), reasons)
        for reason in sorted(reasons):
            with self.subTest(reason=reason):
                line = self.refusal(reason)
                self.assertEqual(line["payload"][REFUSED_KEY], reason)
                event = logged("info", line["message"], line["payload"])
                marked = marked_outcome(event)
                assert marked is not None
                self.assertFalse(marked.won)
                self.assertEqual(marked.word, REFUSAL_WORDS[reason])
                self.assertEqual(
                    marked.before + marked.word + marked.after, line["message"]
                )
                self.assertIn(" chosen", marked.after)
                event.outcome = marked
                self.assertIn("is-lost", rendered(event))

    def test_a_blow_lost_to_a_long_weapon_says_which_and_why(self):
        line = self.refusal(actions.REFUSED_LONG_WEAPON_IN_HAND_TO_HAND)
        self.assertIn("Great Sword is too long to strike with", line["message"])
        self.assertEqual(line["event_type"], "info")

    def test_a_step_inside_is_marked_by_whether_it_got_in(self):
        """Past the free attack a longer weapon makes, or stopped by it, as
        the engine writes each; and with none made (#369)."""
        for got_in, faces, prone in (
            (True, [[2]], False),
            (False, [[19], [4, 4, 4]], False),
            (True, [], True),
        ):
            with self.subTest(got_in=got_in, prone=prone):
                state = duel_state()
                actor, enemy = state.by_id(1), state.by_id(2)
                # A name holding the verbs, which is not what is marked.
                actor.name = "Who steps inside is stopped"
                actor.weapon = _catalog_weapon("dagger")
                enemy.weapon = _catalog_weapon("great_sword")
                enemy.prone = prone
                actor.chosen_letter, actor.chosen_target = "y", 2
                runner, events = make_runner(state)
                runner.roller = ScriptedRoller(faces)
                runner.execute_action(actor)
                (line,) = (
                    one for one in events if STEPPED_INSIDE_KEY in one["payload"]
                )
                event = BattleEvent(
                    event_type=line["event_type"],
                    message=line["message"],
                    actor=line["actor"],
                    payload=line["payload"],
                )
                marked = marked_outcome(event)
                assert marked is not None
                self.assertIs(marked.won, got_in)
                self.assertEqual(marked.word, STEP_INSIDE_WORDS[got_in])
                self.assertEqual(marked.before, f"{actor.name} ")
                self.assertEqual(
                    marked.before + marked.word + marked.after, line["message"]
                )

    def test_a_step_inside_that_comes_to_nothing_is_marked_lost(self):
        """Each reason the engine gives as the figure acts, on its own line
        (#369): the words that say the step is lost are red."""
        reached = set()
        for reason in STEP_INSIDE_REFUSALS:
            with self.subTest(reason=reason):
                state = duel_state()
                actor, enemy = state.by_id(1), state.by_id(2)
                # Names holding the words, which are not what is marked.
                actor.name = "No one already too far"
                actor.weapon = _catalog_weapon("dagger")
                enemy.weapon = _catalog_weapon("great_sword")
                actor.chosen_letter, actor.chosen_target = "y", 2
                if reason == "no_target":
                    enemy.alive = False
                elif reason == "out_of_reach":
                    enemy.position = (actor.position[0] + 5, actor.position[1])
                elif reason == "already_inside":
                    actor.hth_with, enemy.hth_with = [2], [1]
                else:
                    enemy.weapon = _catalog_weapon("dagger")
                runner, events = make_runner(state)
                runner.execute_action(actor)
                (line,) = (
                    one for one in events if STEP_INSIDE_REFUSED_KEY in one["payload"]
                )
                reached.add(line["payload"][STEP_INSIDE_REFUSED_KEY])
                marked = marked_outcome(
                    logged("info", line["message"], line["payload"])
                )
                assert marked is not None, line["message"]
                self.assertFalse(marked.won)
                self.assertEqual(marked.word, STEP_INSIDE_REFUSALS[reason])
                self.assertTrue(marked.before.startswith(actor.name), marked.before)
                self.assertEqual(
                    marked.before + marked.word + marked.after, line["message"]
                )
        self.assertEqual(reached, set(STEP_INSIDE_REFUSALS))

    def test_a_refusal_is_not_marked_in_the_name_that_ends_it(self):
        """Some of the engine's lines name the enemy after their own words."""
        for reason, before, name in (
            ("no_target", "Wulf has ", "Hurts no one"),
            ("already_inside", "Wulf is ", "Dead already"),
        ):
            word = STEP_INSIDE_REFUSALS[reason]
            message = f"{before}{word} beside {name}"
            event = logged("info", message, {STEP_INSIDE_REFUSED_KEY: reason})
            with self.subTest(message=message):
                self.assertEqual(
                    marked_outcome(event, {"Wulf", name}),
                    MarkedOutcome(before, word, False, f" beside {name}"),
                )

    def test_a_refusal_in_other_words_is_left_as_it_is(self):
        for payload in (
            {STEP_INSIDE_REFUSED_KEY: "too_far"},
            {STEP_INSIDE_REFUSED_KEY: "out_of_reach"},
            {REFUSED_KEY: actions.REFUSED_WHILE_HELD},
            {REFUSED_KEY: "a reason of a later release"},
        ):
            with self.subTest(payload=payload):
                self.assertIsNone(marked_outcome(logged("info", "Wulf waits", payload)))

    def test_real_turns_are_marked_as_their_dice_fell(self):
        """Over many seeds of a duel's turn and of a cast: each roll with a
        target is marked by whether its dice met it, and every other roll is
        plain."""
        seen: dict[str, set[bool]] = {}
        for seed in range(40):
            duel = run_one_turn(duel_state(), SeededStubRoller(seed))
            for events in (duel, a_cast(seed)):
                for event in events_of_type(events, "roll"):
                    payload = event["payload"]
                    marked = marked_outcome(logged("roll", event["message"], payload))
                    with self.subTest(seed=seed, message=event["message"]):
                        if payload["target_number"] is None:
                            self.assertIsNone(marked)
                            continue
                        assert marked is not None
                        self.assertIs(marked.won, succeeded_by_its_dice(payload))
                        self.assertEqual(marked.before + marked.word, event["message"])
                        seen.setdefault(payload["purpose"], set()).add(marked.won)
        for purpose in (ATTACK_PURPOSE, "casting", "spell aim"):
            self.assertEqual(seen.get(purpose), {True, False}, purpose)


@with_fixed_words
class InitiativeWinnerTest(SimpleTestCase):
    def test_the_roll_of_the_first_to_move_is_marked(self):
        self.assertEqual(winners(initiative(3, 6, order=[9, 7])), [1])
        self.assertEqual(winners(initiative(6, 3, order=[7, 9])), [0])

    def test_a_tie_goes_to_whom_the_order_names(self):
        self.assertEqual(winners(initiative(5, 5, order=[9, 7])), [1])
        self.assertEqual(winners(initiative(5, 5, order=[7, 9])), [0])

    def test_of_three_or_more_the_first_to_move_alone_wins(self):
        self.assertEqual(winners(initiative(4, 2, 6, 4, order=[8, 5, 9, 6])), [2])

    def test_each_turns_order_marks_its_own_turns_roll(self):
        events = initiative(3, 6, order=[9, 7]) + initiative(6, 2, order=[7, 9], turn=2)
        self.assertEqual(winners(events), [1, 3])

    def test_a_figure_that_rolls_alone_wins_against_nobody(self):
        self.assertEqual(winners(initiative(4, order=[7])), [])

    def test_rolls_that_do_not_bear_the_order_out_mark_nobody(self):
        self.assertEqual(winners(initiative(6, 3, order=[9, 7])), [])

    def test_rolls_that_are_not_all_there_mark_nobody(self):
        self.assertEqual(winners(initiative(3, 6, order=[9, 7])[1:]), [])
        (first, second, line) = initiative(3, 6, order=[9, 7])
        first.turn = 0
        self.assertEqual(winners([first, second, line]), [])
        first.turn = 1
        first.payload = {PURPOSE_KEY: "damage", "total": 3}
        self.assertEqual(winners([first, second, line]), [])

    def test_an_order_or_a_total_that_is_missing_marks_nobody(self):
        """A line the engine would not write leaves the page standing."""
        for order in (None, []):
            with self.subTest(order=order):
                events = initiative(3, 6, order=[9, 7])
                events[-1].payload = {ORDER_KEY: order}
                self.assertEqual(winners(events), [])
        for payload in (
            {PURPOSE_KEY: INITIATIVE_PURPOSE},
            {PURPOSE_KEY: INITIATIVE_PURPOSE, "total": None},
        ):
            with self.subTest(payload=payload):
                events = initiative(3, 6, order=[9, 7])
                events[0].payload = payload
                self.assertEqual(winners(events), [])

    def test_the_winners_line_says_so_in_words(self):
        shown = readable_log(initiative(3, 6, order=[9, 7]))
        self.assertIn(
            "Figure initiative 1d6: [6] = 6 — "
            f'<strong class="event-outcome is-won">{WINS_INITIATIVE}</strong>',
            rendered(shown[1]),
        )
        self.assertNotIn("event-outcome", rendered(shown[0]))
        self.assertNotIn("event-outcome", rendered(shown[2]))


@with_fixed_words
class SavedBattleTest(BaseTestCase):
    """The marks on battles the app ran, read back from their rows."""

    def test_the_initiative_mark_agrees_with_the_movement_order(self):
        """Over several seeds, three figures each, a tie for first among
        them; and still after a rename, which the saved rolls do not follow."""
        game_master = self.create_dm()
        ties = 0
        for seed in range(1, 13):
            battle = create_battle(game_master, name="Three", count=3, seed=seed)
            advance_turn(battle.pk)
            events = list(BattleEvent.objects.filter(battle=battle))
            (line,) = [event for event in events if ORDER_KEY in event.payload]
            first = battle.combatants.get(pk=line.payload[ORDER_KEY][0])
            totals = sorted(
                event.payload["total"]
                for event in events
                if event.payload.get(PURPOSE_KEY) == INITIATIVE_PURPOSE
            )
            ties += totals[-1] == totals[-2]
            rename_combatant(battle.pk, first.pk, "Renamed Since")
            shown = [
                event
                for group in event_turns(BattleEvent.objects.filter(battle=battle))
                for event in lines_played(group)
            ]
            with self.subTest(seed=seed):
                (winner,) = [
                    event
                    for event in shown
                    if event.outcome and event.outcome.word == WINS_INITIATIVE
                ]
                self.assertEqual(winner.actor, first.display_name)
        self.assertGreater(ties, 0)

    @with_shipped_words
    def test_a_classic_battles_lines_are_unmarked_where_its_engine_sends_no_outcomes(
        self,
    ):
        """Every classic battle saved before its engine sent them is such a
        one (tarmar-studio #371)."""
        battle = create_battle(
            self.create_dm(),
            name="Classic",
            count=2,
            seed=7,
            rules_profile=CLASSIC_PROFILE,
        )
        with classic_engine_telling(str):
            for _turn in range(4):
                advance_turn(battle.pk)
        events = list(BattleEvent.objects.filter(battle=battle))
        shown = readable_log(events)
        self.assertTrue(shown)
        for event in shown:
            with self.subTest(message=event.message):
                self.assertIsNone(event.outcome)
                html = rendered(event)
                self.assertNotIn("event-outcome", html)
                if event.event_type == BattleEvent.INFO:
                    self.assertIn(" ".join(event.message.split()), unescape(html))

    @with_shipped_words
    def test_a_classic_battles_page_is_newest_first_and_unmarked_without_outcomes(
        self,
    ):
        """Both profiles' logs read the latest turn first (tarmar-studio #364).
        An engine that sends no outcomes leaves nothing to mark (#371)."""
        owner = self.create_dm()
        battle = create_battle(
            owner, name="Classic", count=2, seed=7, rules_profile=CLASSIC_PROFILE
        )
        with classic_engine_telling(str):
            for _turn in range(3):
                advance_turn(battle.pk)
        self.login_as(owner)
        page = self.client.get(reverse("battle:detail", args=[battle.pk]))
        self.assertNotContains(page, "event-outcome")
        html = page.content.decode()
        turns = [
            int(turn) for turn in re.findall(r'"turn-group" data-turn="(\d+)"', html)
        ]
        self.assertEqual(turns[:3], [3, 2, 1])
        for turn in turns:
            with self.subTest(turn=turn):
                section = html.split(f'"turn-group" data-turn="{turn}"')[1]
                section = section.split("</section>")[0]
                lines = re.findall(r'<li value="(\d+)" id="event-(\d+)"', section)
                self.assertEqual(
                    [int(number) for number, _sequence in lines],
                    list(range(len(lines), 0, -1)),
                )
                sequences = [int(sequence) for _number, sequence in lines]
                self.assertEqual(sequences, sorted(sequences, reverse=True))
