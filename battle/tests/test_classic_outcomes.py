"""A Classic battle's lines are marked by the outcome their engine sends
(tarmar-studio #371).

The classic engine hands each line over as text. From the release that sends
outcomes, a line that tells of a to-hit, cast, save or escape roll carries
"hits", "misses", "success" or "failure" beside its sentence. The stored event
keeps that and nothing made up beside it, and the log marks the configured
words the sentence tells it in.

Most tests here stand in for what the engine says beside its lines
(:func:`classic_engine_telling`), so they hold whichever engine is installed.
The ones that read the engine's own outcomes hold the pinned engine to sending
them: the pin is the contract, so an engine that stops sending them fails here
rather than skipping (#437).
"""

import importlib.util
from dataclasses import replace
from typing import Self

from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from tarmar_engine.classic.narrative import narrate_trip

from battle import control
from battle.log_lines import readable_log
from battle.models import Battle, BattleEvent
from battle.persistence import CLASSIC_PROFILE
from battle.profiles import EVENTS_SO_FAR_KEY
from battle.roll_outcomes import (
    ATTACK_PURPOSE,
    CLASSIC_WINS,
    OUTCOME_KEY,
    PURPOSE_KEY,
    MarkedOutcome,
    marked_outcome,
)
from battle.services import (
    advance_turn,
    create_battle,
    record_player_action,
    rename_combatant,
    set_combatant_control_mode,
)
from common.test_helpers import BaseTestCase

from .classic_engine import classic_engine_telling
from .engine_purposes import PINNED_ENGINE
from .rulings_words import FIXED_WORDS, SHIPPED_WORDS, with_shipped_words
from .test_board_at_the_pause import AI_MOVES_FIRST_SEED
from .test_classic_adaptation import placed_figures
from .test_roll_outcomes import rendered

#: The pinned engine's module that sends outcomes.
ENGINE_OUTCOMES_MODULE = "tarmar_engine.classic.log_line"

#: How the engine's sentences tell of a blow, and the outcome each is of.
BLOWS_TOLD = {
    "connects for": "hits",
    "the armour turns it aside": "hits",
    "and misses": "misses",
}

#: Words for the outcomes, none of them the shipped file's.
OUTCOME_WORDS = {
    "hits": ["lands", "bites home"],
    "misses": ["whiffs"],
    "success": ["works"],
    "failure": ["flops"],
}
with_outcome_words = override_settings(
    BATTLE_RULINGS_WORDING=replace(
        FIXED_WORDS,
        battle_log=replace(FIXED_WORDS.battle_log, classic_outcomes=OUTCOME_WORDS),
    )
)


#: A seed whose two figures both land a blow and miss one in eight turns.
HIT_AND_MISS_SEED = 0

#: Seeds whose six figures include classic wizards, and the turns in which,
#: between them, they cast and fail to.
SEEDS_WITH_CASTERS = (3, 7, 15, 23)
CASTERS_TURNS = 8


class ToldLine(str):
    """A line with the outcome of its roll beside it, as the engine sends one.

    ``outcome`` has a default because a copy is made with the sentence alone
    and given its outcome after.
    """

    __slots__ = ("outcome",)

    outcome: str

    def __new__(cls, sentence: str, outcome: str = "") -> Self:
        line = super().__new__(cls, sentence)
        line.outcome = outcome
        return line


def told_by_its_sentence(line: str) -> str:
    """``line`` with the outcome its sentence tells of, for a blow's."""
    for said, outcome in BLOWS_TOLD.items():
        if said in line:
            return ToldLine(line, outcome)
    return str(line)


def told(message: str, outcome: str | None) -> BattleEvent:
    """A classic line's event, never saved."""
    return BattleEvent(
        event_type=BattleEvent.INFO,
        message=message,
        payload={} if outcome is None else {OUTCOME_KEY: outcome},
        turn=1,
    )


