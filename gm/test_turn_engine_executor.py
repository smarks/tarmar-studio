"""Running plan actions against the character records (issue #590)."""

import json
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from decimal import Decimal
from unittest.mock import patch

from characters import services
from characters.constants import CHARACTER_ATTRIBUTE_FIELDS
from characters.models import Character
from characters.purse import format_purse, given_by_game_master
from characters.refusal_words import refusal_words as characters_words
from common.test_helpers import BaseTestCase, create_character, says, sentence_parts

from .engine import MODE_AIDE, MODE_PLAY
from .models import (
    CampaignState,
    GMEvent,
    GMSession,
    GMTurnRecord,
    SceneEntity,
    SessionCharacter,
    StoryThread,
    SupplyItem,
)
from .refusal_words import refusal_words
from .testing import (
    a_mapped_place,
    add_character,
    gm_replies,
    recorded,
    with_fixed_gm_refusals,
)
from .turn_engine import events
from .turn_engine.engine import TurnEngine, TurnRequest
from .turn_engine.executor import RecordsExecutor
from .turn_engine.model import FakeModel
from .turn_engine.plan import NewCharacter, PlannedAction, read_plan
from .turn_engine.policy import (
    REASON_ACTION_UNREADABLE,
    REFUSAL_REASON,
    TurnPolicy,
)
from .turn_engine.state import refusal_lines, settled_refusals


def not_enough_coin() -> str:
    """The fixed opening of the purse's refusal, in the configured words."""
    return sentence_parts(characters_words().purse.not_enough)[0]


def plan(*actions: dict) -> str:
    return json.dumps({"actions": list(actions)})


class ExecutorTestCase(BaseTestCase):
    """A session, an executor for it, and a way to run a plan through a turn."""

    game_master = True
    mode = MODE_AIDE

    def setUp(self):
        super().setUp()
        self.user = self.create_dm() if self.game_master else self.create_user()
        self.session = GMSession.objects.create(
            user=self.user, name="s", mode=self.mode
        )
        self.policy = TurnPolicy.for_turn(self.mode, is_game_master=self.game_master)

    def executor(self, session=None, turn_id=None) -> RecordsExecutor:
        return RecordsExecutor(
            self.policy,
            self.session if session is None else session,
            ensure_session=lambda: self.session,
            actor=self.user,
            turn_id=turn_id,
        )

    def play(self, raw_plan: str, *, session=None, narration="Done.", replan=None):
        """Run a whole turn whose plan is ``raw_plan``.

        Args:
            replan: The second planning reply, for a turn whose first plan is
                rejected and asked again (issue #614).

        Returns:
            ``(outcome, events, model, turn)``.
        """
        # The session is set as gm/turn_record.py sets it, so records that
        # hang off the turn -- rulings, threads, and the refusals a later
        # turn reads back (issue #614) -- are reachable from the session.
        turn = GMTurnRecord.objects.create(
            user=self.user,
            session=self.session if session is None else session,
            outcome="running",
            mode=self.mode,
            # As gm_stream records it: the authority the turn was taken with,
            # which the refusal memory is keyed by (issue #835).
            is_game_master=self.policy.is_game_master,
        )
        replies = (
            [raw_plan, narration] if replan is None else [raw_plan, replan, narration]
        )
        model = FakeModel(replies)
        # The turn is passed as the view passes it, so records that point at
        # the turn that made them (rulings, threads) are exercised here too.
        executor = self.executor(session, turn_id=turn.pk)
        engine = TurnEngine(
            model,
            events.DatabaseSink(turn.pk),
            executor,
            started_at=time.monotonic(),
            budget_seconds=60,
        )
        generator = engine.run(
            TurnRequest(
                policy=self.policy,
                prefix=[{"role": "system", "content": "S"}],
                latest="go",
                commit=lambda text: self.session.pk,
            )
        )
        yielded = []
        while True:
            try:
                yielded.append(next(generator))
            except StopIteration as stop:
                return stop.value, yielded, model, turn

    def characters(self):
        return list(self.session.attached_characters())


class GameMasterActionsTest(ExecutorTestCase):
    def test_twins_with_stated_scores_are_two_records_in_one_plan(self):
        outcome, yielded, model, turn = self.play(
            plan(
                {
                    "action": "record_attributes",
                    "new_character": {"name": "Twain", "label": "the brother"},
                    "all": 18,
                },
                {
                    "action": "record_attributes",
                    "new_character": {"name": "Thread"},
                    "all": 18,
                },
            )
        )

        twain, thread = self.characters()
        self.assertEqual((twain.name, thread.name), ("Twain", "Thread"))
        for character in (twain, thread):
            self.assertEqual(
                {getattr(character, name) for name in CHARACTER_ATTRIBUTE_FIELDS}, {18}
            )
        self.assertEqual(
            SessionCharacter.objects.get(character=twain).label, "the brother"
        )
        self.assertTrue(
            all(result.ran for result in outcome.results),
            [result.error for result in outcome.results],
        )
        narrate = model.requests[1][-1]["content"]
        self.assertIn(f"- id {twain.pk}: Twain (the brother)", narrate)
        # The background start_character rolled is named with it (#754).
        self.assertIn(
            f"Twain (the brother) is a new character, id {twain.pk}, with a rolled "
            f"background: {twain.background_summary}. Twain (the brother): all six "
            "attributes recorded as 18.",
            narrate,
        )
        frames = [
            event.payload["frame"] for event in yielded if event.kind == events.ACTION
        ]
        self.assertEqual([frame["ran"] for frame in frames], [True, True])
        stored = GMEvent.objects.filter(turn=turn, kind=events.ACTION)
        self.assertEqual(stored.count(), 2)
        self.assertTrue(all(event.visible for event in stored))

    def test_years_can_follow_a_character_started_in_the_same_plan(self):
        outcome, yielded, model, _turn = self.play(
            plan(
                {
                    "action": "record_attributes",
                    "new_character": {"name": "Twain"},
                    "all": 18,
                },
                {
                    "action": "play_years",
                    "character_id": "twain",
                    "track": "laborer",
                    "years": 2,
                },
            )
        )

        (twain,) = self.characters()
        self.assertGreaterEqual(twain.experience_years, 1)
        years = outcome.results[1]
        self.assertTrue(years.ran)
        self.assertTrue(
            years.procedure["lines"][0].startswith("⚙️ laborer year 1 survival: 3d6")
        )
        self.assertIn("Survival check: 3d6 rolled", years.result)
        statuses = [
            event.payload["status"] for event in yielded if event.kind == events.STATUS
        ]
        self.assertIn("playing years of experience for Twain", statuses)

    def test_a_refused_first_change_creates_no_character(self):
        outcome, *_rest = self.play(
            plan(
                {
                    "action": "record_attributes",
                    "new_character": {"name": "Giant"},
                    "all": 40,
                },
                {
                    "action": "play_years",
                    "character_id": "Giant",
                    "track": "laborer",
                    "years": 1,
                },
            )
        )

        self.assertEqual(self.characters(), [])
        self.assertFalse(Character.objects.filter(name="Giant").exists())
        first, second = outcome.results
        self.assertIn("between 1 and", first.error)
        self.assertIn(
            refusal_words().executor.not_created.format(ref="Giant"), second.error
        )
        self.assertTrue(
            first.procedure["lines"][0].startswith(
                "⚙️ Not done: recording attributes for Giant, because"
            )
        )

    def test_every_character_action_changes_the_record(self):
        character = add_character(self.session, recorded("Gorn"))
        character.is_alive = False
        character.death_cause = "a fall"
        character.save()
        with patch("characters.services.roll_expression", return_value=([3, 4], 7)):
            outcome, *_rest = self.play(
                plan(
                    {"action": "revive_character", "character_id": character.pk},
                    {"action": "roll_fatigue", "character_id": character.pk},
                    {
                        "action": "add_equipment",
                        "character_id": character.pk,
                        "item": "rope",
                        "quantity": 2,
                    },
                    {
                        "action": "rename_character",
                        "character_id": character.pk,
                        "name": "Gorn the Second",
                    },
                    {
                        "action": "set_background",
                        "character_id": character.pk,
                        "provenance": "Merchant",
                        "location": "city",
                        "wealth": "rich",
                    },
                    {
                        "action": "spend_skill_points",
                        "character_id": character.pk,
                        "skill": "Sword",
                        "points": 2,
                    },
                    {"action": "roll_attributes", "character_id": character.pk},
                )
            )

        character.refresh_from_db()
        self.assertTrue(character.is_alive)
        self.assertEqual(character.fatigue_roll, 7)
        # Stored as the sheet stores a custom item (#927).
        self.assertEqual(
            character.equipment,
            [
                {
                    "item_id": "custom",
                    "name": "rope",
                    "category": "gear",
                    "weight": 0.0,
                    "cost": 0.0,
                    "quantity": 2,
                    "in_pack": False,
                    "notes": "",
                }
            ],
        )
        self.assertEqual(character.name, "Gorn the Second")
        self.assertEqual(
            (character.provenance_class, character.location, character.wealth_level),
            ("merchant", "City", "Rich"),
        )
        self.assertEqual(character.skills.get("sword"), 2)
        self.assertEqual(
            SessionCharacter.objects.get(character=character).game_master_skill_points,
            2,
        )
        self.assertEqual([result.ran for result in outcome.results], [True] * 7)
        self.assertIn("granted by the Game Master", outcome.results[5].note)
        self.assertIn("rolled the six attributes", outcome.results[6].note)
        self.assertIn("strength: 3d6: [", character.dice_log)

    def test_removing_takes_the_character_out_of_the_session(self):
        character = add_character(self.session, {"name": "Temp"})

        outcome, *_rest = self.play(
            plan({"action": "remove_character", "character_id": character.pk})
        )

        self.assertEqual(self.characters(), [])
        self.assertIn("removed Temp from this session", outcome.results[0].note)

    def test_rules_refusals_are_reported_in_words(self):
        character = add_character(self.session, {"name": "Blank"})

        outcome, *_rest = self.play(
            plan(
                {
                    "action": "play_years",
                    "character_id": character.pk,
                    "track": "laborer",
                    "years": 1,
                },
                {
                    "action": "set_background",
                    "character_id": character.pk,
                    "wealth": "Loaded",
                },
                {
                    "action": "rename_character",
                    "character_id": character.pk,
                    "name": "<b>",
                },
                {"action": "roll_fatigue", "character_id": 999},
            )
        )

        years, background, rename, stranger = outcome.results
        self.assertIn("six core attributes", years.error)
        self.assertIn("wealth_level must be one of", background.error)
        self.assertIn("Name may contain", rename.error)
        self.assertIn(
            refusal_words().executor.no_such_character.format(id=999), stranger.error
        )
        self.assertFalse(any(result.ran for result in outcome.results))
        self.assertIn(
            "Not done: playing years of experience for Blank, because", years.result
        )

    def test_a_character_that_vanished_mid_turn_is_refused(self):
        character = add_character(self.session, {"name": "Ghost"})
        executor = self.executor()
        (action,) = read_plan(
            plan({"action": "roll_fatigue", "character_id": character.pk}),
            roster_ids={character.pk},
            policy=self.policy,
        ).actions
        recorded_events = []

        with patch("characters.services.changing", side_effect=Character.DoesNotExist):
            result = executor.run(action, recorded_events.append)

        self.assertEqual(result.error, refusal_words().executor.character_gone)
        self.assertEqual(len(recorded_events), 1)

    def test_dice_are_rolled_and_shown_without_changing_anyone(self):
        character = add_character(self.session, recorded("Gorn"))

        outcome, yielded, model, _turn = self.play(
            plan(
                {
                    "action": "roll",
                    "dice": "3d6 x2",
                    "purpose": "a test of nerve",
                    "character_id": character.pk,
                },
                {"action": "roll", "dice": "0d6"},
            )
        )

        rolls = [event.payload for event in yielded if event.kind == events.ROLL]
        self.assertEqual(len(rolls), 3)
        self.assertTrue(
            rolls[0]["line"].startswith("🎲 Gorn rolls 3d6 for a test of nerve: [")
        )
        nerve, broken = outcome.results
        self.assertTrue(nerve.ran)
        self.assertEqual(len(nerve.rolls), 2)
        self.assertFalse(broken.ran)
        self.assertTrue(broken.error)
        self.assertIn(
            "Gorn rolls 3d6 for a test of nerve", model.requests[1][-1]["content"]
        )

    def test_a_question_is_passed_on_not_run(self):
        outcome, yielded, model, turn = self.play(
            plan({"action": "ask_gm", "question": "Which track?"})
        )

        self.assertFalse(outcome.results[0].ran)
        self.assertIn(
            "Question to ask first: Which track?", model.requests[1][-1]["content"]
        )
        self.assertFalse(GMEvent.objects.get(turn=turn, kind=events.ACTION).visible)

    def test_the_first_action_of_a_new_session_creates_it(self):
        created = []

        def ensure():
            created.append(True)
            return self.session

        executor = RecordsExecutor(
            self.policy, None, ensure_session=ensure, actor=self.user
        )
        self.assertEqual(executor.roster(), [])
        (action,) = read_plan(
            plan(
                {
                    "action": "record_attributes",
                    "new_character": {"label": "the sister"},
                    "all": 12,
                }
            ),
            roster_ids=set(),
            policy=self.policy,
        ).actions

        result = executor.run(action, lambda event: None)

        self.assertTrue(result.ran)
        self.assertEqual(created, [True])
        self.assertEqual(executor.label(action), "recording attributes for the sister")
        self.assertEqual(len(executor.roster()), 1)


