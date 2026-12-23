"""The line after a Tarmar roll is marked at its own words (tarmar-studio #363).

The pinned engine stores what a roll was for and how it came out beside the
sentence that tells what came of it: "Wulf has no retreat hex but keeps their
feet". The log marks the configured words that tell it, and adds the outcome
only to a sentence that does not. The pin is the contract: an engine that
stops storing them fails here rather than skipping (#437).
"""

from dataclasses import replace

import tarmar_engine.engine as tarmar_engine_module
from django.test import SimpleTestCase, override_settings

from battle.log_lines import readable_log
from battle.models import BattleEvent
from battle.roll_outcomes import (
    OUTCOME_KEY,
    PURPOSE_KEY,
    STEP_INSIDE_REFUSED_KEY,
    WINNING_OUTCOMES,
    MarkedOutcome,
    marked_outcome,
)
from battle.services import create_battle, rename_combatant
from common.test_helpers import BaseTestCase

from .engine_purposes import PINNED_ENGINE
from .rulings_words import FIXED_WORDS, SHIPPED_WORDS, with_shipped_words
from .test_roll_outcomes import a_cast, rendered

#: The pinned engine's own function for what these lines store.
ENGINE_TELLS = "told_by"

#: The sentences the engine writes after a roll: what the roll was for, how it
#: came out, and the words of the sentence that tell it.
SENTENCES = (
    ("retreat save", "falls", "Ulfa has no retreat hex and falls", "falls"),
    (
        "retreat save",
        "keeps their feet",
        "Ulfa has no retreat hex but keeps their feet",
        "keeps their feet",
    ),
    (
        "survival",
        "clings to life",
        "Ulfa clings to life (survival save made)",
        "clings to life",
    ),
    (
        "escape",
        "still held",
        "Ulfa fails to struggle free and remains held",
        "remains held",
    ),
    ("escape", "struggles free", "Ulfa struggles free of Wulf", "struggles free"),
    (
        "escape",
        "still in",
        "Ulfa fails to disengage and remains in hand-to-hand",
        "remains in hand-to-hand",
    ),
    (
        "escape",
        "breaks away",
        "Ulfa disengages from hand-to-hand with Wulf and steps 1 hex east",
        "disengages",
    ),
    ("draw dagger", "fumbles the draw", "Ulfa fails to draw the Dagger", "fails"),
    ("draw dagger", "draws it", "Ulfa draws the Dagger", "draws"),
    (
        "concentration",
        "held",
        "Ulfa keeps their craft of Blur through the hit",
        "keeps",
    ),
    (
        "concentration",
        "Wobble",
        "Ulfa's craft of Blur is broken by the hit: Wobble",
        "is broken",
    ),
    ("control", "held", "Ulfa holds the pushed Dart", "holds"),
    ("control", "Wobble", "Ulfa's pushed Dart: Wobble", "Wobble"),
    (
        "control",
        "Torrent",
        "Dart runs away from Ulfa; the spell does not take effect",
        "runs away",
    ),
    ("debt", "held", "Ulfa holds the debt roll for Dart (3 owed)", "holds"),
    ("debt", "failed", "Ulfa fails the debt roll for Dart (3 owed)", "fails"),
    ("anchor", "held", "Ulfa anchors Wulf's Dart after 2 turn(s)", "anchors"),
    ("anchor", "failed", "Ulfa fails to anchor Wulf's Dart; it runs on", "fails"),
    (
        "counter",
        "gets through",
        "Ulfa's Dart gets through: 29 against 16",
        "gets through",
    ),
    ("counter", "countered", "Ulfa's Dart is countered: 24 against 24", "is countered"),
    ("attack", "miss", "Ulfa's Dart misses Wulf", "misses"),
    (
        "attack",
        "hit",
        "Ulfa's Dart lands 2 hexes east of where they stand and strikes nobody",
        "lands",
    ),
    (
        "attack",
        "hit",
        "Ulfa's Dart bursts 2 hexes east of where they stand and strikes Wulf",
        "bursts",
    ),
)