@with_outcome_words
class ClassicLineTest(SimpleTestCase):
    def test_the_configured_words_are_marked_where_the_sentence_has_them(self) -> None:
        for outcome, message, expected in (
            (
                "hits",
                "Ulfa (red) swings and bites home (needed 12).",
                ("Ulfa (red) swings and ", "bites home", True, " (needed 12)."),
            ),
            ("misses", "Ulfa (red) whiffs.", ("Ulfa (red) ", "whiffs", False, ".")),
            ("success", "The Blur works!", ("The Blur ", "works", True, "!")),
            ("failure", "The Blur flops.", ("The Blur ", "flops", False, ".")),
        ):
            with self.subTest(outcome=outcome):
                self.assertEqual(
                    marked_outcome(told(message, outcome)), MarkedOutcome(*expected)
                )

    def test_the_first_configured_word_a_sentence_has_is_the_one_marked(self) -> None:
        shown = marked_outcome(told("It bites home and lands.", "hits"))
        assert shown is not None
        self.assertEqual(shown.word, "lands")

    def test_a_sentence_with_none_of_the_words_has_the_first_added(self) -> None:
        shown = marked_outcome(told("Ulfa (red) grins.", "hits"))
        self.assertEqual(shown, MarkedOutcome("Ulfa (red) grins. — ", "lands", True))

    def test_the_outcome_is_the_stored_one_not_the_sentences(self) -> None:
        shown = marked_outcome(told("The blade lands.", "misses"))
        self.assertEqual(
            shown, MarkedOutcome("The blade lands. — ", "whiffs", won=False)
        )

    def test_a_line_with_no_outcome_or_an_unknown_one_is_plain(self) -> None:
        for outcome in (None, "", "shrugs"):
            with self.subTest(outcome=outcome):
                self.assertIsNone(marked_outcome(told("It lands.", outcome)))

    def test_an_event_that_says_what_it_rolled_for_is_not_read_as_classic(
        self,
    ) -> None:
        event = told("It lands.", "hits")
        event.payload[PURPOSE_KEY] = ATTACK_PURPOSE
        shown = marked_outcome(event)
        assert shown is not None
        self.assertEqual((shown.before, shown.word), ("It lands. — ", "hits"))

    def test_a_word_in_a_figures_name_or_side_is_not_marked(self) -> None:
        """A player names the figures and the sides."""
        for message, name in (
            ("lands (whiffs) swings at Ravan (red) and lands.", "lands"),
            ("Ulfa (red) lands a blow on Old lands (lands).", "Old lands"),
            ("lands (red) lands (needed 12 or less, rolled 9).", "lands"),
            ("Ulfa (red) lands (needed -1 or less, rolled 3).", "lands"),
            ("Sir lands (a+b) (red) lands.", "Sir lands (a+b)"),
        ):
            with self.subTest(message=message):
                shown = marked_outcome(
                    told(message, "hits"), ["Ulfa", "Ravan", name, "lands"]
                )
                assert shown is not None
                self.assertEqual(f"{shown.before}{shown.word}{shown.after}", message)
                verb = {
                    "lands (whiffs)": "red) and ",
                    "Ulfa (red) lands a": "Ulfa (red) ",
                    "lands (red) lands": "lands (red) ",
                    "Ulfa (red) lands (": "Ulfa (red) ",
                    "Sir lands (a+b)": "(a+b) (red) ",
                }
                (before,) = [
                    end for start, end in verb.items() if message.startswith(start)
                ]
                self.assertTrue(shown.before.endswith(before), shown.before)

    def test_a_figure_with_no_side_is_passed_over_too(self) -> None:
        """A teamless figure prints as its name alone, capital first."""
        for message, names, before in (
            (
                "Old lands swings at Wulf and lands (needed 12).",
                ["old lands", "Wulf"],
                "Old lands swings at Wulf and ",
            ),
            (
                "Wulf lands a blow on Old lands.",
                ["Wulf", "Old lands"],
                "Wulf ",
            ),
            (
                "Lands swings at lands and lands (needed 12).",
                ["Lands", "lands"],
                "Lands swings at lands and ",
            ),
            (
                "Wulf swings at lands and bites home.",
                ["Wulf", "lands"],
                "Wulf swings at lands and ",
            ),
            (
                "Bites home swings at lands and bites home.",
                ["bites home", "lands"],
                "Bites home swings at lands and ",
            ),
        ):
            with self.subTest(message=message):
                shown = marked_outcome(told(message, "hits"), names)
                assert shown is not None
                self.assertEqual(shown.before, before)
                self.assertEqual(f"{before}{shown.word}{shown.after}", message)