class GameMasterOriginChangeTest(ExecutorTestCase):
    """A Game Master's plan that moves a rolled character's Origin rolls
    literacy again against the new one (#741), as the sheet does."""

    def test_set_background_rerolls_literacy(self):
        character = add_character(self.session, recorded("Gorn", score=10))
        character.location = "Village"
        character.literacy_roll = 9
        character.literacy_rolled = True
        character.save()

        with patch(
            "characters.services.roll_literacy_logged",
            return_value=(5, "3d6: [1, 1, 3] = 5"),
        ):
            outcome, *_rest = self.play(
                plan(
                    {
                        "action": "set_background",
                        "character_id": character.pk,
                        "location": "rural",
                    }
                )
            )

        self.assertTrue(outcome.results[0].ran, outcome.results[0].error)
        character.refresh_from_db()
        self.assertEqual((character.location, character.literacy_roll), ("Rural", 5))
        self.assertEqual(character.literacy_result, "Literate (rolled 5 ≤ 10 − 4)")
        self.assertEqual(character.history[-1]["field"], "literacy_roll")


class PlayerActionsTest(ExecutorTestCase):
    game_master = False
    mode = MODE_PLAY

    def test_a_players_session_buys_catalog_gear_from_the_purse(self):
        """The #757 review ruling: for a player, add_equipment is a purchase."""
        character = add_character(self.session, recorded("Buyer"))
        character.starting_coin = 100
        character.save()
        outcome, *_rest = self.play(
            plan(
                {
                    "action": "add_equipment",
                    "character_id": character.pk,
                    "item": "broadsword",
                    "quantity": 1,
                },
                {
                    "action": "add_equipment",
                    "character_id": character.pk,
                    "item": "chainmail",
                    "quantity": 1,
                },
            )
        )

        character.refresh_from_db()
        self.assertEqual(character.purse, 20)
        self.assertEqual(
            character.equipment, [{"item_id": "broadsword", "quantity": 1}]
        )
        bought, refused = outcome.results
        self.assertTrue(bought.ran)
        self.assertTrue(says(refused.error, characters_words().purse.not_enough))

    def test_a_players_stated_scores_are_refused_and_nobody_is_created(self):
        outcome, yielded, model, _turn = self.play(
            plan(
                {
                    "action": "record_attributes",
                    "new_character": {"name": "Bob"},
                    "all": 18,
                }
            )
        )

        self.assertEqual(self.characters(), [])
        self.assertEqual(
            outcome.results[0].error, refusal_words().policy.player_stated_scores
        )
        self.assertIn("This message is from a player", model.requests[1][-1]["content"])
        self.assertIn(
            refusal_words().policy.player_stated_scores,
            model.requests[1][-1]["content"],
        )

    def test_a_player_rolls_attributes_and_fatigue_once(self):
        outcome, *_rest = self.play(
            plan(
                {"action": "roll_attributes", "new_character": {"name": "Bob"}},
                {"action": "roll_fatigue", "character_id": "Bob"},
                {"action": "roll_fatigue", "character_id": "Bob"},
                {"action": "roll_attributes", "character_id": "Bob"},
            )
        )

        (bob,) = self.characters()
        self.assertTrue(bob.is_complete)
        self.assertEqual(
            [result.ran for result in outcome.results], [True, True, False, False]
        )
        self.assertIn("only a Game Master can roll again", outcome.results[2].error)
        self.assertIn("The attributes are already recorded", outcome.results[3].error)

    def test_a_player_cannot_move_the_origin_under_a_rolled_literacy_check(self):
        """The Origin lock (#741) holds in a player's session as on the sheet:
        set_background is open to players, and moved a rolled-illiterate
        Village character to City, where the same roll read as literate."""
        character = add_character(self.session, recorded("Gorn", score=10))
        character.location = "Village"
        character.literacy_roll = 9
        character.literacy_rolled = True
        character.save()

        outcome, _yielded, model, _turn = self.play(
            plan(
                {
                    "action": "set_background",
                    "character_id": character.pk,
                    "location": "city",
                }
            )
        )

        self.assertFalse(outcome.results[0].ran)
        self.assertEqual(outcome.results[0].error, services.origin_fixed_reason())
        self.assertIn(services.origin_fixed_reason(), model.requests[1][-1]["content"])
        character.refresh_from_db()
        self.assertEqual((character.location, character.literacy_roll), ("Village", 9))
        self.assertFalse(character.is_literate)

    def test_a_player_cannot_choose_over_a_rolled_origin(self):
        """A rolled Origin is final for a player (#970) in a session as on the
        sheet: set_background goes through change_field, which refuses it."""
        character = add_character(self.session, recorded("Gorn"))
        character.location = "Rural"
        # The roll's line and its record, as the roll leaves them (#157).
        character.dice_log = "Location: d100=80 -> Rural"
        character.record_roll("location")
        character.save()

        outcome, _yielded, model, _turn = self.play(
            plan(
                {
                    "action": "set_background",
                    "character_id": character.pk,
                    "location": "city",
                }
            )
        )

        reason = services.roll_fixed_reason("location")
        self.assertFalse(outcome.results[0].ran)
        self.assertEqual(outcome.results[0].error, reason)
        self.assertIn(reason, model.requests[1][-1]["content"])
        character.refresh_from_db()
        self.assertEqual(character.location, "Rural")

    def test_a_stated_origin_at_creation_is_recorded_as_a_choice(self):
        """A plan that states a new character's Origin starts it unrolled, so
        set_background records the stated one as a choice (#860: "a stated
        Origin is recorded, not rolled"), which stays the player's until
        literacy; the roll that is final for a player (#970) never happens."""
        with patch("characters.dice.roll_d100", side_effect=[40, 3, 50]) as d100:
            outcome, *_rest = self.play(
                plan(
                    {"action": "roll_attributes", "new_character": {"name": "Wren"}},
                    {
                        "action": "set_background",
                        "new_character_ref": "Wren",
                        "location": "village",
                    },
                )
            )

        character = Character.objects.get(user=self.user, name="Wren")
        self.assertEqual([result.ran for result in outcome.results], [True, True])
        # Provenance (class, detail) and wealth: no Origin roll among them.
        self.assertEqual(d100.call_count, 3)
        self.assertEqual(character.location, "Village")
        self.assertTrue(character.location_recorded)
        self.assertNotIn("Location: d100=", character.dice_log)
        self.assertTrue(character.provenance_recorded and character.wealth_recorded)
        self.assertEqual(character.origin_skill, "street smarts")
        self.assertIn("the Origin the plan states", outcome.results[0].result)
        self.assertIn(
            "background already recorded as stated: origin Village",
            outcome.results[1].result,
        )
        self.assertTrue(
            services.can_set_field(character, "location", is_game_master=False)
        )
        services.update_field(character.pk, "location", "Rural")
        character.refresh_from_db()
        self.assertEqual(character.location, "Rural")

    def test_a_refused_part_does_not_take_the_stated_origin_back(self):
        """The board's procedure_authority run: a player's plan names a whole
        background, the provenance and wealth parts are the Game Master's, so
        the set_background is refused as one change. The stated Origin was
        recorded as the character was made, so it stands, and the literacy
        roll after it is made against it rather than refused."""
        with patch("characters.dice.roll_d100", side_effect=[40, 3, 50]):
            outcome, *_rest = self.play(
                plan(
                    {"action": "roll_attributes", "new_character": {"name": "Wren"}},
                    {
                        "action": "set_background",
                        "new_character_ref": "Wren",
                        "provenance": "Commoner",
                        "location": "City",
                        "wealth": "Subsistence",
                    },
                    {"action": "roll_literacy", "new_character_ref": "Wren"},
                )
            )

        character = Character.objects.get(user=self.user, name="Wren")
        self.assertEqual(
            [result.ran for result in outcome.results], [True, False, True]
        )
        self.assertEqual(character.location, "City")
        self.assertTrue(character.location_recorded)
        self.assertTrue(character.literacy_rolled)
        self.assertEqual(character.wealth_level, "Moderate")

    def test_a_refused_set_background_states_no_origin(self):
        """A set_background the plan reader marked refused will not run, so
        the Origin it names is not recorded; the character's is rolled. No
        policy refuses a player's set_background today, so the refusal is
        set here as the reader sets one (dataclasses.replace)."""
        making, stating = read_plan(
            plan(
                {"action": "roll_attributes", "new_character": {"name": "Wren"}},
                {
                    "action": "set_background",
                    "new_character_ref": "Wren",
                    "location": "village",
                },
            ),
            roster_ids=set(),
            policy=self.policy,
        ).actions
        actions = (making, replace(stating, refusal="refused before it ran"))
        executor = self.executor()

        executor.begin(actions)
        with patch("characters.dice.roll_d100", side_effect=[40, 3, 80, 50]):
            results = [executor.run(action, lambda event: None) for action in actions]

        character = Character.objects.get(user=self.user, name="Wren")
        self.assertEqual([result.ran for result in results], [True, False])
        self.assertEqual(character.location, "Rural")
        self.assertIn("Location: d100=80 -> Rural", character.dice_log)

    def test_a_plan_that_states_no_origin_rolls_it_and_the_roll_is_final(self):
        """No set_background naming a location: the Origin is rolled as the
        creation page rolls it, and a player may not choose over it later."""
        with patch("characters.dice.roll_d100", side_effect=[40, 3, 80, 50]):
            outcome, *_rest = self.play(
                plan(
                    {"action": "roll_attributes", "new_character": {"name": "Wren"}},
                    {
                        "action": "set_background",
                        "new_character_ref": "Wren",
                        "wealth": "moderate",
                    },
                )
            )

        character = Character.objects.get(user=self.user, name="Wren")
        self.assertEqual(character.location, "Rural")
        self.assertIn("Location: d100=80 -> Rural", character.dice_log)
        self.assertIn("a rolled background", outcome.results[0].result)
        with self.assertRaisesMessage(
            services.CharacterChangeError, services.roll_fixed_reason("location")
        ):
            services.update_field(character.pk, "location", "City")

    def test_a_later_plans_origin_is_refused_over_the_creation_roll(self):
        """The Origin rolled when an earlier plan made the character is the
        player's one roll; naming another later is choosing over it."""
        with patch("characters.dice.roll_d100", side_effect=[40, 3, 80, 50]):
            self.play(
                plan({"action": "roll_attributes", "new_character": {"name": "Wren"}})
            )
        character = Character.objects.get(user=self.user, name="Wren")

        outcome, *_rest = self.play(
            plan(
                {
                    "action": "set_background",
                    "character_id": character.pk,
                    "location": "village",
                }
            )
        )

        self.assertEqual(
            outcome.results[0].error, services.roll_fixed_reason("location")
        )
        character.refresh_from_db()
        self.assertEqual(character.location, "Rural")

    def test_a_player_cannot_revive(self):
        character = add_character(self.session, recorded("Gorn"))
        outcome, *_rest = self.play(
            plan({"action": "revive_character", "character_id": character.pk})
        )
        self.assertIn(refusal_words().policy.game_master_only, outcome.results[0].error)


