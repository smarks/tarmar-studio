"""A roll reads as a sentence in the battle log (tarmar-studio #410).

Run under fixed words (``rulings_words``) with a fixed opening for each roll,
so each test proves which sentence was chosen and what filled it. One class
reads the shipped words, for what a player sees.
"""

import re
from dataclasses import replace

from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings
from tarmar_engine import engine as tarmar_engine_module

from battle.log_lines import readable_log, spell_name
from battle.models import BattleEvent
from battle.roll_lines import BARE_HANDS, ROLL_KEYS, roll_line
from battle.roll_outcomes import INITIATIVE_PURPOSE, ORDER_KEY
from battle.services import advance_turn, create_battle
from common.test_helpers import BaseTestCase

from .engine_purposes import engine_purposes
from .rulings_words import FIXED_WORDS, SHIPPED_WORDS, with_shipped_words
from .test_dice_fidelity import make_runner
from .test_engine import SeededStubRoller, duel_state

ROLL_WORDS = replace(
    FIXED_WORDS,
    battle_log=replace(
        FIXED_WORDS.battle_log,
        rolls={
            purpose: f"{{name}} ({purpose})"
            for purpose in SHIPPED_WORDS.battle_log.rolls
        },
        rolls_with={
            purpose: f"{{name}} ({purpose} with {{made_with}})"
            for purpose in SHIPPED_WORDS.battle_log.rolls_with
        },
    ),
)

with_roll_words = override_settings(BATTLE_RULINGS_WORDING=ROLL_WORDS)


def a_roll(purpose: str = "attack", **changed: object) -> BattleEvent:
    """A roll as the engine logs it, Ulfa's, with ``changed`` in its payload."""
    payload: dict[str, object] = {
        "purpose": purpose,
        "specification": "1d20",
        "faces": [17],
        "modifier": 0,
        "total": 17,
        "target_number": None,
        "versus": "TN",
        "roll_under": False,
        "outcome": None,
        **changed,
    }
    return BattleEvent(
        event_type=BattleEvent.ROLL,
        actor="Ulfa",
        turn=1,
        message=f"Ulfa {purpose} as the engine has it",
        payload=payload,
    )


def an_action(actor: str = "Ulfa", turn: int = 1, **payload: object) -> BattleEvent:
    return BattleEvent(
        event_type=BattleEvent.ACTION,
        actor=actor,
        turn=turn,
        message=f"{actor} acts",
        payload=payload,
    )


def alone(event: BattleEvent) -> str | None:
    return roll_line([event], 0, spell_name)


@with_shipped_words
class ShippedSentencesTest(SimpleTestCase):
    """The lines as the repository's own words have them."""

    def test_the_lines_spencer_asked_about(self):
        """ "Fena Wolfden damage 2d6: [4, 1] = 5" and a roll to hit."""
        blow = an_action(attack_roll=3, weapon="Shortsword")
        damage = a_roll("damage", specification="2d6", faces=[4, 1], total=5)
        self.assertEqual(
            roll_line([blow, damage], 1, spell_name),
            "Ulfa rolls for damage with the Shortsword: two six-sided dice came up "
            "4 and 1, which makes 5",
        )
        self.assertEqual(
            alone(a_roll(modifier=6, total=23, target_number=15, outcome="hit")),
            "Ulfa rolls to hit: one 20-sided die came up 17, plus 6 makes 23; "
            "they needed 15 or more — hit",
        )
        self.assertEqual(
            alone(
                a_roll(
                    "casting",
                    specification="3d6",
                    faces=[4, 5, 3],
                    total=12,
                    target_number=12,
                    versus="INT",
                    roll_under=True,
                    outcome="success",
                )
            ),
            "Ulfa rolls to cast the spell: three six-sided dice came up 4, 5 and 3, "
            "which makes 12; they needed 12 or less on their INT — success",
        )


class ShippedOpeningsTest(SimpleTestCase):
    def test_every_roll_the_engine_makes_has_an_opening_and_no_other(self):
        """A roll an engine release adds fails here until it has its words."""
        purposes = engine_purposes(tarmar_engine_module, without=("payload_key",))
        self.assertTrue(purposes)
        self.assertEqual(purposes, SHIPPED_WORDS.battle_log.rolls.keys())

    def test_an_opening_that_names_what_it_was_made_with_has_a_plain_one(self):
        said = SHIPPED_WORDS.battle_log
        self.assertLessEqual(said.rolls_with.keys(), said.rolls.keys())