class ShippedOutcomeWordsTest(SimpleTestCase):
    def test_the_shipped_file_has_words_for_each_outcome(self) -> None:
        outcomes = set(SHIPPED_WORDS.battle_log.classic_outcomes)
        self.assertEqual(outcomes, {"hits", "misses", "success", "failure"})
        self.assertLess(CLASSIC_WINS, outcomes)

    @with_shipped_words
    def test_a_trip_says_its_outcome_in_the_shipped_words(self) -> None:
        """As the engine says it, and as battles saved before tarmar-engine
        v0.9.34 have it: neither line needs a word added after it.

        Only a hard Magic Fist trips a figure, so battles played from a few
        seeds may hold no such line.
        """
        (ulfa,) = placed_figures((1, "Ulfa", "red"))
        lines = [
            (str(line), line.outcome, word)
            for line, word in (
                (
                    narrate_trip(ulfa, fell=False, rolled=9, needed=12),
                    "keeps their feet",
                ),
                (narrate_trip(ulfa, fell=True, rolled=14, needed=12), "down they go"),
            )
        ]
        lines += [
            (
                "Ulfa (red) staggers under the blow but keeps its feet "
                "(needed 12 or less, rolled 9).",
                "success",
                "keeps its feet",
            ),
            (
                "The blow sweeps Ulfa (red) off its feet — down it goes "
                "(needed 12 or less to keep footing, rolled 14)!",
                "failure",
                "down it goes",
            ),
        ]
        for message, outcome, word in lines:
            with self.subTest(message=message):
                before, after = message.split(word)
                self.assertEqual(
                    marked_outcome(told(message, outcome), ["Ulfa"]),
                    MarkedOutcome(before, word, outcome == "success", after),
                )


@with_outcome_words
class ClassicBattleTest(BaseTestCase):
    """What a battle played through the app stores and shows."""

    def setUp(self) -> None:
        super().setUp()
        self.dm = self.create_dm()

    def classic_battle(self, seed: int = HIT_AND_MISS_SEED) -> Battle:
        return create_battle(
            self.dm,
            name="Classic",
            count=2,
            seed=seed,
            rules_profile=CLASSIC_PROFILE,
        )

    def played(self, battle: Battle, turns: int = 8) -> list[BattleEvent]:
        for _turn in range(turns):
            advance_turn(battle.pk)
        return list(battle.events.filter(turn__gt=0))

    def test_each_line_stores_the_outcome_beside_it_and_no_more(self) -> None:
        battle = self.classic_battle()
        with classic_engine_telling(told_by_its_sentence):
            events = self.played(battle)
        stored = []
        for event in events:
            if event.event_type != BattleEvent.INFO:
                continue
            outcome = getattr(told_by_its_sentence(event.message), "outcome", None)
            stored.append(outcome)
            with self.subTest(message=event.message):
                self.assertEqual(
                    event.payload, {OUTCOME_KEY: outcome} if outcome else {}
                )
        self.assertLessEqual({"hits", "misses", None}, set(stored))

    def test_the_sentences_are_the_same_whatever_the_engine_says_beside_them(
        self,
    ) -> None:
        """So are the dice: the outcome is only read."""
        logs = []
        for tell in (str, told_by_its_sentence):
            with classic_engine_telling(tell):
                events = self.played(self.classic_battle())
            logs.append([(event.turn, event.message) for event in events])
        self.assertEqual(*logs)

    def test_a_line_is_marked_as_it_was_told(self) -> None:
        battle = self.classic_battle()
        with classic_engine_telling(told_by_its_sentence):
            self.played(battle)
        marked = {
            event.payload[OUTCOME_KEY]: rendered(event)
            for event in readable_log(list(battle.events.all()))
            if event.outcome
        }
        self.assertIn('event-outcome is-won">lands</strong>', marked["hits"])
        self.assertIn('event-outcome is-lost">whiffs</strong>', marked["misses"])

    def test_a_figure_named_for_the_word_is_not_marked(self) -> None:
        """Its name then and its name now: a rename leaves the old lines."""
        battle = self.classic_battle()
        with classic_engine_telling(told_by_its_sentence):
            first, second = battle.combatants.order_by("pk")
            rename_combatant(battle.pk, first.pk, "misses")
            rename_combatant(battle.pk, second.pk, "Lady misses")
            self.played(battle)
            rename_combatant(battle.pk, first.pk, "Ulfa")
        words_with_misses = replace(
            SHIPPED_WORDS.battle_log, classic_outcomes={"misses": ["misses"]}
        )
        with override_settings(
            BATTLE_RULINGS_WORDING=replace(SHIPPED_WORDS, battle_log=words_with_misses)
        ):
            marked = [
                event.outcome
                for event in readable_log(list(battle.events.all()))
                if event.outcome
            ]
        self.assertTrue(marked)
        for outcome in marked:
            with self.subTest(line=f"{outcome.before}{outcome.word}{outcome.after}"):
                self.assertTrue(outcome.before.endswith("— and "))

    def test_lines_handed_over_at_a_pause_keep_their_outcomes(self) -> None:
        """A pause reads them off the state's log, and keeps them as JSON."""
        battle = self.classic_battle(seed=AI_MOVES_FIRST_SEED)
        seated = battle.combatants.order_by("pk")[0]
        with classic_engine_telling(lambda line: ToldLine(line, "success")):
            set_combatant_control_mode(battle.pk, seated.pk, control.MANUAL)
            battle, _events = advance_turn(battle.pk)
            self.assertEqual(battle.status, Battle.STATUS_AWAITING)
            battle.refresh_from_db()
            pending = battle.pending_input_json
            so_far = [
                event
                for event in pending[EVENTS_SO_FAR_KEY]
                if event["event_type"] == BattleEvent.INFO
            ]
            self.login_as(self.dm)
            page = self.client.get(reverse("battle:detail", args=[battle.pk]))
            top = pending["candidates"][0]
            battle, _events = record_player_action(
                battle.pk,
                self.dm,
                combatant_id=seated.pk,
                turn=pending["turn"],
                letter=top["letter"],
                target_id=top.get("target_id"),
                spell_key=top.get("spell_key") or "",
            )
        self.assertTrue(so_far)
        for event in so_far:
            self.assertEqual(event["payload"], {OUTCOME_KEY: "success"})
        self.assertContains(page, 'event-outcome is-won">works</strong>')
        saved = battle.events.filter(turn=1, event_type=BattleEvent.INFO)
        self.assertEqual(
            list(saved.values_list("message", flat=True))[: len(so_far)],
            [event["message"] for event in so_far],
        )
        for event in saved:
            self.assertEqual(event.payload, {OUTCOME_KEY: "success"})


