"""The aide's rolls answer to the character's condition (issue #886).

Split from #840 and #839. injury-thresholds-death.md: "Down to 1/2 (but above
5) — −1 to your rolls; Between 1 and 5 — −2 to your rolls", and a character
past minus half a pool makes a survival save each turn. The sheet's attack
panel and skill check took the penalty; the aide's ``roll`` action rolled a
wounded character's dice as if unhurt, and the aide could not roll a
survival save at all.

#911 then took the injury penalty off the free-form roll again: it was
applied in a direction the model named, and a backwards one made it a bonus.
A check against a score is ``skill_check``, ``survival_save`` or
``attribute_check`` (gm/test_injured_roll_direction.py); the tests below that
pinned the direction now pin that no direction is read.
"""

import json
import math
from unittest.mock import patch

from characters import services
from characters.models import MAX_HISTORY_ENTRIES, Character
from characters.services import SURVIVAL_SAVE_FIELD, survival_save_already_rolled
from common.roles import AI_GAME_MASTER, GAME_MASTER
from common.rolling import RollRecord
from common.test_helpers import create_character

from .engine import MODE_AIDE, MODE_PLAY
from .refusal_words import refusal_words
from .roll_service import RollRequest, RollResolution, dice_line, roll_frame_payload
from .test_turn_engine_executor import ExecutorTestCase, plan
from .turn_engine import events
from .turn_engine.plan import read_plan
from .turn_engine.policy import ACTION_NAMES, TurnPolicy


def hurt_to(character: Character, *, fatigue_left: int) -> None:
    """Leave ``character`` with ``fatigue_left`` Fatigue and Body untouched."""
    fatigue = character.fatigue
    assert fatigue is not None
    character.fatigue_damage = fatigue - fatigue_left
    character.save()


def dying(character: Character) -> None:
    """Body at minus half its starting value: a survival save is due."""
    body = character.body
    assert body is not None
    character.body_damage = body + math.ceil(body / 2)
    character.save()


def rolled(total: int, request: RollRequest) -> RollResolution:
    """``request`` as though its dice came to ``total``."""
    return RollResolution(
        request=request,
        record=RollRecord(
            purpose="gm",
            specification=request.expression,
            faces=(total,),
            modifier=0,
            total=total,
            target_number=None,
            outcome=None,
        ),
    )


class TheLineCarriesNoPenaltyTest(ExecutorTestCase):
    """A free-form roll's dice line is the dice alone (#911)."""

    def test_the_line_and_frame_are_the_dice_total(self):
        request = RollRequest("3d6", roller="Dain")
        line = dice_line(rolled(10, request))
        self.assertNotIn("injured", line)
        payload = roll_frame_payload(rolled(10, request))
        self.assertNotIn("counts_as", payload)
        self.assertEqual(payload["total"], 10)

    def test_an_unhurt_roll_is_unchanged(self):
        request = RollRequest("3d6", roller="Dain")
        self.assertEqual(dice_line(rolled(10, request)), "🎲 Dain rolls 3d6: [10] = 10")
        self.assertNotIn("injury_penalty", roll_frame_payload(rolled(10, request)))


class ThePlanSaysWhichWayTest(ExecutorTestCase):
    def read(self, *actions: dict):
        return read_plan(
            json.dumps({"actions": list(actions)}),
            roster_ids={41},
            policy=TurnPolicy.for_turn(MODE_PLAY, is_game_master=False),
        )

    def test_a_direction_on_a_roll_is_not_read(self):
        # #911: the server cannot tell a right direction from a wrong one,
        # so it reads none, whatever the model writes.
        for said in ("Under", "up"):
            with self.subTest(direction=said):
                reading = self.read(
                    {
                        "action": "roll",
                        "dice": "3d6",
                        "character_id": 41,
                        "direction": said,
                    }
                )
                self.assertEqual(reading.errors, ())
                self.assertNotIn("direction", reading.actions[0].as_payload())

    def test_survival_save_is_an_action_on_a_listed_character(self):
        self.assertEqual(ACTION_NAMES[-2:], ("survival_save", "attribute_check"))
        reading = self.read({"action": "survival_save", "character_id": 41})
        self.assertEqual(reading.errors, ())
        self.assertFalse(reading.actions[0].refused)
        self.assertTrue(self.read({"action": "survival_save"}).errors)