@with_roll_words
class RollLineTest(SimpleTestCase):
    def line_of(self, purpose: str = "attack", /, **changed: object) -> str:
        line = alone(a_roll(purpose, **changed))
        assert line is not None
        return line

    def test_the_sentence_for_each_shape_of_roll(self):
        for changed, sentence, absent in (
            # One die with nothing added: its face is the total.
            ({}, "battle_log.one_die 17 20", "dice_total"),
            ({"modifier": 2, "total": 19}, "dice_plus", "dice_total"),
            ({"modifier": -2, "total": 15}, "dice_minus", "dice_plus"),
            (
                {"specification": "2d6", "faces": [4, 1], "total": 5},
                "battle_log.several_dice two 4 common.and_word 1 six",
                "one_die",
            ),
            ({"target_number": 15}, "needed_or_more", "needed_or_less"),
            (
                {"target_number": 12, "roll_under": True},
                "battle_log.needed_or_less ",
                "needed_or_more",
            ),
            (
                {"target_number": 12, "roll_under": True, "versus": "WIS"},
                "battle_log.needed_or_less_on WIS",
                "needed_or_more",
            ),
        ):
            with self.subTest(changed=changed):
                line = self.line_of(**changed)
                self.assertIn(sentence, line)
                self.assertNotIn(absent, line)
                self.assertIn("Ulfa (attack)", line)

    def test_several_dice_with_nothing_added_say_their_total(self):
        line = self.line_of(specification="2d6", faces=[4, 1], total=5)
        self.assertIn("battle_log.dice_total", line)

    def test_a_penalty_is_taken_away_as_a_plain_number(self):
        line = self.line_of(modifier=-3, total=14)
        self.assertRegex(line, r"battle_log\.dice_minus .* 3 14 ")

    def test_the_outcome_follows_the_sentence_whoever_may_win_it(self):
        for purpose, outcome in (("attack", "hit"), ("fumble", "Drop weapon")):
            with self.subTest(purpose=purpose):
                self.assertTrue(
                    self.line_of(purpose, outcome=outcome).endswith(f" — {outcome}")
                )

    def test_a_roll_without_every_key_keeps_the_engines_message(self):
        for key in sorted(ROLL_KEYS):
            with self.subTest(without=key):
                event = a_roll()
                del event.payload[key]
                self.assertIsNone(alone(event))
                (shown,) = readable_log([event])
                self.assertEqual(shown.log_line, event.message)

    def test_a_roll_with_no_opening_keeps_the_engines_message(self):
        self.assertIsNone(alone(a_roll("a roll of a later engine")))


@with_roll_words
class MadeWithTest(SimpleTestCase):
    def damage_after(self, *earlier: BattleEvent, purpose: str = "damage") -> str:
        line = roll_line([*earlier, a_roll(purpose)], len(earlier), spell_name)
        assert line is not None
        return line

    def test_damage_names_the_weapon_of_the_blow_before_it(self):
        line = self.damage_after(
            an_action(attack_roll=1, weapon="Spear"),
            an_action(attack_roll=3, weapon="Shortsword"),
            an_action("Ravan", attack_roll=5, weapon="Club"),
            # A second damage die of a critical stands between.
            a_roll("damage"),
        )
        self.assertIn("damage with turn_menu.the_weapon Shortsword", line)

    def test_a_weapon_drawn_is_no_blow(self):
        line = self.damage_after(
            an_action(attack_roll=1, weapon="Spear"), an_action(weapon="Dagger")
        )
        self.assertIn("the_weapon Spear", line)

    def test_bare_hands_are_not_called_a_weapon(self):
        line = self.damage_after(an_action(attack_roll=1, weapon=BARE_HANDS))
        self.assertIn("damage with turn_menu.bare_hands", line)

    def test_damage_with_no_blow_before_it_this_turn_names_nothing(self):
        for earlier in (
            [],
            [an_action(turn=0, attack_roll=1, weapon="Spear")],
            [an_action("Ravan", attack_roll=1, weapon="Spear")],
            [an_action(attack_roll=1)],
        ):
            with self.subTest(earlier=earlier):
                self.assertIn("Ulfa (damage)", self.damage_after(*earlier))

    def test_a_spells_damage_aim_and_healing_name_the_spell(self):
        for purpose in ("spell damage", "spell aim", "spell scatter", "healing"):
            with self.subTest(purpose=purpose):
                line = self.damage_after(
                    an_action(spell="fire_missile", success=True), purpose=purpose
                )
                self.assertIn(f"({purpose} with Fire Missile)", line)

    def test_a_spell_the_canon_no_longer_holds_goes_unnamed(self):
        line = self.damage_after(
            an_action(spell="long_forgotten"), purpose="spell damage"
        )
        self.assertIn("Ulfa (spell damage)", line)