class CampaignStateTest(ExecutorTestCase):
    """Where the party is, who and what is in play (issue #579).

    Driven through a whole turn, because the point of the issue is that these
    change only through the plan -- never from prose, and never from what the
    model remembers of a transcript it can no longer see.
    """

    def state(self):
        return CampaignState.objects.get(session=self.session)

    def test_the_party_moves_and_the_clock_runs(self):
        self.play(
            plan(
                {"action": "move_party", "place": "the well beneath Farport"},
                {"action": "advance_time", "days": 2, "time_of_day": "evening"},
            )
        )

        state = self.state()
        self.assertEqual(state.place, "the well beneath Farport")
        self.assertEqual((state.day, state.time_of_day), (3, "evening"))

    def test_supplies_are_a_row_each_and_change_one_at_a_time(self):
        """The free-text line could not spend torches without risking the rope."""
        self.play(
            plan(
                {"action": "adjust_supplies", "item": "torches", "amount": "3"},
                {
                    "action": "adjust_supplies",
                    "item": "rope",
                    "amount": "40ft",
                    "note": "hemp",
                },
            )
        )

        self.play(plan({"action": "adjust_supplies", "item": "Torches", "amount": "1"}))

        carried = list(SupplyItem.objects.filter(session=self.session))
        self.assertEqual([item.name for item in carried], ["torches", "rope"])
        self.assertEqual(carried[0].amount, "1")
        self.assertEqual((carried[1].amount, carried[1].note), ("40ft", "hemp"))

    def test_a_note_survives_a_change_of_amount(self):
        self.play(
            plan(
                {
                    "action": "adjust_supplies",
                    "item": "rations",
                    "amount": "4 days",
                    "note": "shared between them",
                }
            )
        )

        self.play(
            plan({"action": "adjust_supplies", "item": "rations", "amount": "2 days"})
        )

        rations = SupplyItem.objects.get(session=self.session, name="rations")
        self.assertEqual(
            (rations.amount, rations.note), ("2 days", "shared between them")
        )

    def test_the_last_of_a_thing_takes_its_row_away(self):
        self.play(plan({"action": "adjust_supplies", "item": "torches", "amount": "1"}))

        self.play(plan({"action": "adjust_supplies", "item": "torches", "spent": True}))

        self.assertFalse(SupplyItem.objects.filter(session=self.session).exists())

    def test_spending_what_they_never_carried_is_refused(self):
        outcome, *_rest = self.play(
            plan({"action": "adjust_supplies", "item": "torches", "spent": True})
        )

        self.assertIn(
            refusal_words().executor.not_carrying.format(item="torches"),
            outcome.results[0].error,
        )
        self.assertFalse(SupplyItem.objects.filter(session=self.session).exists())

    def test_the_clock_only_ever_moves_forward_by_what_it_was_given(self):
        self.play(plan({"action": "advance_time", "days": 1}))
        self.play(plan({"action": "advance_time", "days": 1}))

        self.assertEqual(self.state().day, 3)

    def test_a_mapped_place_is_recognised_and_an_invented_one_is_marked(self):
        place = a_mapped_place()
        self.play(plan({"action": "move_party", "place": place}))
        mapped = self.state().place_key

        self.play(plan({"action": "move_party", "place": "Grandma's cellar"}))

        self.assertTrue(mapped, f"{place} is in the gazetteer and should be keyed")
        self.assertEqual(self.state().place_key, "")
        self.assertIn("not a mapped place", self.state().where)

    def test_an_npc_is_recorded_once_and_updated_in_place(self):
        self.play(
            plan(
                {
                    "action": "record_npc",
                    "name": "Mother Vane",
                    "where": "the Farport shrine",
                    "wants": "the box sealed",
                    "condition": "wary",
                }
            )
        )
        self.play(
            plan(
                {
                    "action": "record_npc",
                    "name": "mother vane",
                    "condition": "grateful",
                }
            )
        )

        people = SceneEntity.objects.filter(
            session=self.session, kind=SceneEntity.PERSON
        )
        self.assertEqual(people.count(), 1, "the same person twice is one record")
        vane = people.get()
        self.assertEqual(vane.condition, "grateful")
        self.assertEqual(vane.wants, "the box sealed", "what it did not say is kept")

    def test_the_box_keeps_the_state_it_was_given(self):
        """The Game Master's complaint, as a test (session 36).

        The box was on a ledge, then chained, then fused to the rock, with
        nothing in between that would have changed it. Now a turn that says
        where it is does not quietly forget what state it is in, and the
        state the narration is handed is the state that was recorded.
        """
        self.play(
            plan(
                {
                    "action": "record_object",
                    "name": "iron box",
                    "where": "a stone ledge above the water",
                    "condition": "resting loose, unfastened",
                }
            )
        )

        _outcome, _yielded, model, _turn = self.play(
            plan(
                {
                    "action": "record_object",
                    "name": "iron box",
                    "where": "the well floor",
                }
            )
        )

        box = SceneEntity.objects.get(session=self.session, name="iron box")
        self.assertEqual(box.where, "the well floor")
        self.assertEqual(box.condition, "resting loose, unfastened")
        # And the narrating call was told so, rather than left to remember.
        narrate = model.requests[-1][-1]["content"]
        self.assertIn("iron box", narrate)
        self.assertIn("resting loose, unfastened", narrate)

    def test_a_thing_and_a_person_do_not_share_a_name(self):
        self.play(plan({"action": "record_object", "name": "Shadow"}))

        _outcome, yielded, _model, _turn = self.play(
            plan({"action": "record_npc", "name": "Shadow"})
        )

        refusals = [
            event.payload["frame"]["error"]
            for event in yielded
            if event.kind == events.ACTION
            and "frame" in event.payload
            and not event.payload["frame"].get("ran")
        ]
        self.assertTrue(refusals)
        self.assertIn(
            refusal_words().executor.already_recorded_as.format(
                name="Shadow", kind="thing"
            ),
            refusals[0],
        )
        self.assertEqual(SceneEntity.objects.filter(session=self.session).count(), 1)

    def test_a_thread_is_opened_and_closed(self):
        self.play(plan({"action": "open_thread", "text": "the Sleeper must not wake"}))
        thread = StoryThread.objects.get(session=self.session)

        self.play(
            plan(
                {
                    "action": "resolve_thread",
                    "thread_id": thread.pk,
                    "resolution": "they sealed it with blood",
                }
            )
        )

        thread.refresh_from_db()
        self.assertTrue(thread.resolved)
        self.assertEqual(thread.resolution, "they sealed it with blood")
        self.assertIsNotNone(thread.resolved_at)

    def test_a_thread_that_is_not_open_is_sent_back_to_the_model(self):
        """A code guarantee rather than another prompt bullet (issue #627).

        The model planned ``resolve_thread`` with an invented id after
        putting the party's oath inside an NPC's ``condition`` field instead
        of opening a thread for it. Refusing the action left the narration
        free to say the promise was kept with nothing recording it, so a
        thread id the session does not hold now makes the plan unreadable:
        the model is asked once more, told the ids it may actually close,
        and told to open one when there are none.
        """
        _outcome, yielded, _model, _turn = self.play(
            plan({"action": "resolve_thread", "thread_id": 4321}),
            replan=plan({"action": "open_thread", "text": "seal the iron box"}),
        )

        rejected = [
            event.payload for event in yielded if event.kind == events.PLAN_REJECTED
        ]
        self.assertTrue(rejected)
        said = " ".join(rejected[0]["errors"])
        self.assertIn("there is no thread 4321", said)
        self.assertIn("no open threads", said)
        self.assertIn("open_thread", said)
        self.assertEqual(StoryThread.objects.filter(session=self.session).count(), 1)

    def test_the_open_thread_ids_are_named_when_there_are_some(self):
        for text in ("the Sleeper must not wake", "the debt to Vane"):
            StoryThread.objects.create(session=self.session, text=text)
        open_ids = sorted(
            StoryThread.objects.filter(session=self.session).values_list(
                "pk", flat=True
            )
        )

        _outcome, yielded, _model, _turn = self.play(
            plan({"action": "resolve_thread", "thread_id": 4321}),
            replan=plan(),
        )

        rejected = [
            event.payload for event in yielded if event.kind == events.PLAN_REJECTED
        ]
        said = " ".join(rejected[0]["errors"])
        self.assertIn(f"{open_ids[0]}, {open_ids[1]}", said)

    MOVE = {"action": "move_party", "place": "the shrine steps"}

    def test_closing_a_closed_thread_is_dropped_quietly(self):
        """Asked about a kept promise, the model closed it again (issue #222).

        Read as no plan, the re-ask returned the same plan and the turn ran
        nothing. The thread is already closed, which is what the action
        asks for, so it is dropped: no refusal in the chat or for the next
        turn, a note in the turn's record, and the rest of the plan runs.
        """
        thread = StoryThread.objects.create(
            session=self.session,
            text="seal the iron box",
            resolved=True,
            resolution="sealed in the well",
        )

        outcome, yielded, model, _turn = self.play(
            plan({"action": "resolve_thread", "thread_id": thread.pk}, self.MOVE)
        )

        self.assertFalse(outcome.plan_unreadable)
        self.assertEqual(len(model.requests), 2, "planned once, then narrated")
        self.assertEqual([action.action for action in outcome.actions], ["move_party"])
        self.assertEqual([result.ran for result in outcome.results], [True])
        self.assertEqual(self.state().place, "the shrine steps")
        refusals = [
            event
            for event in yielded
            if event.kind == events.ACTION and not event.payload.get("ran")
        ]
        self.assertEqual(refusals, [], "no Not done chip")
        self.assertEqual(self.executor().refused(), [])
        (planned,) = [event for event in yielded if event.kind == events.PLAN]
        self.assertIn(
            f"thread {thread.pk} is already closed", planned.payload["set_aside"][0]
        )
        thread.refresh_from_db()
        self.assertEqual(thread.resolution, "sealed in the well")

    @with_fixed_gm_refusals
    def test_an_unknown_thread_asked_twice_costs_only_that_action(self):
        """The evidence of #222: an id no thread had, nothing open, the same
        plan back from the re-ask. The second reading refuses the close and
        runs the move."""
        kept = StoryThread.objects.create(
            session=self.session, text="seal the iron box", resolved=True
        )
        never = kept.pk + 1000
        twice = plan({"action": "resolve_thread", "thread_id": never}, self.MOVE)

        outcome, yielded, model, _turn = self.play(twice, replan=twice)

        rejected = [event for event in yielded if event.kind == events.PLAN_REJECTED]
        self.assertEqual(len(rejected), 1, "asked again once, as before")
        self.assertIn("already closed", " ".join(rejected[0].payload["errors"]))
        self.assertFalse(outcome.plan_unreadable)
        self.assertEqual(len(model.requests), 3, "plan, replan, narrate")
        closing, moving = outcome.results
        self.assertFalse(closing.ran)
        self.assertEqual(
            closing.error, refusal_words().executor.no_open_thread.format(id=never)
        )
        self.assertTrue(moving.ran)
        self.assertEqual(self.state().place, "the shrine steps")

    @with_fixed_gm_refusals
    def test_a_thread_refusal_is_not_read_back_once_a_thread_opens(self):
        """A thread refusal can go false, so the next turns never read it.

        "There is no open thread N" stops being true when a thread opens or
        a Game Master reopens one by hand; held in the refusals the state
        block lists, it would tell the model not to close a thread it may.
        """
        twice = plan({"action": "resolve_thread", "thread_id": 4321})
        self.play(twice, replan=twice)
        self.play(plan({"action": "open_thread", "text": "find the key"}))

        _outcome, _yielded, model, _turn = self.play(plan())

        self.assertEqual(self.executor().refused(), [])
        planning = model.requests[0][-1]["content"]
        self.assertNotIn("resolve_thread:", planning)
        self.assertNotIn(
            refusal_words().executor.no_open_thread.format(id=4321), planning
        )

    def test_a_narration_echoing_the_plan_runs_nothing_twice(self):
        """The echo of a plan that closed a thread and awarded XP is no plan.

        Dropping only the repeated close would have awarded the XP again;
        read strictly, the closed thread makes the whole echo unreadable, so
        the follow-up is dropped (#222 review, #603).
        """
        gorn = create_character(self.user, name="Gorn")
        self.session.characters.add(gorn)
        thread = StoryThread.objects.create(session=self.session, text="the bounty")
        SupplyItem.objects.create(session=self.session, name="torches", amount="3")
        echoed = plan(
            {"action": "resolve_thread", "thread_id": thread.pk},
            {"action": "award_xp", "character_id": gorn.pk, "xp": 50},
            {"action": "adjust_supplies", "item": "torches", "spent": True},
        )

        outcome, _yielded, model, _turn = self.play(
            echoed, narration="Paid, and the torches burned out. " + echoed
        )

        self.assertEqual(len(model.requests), 2, "the echo is not a plan to run")
        self.assertEqual(len(outcome.actions), 3)
        self.assertTrue(
            all(result.ran for result in outcome.results),
            [result.error for result in outcome.results],
        )
        gorn.refresh_from_db()
        self.assertEqual(gorn.total_xp, 50, "awarded once")

    def test_a_narration_repeating_a_closed_thread_is_not_run_again(self):
        """The follow-up a narration carries closes nothing twice (#834)."""
        thread = StoryThread.objects.create(
            session=self.session, text="seal the iron box", resolved=True
        )
        closing = plan({"action": "resolve_thread", "thread_id": thread.pk})

        outcome, _yielded, model, _turn = self.play(
            plan(), narration="It is sealed. " + closing
        )

        self.assertEqual(outcome.actions, ())
        self.assertEqual(len(model.requests), 2, "the repeat is not a plan to run")

    def test_a_thread_closed_between_planning_and_running_is_still_refused(self):
        """The race the plan check cannot see: it closed while the turn ran."""
        thread = StoryThread.objects.create(
            session=self.session, text="the Sleeper must not wake", resolved=True
        )

        result = self.executor().run(
            PlannedAction(action="resolve_thread", thread_id=thread.pk),
            lambda _event: None,
        )

        self.assertFalse(result.ran)
        self.assertIn(
            refusal_words().executor.no_open_thread.format(id=thread.pk), result.error
        )

    def test_an_opened_thread_remembers_the_turn_that_opened_it(self):
        _outcome, _yielded, _model, turn = self.play(
            plan({"action": "open_thread", "text": "find the key"})
        )

        self.assertEqual(
            StoryThread.objects.get(session=self.session).opened_turn_id, turn.pk
        )

    def test_the_campaign_reaches_the_planning_call_too(self):
        """Not only the narration: the plan is made knowing where they are."""
        self.play(plan({"action": "move_party", "place": "the well beneath Farport"}))

        _outcome, _yielded, model, _turn = self.play(plan())

        planning = model.requests[0][-1]["content"]
        self.assertIn("the well beneath Farport", planning)