class PlayersRollTest(ExecutorTestCase):
    game_master = False
    mode = MODE_PLAY

    def setUp(self):
        super().setUp()
        self.dain = create_character(self.user, name="Dain", constitution=12)
        self.session.characters.add(self.dain)

    def roll(self, **fields):
        outcome, *_rest = self.play(
            plan(
                {
                    "action": "roll",
                    "dice": "3d6",
                    "character_id": self.dain.pk,
                    **fields,
                }
            )
        )
        return outcome.results[0]

    def test_an_injured_characters_roll_takes_no_penalty(self):
        # #911: the penalty is the check actions' to apply, the rule's way.
        fatigue = self.dain.fatigue
        assert fatigue is not None
        hurt_to(self.dain, fatigue_left=fatigue // 2)
        result = self.roll(direction="under")
        self.assertTrue(result.ran, result.error)
        (frame,) = result.rolls
        self.assertNotIn("injury_penalty", frame)
        self.assertNotIn("counts_as", frame)
        self.assertNotIn("counts as", result.result)

    def test_a_players_injured_roll_with_no_direction_runs_first_time(self):
        # The #886 review asked again for a direction; #911 reads none, so
        # there is nothing to ask for.
        fatigue = self.dain.fatigue
        assert fatigue is not None
        hurt_to(self.dain, fatigue_left=fatigue // 2)
        outcome, yielded, _model, _turn = self.play(
            plan({"action": "roll", "dice": "3d6", "character_id": self.dain.pk})
        )
        rejected = [event for event in yielded if event.kind == events.PLAN_REJECTED]
        self.assertEqual(rejected, [])
        (result,) = outcome.results
        self.assertTrue(result.ran, result.error)
        self.assertNotIn("counts_as", result.rolls[0])

    def test_an_unhurt_players_roll_needs_no_direction(self):
        result = self.roll()
        self.assertTrue(result.ran, result.error)
        self.assertNotIn("injury_penalty", result.rolls[0])

    def test_an_unconscious_characters_roll_is_refused_for_a_player(self):
        hurt_to(self.dain, fatigue_left=0)
        result = self.roll()
        self.assertFalse(result.ran)
        self.assertIn("unconscious", result.error)

    def test_a_player_rolls_one_survival_save_for_each_state_of_the_wounds(self):
        dying(self.dain)
        with patch(
            "characters.services.roll_dice_logged",
            return_value=(9, "3d6: [3, 3, 3] = 9"),
        ):
            outcome, *_rest = self.play(
                plan({"action": "survival_save", "character_id": self.dain.pk})
            )
            first = outcome.results[0]
            outcome, *_rest = self.play(
                plan({"action": "survival_save", "character_id": self.dain.pk})
            )
            second = outcome.results[0]
        self.assertTrue(first.ran, first.error)
        self.assertIn(
            "survival save, 3d6: [3, 3, 3] = 9 vs CON 12 (need 12 or less)",
            first.result,
        )
        self.assertIn("survives this turn", first.result)
        self.assertFalse(second.ran)
        self.assertEqual(second.error, survival_save_already_rolled())
        self.dain.refresh_from_db()
        self.assertTrue(self.dain.is_alive)
        self.assertEqual(self.dain.history[-1]["field"], SURVIVAL_SAVE_FIELD)

    def test_the_chat_save_holds_a_player_past_the_history_cap(self):
        """#228: the chat's save records its pools where 50 other changes to
        the sheet cannot push them out, so the next chat save is refused."""
        dying(self.dain)
        with patch(
            "characters.services.roll_dice_logged",
            return_value=(9, "3d6: [3, 3, 3] = 9"),
        ):
            outcome, *_rest = self.play(
                plan({"action": "survival_save", "character_id": self.dain.pk})
            )
        self.assertTrue(outcome.results[0].ran, outcome.results[0].error)
        self.dain.refresh_from_db()
        condition = self.dain.condition
        assert condition is not None
        self.assertEqual(self.dain.last_survival_save_pools, condition.pools)
        for index in range(MAX_HISTORY_ENTRIES + 1):
            services.rename(self.dain.pk, f"Dain {index}", actor=self.user)
        self.dain.refresh_from_db()
        self.assertNotIn(
            SURVIVAL_SAVE_FIELD, [entry["field"] for entry in self.dain.history]
        )
        outcome, *_rest = self.play(
            plan({"action": "survival_save", "character_id": self.dain.pk})
        )
        self.assertFalse(outcome.results[0].ran)
        self.assertEqual(outcome.results[0].error, survival_save_already_rolled())


class GameMastersRollTest(ExecutorTestCase):
    game_master = True
    mode = MODE_PLAY

    def setUp(self):
        super().setUp()
        self.dain = create_character(self.user, name="Dain", constitution=12)
        self.session.characters.add(self.dain)

    def test_a_game_master_may_call_an_unconscious_characters_roll(self):
        hurt_to(self.dain, fatigue_left=0)
        outcome, *_rest = self.play(
            plan({"action": "roll", "dice": "3d6", "character_id": self.dain.pk})
        )
        result = outcome.results[0]
        self.assertTrue(result.ran, result.error)
        # Only a Game Master's account calls a roll past a refusal, so the
        # chip credits the person, not the AI (review of #198).
        self.assertIn(f"called by the {GAME_MASTER}: unconscious", result.result)
        self.assertNotIn(AI_GAME_MASTER, result.result)

    def test_a_game_masters_injured_roll_runs_and_takes_no_penalty(self):
        fatigue = self.dain.fatigue
        assert fatigue is not None
        hurt_to(self.dain, fatigue_left=fatigue // 2)
        outcome, yielded, _model, _turn = self.play(
            plan({"action": "roll", "dice": "3d6", "character_id": self.dain.pk})
        )
        self.assertFalse(
            [event for event in yielded if event.kind == events.PLAN_REJECTED]
        )
        result = outcome.results[0]
        self.assertTrue(result.ran, result.error)
        self.assertNotIn("injured", result.result)
        self.assertNotIn("injury_penalty", result.rolls[0])

    def test_the_dead_roll_nothing_for_anyone(self):
        self.dain.is_alive = False
        self.dain.save()
        outcome, *_rest = self.play(
            plan({"action": "roll", "dice": "3d6", "character_id": self.dain.pk})
        )
        self.assertFalse(outcome.results[0].ran)
        self.assertIn("dead", outcome.results[0].error)

    def test_a_game_master_may_call_another_save_and_a_failure_is_a_death(self):
        dying(self.dain)
        with patch(
            "characters.services.roll_dice_logged",
            return_value=(9, "3d6: [3, 3, 3] = 9"),
        ):
            self.play(plan({"action": "survival_save", "character_id": self.dain.pk}))
        with patch(
            "characters.services.roll_dice_logged",
            return_value=(17, "3d6: [6, 6, 5] = 17"),
        ):
            outcome, *_rest = self.play(
                plan({"action": "survival_save", "character_id": self.dain.pk})
            )
        result = outcome.results[0]
        self.assertTrue(result.ran, result.error)
        self.assertIn("fails, and dies", result.result)
        self.dain.refresh_from_db()
        self.assertFalse(self.dain.is_alive)


class AnAideRollsNoDiceUnaskedTest(ExecutorTestCase):
    """#906: a Game Master's aide rolled a check or a save nobody asked for."""

    game_master = True
    mode = MODE_AIDE

    def setUp(self):
        super().setUp()
        self.policy = TurnPolicy.for_turn(
            MODE_AIDE,
            is_game_master=True,
            latest="How is Gorn doing after the fall?",
        )
        self.gorn = create_character(self.user, name="Gorn", skills={"stealth": 3})
        self.session.characters.add(self.gorn)

    def test_a_check_a_save_and_a_roll_are_refused_and_record_nothing(self):
        dying(self.gorn)
        before = len(Character.objects.get(pk=self.gorn.pk).history)
        outcome, *_rest = self.play(
            plan(
                {
                    "action": "skill_check",
                    "character_id": self.gorn.pk,
                    "skill": "stealth",
                },
                {"action": "survival_save", "character_id": self.gorn.pk},
                {"action": "roll", "dice": "3d6", "character_id": self.gorn.pk},
                {
                    "action": "attribute_check",
                    "character_id": self.gorn.pk,
                    "attribute": "strength",
                },
            )
        )
        self.assertEqual(
            [(result.ran, result.error) for result in outcome.results],
            [(False, refusal_words().policy.aide_unasked_roll)] * 4,
        )
        self.assertEqual(len(Character.objects.get(pk=self.gorn.pk).history), before)