@with_roll_words
class InTheLogTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.battle = create_battle(
            self.create_dm(), name="Told in full", count=3, seed=42
        )

    def test_a_real_battles_every_roll_says_what_the_engine_rolled(self):
        """The shipped sentence holds each number the engine stored: every
        face, the total where it is not a lone face, and what was needed."""
        for _turn in range(4):
            advance_turn(self.battle.pk)
        events = list(self.battle.events.all())
        with with_shipped_words:
            shown = readable_log(events)
            rolls = [event for event in shown if event.event_type == BattleEvent.ROLL]
            lines = [event.log_line for event in rolls]
        self.assertGreater(len(rolls), 12)
        for event, line in zip(rolls, lines, strict=True):
            payload = event.payload
            with self.subTest(line=line):
                dice = line.partition(" came up ")[2]
                self.assertTrue(dice)
                # Read in order: the faces, what was added, the total, the
                # number needed.
                expected = [*payload["faces"]]
                if payload["modifier"]:
                    expected.append(abs(payload["modifier"]))
                if payload["modifier"] or len(payload["faces"]) > 1:
                    expected.append(payload["total"])
                if payload["target_number"] is not None:
                    expected.append(payload["target_number"])
                numbers = [int(number) for number in re.findall(r"\d+", dice)]
                self.assertEqual(numbers[: len(expected)], expected)

    def test_a_real_battles_every_roll_is_told_and_its_message_kept(self):
        for _turn in range(4):
            advance_turn(self.battle.pk)
        saved = dict(self.battle.events.values_list("pk", "message"))
        rolls = [
            event
            for event in readable_log(list(self.battle.events.all()))
            if event.event_type == BattleEvent.ROLL
        ]
        self.assertGreater(len(rolls), 12)
        damage = [event for event in rolls if event.payload["purpose"] == "damage"]
        self.assertTrue(damage)
        for event in rolls:
            with self.subTest(message=event.message):
                html = render_to_string("battle/_event.html", {"event": event})
                purpose = event.payload["purpose"]
                self.assertIn(f'data-purpose="{purpose}"', html)
                self.assertIn(f"{event.actor} ({purpose}", event.log_line)
                self.assertNotIn(event.message, html)
                self.assertEqual(event.message, saved[event.pk])
        for event in damage:
            self.assertIn("(damage with turn_menu.", event.log_line)

    def test_the_marks_stand_in_the_new_sentence(self):
        miss = a_roll(target_number=20, outcome="miss")
        first = a_roll(INITIATIVE_PURPOSE, total=5)
        second = a_roll(INITIATIVE_PURPOSE, total=3)
        order = BattleEvent(
            event_type=BattleEvent.INFO,
            turn=1,
            message="Movement order: ...",
            payload={ORDER_KEY: [1, 2]},
        )
        readable_log([miss, first, second, order])
        self.assertIn("battle_log.needed_or_more", miss.outcome.before)
        self.assertEqual((miss.outcome.word, miss.outcome.won), ("miss", False))
        self.assertTrue(first.outcome.before.startswith("battle_log.roll"))
        self.assertIsNone(second.outcome)

    def test_a_spells_rolls_are_told(self):
        state = duel_state()
        caster = state.by_id(1)
        caster.mana = 10
        caster.intelligence = caster.dexterity = 18
        caster.chosen_spell, caster.chosen_target = "fire_missile", 2
        runner, events = make_runner(state)
        runner.roller = SeededStubRoller(1)
        runner.cast_spell(caster)
        shown = readable_log(
            [
                BattleEvent(
                    battle=self.battle,
                    turn=1,
                    phase=5,
                    **{
                        key: event[key]
                        for key in ("event_type", "actor", "message", "payload")
                    },
                )
                for event in events
            ]
        )
        told = [
            event.log_line for event in shown if event.event_type == BattleEvent.ROLL
        ]
        self.assertEqual(len(told), 3)
        for line, purpose in zip(
            told, ("casting", "spell aim with", "spell damage with"), strict=True
        ):
            self.assertIn(f"({purpose}", line)

    def test_no_way_in_close_says_what_getting_in_takes(self):
        charger, enemy = self.battle.combatants.order_by("pk")[:2]
        for payload, told in (
            ({"hth_refused": True, "target": enemy.pk}, True),
            ({"grapple_refused": "no_entry", "target": enemy.pk}, True),
            ({"grapple_refused": "target_held", "target": enemy.pk}, False),
            ({"hth_refused": True, "target": 0}, False),
            ({"hth_refused": True, "target": None}, False),
        ):
            with self.subTest(payload=payload):
                event = BattleEvent(
                    battle=self.battle,
                    event_type=BattleEvent.INFO,
                    actor=charger.display_name,
                    turn=1,
                    phase=5,
                    message="finds no way in close",
                    payload=payload,
                )
                (shown,) = readable_log([event])
                self.assertEqual(
                    shown.log_line,
                    f"battle_log.no_way_in_close {charger.display_name} "
                    f"{enemy.display_name}"
                    if told
                    else event.message,
                )

    def test_a_strike_at_an_enemy_out_of_reach_is_not_said_to_reach_them(self):
        """The engine refuses it in the same words, though they never met."""
        for distance in (1, 3):
            with self.subTest(distance=distance):
                state = duel_state()
                striker, enemy = state.by_id(1), state.by_id(2)
                enemy.position = (striker.position[0] + distance, striker.position[1])
                enemy.facing = 3
                runner, events = make_runner(state)
                striker.chosen_target = enemy.combatant_id
                runner.hth_strike(striker)
                (refused,) = events
                self.assertTrue(refused["payload"]["hth_refused"])
                with with_shipped_words:
                    (shown,) = readable_log(
                        [
                            BattleEvent(
                                battle=self.battle,
                                turn=1,
                                phase=5,
                                event_type=refused["event_type"],
                                actor=refused["actor"],
                                message=refused["message"],
                                payload={
                                    **refused["payload"],
                                    "target": self.battle.combatants.first().pk,
                                },
                            )
                        ]
                    )
                    self.assertIn("right beside an enemy", shown.log_line)
                    self.assertNotIn("reaches", shown.log_line)