class NarratedPlanTestCase(ExecutorTestCase):
    """A turn whose narration carries a plan, and what that plan did."""

    def play_two(
        self, raw_plan: str, narration: str | Callable[[], str], then: str = "Done."
    ):
        """A turn whose narration carries a plan, and the reply that follows.

        ``narration`` may be a callable, written when it is asked for, to
        name a character the first plan started by the id it was given.
        """
        turn = GMTurnRecord.objects.create(
            user=self.user, session=self.session, outcome="running", mode=self.mode
        )
        model = FakeModel(_Deferred(raw_plan, narration, then))
        engine = TurnEngine(
            model,
            events.DatabaseSink(turn.pk),
            self.executor(turn_id=turn.pk),
            started_at=time.monotonic(),
            budget_seconds=60,
        )
        generator = engine.run(
            TurnRequest(
                policy=self.policy,
                prefix=[{"role": "system", "content": "S"}],
                latest="go",
                commit=lambda text: self.session.pk,
            )
        )
        yielded = []
        while True:
            try:
                yielded.append(next(generator))
            except StopIteration as stop:
                return stop.value, yielded, model, engine

    def narration_plans(self) -> list[dict]:
        """The payloads of the plans this turn's narration carried."""
        return [
            payload
            for payload in GMEvent.objects.filter(kind=events.PLAN).values_list(
                "payload", flat=True
            )
            if payload.get("from") == "narration"
        ]


class PlanWrittenIntoTheNarrationTest(NarratedPlanTestCase):
    """A plan the model writes while narrating still runs (issue #603).

    The model sometimes answers with the plan it wanted to run next instead
    of planning it -- most often after seeing results it wants to act on.
    Suppressing the text keeps the machinery off the player's screen; before
    this, it also meant the actions never ran and the turn recorded nothing.
    """

    def test_the_actions_in_it_run(self):
        outcome, _yielded, _model, _engine = self.play_two(
            plan(),
            "To begin, I will note where we are.\n\n"
            + plan({"action": "move_party", "place": "the well beneath Farport"}),
        )

        self.assertEqual(
            CampaignState.objects.get(session=self.session).place,
            "the well beneath Farport",
        )
        self.assertEqual([action.action for action in outcome.actions], ["move_party"])

    def test_the_player_never_sees_the_plan(self):
        outcome, yielded, _model, _engine = self.play_two(
            plan(),
            "Noting it.\n" + plan({"action": "move_party", "place": "Farport"}),
            then="The party stands in Farport.",
        )

        self.assertNotIn("actions", outcome.narration)
        self.assertEqual(outcome.narration, "The party stands in Farport.")
        tokens = "".join(
            event.payload["token"] for event in yielded if event.kind == events.TOKEN
        )
        self.assertNotIn('{"actions"', tokens)

    def test_the_narration_is_written_again_knowing_what_ran(self):
        """The player reads a reply that accounts for the follow-up."""
        _outcome, _yielded, model, _engine = self.play_two(
            plan(),
            "Noting it.\n" + plan({"action": "move_party", "place": "Farport"}),
        )

        self.assertEqual(len(model.requests), 3, "plan, narrate, narrate again")
        last = model.requests[-1][-1]["content"]
        self.assertIn("Farport", last)

    def test_only_one_follow_up_a_turn(self):
        """A second leak is dropped: a follow-up is not a loop."""
        _outcome, _yielded, model, engine = self.play_two(
            plan(),
            "Noting it.\n" + plan({"action": "move_party", "place": "Farport"}),
            then="Still going.\n"
            + plan({"action": "move_party", "place": "Elsewhere"}),
        )

        self.assertEqual(len(model.requests), 3)
        self.assertEqual(
            CampaignState.objects.get(session=self.session).place, "Farport"
        )
        self.assertTrue(engine.followed_up)

    #: A first plan that starts Gorn by name and names them again by name.
    STARTS_GORN = (
        {
            "action": "roll_attributes",
            "new_character": {"name": "Gorn", "label": "the smith"},
        },
        {"action": "award_xp", "new_character_ref": "Gorn", "xp": 50},
    )

    def echo_setting(self):
        """A character to award and a supply to spend, for an echoed plan."""
        gorn = create_character(self.user, name="Gorn")
        self.session.characters.add(gorn)
        SupplyItem.objects.create(session=self.session, name="lamp oil", amount="2")
        return gorn

    def test_an_echo_of_the_plan_runs_nothing_twice(self):
        """A narration that repeats the plan just run awards nothing again.

        The echo closes no thread, so nothing made it unreadable: read as a
        second plan, it awarded the XP a second time and tried to spend the
        oil again (issue #229).
        """
        gorn = self.echo_setting()
        first = plan(
            {"action": "award_xp", "character_id": gorn.pk, "xp": 50},
            {"action": "adjust_supplies", "item": "lamp oil", "spent": True},
        )

        outcome, _yielded, model, _engine = self.play_two(
            first, "The oil is spent, and Gorn learned from it.\n" + first
        )

        self.assertEqual(len(model.requests), 2, "the echo is not a plan to run")
        self.assertEqual(
            [action.action for action in outcome.actions],
            ["award_xp", "adjust_supplies"],
        )
        self.assertTrue(
            all(result.ran for result in outcome.results),
            [result.error for result in outcome.results],
        )
        gorn.refresh_from_db()
        self.assertEqual(gorn.total_xp, 50, "awarded once")

    def test_an_echo_naming_a_started_character_by_id_runs_nothing_twice(self):
        """The echo names the character by the id the first plan gave them.

        The first plan started Gorn and named them by name; the results it
        reported gave Gorn's id, and the echo used that. Compared as written,
        the two awards differed, and the XP was awarded twice (issue #229
        review).
        """

        def echo() -> str:
            gorn = self.session.attached_characters().get(name="Gorn")
            return "Gorn stands, and learns.\n" + plan(
                {"action": "award_xp", "character_id": gorn.pk, "xp": 50}
            )

        outcome, _yielded, model, _engine = self.play_two(
            plan(
                {"action": "roll_attributes", "new_character": {"name": "Gorn"}},
                {"action": "award_xp", "new_character_ref": "Gorn", "xp": 50},
            ),
            echo,
        )

        self.assertEqual(len(model.requests), 2, "the echo is not a plan to run")
        self.assertEqual(
            [action.action for action in outcome.actions],
            ["roll_attributes", "award_xp"],
        )
        self.assertTrue(
            all(result.ran for result in outcome.results),
            [result.error for result in outcome.results],
        )
        gorn = self.session.attached_characters().get(name="Gorn")
        self.assertEqual(gorn.total_xp, 50, "awarded once")

    def test_an_echo_with_a_new_action_runs_only_the_new_one(self):
        """A real follow-up beside the echo still runs (#603), once."""
        gorn = self.echo_setting()
        award = {"action": "award_xp", "character_id": gorn.pk, "xp": 50}
        moving = {"action": "move_party", "place": "the lamplit stair"}

        outcome, _yielded, model, _engine = self.play_two(
            plan(award), "Gorn earned it. Onward.\n" + plan(award, moving)
        )

        self.assertEqual(len(model.requests), 3, "plan, narrate, narrate again")
        self.assertEqual(
            [action.action for action in outcome.actions], ["award_xp", "move_party"]
        )
        gorn.refresh_from_db()
        self.assertEqual(gorn.total_xp, 50, "awarded once")
        self.assertEqual(
            CampaignState.objects.get(session=self.session).place, "the lamplit stair"
        )
        # Kept in the turn's record, beside what the follow-up ran.
        (followed,) = self.narration_plans()
        self.assertIn("(award_xp)", " ".join(followed["set_aside"]))

    def test_an_echo_restarting_a_character_keeps_its_follow_up(self):
        """The echo starts Gorn again by name; what is new beside it runs.

        Read strictly, the repeated start was a second character of a held
        name, which made the whole narrated plan an error: the award meant
        as a follow-up and the move were lost with it (issue #232).
        """
        moving = {"action": "move_party", "place": "the lamplit stair"}
        more = {"action": "award_xp", "new_character_ref": "Gorn", "xp": 20}

        outcome, _yielded, model, _engine = self.play_two(
            plan(*self.STARTS_GORN),
            "Gorn stands, and learns.\n" + plan(*self.STARTS_GORN, more, moving),
        )

        self.assertEqual(len(model.requests), 3, "plan, narrate, narrate again")
        self.assertEqual(
            [action.action for action in outcome.actions],
            ["roll_attributes", "award_xp", "award_xp", "move_party"],
        )
        self.assertTrue(
            all(result.ran for result in outcome.results),
            [result.error for result in outcome.results],
        )
        gorn = self.session.attached_characters().get()
        self.assertEqual(gorn.name, "Gorn", "started once")
        self.assertEqual(gorn.total_xp, 70, "50 once, and the follow-up's 20")
        self.assertEqual(outcome.actions[2].character_id, gorn.pk)
        self.assertEqual(
            CampaignState.objects.get(session=self.session).place, "the lamplit stair"
        )
        (followed,) = self.narration_plans()
        set_aside = " ".join(followed["set_aside"])
        self.assertIn("action 1 (roll_attributes): the same as an action", set_aside)
        self.assertIn("action 2 (award_xp): the same as an action", set_aside)

    def test_an_echo_restarting_a_character_alone_runs_nothing(self):
        """The label left out, it is still the echo of the start that ran."""
        echo = (
            {"action": "roll_attributes", "new_character": {"name": "gorn"}},
            self.STARTS_GORN[1],
        )

        outcome, _yielded, model, _engine = self.play_two(
            plan(*self.STARTS_GORN), "Gorn stands.\n" + plan(*echo)
        )

        self.assertEqual(len(model.requests), 2, "the echo is not a plan to run")
        self.assertEqual(
            [action.action for action in outcome.actions],
            ["roll_attributes", "award_xp"],
        )
        gorn = self.session.attached_characters().get()
        self.assertEqual(gorn.total_xp, 50, "awarded once")
        self.assertEqual(self.narration_plans(), [])

    def test_a_second_character_of_a_started_name_is_still_refused(self):
        """A start of Gorn that is not the one that ran is no echo.

        Another label makes them another character, and the session already
        holds a Gorn: the narrated plan is an error, as before, and nothing
        in it runs (issue #856).
        """
        brother = {
            "action": "roll_attributes",
            "new_character": {"name": "Gorn", "label": "the brother"},
        }
        moving = {"action": "move_party", "place": "the lamplit stair"}

        outcome, _yielded, model, _engine = self.play_two(
            plan(*self.STARTS_GORN), "Another Gorn.\n" + plan(brother, moving)
        )

        self.assertEqual(len(model.requests), 2, "no follow-up narration")
        self.assertEqual(len(outcome.actions), 2)
        self.assertEqual(self.session.attached_characters().count(), 1)
        self.assertFalse(CampaignState.objects.filter(session=self.session).exists())

    def test_a_leak_that_is_not_a_plan_is_dropped(self):
        _outcome, _yielded, model, _engine = self.play_two(
            plan(), 'Here is a thought.\n{"actions": "not a list"}'
        )

        self.assertEqual(len(model.requests), 2, "no follow-up narration")
        self.assertFalse(CampaignState.objects.filter(session=self.session).exists())

    def test_an_empty_leaked_plan_changes_nothing(self):
        _outcome, _yielded, model, _engine = self.play_two(
            plan(), "All quiet.\n" + plan()
        )

        self.assertEqual(len(model.requests), 2)

    def test_a_refused_action_in_the_follow_up_is_reported_not_run(self):
        """The follow-up is held to the same policy as any other plan."""
        self.play_two(
            plan(),
            "Noting it.\n" + plan({"action": "resolve_thread", "thread_id": 999}),
        )

        self.assertFalse(StoryThread.objects.filter(session=self.session).exists())