def after_the_roll(message: str, purpose: str, outcome: str) -> BattleEvent:
    """The event of the line after a roll, never saved."""
    return BattleEvent(
        event_type=BattleEvent.STATUS,
        message=message,
        payload={PURPOSE_KEY: purpose, OUTCOME_KEY: outcome},
        turn=1,
    )


def whole(shown: MarkedOutcome) -> str:
    """The line as it reads, its mark aside."""
    return f"{shown.before}{shown.word}{shown.after}"


@with_shipped_words
class ToldLineTest(SimpleTestCase):
    def test_each_sentence_is_marked_at_its_own_words_and_not_added_to(self) -> None:
        for purpose, outcome, message, word in SENTENCES:
            with self.subTest(message=message):
                shown = marked_outcome(after_the_roll(message, purpose, outcome))
                assert shown is not None
                self.assertEqual(whole(shown), message)
                self.assertEqual(shown.word, word)
                self.assertIs(shown.won, outcome in WINNING_OUTCOMES[purpose])

    def test_a_sentence_that_does_not_tell_it_has_the_outcome_added(self) -> None:
        shown = marked_outcome(after_the_roll("Ulfa grins", "escape", "still held"))
        self.assertEqual(shown, MarkedOutcome("Ulfa grins — ", "still held", False))

    def test_a_purpose_with_no_words_is_marked_at_its_outcome(self) -> None:
        unworded = replace(
            SHIPPED_WORDS,
            battle_log=replace(SHIPPED_WORDS.battle_log, told_won={}, told_lost={}),
        )
        with override_settings(BATTLE_RULINGS_WORDING=unworded):
            shown = marked_outcome(
                after_the_roll("Ulfa has fallen and falls", "retreat save", "falls")
            )
        self.assertEqual(shown, MarkedOutcome("Ulfa has fallen and ", "falls", False))

    def test_a_figures_name_is_not_taken_for_the_outcome(self) -> None:
        message = "Ulfa falls has no retreat hex and falls"
        shown = marked_outcome(
            after_the_roll(message, "retreat save", "falls"), {"Ulfa falls"}
        )
        self.assertEqual(
            shown, MarkedOutcome("Ulfa falls has no retreat hex and ", "falls", False)
        )

    def test_the_roll_itself_is_marked_at_its_end(self) -> None:
        """Its sentence always ends in the outcome, whatever else it holds."""
        message = "Ulfa falls back, retreat save 3d6: [5, 5, 5] = 15 — falls"
        event = after_the_roll(message, "retreat save", "falls")
        event.event_type = BattleEvent.ROLL
        shown = marked_outcome(event)
        assert shown is not None
        self.assertEqual(shown.before, message.removesuffix("falls"))

    def test_the_line_is_printed_with_its_words_marked(self) -> None:
        event = after_the_roll(
            "Ulfa has no retreat hex but keeps their feet",
            "retreat save",
            "keeps their feet",
        )
        event.outcome = marked_outcome(event)
        self.assertIn(
            'but <strong class="event-outcome is-won">keeps their feet</strong>',
            rendered(event),
        )


class ConfiguredWordsTest(SimpleTestCase):
    def test_words_are_configured_for_rolls_somebody_wins_or_loses(self) -> None:
        """A key that names no such roll would never be read."""
        log = SHIPPED_WORDS.battle_log
        for table in (log.told_won, log.told_lost):
            self.assertLessEqual(table.keys(), WINNING_OUTCOMES.keys())

    def test_changing_a_word_moves_the_mark_and_not_its_colour(self) -> None:
        words = replace(
            FIXED_WORDS,
            battle_log=replace(
                FIXED_WORDS.battle_log, told_lost={"retreat save": ["no retreat hex"]}
            ),
        )
        with override_settings(BATTLE_RULINGS_WORDING=words):
            shown = marked_outcome(
                after_the_roll(
                    "Ulfa has no retreat hex and falls", "retreat save", "falls"
                )
            )
        self.assertEqual(
            shown, MarkedOutcome("Ulfa has ", "no retreat hex", False, " and falls")
        )