@with_shipped_words
class EngineOutcomesTest(BaseTestCase):
    """The engine's own outcomes and sentences, under the shipped words."""

    def test_the_pinned_engine_sends_outcomes(self) -> None:
        self.assertIsNotNone(
            importlib.util.find_spec(ENGINE_OUTCOMES_MODULE),
            f"{PINNED_ENGINE} has no {ENGINE_OUTCOMES_MODULE}, so a Classic "
            f"battle's lines carry no outcome",
        )

    def test_the_shipped_words_have_every_outcome_the_engine_sends(self) -> None:
        engine = importlib.import_module(ENGINE_OUTCOMES_MODULE)
        self.assertEqual(
            set(SHIPPED_WORDS.battle_log.classic_outcomes), set(engine.OUTCOMES)
        )

    def test_the_engines_sentences_say_their_outcome_in_the_shipped_words(
        self,
    ) -> None:
        """None of these battles' lines needs the word added after it."""
        owner = self.create_dm()
        told_of = set()
        for seed in SEEDS_WITH_CASTERS:
            battle = create_battle(
                owner,
                name="Classic",
                count=6,
                seed=seed,
                rules_profile=CLASSIC_PROFILE,
            )
            for _turn in range(CASTERS_TURNS):
                advance_turn(battle.pk)
            for event in readable_log(list(battle.events.all())):
                # With a purpose beside it a line would be read as a Tarmar
                # one, whose words for an attack are "hit" and "miss": "hits"
                # would then be marked as a failure.
                self.assertNotIn(PURPOSE_KEY, event.payload, event.message)
                if OUTCOME_KEY not in event.payload:
                    continue
                told_of.add(event.payload[OUTCOME_KEY])
                shown = event.outcome
                with self.subTest(message=event.message):
                    self.assertEqual(
                        f"{shown.before}{shown.word}{shown.after}", event.message
                    )
        self.assertEqual(
            told_of, set(SHIPPED_WORDS.battle_log.classic_outcomes), "seeds too few"
        )