class PlayersNarratedEchoTest(NarratedPlanTestCase):
    """A player's narration echoing a settled refusal (#232 review).

    The first plan's award was refused: a player does not award XP. The
    refusal is recorded as the action runs, so it is settled by the time
    the narration is read, and the echo of the award was sent back as an
    action already refused: the whole narrated plan was dropped, and the
    move beside the echo never ran.
    """

    game_master = False
    mode = MODE_PLAY

    def test_the_echo_is_dropped_and_the_follow_up_runs(self):
        gorn = create_character(self.user, name="Gorn")
        self.session.characters.add(gorn)
        award = {"action": "award_xp", "character_id": gorn.pk, "xp": 50}
        moving = {"action": "move_party", "place": "the lamplit stair"}

        outcome, _yielded, model, _engine = self.play_two(
            plan(award), "Gorn learned from it. Onward.\n" + plan(award, moving)
        )

        self.assertEqual(len(model.requests), 3, "plan, narrate, narrate again")
        self.assertEqual(
            [action.action for action in outcome.actions], ["award_xp", "move_party"]
        )
        refused, moved = outcome.results
        self.assertFalse(refused.ran, "a player does not award XP")
        self.assertTrue(moved.ran, moved.error)
        gorn.refresh_from_db()
        self.assertEqual(gorn.total_xp, 0)
        self.assertEqual(
            CampaignState.objects.get(session=self.session).place, "the lamplit stair"
        )
        (followed,) = self.narration_plans()
        self.assertIn("action 1 (award_xp)", " ".join(followed["set_aside"]))


class _Deferred(Sequence):
    """Scripted replies, any of which may be written when it is asked for.

    A follow-up plan has to name the id of a character the first plan
    created, which does not exist when the script is written.
    """

    def __init__(self, *replies):
        self._replies = replies

    def __len__(self) -> int:
        return len(self._replies)

    def __getitem__(self, index):
        reply = self._replies[index]
        return reply() if callable(reply) else reply


class FollowUpReadsTheRecordsAfterTheFirstPlanTest(ExecutorTestCase):
    """The follow-up is held to the session as the first plan left it (#834).

    The ids a plan may name were read once, before the first plan ran, and
    handed unchanged to the plan the narration carried. A character the first
    plan started was then "no character with id N in this session" -- which
    the second narration read as fact and told the player -- and a thread it
    opened could not be closed.
    """

    game_master = False
    mode = MODE_PLAY

    def play_script(self, *replies):
        turn = GMTurnRecord.objects.create(
            user=self.user, session=self.session, outcome="running", mode=self.mode
        )
        model = FakeModel(_Deferred(*replies))
        engine = TurnEngine(
            model,
            events.DatabaseSink(turn.pk),
            self.executor(turn_id=turn.pk),
            started_at=time.monotonic(),
            budget_seconds=60,
        )
        generator = engine.run(
            TurnRequest(
                policy=self.policy,
                prefix=[{"role": "system", "content": "S"}],
                latest="make Wren",
                commit=lambda text: self.session.pk,
            )
        )
        while True:
            try:
                next(generator)
            except StopIteration as stop:
                return stop.value, model

    @with_fixed_gm_refusals
    def test_a_character_the_first_plan_started_can_be_named(self):
        def leaked() -> str:
            wren = self.session.attached_characters().get(name="Wren")
            return "Wren stands. " + plan(
                {"action": "roll_fatigue", "character_id": wren.pk}
            )

        outcome, model = self.play_script(
            plan({"action": "roll_attributes", "new_character": {"name": "Wren"}}),
            leaked,
            "Wren is ready.",
        )

        wren = self.session.attached_characters().get(name="Wren")
        self.assertEqual(
            [action.action for action in outcome.actions],
            ["roll_attributes", "roll_fatigue"],
        )
        self.assertTrue(
            all(result.ran for result in outcome.results),
            [result.error for result in outcome.results],
        )
        self.assertIsNotNone(wren.fatigue_roll)
        self.assertNotIn(
            "executor.no_such_character", model.requests[-1][-1]["content"]
        )

    def test_a_thread_the_first_plan_opened_can_be_closed(self):
        def leaked() -> str:
            thread = StoryThread.objects.get(session=self.session)
            return "Settled. " + plan(
                {"action": "resolve_thread", "thread_id": thread.pk}
            )

        outcome, _model = self.play_script(
            plan({"action": "open_thread", "text": "Owes the ferryman a coin"}),
            leaked,
            "The ferryman is paid.",
        )

        thread = StoryThread.objects.get(session=self.session)
        self.assertTrue(thread.resolved)
        self.assertEqual(
            [action.action for action in outcome.actions],
            ["open_thread", "resolve_thread"],
        )

    def test_a_thread_the_first_plan_closed_is_not_closed_again(self):
        thread = StoryThread.objects.create(session=self.session, text="The debt")
        closing = plan({"action": "resolve_thread", "thread_id": thread.pk})

        outcome, model = self.play_script(closing, "Paid. " + closing, "Paid.")

        self.assertEqual(
            [action.action for action in outcome.actions], ["resolve_thread"]
        )
        self.assertEqual(len(model.requests), 2, "the repeat is not a plan to run")
        self.assertEqual(len(outcome.results), 1)


class RefusalsReachTheNextTurnTest(ExecutorTestCase):
    """A refused action is not planned again (issue #614).

    Session 255 spent all five of its turns planning record_attributes for a
    player who had stated their own scores, being refused each time for a
    reason that could not change, and recorded nothing. The refusal was
    invisible to the next turn, so the model had no way to know it had
    already tried.
    """

    game_master = False
    mode = MODE_PLAY

    def test_a_refusal_is_listed_in_the_next_turns_state(self):
        self.play(
            plan(
                {
                    "action": "record_attributes",
                    "new_character": {"name": "Wren", "label": ""},
                    "scores": {"strength": 13},
                }
            )
        )

        _outcome, _yielded, model, _turn = self.play(plan())

        planning = model.requests[0][-1]["content"]
        self.assertIn("Already refused in this session", planning)
        self.assertIn("record_attributes", planning)
        self.assertIn(refusal_words().policy.player_stated_scores, planning)

    def test_the_narrating_call_is_told_too(self):
        """So the reply explains the refusal instead of ignoring it."""
        self.play(
            plan(
                {
                    "action": "record_attributes",
                    "new_character": {"name": "Wren", "label": ""},
                    "scores": {"strength": 13},
                }
            )
        )

        _outcome, _yielded, model, _turn = self.play(plan())

        self.assertIn(
            "Already refused in this session", model.requests[-1][-1]["content"]
        )

    def test_planning_a_settled_refusal_again_is_no_plan_at_all(self):
        """The turn is not spent asking a question already answered (#614).

        Session 517 planned record_attributes for a player's stated scores on
        two turns running, was refused both times for a reason that cannot
        change, and arrived at the fourth turn two turns behind itself. The
        repeat now makes the reply no plan, so the model is asked again
        inside the same turn with the reason and what to do instead.
        """
        stated = plan(
            {
                "action": "record_attributes",
                "new_character": {"name": "Wren", "label": ""},
                "scores": {"strength": 13},
            }
        )
        self.play(stated)

        _outcome, yielded, model, _turn = self.play(
            stated,
            replan=plan(
                {"action": "roll_attributes", "new_character": {"name": "Wren"}}
            ),
            narration="Rolling her attributes instead.",
        )

        rejected = [event for event in yielded if event.kind == events.PLAN_REJECTED]
        self.assertTrue(rejected, "the repeat should have been rejected")
        errors = " ".join(rejected[0].payload["errors"])
        said = refusal_words().repeated_refusal
        self.assertTrue(says(errors, said.already_refused))
        self.assertIn(said.instead_record_attributes, errors)
        # And the second try, inside the same turn, did the work.
        self.assertEqual(len(model.requests), 3, "plan, replan, narrate")
        wren = self.session.attached_characters().get()
        self.assertIsNotNone(wren.strength, "the attributes were rolled")

    def test_a_settled_refusal_planned_twice_costs_only_that_action(self):
        """The second reading refuses it by the policy, as before #614 (#222)."""
        stated = {
            "action": "record_attributes",
            "new_character": {"name": "Wren", "label": ""},
            "scores": {"strength": 13},
        }
        self.play(plan(stated))
        twice = plan(stated, {"action": "move_party", "place": "the shrine steps"})

        outcome, yielded, _model, _turn = self.play(twice, replan=twice)

        rejected = [event for event in yielded if event.kind == events.PLAN_REJECTED]
        self.assertEqual(len(rejected), 1)
        self.assertFalse(outcome.plan_unreadable)
        stating, moving = outcome.results
        self.assertFalse(stating.ran)
        self.assertEqual(stating.error, refusal_words().policy.player_stated_scores)
        self.assertTrue(moving.ran)

    def test_the_same_refusal_is_listed_once_however_often_it_happened(self):
        stated = plan(
            {
                "action": "record_attributes",
                "new_character": {"name": "Wren", "label": ""},
                "scores": {"strength": 13},
            }
        )
        self.play(stated)

        _outcome, _yielded, model, _turn = self.play(plan())

        planning = model.requests[0][-1]["content"]
        listed = planning.split("Already refused in this session")[1]
        self.assertEqual(listed.count("record_attributes"), 1)

    def test_a_session_with_nothing_refused_carries_no_section(self):
        _outcome, _yielded, model, _turn = self.play(plan())

        self.assertNotIn(
            "Already refused in this session", model.requests[0][-1]["content"]
        )

    def test_an_action_that_ran_is_not_listed(self):
        self.play(plan({"action": "roll", "dice": "3d6", "purpose": "a test"}))

        _outcome, _yielded, model, _turn = self.play(plan())

        self.assertNotIn(
            "Already refused in this session", model.requests[0][-1]["content"]
        )

    def test_one_session_does_not_see_anothers_refusals(self):
        other = GMSession.objects.create(user=self.user, name="other", mode=self.mode)
        self.play(
            plan(
                {
                    "action": "record_attributes",
                    "new_character": {"name": "Wren", "label": ""},
                    "scores": {"strength": 13},
                }
            )
        )

        self.assertEqual(refusal_lines(other), [])
        self.assertTrue(refusal_lines(self.session))