@with_shipped_words
class SavedLineTest(BaseTestCase):
    def test_the_names_on_the_roster_are_passed_over(self) -> None:
        """A figure's own name, and the one it had when the line was saved."""
        battle = create_battle(self.create_dm(), name="Duel", count=2, seed=3)
        victim = battle.combatants.order_by("pk").first()
        rename_combatant(battle.pk, victim.pk, "Ulfa falls")
        for name, actor in (("Ulfa falls", ""), ("Wulf falls", "Wulf falls")):
            with self.subTest(name=name):
                line = after_the_roll(
                    f"{name} has no retreat hex and falls", "retreat save", "falls"
                )
                line.battle = battle
                line.actor = actor
                line.sequence = 1
                (shown,) = [
                    event.outcome
                    for event in readable_log([line])
                    if event.message == line.message
                ]
                self.assertEqual(shown.before, f"{name} has no retreat hex and ")

    def test_the_names_are_passed_over_in_a_refused_choice(self) -> None:
        battle = create_battle(self.create_dm(), name="Duel", count=2, seed=3)
        enemy = battle.combatants.order_by("pk").last()
        rename_combatant(battle.pk, enemy.pk, "Hurts no one")
        line = BattleEvent(
            battle=battle,
            turn=1,
            sequence=1,
            event_type=BattleEvent.INFO,
            message="Ulfa has no one to step inside of: Hurts no one is dead",
            payload={STEP_INSIDE_REFUSED_KEY: "no_target"},
        )
        (shown,) = [
            event.outcome
            for event in readable_log([line])
            if event.message == line.message
        ]
        self.assertEqual(shown.before, "Ulfa has ")


@with_shipped_words
class EngineSentencesTest(SimpleTestCase):
    def test_the_pinned_engine_stores_the_outcome_beside_the_line(self) -> None:
        self.assertTrue(
            hasattr(tarmar_engine_module, ENGINE_TELLS),
            f"{PINNED_ENGINE} has no {ENGINE_TELLS}, so it stores no outcome "
            f"beside the line after a roll",
        )

    def test_the_engines_lines_after_a_casts_rolls_need_no_word_added(self) -> None:
        told = set()
        for seed in range(40):
            for event in a_cast(seed):
                payload = event["payload"]
                if event["event_type"] == "roll" or PURPOSE_KEY not in payload:
                    continue
                shown = marked_outcome(
                    BattleEvent(
                        event_type=event["event_type"],
                        message=event["message"],
                        payload=payload,
                    )
                )
                with self.subTest(message=event["message"]):
                    assert shown is not None
                    self.assertEqual(whole(shown), event["message"])
                    told.add(payload[OUTCOME_KEY])
        self.assertIn("miss", told)

    def test_a_spell_aimed_at_a_hex_is_marked_by_whether_it_went_there(self) -> None:
        """A Missile strikes whoever is in the hex, or nobody; a Ball bursts in
        it, or goes wide and bursts elsewhere, which is told and not marked
        again (#365, #368). The fighters stand at (0, 0) and (1, 0)."""
        hits = {"fire_missile": "lands", "fire_ball": "bursts"}
        for spell, hit in hits.items():
            marked, wide = set(), 0
            for seed in range(40):
                for target_hex in ((0, 0), (1, 0), (2, 1), (-1, 2), (3, 0)):
                    for event in a_cast(seed, spell, target_hex):
                        payload = event["payload"]
                        if event["event_type"] == "roll":
                            continue
                        shown = marked_outcome(
                            BattleEvent(
                                event_type=event["event_type"],
                                message=event["message"],
                                payload=payload,
                            )
                        )
                        with self.subTest(message=event["message"]):
                            if payload.get("scattered"):
                                wide += 1
                                self.assertIsNone(shown)
                            elif PURPOSE_KEY in payload:
                                assert shown is not None
                                self.assertEqual(whole(shown), event["message"])
                                marked.add((shown.word, shown.won))
            with self.subTest(spell=spell):
                self.assertEqual(marked, {(hit, True), ("misses", False)})
                self.assertEqual(wide > 0, spell == "fire_ball")