class RefusalMemoryIsKeyedByRoleTest(ExecutorTestCase):
    """A refusal settled while the account was a player is not a Game Master's.

    Issue #835: the settled-refusal memory rested on "an account's role does
    not change inside a session", but the role is read off the account every
    turn and an administrator may grant it at any time. A player made Game
    Master was still told "already refused ... That will not change by asking
    again" for stated scores, reviving and house rules, for the next 80
    events of the session.
    """

    game_master = False
    mode = MODE_PLAY

    STATED = plan(
        {
            "action": "record_attributes",
            "new_character": {"name": "Wren", "label": ""},
            "scores": {"strength": 13},
        }
    )

    def become_game_master(self) -> None:
        self.user.is_dm = True
        self.user.save(update_fields=["is_dm"])
        self.policy = TurnPolicy.for_turn(self.mode, is_game_master=True)

    def test_a_player_refusal_is_not_held_against_the_game_master(self):
        self.play(self.STATED)
        self.become_game_master()

        outcome, yielded, model, _turn = self.play(self.STATED)

        self.assertFalse(
            [event for event in yielded if event.kind == events.PLAN_REJECTED]
        )
        self.assertTrue(outcome.results[0].ran)
        self.assertEqual(self.session.attached_characters().get().strength, 13)
        self.assertNotIn(
            "Already refused in this session", model.requests[0][-1]["content"]
        )

    def test_the_player_is_still_held_to_it(self):
        """The neighbouring case #614 fixed stays fixed."""
        self.play(self.STATED)

        _outcome, yielded, model, _turn = self.play(
            self.STATED,
            replan=plan(
                {"action": "roll_attributes", "new_character": {"name": "Wren"}}
            ),
        )

        self.assertTrue(
            [event for event in yielded if event.kind == events.PLAN_REJECTED]
        )
        self.assertIn(
            "Already refused in this session", model.requests[0][-1]["content"]
        )

    def test_the_memory_reads_only_turns_taken_with_the_role(self):
        self.play(self.STATED)

        self.assertTrue(refusal_lines(self.session, is_game_master=False))
        self.assertEqual(refusal_lines(self.session, is_game_master=True), [])
        self.assertTrue(refusal_lines(self.session), "None reads every turn")
        self.assertEqual(settled_refusals(self.session, is_game_master=True), {})
        self.assertIn(
            "record_attributes", settled_refusals(self.session, is_game_master=False)
        )

    def test_a_settled_reason_the_policy_no_longer_gives_is_not_held(self):
        reading = read_plan(
            self.STATED,
            roster_ids=set(),
            policy=TurnPolicy.for_turn(MODE_PLAY, is_game_master=True),
            settled={"record_attributes": refusal_words().policy.player_stated_scores},
        )

        self.assertTrue(reading.ok)
        self.assertEqual(reading.actions[0].refusal, "")


class AnotherPlayersCharacterTest(ExecutorTestCase):
    """The role is checked when the chat writes a character, not only when it
    is attached (issue #837).

    A Game Master may attach any player's character. The executor passed no
    ``authorize`` to the services, so after the account lost the role its
    session went on renaming, equipping and playing years for the other
    player's character, now under player rules.
    """

    game_master = True
    mode = MODE_PLAY

    def setUp(self):
        super().setUp()
        self.other = self.create_user(username="their_player")
        self.theirs = create_character(self.other, name="Brenna")
        self.session.characters.add(self.theirs)
        self.mine = create_character(self.user, name="Gorm")
        self.session.characters.add(self.mine)

    def lose_the_role(self) -> None:
        self.user.is_dm = False
        self.user.save(update_fields=["is_dm"])
        self.policy = TurnPolicy.for_turn(self.mode, is_game_master=False)

    def test_a_game_master_writes_another_players_character(self):
        """The neighbouring case: the role still carries its power."""
        outcome, *_rest = self.play(
            plan(
                {
                    "action": "rename_character",
                    "character_id": self.theirs.pk,
                    "name": "Brenna the Bold",
                }
            )
        )

        self.assertTrue(outcome.results[0].ran)
        self.theirs.refresh_from_db()
        self.assertEqual(self.theirs.name, "Brenna the Bold")

    def test_after_losing_the_role_every_write_to_it_is_refused(self):
        self.lose_the_role()
        before = Character.objects.get(pk=self.theirs.pk)

        outcome, *_rest = self.play(
            plan(
                {
                    "action": "rename_character",
                    "character_id": self.theirs.pk,
                    "name": "Mine now",
                },
                {
                    "action": "add_equipment",
                    "character_id": self.theirs.pk,
                    "item": "rope",
                },
                {
                    "action": "play_years",
                    "character_id": self.theirs.pk,
                    "track": "random",
                    "years": 1,
                },
                {
                    "action": "set_background",
                    "character_id": self.theirs.pk,
                    "wealth": "Poor",
                },
            )
        )

        self.assertEqual([result.ran for result in outcome.results], [False] * 4)
        self.assertTrue(
            all(
                refusal_words().executor.not_yours in result.error
                for result in outcome.results
            ),
            [result.error for result in outcome.results],
        )
        after = Character.objects.get(pk=self.theirs.pk)
        self.assertEqual(
            (after.name, after.equipment, after.experience_years, after.wealth_level),
            (
                before.name,
                before.equipment,
                before.experience_years,
                before.wealth_level,
            ),
        )

    def test_their_own_character_is_still_theirs_to_change(self):
        self.lose_the_role()

        outcome, *_rest = self.play(
            plan(
                {
                    "action": "rename_character",
                    "character_id": self.mine.pk,
                    "name": "Gorm the Younger",
                }
            )
        )

        self.assertTrue(outcome.results[0].ran)

    def test_the_role_is_read_when_the_write_happens(self):
        """Not from the turn's policy: a role withdrawn mid-turn holds."""
        executor = self.executor()
        self.user.is_dm = False
        self.user.save(update_fields=["is_dm"])

        result = executor.run(
            PlannedAction(
                action="rename_character",
                character_id=self.theirs.pk,
                name="Taken",
            ),
            lambda event: None,
        )

        self.assertFalse(result.ran)
        self.assertIn(refusal_words().executor.not_yours, result.error)


class NoSecondCharacterOfTheSameNameTest(ExecutorTestCase):
    """A plan may not start a character the session already holds (#856).

    On the #760 board a player's second turn planned ``roll_attributes`` with
    ``new_character: {"name": "Wren"}`` for the Wren made the turn before;
    the server rolled a second Wren and played five years on her, and the
    first Wren stayed at nought. Players and Game Masters alike: a Game
    Master who wants two of a name can name the second differently.
    """

    game_master = False
    mode = MODE_PLAY

    SECOND_WREN = plan(
        {
            "action": "roll_attributes",
            "new_character": {"name": "Wren", "label": "the sister"},
        },
        {"action": "roll_fatigue", "new_character_ref": "Wren"},
        {
            "action": "play_years",
            "new_character_ref": "Wren",
            "track": "campaigner",
            "years": 5,
        },
    )

    def make_wren(self):
        self.play(
            plan({"action": "roll_attributes", "new_character": {"name": "Wren"}})
        )
        return self.session.attached_characters().get(name="Wren")

    def test_the_plan_is_sent_back_naming_the_one_held(self):
        wren = self.make_wren()

        _outcome, yielded, model, _turn = self.play(
            self.SECOND_WREN,
            replan=plan(
                {"action": "roll_fatigue", "character_id": wren.pk},
                {
                    "action": "play_years",
                    "character_id": wren.pk,
                    "track": "campaigner",
                    "years": 5,
                },
            ),
        )

        rejected = [event for event in yielded if event.kind == events.PLAN_REJECTED]
        self.assertTrue(rejected)
        errors = " ".join(rejected[0].payload["errors"])
        self.assertIn(
            f"Wren is already a character in this session, id {wren.pk}", errors
        )
        self.assertIn(f'"character_id": {wren.pk}', errors)
        self.assertEqual(self.session.attached_characters().count(), 1)
        wren.refresh_from_db()
        self.assertGreater(wren.experience_years, 0, "the years went to the one Wren")

    @with_fixed_gm_refusals
    def test_a_second_wren_planned_twice_costs_only_that_action(self):
        """The second reading leaves it to the executor's refusal (#222)."""
        wren = self.make_wren()
        twice = plan(
            {"action": "roll_attributes", "new_character": {"name": "Wren"}},
            {"action": "move_party", "place": "the shrine steps"},
        )

        outcome, yielded, _model, _turn = self.play(twice, replan=twice)

        rejected = [event for event in yielded if event.kind == events.PLAN_REJECTED]
        self.assertEqual(len(rejected), 1)
        self.assertFalse(outcome.plan_unreadable)
        starting, moving = outcome.results
        self.assertFalse(starting.ran)
        self.assertEqual(
            starting.error,
            refusal_words().executor.duplicate_character_name.format(
                name="Wren", id=wren.pk
            ),
        )
        self.assertTrue(moving.ran)
        self.assertEqual(self.session.attached_characters().count(), 1)

    def test_a_game_master_is_held_to_it_too(self):
        # A Game Master's account, not a player's handed the authority: the
        # executor reads the role off the account (second review of #837).
        self.user.is_dm = True
        self.user.save(update_fields=["is_dm"])
        self.policy = TurnPolicy.for_turn(self.mode, is_game_master=True)
        wren = self.make_wren()

        reading = read_plan(
            self.SECOND_WREN,
            roster_ids={wren.pk},
            policy=self.policy,
            held_names={"wren": wren.pk},
        )

        self.assertFalse(reading.ok)

    def test_a_different_name_is_a_new_character(self):
        """The neighbouring case: a sister of her own is still made."""
        self.make_wren()

        self.play(
            plan({"action": "roll_attributes", "new_character": {"name": "Wrenna"}})
        )

        self.assertEqual(
            sorted(character.name for character in self.characters()),
            ["Wren", "Wrenna"],
        )

    def test_one_plan_cannot_start_the_same_name_twice(self):
        reading = read_plan(
            plan(
                {"action": "roll_attributes", "new_character": {"name": "Wren"}},
                {"action": "roll_attributes", "new_character": {"name": "wren"}},
            ),
            roster_ids=set(),
            policy=self.policy,
        )

        self.assertFalse(reading.ok)
        self.assertIn("already started earlier in this plan", reading.errors[0])

    def test_the_executor_refuses_it_even_unread(self):
        wren = self.make_wren()

        result = self.executor().run(
            PlannedAction(
                action="roll_attributes", new_character=NewCharacter(name="WREN")
            ),
            lambda event: None,
        )

        self.assertFalse(result.ran)
        self.assertIn(
            refusal_words().executor.duplicate_character_name.format(
                name="Wren", id=wren.pk
            ),
            result.error,
        )
        self.assertEqual(self.session.attached_characters().count(), 1)


class GameMasterRecordsTest(ExecutorTestCase):
    """A Game Master's death, XP, coin and stated Fatigue in chat (issue #802).

    All four were his on the sheet and missing from the chat: an aide told
    "Gorn died" or "give them 500 XP" could record neither, and a Fatigue
    roll made at his table could not be stated.
    """

    game_master = True
    mode = MODE_AIDE

    def setUp(self):
        super().setUp()
        self.gorn = create_character(self.user, name="Gorn", starting_coin=100)
        self.session.characters.add(self.gorn)

    def run_one(self, **fields):
        outcome, *_rest = self.play(plan({"character_id": self.gorn.pk, **fields}))
        self.gorn.refresh_from_db()
        return outcome.results[0]

    def test_a_death_is_marked_with_its_cause(self):
        result = self.run_one(action="mark_dead", cause="fell from the tower")

        self.assertTrue(result.ran, result.error)
        self.assertFalse(self.gorn.is_alive)
        self.assertEqual(self.gorn.death_cause, "fell from the tower")
        self.assertIn("is_alive", self.gorn.history[-1]["field"])

    def test_the_dead_are_not_marked_twice(self):
        self.run_one(action="mark_dead", cause="the fall")

        result = self.run_one(action="mark_dead", cause="again")

        self.assertFalse(result.ran)
        self.assertIn("already dead", result.error)
        self.assertEqual(self.gorn.death_cause, "the fall")

    def test_xp_is_added_to_the_lifetime_total(self):
        before = self.gorn.total_xp

        result = self.run_one(action="award_xp", xp=500)

        self.assertTrue(result.ran, result.error)
        self.assertEqual(self.gorn.total_xp, before + 500)
        self.assertIn("awarded 500 XP", result.result)

    def test_xp_awarded_in_chat_earns_the_skill_points_the_sheet_would(self):
        """Through the sheet's change_field, so #769's grant comes with it."""
        before = self.gorn.free_skill_points

        result = self.run_one(action="award_xp", xp=3000)

        self.assertTrue(result.ran, result.error)
        # prior-experience.md: "at 3,000 XP you would have earned 2 skill points"
        self.assertEqual(self.gorn.free_skill_points, before + 2)

    def test_coin_is_given_taken_and_set(self):
        given = self.run_one(action="set_coin", change=50, reason="the bounty")
        self.assertTrue(given.ran, given.error)
        self.assertEqual(self.gorn.purse, 150)

        taken = self.run_one(action="set_coin", change=-30)
        self.assertTrue(taken.ran, taken.error)
        self.assertEqual(self.gorn.purse, 120)

        set_to = self.run_one(action="set_coin", purse=10)
        self.assertTrue(set_to.ran, set_to.error)
        self.assertEqual(self.gorn.purse, 10)

    def test_a_take_the_purse_cannot_cover_is_refused(self):
        result = self.run_one(action="set_coin", change=-500)

        self.assertFalse(result.ran)
        self.assertTrue(says(result.error, characters_words().purse.not_enough))
        self.assertEqual(self.gorn.purse, 100)

    def test_a_stated_fatigue_roll_is_recorded(self):
        result = self.run_one(action="roll_fatigue", value=9)

        self.assertTrue(result.ran, result.error)
        self.assertEqual(self.gorn.fatigue_roll, 9)

    def test_a_skill_check_rolls_through_the_sheets_rule(self):
        self.gorn.skills = {"stealth": 3}
        self.gorn.save()

        result = self.run_one(action="skill_check", skill="Stealth", difficulty=10)

        self.assertTrue(result.ran, result.error)
        self.assertIn("stealth check: 2d6", result.result)
        self.assertIn("vs 10", result.result)
        self.assertEqual(self.gorn.history[-1]["field"], "skill_check")

    def test_the_game_master_states_the_dice_and_the_attribute(self):
        result = self.run_one(
            action="skill_check",
            skill="stealth",
            total=12,
            attribute="wisdom",
            difficulty=30,
        )

        self.assertTrue(result.ran, result.error)
        self.assertIn("2d6 stated by a Game Master = 12", result.result)
        self.assertIn("WIS named by a Game Master", result.result)
        self.assertIn("success", result.result, "a natural 12 always succeeds")


class PlayersAreHeldToTheRecordsRulesTest(ExecutorTestCase):
    """A player's session gets none of the Game Master's records (issue #802)."""

    game_master = False
    mode = MODE_PLAY

    def setUp(self):
        super().setUp()
        self.wren = create_character(self.user, name="Wren", starting_coin=100)
        self.session.characters.add(self.wren)

    def test_death_xp_and_coin_are_refused_and_change_nothing(self):
        before = Character.objects.get(pk=self.wren.pk)

        outcome, *_rest = self.play(
            plan(
                {"action": "mark_dead", "character_id": self.wren.pk, "cause": "x"},
                {"action": "award_xp", "character_id": self.wren.pk, "xp": 500},
                {"action": "set_coin", "character_id": self.wren.pk, "change": 50},
            )
        )

        self.assertEqual([result.ran for result in outcome.results], [False] * 3)
        self.assertTrue(
            all(
                result.error == refusal_words().policy.game_master_records
                for result in outcome.results
            )
        )
        after = Character.objects.get(pk=self.wren.pk)
        self.assertEqual(
            (after.is_alive, after.total_xp, after.purse),
            (before.is_alive, before.total_xp, before.purse),
        )

    def test_a_players_fatigue_is_rolled_not_stated(self):
        self.wren.fatigue_roll = None
        self.wren.save()

        outcome, *_rest = self.play(
            plan({"action": "roll_fatigue", "character_id": self.wren.pk, "value": 12})
        )

        self.assertFalse(outcome.results[0].ran)
        self.assertEqual(
            outcome.results[0].error, refusal_words().policy.player_stated_fatigue
        )
        self.wren.refresh_from_db()
        self.assertIsNone(self.wren.fatigue_roll)

    def test_a_stated_fatigue_refusal_does_not_hold_back_a_roll(self):
        """Settled for the value, not for rolling: the next turn may roll."""
        self.wren.fatigue_roll = None
        self.wren.save()
        self.play(
            plan({"action": "roll_fatigue", "character_id": self.wren.pk, "value": 12})
        )

        outcome, yielded, _model, _turn = self.play(
            plan({"action": "roll_fatigue", "character_id": self.wren.pk})
        )

        self.assertFalse(
            [event for event in yielded if event.kind == events.PLAN_REJECTED]
        )
        self.assertTrue(outcome.results[0].ran, outcome.results[0].error)

    def test_a_player_rolls_a_skill_check_with_no_difficulty(self):
        self.wren.skills = {"stealth": 3}
        self.wren.save()

        outcome, *_rest = self.play(
            plan(
                {
                    "action": "skill_check",
                    "character_id": self.wren.pk,
                    "skill": "stealth",
                }
            )
        )

        self.assertTrue(outcome.results[0].ran, outcome.results[0].error)
        self.assertNotIn(" vs ", outcome.results[0].result)

    def test_a_player_may_not_set_the_difficulty(self):
        """Sent back inside the turn, so the check the player asked for rolls."""
        self.wren.skills = {"stealth": 3}
        self.wren.save()
        check = {
            "action": "skill_check",
            "character_id": self.wren.pk,
            "skill": "stealth",
        }

        outcome, yielded, _model, _turn = self.play(
            plan({**check, "difficulty": 2}), replan=plan(check)
        )

        rejected = [event for event in yielded if event.kind == events.PLAN_REJECTED]
        self.assertIn("carries no difficulty", " ".join(rejected[0].payload["errors"]))
        self.assertTrue(outcome.results[0].ran, outcome.results[0].error)
        self.assertNotIn(" vs ", outcome.results[0].result)

    def test_an_unreadable_check_is_not_listed_to_the_next_turn(self):
        """One slip in a plan must not tell the model to stop planning checks."""
        self.wren.skills = {"stealth": 3}
        self.wren.save()
        twice = plan(
            {"action": "skill_check", "character_id": self.wren.pk},
            {"action": "move_party", "place": "the shrine steps"},
        )

        outcome, *_rest = self.play(twice, replan=twice)
        _outcome, _yielded, model, _turn = self.play(plan())

        checking, moving = outcome.results
        self.assertFalse(checking.ran)
        self.assertEqual(checking.procedure[REFUSAL_REASON], REASON_ACTION_UNREADABLE)
        self.assertTrue(moving.ran)
        self.assertEqual(self.executor().refused(), [])
        self.assertEqual(self.executor().settled(), {})
        self.assertNotIn(
            refusal_words().policy.action_unreadable, model.requests[0][-1]["content"]
        )

    def test_an_unreadable_question_is_refused_not_asked(self):
        """A refused ask_gm is reported as refused, not as a question."""
        twice = plan(
            {"action": "ask_gm"},
            {"action": "move_party", "place": "the shrine steps"},
        )

        outcome, *_rest = self.play(twice, replan=twice)

        asking, moving = outcome.results
        self.assertFalse(asking.ran)
        self.assertEqual(asking.error, refusal_words().policy.action_unreadable)
        self.assertNotIn("Question to ask first", asking.result)
        self.assertTrue(moving.ran)

    def test_a_difficulty_planned_twice_costs_only_that_check(self):
        """The second reading leaves it to the service's refusal (#222)."""
        self.wren.skills = {"stealth": 3}
        self.wren.save()
        twice = plan(
            {
                "action": "skill_check",
                "character_id": self.wren.pk,
                "skill": "stealth",
                "difficulty": 2,
            },
            {"action": "move_party", "place": "the shrine steps"},
        )

        outcome, yielded, _model, _turn = self.play(twice, replan=twice)

        rejected = [event for event in yielded if event.kind == events.PLAN_REJECTED]
        self.assertEqual(len(rejected), 1)
        self.assertFalse(outcome.plan_unreadable)
        checking, moving = outcome.results
        self.assertFalse(checking.ran)
        self.assertIn("Only a Game Master can set the difficulty", checking.error)
        self.assertTrue(moving.ran)

    def test_the_service_refuses_a_players_difficulty_too(self):
        """Behind the plan reader, the sheet's own rule holds."""
        self.wren.skills = {"stealth": 3}
        self.wren.save()

        result = self.executor().run(
            PlannedAction(
                action="skill_check",
                character_id=self.wren.pk,
                skill="stealth",
                difficulty=2,
            ),
            lambda event: None,
        )

        self.assertFalse(result.ran)
        self.assertIn("Only a Game Master can set the difficulty", result.error)


class FatigueIsRolledAtCreationTest(ExecutorTestCase):
    """A chat-built character's Fatigue is rolled as it is made (issue #859).

    The creation page rolls the 2d6 with everything else; a session left it
    null until a plan asked. Under the standing rule, as the coordinator
    ruled it, the chat rolls it at creation, and a plan that then lists the
    roll is told it was made rather than refused.
    """

    game_master = False
    mode = MODE_PLAY

    def test_a_roll_planned_with_the_character_is_reported_not_rerolled(self):
        outcome, *_rest = self.play(
            plan(
                {"action": "roll_attributes", "new_character": {"name": "Wren"}},
                {"action": "roll_fatigue", "new_character_ref": "Wren"},
            )
        )

        wren = self.session.attached_characters().get()
        self.assertTrue(
            all(result.ran for result in outcome.results),
            [result.error for result in outcome.results],
        )
        self.assertIn(
            f"Fatigue roll made when the character was made: {wren.fatigue_roll}",
            outcome.results[1].result,
        )
        self.assertEqual(wren.dice_log.count("Fatigue:"), 1, "rolled once")
        self.assertTrue(wren.is_complete)

    def test_a_players_later_roll_is_a_second_roll(self):
        self.play(
            plan({"action": "roll_attributes", "new_character": {"name": "Wren"}})
        )
        wren = self.session.attached_characters().get()
        first = wren.fatigue_roll

        outcome, *_rest = self.play(
            plan({"action": "roll_fatigue", "character_id": wren.pk})
        )

        self.assertFalse(outcome.results[0].ran)
        self.assertIn("only a Game Master can roll again", outcome.results[0].error)
        wren.refresh_from_db()
        self.assertEqual(wren.fatigue_roll, first)

    def test_a_game_masters_stated_roll_replaces_the_creation_roll(self):
        self.policy = TurnPolicy.for_turn(self.mode, is_game_master=True)
        self.user.is_dm = True
        self.user.save(update_fields=["is_dm"])

        outcome, *_rest = self.play(
            plan(
                {"action": "roll_attributes", "new_character": {"name": "Wren"}},
                {"action": "roll_fatigue", "new_character_ref": "Wren", "value": 11},
            )
        )

        self.assertTrue(outcome.results[1].ran, outcome.results[1].error)
        self.assertEqual(self.session.attached_characters().get().fatigue_roll, 11)


class DemotedMidTurnTest(ExecutorTestCase):
    """A Game Master demoted part-way through a turn loses the role's writes.

    Review of #837: the account was re-read for ownership on every write, but
    the Game Master authority still came from the policy the turn started
    with, so a Game Master demoted mid-turn went on awarding XP, moving coin
    and marking deaths on his own characters.
    """

    game_master = True
    mode = MODE_AIDE

    def setUp(self):
        super().setUp()
        self.gorn = create_character(self.user, name="Gorn", starting_coin=100)
        self.gorn.skills = {"stealth": 3}
        self.gorn.is_alive = True
        self.gorn.save()
        self.session.characters.add(self.gorn)

    def demoted_executor(self):
        executor = self.executor()
        self.user.is_dm = False
        self.user.save(update_fields=["is_dm"])
        return executor

    def test_every_game_master_write_is_refused_after_the_demotion(self):
        executor = self.demoted_executor()
        gorn = self.gorn.pk
        for action in (
            PlannedAction(action="award_xp", character_id=gorn, xp=5000),
            PlannedAction(action="set_coin", character_id=gorn, coin_change="500.00"),
            PlannedAction(action="mark_dead", character_id=gorn, cause="a fall"),
            PlannedAction(action="roll_fatigue", character_id=gorn, fatigue_value=12),
            PlannedAction(
                action="skill_check", character_id=gorn, skill="stealth", difficulty=2
            ),
            PlannedAction(action="revive_character", character_id=gorn),
            PlannedAction(action="record_house_rule", topic="crits", rule="no crits"),
        ):
            with self.subTest(action=action.action):
                result = executor.run(action, lambda event: None)
                self.assertFalse(result.ran, result.result)

        after = Character.objects.get(pk=gorn)
        self.assertEqual((after.total_xp, after.purse, after.is_alive), (0, 100, True))

    def test_later_actions_run_under_a_players_rules(self):
        """Not refused outright: a plain skill check still rolls, as a player's."""
        executor = self.demoted_executor()

        result = executor.run(
            PlannedAction(
                action="skill_check", character_id=self.gorn.pk, skill="stealth"
            ),
            lambda event: None,
        )

        self.assertTrue(result.ran, result.error)
        self.assertNotIn(" vs ", result.result)

    def test_a_game_master_who_keeps_the_role_keeps_its_writes(self):
        """The neighbouring case: no demotion, nothing refused."""
        result = self.executor().run(
            PlannedAction(action="award_xp", character_id=self.gorn.pk, xp=5000),
            lambda event: None,
        )

        self.assertTrue(result.ran, result.error)
        self.assertEqual(Character.objects.get(pk=self.gorn.pk).total_xp, 5000)


class DemotedBeforeTheExecutorTest(ExecutorTestCase):
    """A role withdrawn between the policy and the executor is caught.

    Second review of #837: the turn's policy is read when the request
    arrives, the executor is built only after a fold that may take the whole
    budget, and the executor took its own first read as the baseline. An
    admin demoting the Game Master during the fold left the policy a Game
    Master's, the baseline a player's, and nothing withdrawn, so every Game
    Master action in the turn ran.
    """

    game_master = True
    mode = MODE_AIDE

    def test_the_refusals_hold_when_the_demotion_lands_before_the_executor(self):
        gorn = create_character(self.user, name="Gorn", starting_coin=100)
        self.session.characters.add(gorn)
        # The policy (self.policy) was built with the role; then it goes.
        self.user.is_dm = False
        self.user.save(update_fields=["is_dm"])
        executor = self.executor()

        for action in (
            PlannedAction(action="award_xp", character_id=gorn.pk, xp=5000),
            PlannedAction(
                action="set_coin", character_id=gorn.pk, coin_change="500.00"
            ),
            PlannedAction(action="mark_dead", character_id=gorn.pk, cause="a fall"),
            PlannedAction(
                action="roll_fatigue", character_id=gorn.pk, fatigue_value=12
            ),
            PlannedAction(
                action="skill_check",
                character_id=gorn.pk,
                skill="stealth",
                difficulty=2,
            ),
            PlannedAction(action="revive_character", character_id=gorn.pk),
            PlannedAction(action="record_house_rule", topic="crits", rule="no crits"),
        ):
            with self.subTest(action=action.action):
                self.assertFalse(executor.run(action, lambda event: None).ran)

        after = Character.objects.get(pk=gorn.pk)
        self.assertEqual((after.total_xp, after.purse, after.is_alive), (0, 100, True))

    def test_a_turn_through_the_view_demoted_during_the_fold_is_refused(self):
        """The same, end to end: the demotion lands while the recap is written."""
        from .test_summary import turns

        gorn = create_character(self.user, name="Gorn", starting_coin=100)
        self.session.characters.add(gorn)
        self.session.history = turns(400, words=120)
        self.session.save()
        self.login_as(self.user)

        from . import services as gm_services

        real_save_fold = gm_services.save_fold

        def demote_while_folding(*args, **kwargs):
            # On the request's own thread and connection, where the recap's
            # worker thread's writes would not be seen inside a test case.
            type(self.user).objects.filter(pk=self.user.pk).update(is_dm=False)
            return real_save_fold(*args, **kwargs)

        award = plan({"action": "award_xp", "character_id": gorn.pk, "xp": 5000})
        with (
            patch("gm.services.write_session_recap", return_value="A recap."),
            patch("gm.views.save_fold", side_effect=demote_while_folding),
            patch(
                "gm.turn_engine.model.ollama_client.stream_chat",
                side_effect=gm_replies("Done.", plans=[award]),
            ),
        ):
            response = self.client.post(
                "/tarmar/gm/stream/",
                json.dumps(
                    {"session_id": self.session.pk, "message": "Give Gorn 5000 XP"}
                ),
                content_type="application/json",
            )
            body = b"".join(response.streaming_content).decode()

        self.assertIn("Not done: awarding XP", body)
        self.assertEqual(Character.objects.get(pk=gorn.pk).total_xp, 0)


#: Custom items with combat numbers, as a plan states them (#845, #927).
_COMBAT_ITEMS = (
    {"item": "Dragonhide", "category": "armor", "stops": 10, "dex_penalty": -1},
    {"item": "Moonshield", "category": "shield", "stops": 3},
    {"item": "Starblade", "category": "weapons", "damage": "3d6"},
)


class _CustomItemCase(ExecutorTestCase):
    """One character with 100 gp and its wealth rolled, and one item added."""

    def setUp(self):
        super().setUp()
        self.wren = create_character(self.user, name="Wren", starting_coin=100)
        self.session.characters.add(self.wren)
        self.history_before = len(self.wren.history or [])

    def add(self, **fields):
        """Run one ``add_equipment`` for Wren.

        Returns:
            ``(result, stored_event)``: the action's result and the event the
            ledger shows for it.
        """
        outcome, _yielded, _model, turn = self.play(
            plan({"action": "add_equipment", "character_id": self.wren.pk, **fields})
        )
        self.wren.refresh_from_db()
        return outcome.results[0], GMEvent.objects.get(turn=turn, kind=events.ACTION)

    def carry(self, item: dict) -> None:
        """Wren carries only ``item``, as the Game Master left it, and 100 gp."""
        self.wren.equipment = [item]
        self.wren.coin_adjustment = 0
        self.wren.save()
        self.history_before = len(self.wren.history or [])

    def assert_refused_writing_nothing(
        self, result, event, reason: str, equipment=()
    ) -> None:
        self.assertFalse(result.ran)
        self.assertIn(reason, result.error)
        # The refusal is a line the ledger shows, not a silent drop.
        self.assertTrue(event.visible)
        self.wren.refresh_from_db()
        self.assertEqual(self.wren.equipment, list(equipment))
        self.assertEqual(self.wren.purse, Decimal(100))
        self.assertEqual(len(self.wren.history or []), self.history_before)


class PlayersBuyCustomItemsInChatTest(_CustomItemCase):
    """A player's chat is held to the sheet's custom-item rule (#927, #845).

    The chat added any item the catalog does not sell for nothing, where the
    sheet charges its stated cost and refuses one with combat numbers.
    """

    game_master = False
    mode = MODE_PLAY

    def test_a_custom_item_is_bought_at_its_stated_price(self):
        result, event = self.add(item="Heirloom ring", quantity=2, price=15)

        self.assertTrue(result.ran, result.error)
        self.assertTrue(event.visible)
        self.assertEqual(self.wren.purse, Decimal(70))
        (ring,) = self.wren.equipment
        self.assertEqual(
            (ring["item_id"], ring["name"], ring["quantity"], ring["cost"]),
            ("custom", "Heirloom ring", 2, 15.0),
        )
        purse = characters_words().purse
        self.assertIn(
            purse.paid.format(
                coin="30",
                reason=purse.quantity_of.format(quantity=2, name="Heirloom ring"),
                purse=format_purse(self.wren),
            ),
            self.wren.history[-1]["new"],
        )

    def test_a_price_the_purse_cannot_pay_is_refused(self):
        result, event = self.add(item="Silver crown", price=500)

        self.assert_refused_writing_nothing(result, event, not_enough_coin())

    def test_an_item_with_no_price_is_refused_not_given(self):
        result, event = self.add(item="Vane's key")

        self.assert_refused_writing_nothing(
            result, event, characters_words().purse.custom_item_price
        )

    def test_combat_numbers_are_refused_whatever_the_price(self):
        for fields in _COMBAT_ITEMS:
            with self.subTest(fields["item"]):
                result, event = self.add(price=1, **fields)

                self.assert_refused_writing_nothing(
                    result, event, characters_words().purse.custom_combat_item
                )

    def test_more_of_a_carried_item_costs_its_stored_cost_not_the_stated_one(self):
        """Review of #927: stacking at a stated 0 got a Game Master's 500-gp crown free."""
        for stored_cost, purse_after in ((10, Decimal(50)), (500, None)):
            with self.subTest(stored_cost=stored_cost):
                crown = {
                    "item_id": "custom",
                    "name": "Silver crown",
                    "category": "gear",
                    "cost": stored_cost,
                    "quantity": 1,
                }
                self.carry(crown)

                result, event = self.add(item="silver crown", quantity=5, price=0)

                if purse_after is None:
                    self.assert_refused_writing_nothing(
                        result, event, not_enough_coin(), equipment=[crown]
                    )
                    continue
                self.assertTrue(result.ran, result.error)
                self.assertEqual(self.wren.purse, purse_after)
                self.assertEqual(self.wren.equipment[0]["quantity"], 6)
                purse = characters_words().purse
                paid = purse.paid.format(
                    coin="50",
                    reason=purse.quantity_of.format(quantity=5, name="Silver crown"),
                    purse=format_purse(self.wren),
                )
                self.assertIn(
                    f"now carrying 6 × Silver crown; {paid}",
                    self.wren.history[-1]["new"],
                )

    def test_more_of_an_item_carried_at_no_cost_is_the_game_masters(self):
        """Review of #927: a cost-0 gift, or an old item with no cost, multiplied."""
        for carried in (
            {"item_id": "custom", "name": "Vane's key", "cost": 0, "quantity": 1},
            {"name": "Vane's key", "quantity": 1},
        ):
            with self.subTest(carried=carried):
                self.carry(carried)

                result, event = self.add(item="Vane's key", quantity=3, price=20)

                self.assert_refused_writing_nothing(
                    result,
                    event,
                    characters_words().purse.custom_item_more,
                    equipment=[carried],
                )

    def test_a_catalog_item_is_bought_at_the_catalogs_price(self):
        """A price stated for a catalog item changes nothing (#757 unchanged)."""
        result, _event = self.add(item="broadsword", price=1)

        self.assertTrue(result.ran, result.error)
        self.assertEqual(self.wren.purse, Decimal(20))
        self.assertEqual(
            self.wren.equipment, [{"item_id": "broadsword", "quantity": 1}]
        )


class GameMasterGivesCustomItemsInChatTest(_CustomItemCase):
    """A Game Master's chat gives a custom item, and the history says so (#927)."""

    game_master = True
    mode = MODE_AIDE

    def assert_given(self, result, name: str) -> dict:
        self.assertTrue(result.ran, result.error)
        self.assertEqual(self.wren.purse, Decimal(100))
        self.assertIn(given_by_game_master(1, name), self.wren.history[-1]["new"])
        (item,) = self.wren.equipment
        self.assertEqual((item["item_id"], item["name"]), ("custom", name))
        return item

    def test_a_priced_item_is_given_free_and_keeps_its_price(self):
        result, _event = self.add(item="Heirloom ring", price=15)

        self.assertEqual(self.assert_given(result, "Heirloom ring")["cost"], 15.0)

    def test_a_price_past_the_purse_is_still_a_gift(self):
        result, _event = self.add(item="Silver crown", price=500)

        self.assert_given(result, "Silver crown")

    def test_an_item_with_no_price_is_a_gift(self):
        result, _event = self.add(item="Vane's key")

        self.assertEqual(self.assert_given(result, "Vane's key")["cost"], 0)

    def test_combat_numbers_are_given_and_recorded(self):
        armour = {"stops": 10, "dex_penalty": -1}
        for fields, numbers, line in (
            (_COMBAT_ITEMS[0], armour, "(10 Stops, DEX -1)"),
            (_COMBAT_ITEMS[1], {"stops": 3}, "(3 Stops, DEX +0)"),
            (_COMBAT_ITEMS[2], {"damage": "3d6"}, "(damage 3d6)"),
        ):
            with self.subTest(fields["item"]):
                self.wren.equipment = []
                self.wren.save()

                result, _event = self.add(**fields)

                item = self.assert_given(result, fields["item"])
                self.assertEqual(item["category"], fields["category"])
                self.assertEqual({key: item[key] for key in numbers}, numbers)
                self.assertIn(line, self.wren.history[-1]["new"])

    def test_more_of_an_item_carried_at_no_cost_is_given(self):
        self.carry({"name": "Vane's key", "quantity": 1})

        result, _event = self.add(item="vane's key", quantity=2)

        self.assertTrue(result.ran, result.error)
        self.assertEqual(self.wren.equipment, [{"name": "Vane's key", "quantity": 3}])
        self.assertIn(
            f"now carrying 3 × Vane's key; {given_by_game_master(2, "Vane's key")}",
            self.wren.history[-1]["new"],
        )

    def test_combat_numbers_out_of_the_sheets_bounds_are_refused(self):
        result, event = self.add(item="Odd blade", category="weapons", damage="lots")

        self.assert_refused_writing_nothing(result, event, "Damage must look like")

    def test_a_catalog_item_cannot_be_given_other_numbers(self):
        result, event = self.add(item="Broadsword", category="weapons", damage="9d9")

        self.assert_refused_writing_nothing(result, event, "sold from the catalog")
