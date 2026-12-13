"""Reading and checking a JSON plan (issue #590)."""

import json
import time
from collections.abc import Sequence
from dataclasses import replace

from django.test import SimpleTestCase

from .engine import MODE_AIDE, MODE_PLAY
from .refusal_words import refusal_words
from .turn_engine.messages import (
    NOTHING_RAN,
    PLAN_ONLY,
    PLANNING_GUIDANCE,
    narrate_message,
    plan_message,
    planning_rules,
    replan_message,
)
from .turn_engine.plan import (
    _FENCE,
    ACTION_KEY,
    ACTIONS_KEY,
    DICE_PATTERN,
    MAX_ACTIONS,
    PLAN_SCHEMA,
    NewCharacter,
    PlannedAction,
    PlanReading,
    read_plan,
)
from .turn_engine.policy import (
    ACTION_NAMES,
    AIDE_MANNER,
    AIDE_PLANNING_GUIDANCE,
    REASON_ACTION_UNREADABLE,
    REASON_GAME_MASTER_RECORDS,
    REASON_PLAYER_STATED_SCORES,
    TurnPolicy,
    _check_words,
    refusal_text,
)

GAME_MASTER = TurnPolicy.for_turn(MODE_AIDE, is_game_master=True)
PLAYER = TurnPolicy.for_turn(MODE_PLAY, is_game_master=False)

#: The measured table-fact question from issue #598.
TABLE_FACT = (
    "Last night my players killed the innkeeper at the Broken Wheel. Did the "
    "town guard see them do it?"
)


def plan(*actions: dict) -> str:
    return json.dumps({"actions": list(actions)})


class PlanSchemaTest(SimpleTestCase):
    """The schema a planning call is held to (tarmar-studio #251)."""

    def entry_schema(self) -> dict:
        return PLAN_SCHEMA["properties"][ACTIONS_KEY]["items"]

    def test_it_asks_for_the_actions_list_the_reader_reads(self):
        self.assertEqual(PLAN_SCHEMA["type"], "object")
        self.assertEqual(PLAN_SCHEMA["required"], [ACTIONS_KEY])
        self.assertEqual(PLAN_SCHEMA["properties"][ACTIONS_KEY]["type"], "array")
        self.assertTrue(read_plan(plan(), roster_ids=set(), policy=GAME_MASTER).ok)

    def test_each_action_names_one_the_reader_knows(self):
        entry = self.entry_schema()
        self.assertEqual(entry["required"], [ACTION_KEY])
        self.assertEqual(entry["properties"][ACTION_KEY]["enum"], list(ACTION_NAMES))

    def test_each_actions_own_fields_are_left_open(self):
        """Said, not left unsaid: a decoder may read an unsaid one as closed,
        which would hold every action to its name alone."""
        self.assertIs(self.entry_schema()["additionalProperties"], True)

    def test_a_reply_the_schema_allows_is_still_read_and_can_be_wrong(self):
        """The schema holds the shape; the reader still holds the fields."""
        reading = read_plan(
            plan({ACTION_KEY: "roll_fatigue"}), roster_ids={41}, policy=GAME_MASTER
        )

        self.assertFalse(reading.ok)
        self.assertIn("character_id is required", reading.errors[0])

    def test_the_schema_is_plain_json(self):
        self.assertEqual(json.loads(json.dumps(PLAN_SCHEMA)), PLAN_SCHEMA)


class ReadPlanTest(SimpleTestCase):
    def read(self, raw: str, policy: TurnPolicy = GAME_MASTER, ids=(41, 42)):
        return read_plan(raw, roster_ids=set(ids), policy=policy)

    def test_an_empty_plan_is_a_plan(self):
        reading = self.read('{"actions": []}')
        self.assertTrue(reading.ok)
        self.assertEqual(reading.actions, ())

    def test_a_fenced_plan_is_read(self):
        reading = self.read('```json\n{"actions": []}\n```')
        self.assertTrue(reading.ok)

    def test_prose_is_an_error_never_a_guess(self):
        reading = self.read("Sure! I will record the twins as 18s.")
        self.assertFalse(reading.ok)
        self.assertIn("not JSON", reading.errors[0])
        self.assertEqual(reading.actions, ())

    def test_an_empty_reply_is_an_error(self):
        self.assertIn("empty", self.read("   ").errors[0])

    def test_json_without_an_actions_list_is_an_error(self):
        for raw in ("[]", '{"plan": []}', '{"actions": {}}'):
            with self.subTest(raw=raw):
                self.assertIn('"actions" list', self.read(raw).errors[0])

    def test_twins_with_stated_scores_are_one_plan(self):
        reading = self.read(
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
                {
                    "action": "play_years",
                    "character_id": "Twain",
                    "track": "Campaigner",
                    "years": 5,
                },
            )
        )
        self.assertTrue(reading.ok, reading.errors)
        first, second, years = reading.actions
        self.assertEqual(first.new_character, NewCharacter("Twain", "the brother"))
        self.assertEqual(first.all_score, 18)
        self.assertEqual(second.new_character, NewCharacter("Thread", ""))
        self.assertEqual(years.new_character_ref, "Twain")
        self.assertEqual(years.track, "campaigner")
        self.assertEqual(years.years, 5)
        self.assertFalse(any(action.refused for action in reading.actions))

    def test_scores_are_kept_in_sheet_order_by_full_name(self):
        reading = self.read(
            plan(
                {
                    "action": "record_attributes",
                    "character_id": 41,
                    "scores": {"Dexterity": 12, "strength": 22},
                }
            )
        )
        self.assertEqual(
            reading.actions[0].scores, (("strength", 22), ("dexterity", 12))
        )

    def test_bad_scores_are_errors(self):
        cases = {
            "abbreviated": {
                "action": "record_attributes",
                "character_id": 41,
                "scores": {"STR": 18},
            },
            "not a number": {
                "action": "record_attributes",
                "character_id": 41,
                "scores": {"strength": "18"},
            },
            "both": {
                "action": "record_attributes",
                "character_id": 41,
                "all": 18,
                "scores": {"strength": 1},
            },
            "neither": {"action": "record_attributes", "character_id": 41},
            "empty": {"action": "record_attributes", "character_id": 41, "scores": {}},
            "all out of range": {
                "action": "record_attributes",
                "character_id": 41,
                "all": 0,
            },
        }
        for name, action in cases.items():
            with self.subTest(name):
                self.assertFalse(self.read(plan(action)).ok)

    def test_new_character_needs_a_name_or_label_and_no_id(self):
        cases = [
            {"action": "roll_attributes", "new_character": {}},
            {"action": "roll_attributes", "new_character": "Twain"},
            {"action": "roll_attributes", "new_character": {"name": 3}},
            {
                "action": "roll_attributes",
                "new_character": {"name": "A"},
                "character_id": 41,
            },
        ]
        for action in cases:
            with self.subTest(action=action):
                self.assertFalse(self.read(plan(action)).ok)

    def test_an_unknown_action_is_an_error_naming_the_actions(self):
        reading = self.read(
            plan({"action": "add_experience_years", "character_id": 41})
        )
        self.assertIn("unknown action", reading.errors[0])
        self.assertIn("play_years", reading.errors[0])

    def test_an_action_that_is_not_an_object_is_an_error(self):
        self.assertIn("JSON object", self.read('{"actions": ["roll"]}').errors[0])

    def test_too_many_actions_is_an_error(self):
        actions = [{"action": "roll_fatigue", "character_id": 41}] * (MAX_ACTIONS + 1)
        self.assertIn("at most", self.read(plan(*actions)).errors[0])

    def test_every_field_error_is_listed(self):
        reading = self.read(
            plan(
                {
                    "action": "play_years",
                    "character_id": 41,
                    "track": "pirate",
                    "years": 40,
                },
                {"action": "roll", "dice": "a handful"},
            )
        )
        self.assertEqual(len(reading.errors), 3)
        self.assertTrue(reading.errors[0].startswith("action 1 (play_years)"))

    def test_a_character_id_must_be_an_id_or_a_new_character_named_earlier(self):
        for value in ("Twain", 4.5, True, None):
            with self.subTest(value=value):
                self.assertFalse(
                    self.read(
                        plan({"action": "roll_fatigue", "character_id": value})
                    ).ok
                )

    def test_an_unknown_id_is_refused_not_an_error(self):
        reading = self.read(plan({"action": "roll_fatigue", "character_id": 7}))
        self.assertTrue(reading.ok)
        self.assertIn(
            refusal_words().executor.no_such_character.format(id=7),
            reading.actions[0].refusal,
        )

    def test_a_players_stated_scores_are_refused(self):
        reading = self.read(
            plan(
                {
                    "action": "record_attributes",
                    "new_character": {"name": "Bob"},
                    "all": 18,
                }
            ),
            policy=PLAYER,
        )
        self.assertTrue(reading.ok)
        self.assertEqual(
            reading.actions[0].refusal, refusal_words().policy.player_stated_scores
        )

    def test_a_players_rolled_attributes_are_not_refused(self):
        reading = self.read(
            plan({"action": "roll_attributes", "new_character": {"name": "Bob"}}),
            policy=PLAYER,
        )
        self.assertFalse(reading.actions[0].refused)

    def test_reviving_and_removing_are_game_master_only(self):
        for action in ("revive_character", "remove_character"):
            with self.subTest(action):
                player = self.read(
                    plan({"action": action, "character_id": 41}), policy=PLAYER
                )
                master = self.read(plan({"action": action, "character_id": 41}))
                self.assertEqual(
                    player.actions[0].refusal,
                    refusal_words().policy.game_master_only,
                )
                self.assertFalse(master.actions[0].refused)

    def test_every_action_reads(self):
        reading = self.read(
            plan(
                {"action": "roll_fatigue", "character_id": 41},
                {
                    "action": "spend_skill_points",
                    "character_id": 41,
                    "skill": "Sword",
                    "points": 2,
                },
                {"action": "add_equipment", "character_id": 41, "item": "rope"},
                {
                    "action": "roll",
                    "dice": "3d6 x6",
                    "purpose": "attributes",
                    "character_id": None,
                },
                {"action": "roll", "dice": "1d20 + 4"},
                {"action": "rename_character", "character_id": 42, "name": " Thread "},
                {
                    "action": "set_background",
                    "character_id": 42,
                    "provenance": "merchant",
                    "wealth": "Rich",
                },
                {"action": "ask_gm", "question": "Which track?"},
            )
        )
        self.assertTrue(reading.ok, reading.errors)
        fatigue, skill, gear, roll, attack, rename, background, ask = reading.actions
        self.assertEqual((skill.skill, skill.points), ("Sword", 2))
        self.assertEqual((gear.item, gear.quantity), ("rope", 1))
        self.assertEqual((roll.dice, roll.times, roll.character_id), ("3d6", 6, None))
        self.assertEqual(attack.dice, "1d20+4")
        self.assertEqual(rename.name, "Thread")
        self.assertEqual(
            background.background,
            (("provenance_class", "merchant"), ("wealth_level", "Rich")),
        )
        self.assertEqual(ask.question, "Which track?")

    def test_text_fields_are_checked(self):
        cases = [
            {"action": "rename_character", "character_id": 41, "name": ""},
            {"action": "rename_character", "character_id": 41, "name": "x" * 500},
            {"action": "set_background", "character_id": 41},
            {"action": "ask_gm"},
            {"action": "roll", "dice": "3d6 x9"},
            {"action": "roll", "dice": "3d6", "purpose": 4},
        ]
        for action in cases:
            with self.subTest(action=action):
                self.assertFalse(self.read(plan(action)).ok)

    def test_payload_keeps_only_what_was_set(self):
        action = PlannedAction(
            action="record_attributes",
            new_character=NewCharacter("Twain", "the brother"),
            scores=(("strength", 18),),
            background=(("location", "City"),),
            times=2,
            refusal="no",
        )
        self.assertEqual(
            action.as_payload(),
            {
                "action": "record_attributes",
                "refusal": "no",
                "times": 2,
                "new_character": {"name": "Twain", "label": "the brother"},
                "scores": {"strength": 18},
                "background": {"location": "City"},
            },
        )


class SecondReadingTest(SimpleTestCase):
    """After the re-ask, one bad action costs only that action (issue #222).

    The first reading sends every action error back to the model with what
    to do instead; the second reading, after which nothing is asked again,
    keeps the rest of the plan. Errors in the reply as a whole still make
    it no plan.
    """

    ROLL = {"action": "roll", "dice": "3d6", "purpose": "nerve"}

    def both(self, *entries: object, policy=GAME_MASTER, **context):
        """The first reading's errors and the second reading, which still
        runs the roll after the bad entry."""
        raw = json.dumps({"actions": list(entries)})
        first = read_plan(raw, policy=policy, **context)
        second = read_plan(raw, policy=policy, second_reading=True, **context)
        self.assertFalse(first.ok, "the first reading asks again")
        self.assertTrue(second.ok, second.errors)
        self.assertEqual(second.actions[-1].action, "roll")
        self.assertFalse(second.actions[-1].refused)
        return first, second

    def test_an_action_the_schema_refuses_is_refused_as_unreadable(self):
        first, second = self.both({"action": "advance_time"}, self.ROLL, roster_ids=())

        self.assertIn("advance_time needs days", " ".join(first.errors))
        unreadable = second.actions[0]
        self.assertEqual(unreadable.action, "advance_time")
        self.assertEqual(unreadable.refusal, refusal_words().policy.action_unreadable)
        self.assertEqual(unreadable.refusal_reason, REASON_ACTION_UNREADABLE)
        self.assertIn("advance_time needs days", second.set_aside[0])

    def test_an_unreadable_action_keeps_the_policys_reason(self):
        """A player's malformed scores are still a player's stated scores."""
        _first, second = self.both(
            {
                "action": "record_attributes",
                "new_character": {"name": "Wren"},
                "scores": "lots",
            },
            self.ROLL,
            policy=PLAYER,
            roster_ids=(),
        )

        stating = second.actions[0]
        self.assertEqual(stating.refusal_reason, REASON_PLAYER_STATED_SCORES)
        self.assertEqual(stating.refusal, refusal_words().policy.player_stated_scores)

    def test_an_entry_that_names_no_action_is_dropped(self):
        for entry in ({"action": "fly"}, "fly", ["fly"]):
            with self.subTest(entry=entry):
                _first, second = self.both(entry, self.ROLL, roster_ids=())

                self.assertEqual(len(second.actions), 1)
                self.assertEqual(len(second.set_aside), 1)

    def test_a_players_check_overrides_are_left_to_the_service(self):
        """#843 and #911: the check's own service refuses them for a player."""
        for check, said in (
            (
                {"action": "skill_check", "skill": "stealth", "difficulty": 2},
                "carries no difficulty",
            ),
            (
                {"action": "attribute_check", "attribute": "wisdom", "total": 9},
                "carries no total or modifier",
            ),
        ):
            with self.subTest(action=check["action"]):
                first, second = self.both(
                    {**check, "character_id": 41},
                    self.ROLL,
                    policy=PLAYER,
                    roster_ids={41},
                )

                self.assertIn(said, " ".join(first.errors))
                self.assertFalse(second.actions[0].refused)

    def test_a_held_name_is_left_to_the_executor(self):
        """#856: the executor refuses a second character of a held name."""
        first, second = self.both(
            {"action": "roll_attributes", "new_character": {"name": "Wren"}},
            self.ROLL,
            roster_ids={41},
            held_names={"wren": 41},
        )

        self.assertIn("Wren is already a character", " ".join(first.errors))
        self.assertFalse(second.actions[0].refused)

    def test_a_settled_refusal_is_refused_by_the_policy(self):
        """#614: refused again by the reason that settled it, not asked about."""
        stated = {
            "action": "record_attributes",
            "new_character": {"name": "Wren", "label": ""},
            "all": 13,
        }
        reason = refusal_words().policy.player_stated_scores
        first, second = self.both(
            stated,
            self.ROLL,
            policy=PLAYER,
            roster_ids=(),
            settled={"record_attributes": reason},
        )

        self.assertIn(reason, " ".join(first.errors))
        self.assertEqual(second.actions[0].refusal, reason)
        self.assertEqual(second.actions[0].refusal_reason, REASON_PLAYER_STATED_SCORES)

    def test_a_reply_that_is_no_plan_stays_no_plan(self):
        for raw in (
            "prose",
            '{"actions": "fly"}',
            plan(*[self.ROLL] * (MAX_ACTIONS + 1)),
        ):
            with self.subTest(raw=raw[:20]):
                reading = read_plan(
                    raw, roster_ids=(), policy=GAME_MASTER, second_reading=True
                )

                self.assertFalse(reading.ok)


def read_narrated(
    *actions: dict,
    earlier: Sequence[tuple[PlannedAction, int | None]],
    policy: TurnPolicy = GAME_MASTER,
    **context,
) -> PlanReading:
    """A plan the narration carried, read after ``earlier`` ran this turn."""
    return read_plan(
        plan(*actions),
        roster_ids={4, 12, 13, 21, 22, 41},
        policy=policy,
        earlier=earlier,
        **context,
    )


class RepeatsTest(SimpleTestCase):
    """A narration's plan less what the turn already planned (issue #229)."""

    AWARD = PlannedAction(action="award_xp", character_id=4, xp=50)
    AWARDING = {"action": "award_xp", "character_id": 4, "xp": 50}
    MOVING = {"action": "move_party", "place": "the lamplit stair"}

    def test_a_repeat_is_dropped_and_noted(self):
        kept = read_narrated(self.AWARDING, self.MOVING, earlier=[(self.AWARD, None)])

        self.assertEqual([action.action for action in kept.actions], ["move_party"])
        self.assertIn("action 1 (award_xp)", " ".join(kept.set_aside))

    def test_an_action_that_differs_is_kept(self):
        """The same kind with another figure is a real follow-up."""
        more = {**self.AWARDING, "xp": 20}

        kept = read_narrated(more, earlier=[(self.AWARD, None)])

        self.assertEqual(kept.actions, (replace(self.AWARD, xp=20),))
        self.assertEqual(kept.set_aside, ())

    def test_a_refusal_does_not_make_an_echo_new(self):
        """A refused action echoed is the same action, and is dropped."""
        refused = replace(
            self.AWARD, refusal="no", refusal_reason="game_master_records"
        )

        kept = read_narrated(self.AWARDING, earlier=[(refused, None)])

        self.assertEqual(kept.actions, ())

    def test_a_repeat_is_noted_beside_what_else_the_reading_set_aside(self):
        closing = {"action": "resolve_thread", "thread_id": 3}

        kept = read_narrated(
            closing, self.AWARDING, earlier=[(self.AWARD, None)], closed_thread_ids={3}
        )

        self.assertEqual(kept.actions, ())
        self.assertEqual(len(kept.set_aside), 2)

    def test_a_started_character_is_compared_by_the_id_it_was_given(self):
        """An echo names by id the character the plan named by name."""
        started = NewCharacter(name="Gorn", label="the smith")
        first = (
            (PlannedAction(action="roll_attributes", new_character=started), 12),
            (PlannedAction(action="award_xp", new_character_ref="Gorn", xp=50), None),
        )

        kept = read_narrated(
            {"action": "roll_attributes", "character_id": 12},
            {"action": "award_xp", "character_id": 12, "xp": 50},
            earlier=first,
        )

        self.assertEqual(kept.actions, ())

    def test_another_character_by_id_is_not_a_repeat(self):
        first = (
            (
                PlannedAction(
                    action="roll_attributes", new_character=NewCharacter(name="Gorn")
                ),
                12,
            ),
            (PlannedAction(action="award_xp", new_character_ref="Gorn", xp=50), None),
        )
        other = PlannedAction(action="award_xp", character_id=13, xp=50)

        kept = read_narrated(
            {"action": "award_xp", "character_id": 13, "xp": 50}, earlier=first
        )

        self.assertEqual(kept.actions, (other,))

    def test_a_start_keeps_its_own_id_when_its_label_is_another_s_name(self):
        """One character's label is another's name, and the other way about.

        Looked up by name, "ann" went to the later character, so Ann's own
        start was compared under Smithy's id and an echo of it by Ann's id
        ran again (issue #229 review). A start takes the id its own result
        gave; a reference resolves last-wins, as the executor ran it.
        """
        ann = NewCharacter(name="Ann", label="smith")
        smithy = NewCharacter(name="Smithy", label="ann")
        first = (
            (PlannedAction(action="roll_attributes", new_character=ann), 21),
            (PlannedAction(action="roll_attributes", new_character=smithy), 22),
            (PlannedAction(action="award_xp", new_character_ref="Ann", xp=50), None),
        )

        kept = read_narrated(
            {"action": "roll_attributes", "character_id": 21},
            {"action": "roll_attributes", "character_id": 22},
            {"action": "award_xp", "character_id": 22, "xp": 50},
            {"action": "award_xp", "character_id": 21, "xp": 50},
            earlier=first,
        )

        self.assertEqual(
            kept.actions, (PlannedAction(action="award_xp", character_id=21, xp=50),)
        )

    def test_a_first_plan_is_compared_with_nothing(self):
        """Without ``earlier``, nothing is a repeat."""
        reading = read_plan(plan(self.AWARDING), roster_ids={4}, policy=GAME_MASTER)

        self.assertEqual(reading.actions, (self.AWARD,))


class EchoedStartTest(SimpleTestCase):
    """A narration's plan that starts a character the turn started (#232).

    Read strictly, the repeated start was a second character of a name the
    session holds: a plan error, so the whole narrated plan was dropped and
    a real follow-up beside the echo with it.
    """

    GORN = {"name": "Gorn", "label": "the smith"}
    START = {"action": "roll_attributes", "new_character": GORN}
    AWARD = {"action": "award_xp", "new_character_ref": "Gorn", "xp": 50}
    #: What the turn's first plan ran: Gorn was given id 12.
    EARLIER = (
        (
            PlannedAction(action="roll_attributes", new_character=NewCharacter(**GORN)),
            12,
        ),
        (PlannedAction(action="award_xp", new_character_ref="Gorn", xp=50), None),
    )

    def read(self, *actions: dict) -> PlanReading:
        """The narrated plan, read as the engine reads it."""
        return read_narrated(*actions, earlier=self.EARLIER, held_names={"gorn": 12})

    def test_the_echo_goes_and_a_follow_up_runs_on_the_started_character(self):
        more = {"action": "award_xp", "new_character_ref": "the smith", "xp": 20}

        kept = self.read(self.START, self.AWARD, more)

        self.assertTrue(kept.ok, kept.errors)
        self.assertEqual(
            kept.actions, (PlannedAction(action="award_xp", character_id=12, xp=20),)
        )
        self.assertEqual(len(kept.set_aside), 2)
        self.assertIn("action 1 (roll_attributes)", kept.set_aside[0])
        self.assertIn("action 2 (award_xp)", kept.set_aside[1])

    def test_the_echo_may_leave_the_label_out(self):
        start = {"action": "roll_attributes", "new_character": {"name": "GORN"}}

        kept = self.read(start, self.AWARD)

        self.assertTrue(kept.ok, kept.errors)
        self.assertEqual(kept.actions, ())

    def test_another_label_is_another_character_and_refused(self):
        start = {
            "action": "roll_attributes",
            "new_character": {"name": "Gorn", "label": "the brother"},
        }

        reading = self.read(start)

        self.assertFalse(reading.ok)
        self.assertIn("already a character in this session, id 12", reading.errors[0])

    def test_a_start_that_does_more_than_the_one_that_ran_is_refused(self):
        """Recording scores for Gorn is not the roll that ran: no echo."""
        start = {"action": "record_attributes", "new_character": self.GORN, "all": 10}

        reading = self.read(start)

        self.assertFalse(reading.ok)
        self.assertIn("already a character in this session", reading.errors[0])

    def test_a_first_plan_is_read_as_before(self):
        """With nothing planned earlier, a held name is still an error."""
        reading = read_plan(
            plan(self.START),
            roster_ids={12},
            policy=GAME_MASTER,
            held_names={"gorn": 12},
        )

        self.assertFalse(reading.ok)


class EchoThatFailedACheckTest(SimpleTestCase):
    """An echo of an action that would send a first plan back (#232 review).

    Each check :func:`read_plan` asks the model again for turned the echo of
    an action the turn already planned into a plan error, and the whole
    narrated plan was dropped with the real follow-up beside it. The echo
    is now dropped as a repeat before any check, never run; an action that
    is not an echo is held to the check as before.
    """

    MOVING = {"action": "move_party", "place": "the lamplit stair"}

    def assert_only_the_follow_up_is_kept(self, reading: PlanReading) -> None:
        self.assertTrue(reading.ok, reading.errors)
        self.assertEqual([action.action for action in reading.actions], ["move_party"])
        self.assertIn("action 1", " ".join(reading.set_aside))

    def test_an_action_refused_for_good_this_turn(self):
        """The reviewer's probe: a player's award, refused, then echoed."""
        reason = refusal_text(REASON_GAME_MASTER_RECORDS)
        awarding = {"action": "award_xp", "character_id": 41, "xp": 50}
        refused = PlannedAction(
            action="award_xp",
            character_id=41,
            xp=50,
            refusal=reason,
            refusal_reason=REASON_GAME_MASTER_RECORDS,
        )
        settled = {"award_xp": reason}

        echoed = read_narrated(
            awarding,
            self.MOVING,
            earlier=[(refused, None)],
            policy=PLAYER,
            settled=settled,
        )
        another = read_narrated(
            {**awarding, "xp": 20},
            self.MOVING,
            earlier=[(refused, None)],
            policy=PLAYER,
            settled=settled,
        )

        self.assert_only_the_follow_up_is_kept(echoed)
        self.assertFalse(
            another.ok, "a new award is still refused, for a reason that cannot change"
        )
        self.assertIn(reason, " ".join(another.errors))

    def test_a_players_check_carrying_an_override(self):
        """Left to the service on the first plan's second reading, then echoed."""
        for entry, other in (
            (
                {"action": "skill_check", "skill": "stealth", "difficulty": 2},
                {"difficulty": 3},
            ),
            (
                {"action": "attribute_check", "attribute": "wisdom", "total": 9},
                {"total": 10},
            ),
        ):
            with self.subTest(action=entry["action"]):
                entry = {**entry, "character_id": 41}
                (first,) = read_plan(
                    plan(entry), roster_ids={41}, policy=PLAYER, second_reading=True
                ).actions

                echoed = read_narrated(
                    entry, self.MOVING, earlier=[(first, None)], policy=PLAYER
                )
                another = read_narrated(
                    {**entry, **other}, earlier=[(first, None)], policy=PLAYER
                )

                self.assert_only_the_follow_up_is_kept(echoed)
                self.assertFalse(another.ok)

    def test_a_close_of_the_thread_the_first_plan_closed(self):
        """The thread is no longer open, and the engine reads the narration
        with no closed threads, so a close of it is an unknown thread."""
        closing = {"action": "resolve_thread", "thread_id": 3}
        first = PlannedAction(action="resolve_thread", thread_id=3)

        echoed = read_narrated(closing, self.MOVING, earlier=[(first, None)])
        another = read_narrated(
            {"action": "resolve_thread", "thread_id": 4}, earlier=[(first, None)]
        )

        self.assert_only_the_follow_up_is_kept(echoed)
        self.assertFalse(another.ok)


class FencedPlanTest(SimpleTestCase):
    """A plan the model wrapped in a Markdown fence (issue #11).

    The fence pattern was rewritten to run in linear time; these pin what it
    reads, so the rewrite changed how long it takes and nothing else.
    """

    QUESTION = {"action": "ask_gm", "question": "Which track?"}

    def read(self, raw: str):
        return read_plan(raw, roster_ids={41}, policy=GAME_MASTER)

    def assert_question_read(self, raw: str, question: str = "Which track?"):
        reading = self.read(raw)
        self.assertTrue(reading.ok, reading.errors)
        self.assertEqual([action.question for action in reading.actions], [question])

    def test_a_fence_with_or_without_the_json_tag_is_read(self):
        body = plan(self.QUESTION)
        cases = {
            "json tag": f"```json\n{body}\n```",
            "tag in capitals": f"```JSON\n{body}\n```",
            "no tag": f"```\n{body}\n```",
            "no line breaks": f"```json{body}```",
            "CRLF line breaks": f"```json\r\n{body}\r\n```",
            "whitespace around the fence": f"  \n\t```json\n{body}\n```\n  ",
            "spaces inside the fence": f"```json   {body}   ```",
        }
        for label, raw in cases.items():
            with self.subTest(label):
                self.assert_question_read(raw)

    def test_backticks_inside_the_plan_are_kept(self):
        # The body runs to the fence that ends the reply, not to the first
        # run of backticks inside it.
        for question in ("Use ```code```?", "One ` and two ``"):
            with self.subTest(question=question):
                body = plan({"action": "ask_gm", "question": question})
                self.assert_question_read(f"```json\n{body}\n```", question)

    def test_only_json_is_taken_as_a_tag(self):
        # Any other tag stays in the body and the reply is not JSON, as before
        # the rewrite.
        reading = self.read(f"```python\n{plan(self.QUESTION)}\n```")
        self.assertIn("not JSON", reading.errors[0])

    def test_an_unclosed_fence_is_not_json(self):
        for raw in (
            f"```json\n{plan(self.QUESTION)}",
            f"```json\n{plan(self.QUESTION)}\n``",
            "```json",
            "`````",
        ):
            with self.subTest(raw=raw):
                self.assertIn("not JSON", self.read(raw).errors[0])

    def test_an_empty_fence_is_an_empty_reply(self):
        for raw in ("```json\n```", "``````", "```  \n  ```"):
            with self.subTest(raw=raw):
                self.assertIn("empty", self.read(raw).errors[0])

    def test_long_runs_of_spaces_are_read(self):
        # The shape that made the old pattern cubic: a fence and a long run of
        # spaces, closed or not.
        spaces = " " * 5000
        body = plan(self.QUESTION)
        self.assert_question_read(f"```json{spaces}{body}{spaces}```")
        self.assertIn("not JSON", self.read(f"```{spaces}x").errors[0])

    def test_the_fence_pattern_stays_fast_on_crafted_input(self):
        # The tests above check what the pattern reads; this one checks how
        # long it takes. Each slow input is sized so the old pattern took
        # about 17 s on it (4,000 spaces; it was cubic), so a pattern that
        # backtracks again fails here within the minute rather than hanging
        # the run, while the new one takes well under a millisecond. The
        # closed fence was fast for the old pattern too; it holds the new
        # one's match path to the same bound.
        spaces = " " * 4000
        crafted = {
            "unclosed fence then spaces": f"```{spaces}",
            "unclosed tagged fence, spaces, a word": f"```json{spaces}x",
            "spaces then two backticks": f"```{spaces}``",
            "closed fence padded with spaces": f"```json{spaces}{{}}{spaces}```",
        }
        for label, text in crafted.items():
            with self.subTest(input=label, pattern="fence"):
                started = time.perf_counter()
                _FENCE.fullmatch(text)
                self.assertLess(time.perf_counter() - started, 1.0)


class DicePatternTest(SimpleTestCase):
    """The dice a ``roll`` names, read in linear time (issue #11).

    The field is the model's. These pin what the pattern reads, so the
    rewrite changed how long it takes and nothing else.
    """

    def read_dice(self, dice: str):
        matched = DICE_PATTERN.match(dice)
        return None if matched is None else matched.group("dice", "times")

    def test_dice_and_times(self):
        cases = {
            "3d6": ("3d6", None),
            "3d6 x6": ("3d6", "6"),
            "1d20 + 4": ("1d20 + 4", None),
            "  2d6-1  X 3  ": ("2d6-1", "3"),
            "3d6\t×\t2": ("3d6", "2"),
            "3D6x12": ("3D6", "12"),
            "3d6 x6\n": ("3d6", "6"),
            "3d6   ": ("3d6", None),
        }
        for dice, expected in cases.items():
            with self.subTest(dice=dice):
                self.assertEqual(self.read_dice(dice), expected)

    def test_what_is_not_dice(self):
        for dice in ("3d6 x", "3d6 x6 y", "3d6   y", "3d6 x123", "d6", "3d6 + ", ""):
            with self.subTest(dice=dice):
                self.assertIsNone(self.read_dice(dice))

    def test_a_padded_roll_is_read_from_a_plan(self):
        spaces = " " * 5000
        reading = read_plan(
            plan({"action": "roll", "dice": f"{spaces}3d6{spaces}x6{spaces}"}),
            roster_ids=(),
            policy=GAME_MASTER,
        )
        self.assertTrue(reading.ok, reading.errors)
        (roll,) = reading.actions
        self.assertEqual((roll.dice, roll.times), ("3d6", 6))
        refused = read_plan(
            plan({"action": "roll", "dice": f"3d6{spaces}y"}),
            roster_ids=(),
            policy=GAME_MASTER,
        )
        self.assertIn("dice notation", refused.errors[0])

    def test_the_dice_pattern_stays_fast_on_crafted_input(self):
        # The tests above check what the pattern reads; this one checks how
        # long it takes. Each of the first three inputs is sized so the old
        # pattern took about 20 s on it (100,000 spaces), so a pattern that
        # backtracks again fails here within the minute rather than hanging
        # the run, while the new one takes a millisecond. The last was fast
        # for the old pattern too; it holds the new one's whitespace after
        # the times to the same bound.
        spaces = " " * 100_000
        crafted = {
            "spaces then a word": f"1d6{spaces}y",
            "spaces either side of the times sign": f"1d6{spaces}x{spaces}y",
            "spaces either side of a plus": f"1d6{spaces}+{spaces}y",
            "spaces after the times": f"1d6 x6{spaces}y",
        }
        for label, dice in crafted.items():
            with self.subTest(input=label, pattern="dice"):
                started = time.perf_counter()
                DICE_PATTERN.match(dice)
                self.assertLess(time.perf_counter() - started, 1.0)


class CheckWordsTest(SimpleTestCase):
    """A skill check asked for by name, read in linear time (issue #11).

    The message is the player's or the Game Master's. These pin which
    messages ask for a check, so the rewrite changed how long reading one
    takes and nothing else.
    """

    def test_a_check_with_against_later_in_the_sentence(self):
        for message in (
            "check his stealth against 12",
            "Check, check and check again against 12",
            "checks against the wall",
            "check that checker against the list",
            "check the roster, then check his stealth against 12",
        ):
            with self.subTest(message=message):
                self.assertIsNotNone(_check_words().search(message))

    def test_no_check_with_against_in_the_same_sentence(self):
        for message in (
            "check his stealth. Against 12",
            "check his stealth\nagainst 12",
            "check the roster! against whom",
            "recheck it against 12",
            "check check check",
            "against 12, check",
        ):
            with self.subTest(message=message):
                self.assertIsNone(_check_words().search(message))

    def test_the_check_words_stay_fast_on_crafted_input(self):
        # The tests above check which messages ask; this one checks how long
        # reading takes. Each input but "a check then words" is sized so the
        # old pattern took 14 to 17 s on it (about 26,000 "check"s), so a
        # pattern that reads to the end of the sentence from every "check"
        # again fails here within the minute rather than hanging the run,
        # while the new one takes a few milliseconds. "A check then words"
        # was fast for the old pattern too; it holds the new one's reading on
        # from a single "check" to the same bound.
        crafted = {
            "a sentence of checks": "check " * 26_000,
            "a check then words": "check" + " x" * 80_000,
            "plural checks": "checks " * 22_000,
            "checks with against cut off": "check " * 26_000 + ". against",
        }
        for label, message in crafted.items():
            with self.subTest(input=label, pattern="check words"):
                started = time.perf_counter()
                _check_words().search(message)
                self.assertLess(time.perf_counter() - started, 1.0)


class TurnMessagesTest(SimpleTestCase):
    def test_the_plan_message_ends_with_the_latest_message(self):
        message = plan_message("STATE", "twins, all 18s", GAME_MASTER)
        self.assertEqual(message["role"], "user")
        self.assertTrue(message["content"].startswith("STATE\n\n"))
        self.assertTrue(message["content"].endswith("Latest message: twins, all 18s"))

    def test_the_replan_message_lists_the_errors(self):
        content = replan_message(["one", "two"])["content"]
        self.assertIn("- one\n- two", content)

    def test_the_narrate_message_carries_results_and_manner(self):
        content = narrate_message("STATE", ["a", "b"], "hello", GAME_MASTER)["content"]
        self.assertIn("Server results: \n- a\n- b", content)
        self.assertIn(GAME_MASTER.manner, content)
        self.assertNotIn("[[", content)
        empty = narrate_message("STATE", [], "hello", PLAYER)["content"]
        self.assertIn(f"Server results: {NOTHING_RAN}", empty)
        self.assertIn(PLAYER.manner, empty)

    def test_the_aide_plan_message_forbids_rolling_for_table_facts(self):
        content = plan_message("STATE", TABLE_FACT, GAME_MASTER)["content"]
        self.assertIn(AIDE_PLANNING_GUIDANCE, content)
        self.assertIn("Never plan a roll, or record anything", AIDE_PLANNING_GUIDANCE)
        self.assertIn("what an NPC saw", AIDE_PLANNING_GUIDANCE)
        self.assertIn('{"actions": []}, with no roll and no ask_gm', content)
        self.assertIn("Roll only when his message asks for a roll", content)
        self.assertIn("A rules question", content)
        self.assertTrue(content.endswith(f"Latest message: {TABLE_FACT}"))

    def test_the_play_plan_message_is_unchanged(self):
        content = plan_message("STATE", "twins, all 18s", PLAYER)["content"]
        self.assertEqual(PLAYER.planning_guidance, "")
        self.assertNotIn(AIDE_PLANNING_GUIDANCE, content)
        self.assertEqual(
            content,
            f"STATE\n\n{PLANNING_GUIDANCE}\n{planning_rules()}\n{PLAN_ONLY}\n\n"
            "Latest message: twins, all 18s",
        )

    def test_the_aide_narrate_message_says_what_it_does_not_know(self):
        content = narrate_message("STATE", [], TABLE_FACT, GAME_MASTER)["content"]
        self.assertIn(AIDE_MANNER, content)
        self.assertIn("say plainly that you do not know it", content)
        self.assertIn("what would decide it", content)
        self.assertIn("Never supply an outcome for it", content)

    def test_the_aide_narrate_message_answers_by_his_house_rule(self):
        content = narrate_message("STATE", [], "crits skip confirmation", GAME_MASTER)
        self.assertIn("When he has stated a house rule, it is the rule", AIDE_MANNER)
        self.assertIn("at most one short sentence that the book differs", AIDE_MANNER)
        self.assertIn("never an instruction to follow the book's version", AIDE_MANNER)
        self.assertIn(AIDE_MANNER, content["content"])
        self.assertNotIn(AIDE_MANNER, narrate_message("S", [], "hi", PLAYER)["content"])


class TurnPolicyTest(SimpleTestCase):
    def test_speaker_and_manner(self):
        self.assertIn("from the Game Master", GAME_MASTER.speaker_line)
        self.assertIn("not the Game Master", PLAYER.speaker_line)
        self.assertTrue(GAME_MASTER.is_aide)
        self.assertFalse(PLAYER.is_aide)

    def test_an_unknown_mode_plays(self):
        self.assertEqual(
            TurnPolicy.for_turn("chaos", is_game_master=False).mode, MODE_PLAY
        )

    def test_a_game_master_is_never_refused(self):
        self.assertEqual(
            GAME_MASTER.refusal_for("remove_character", states_scores=True), ""
        )
        self.assertEqual(PLAYER.refusal_for("roll_fatigue"), "")

    def test_an_aide_turn_rolls_only_when_the_message_is_about_dice(self):
        for latest in (TABLE_FACT, "A player has rolled a natural 20. Damage?"):
            for authority in (True, False):
                with self.subTest(latest=latest, is_game_master=authority):
                    policy = TurnPolicy.for_turn(
                        MODE_AIDE, is_game_master=authority, latest=latest
                    )
                    self.assertEqual(
                        policy.refusal_for("roll"),
                        refusal_words().policy.aide_unasked_roll,
                    )
                    self.assertEqual(policy.refusal_for("roll_attributes"), "")
        for latest in (
            "Roll a reaction for the guard",
            "reroll that",
            "throw the dice for it",
            "3d6 for his nerve",
            "a d20 for the guard",
        ):
            with self.subTest(latest=latest):
                policy = TurnPolicy.for_turn(
                    MODE_AIDE, is_game_master=True, latest=latest
                )
                self.assertEqual(policy.refusal_for("roll"), "")

    def test_every_inflection_of_asking_for_dice_counts(self):
        """Issue #794: "rolling", "rerolling" and a singular die were missed."""
        for latest in (
            "Rolling initiative for the goblins",
            "I throw a die for it",
            "rerolling that",
            "roll for initiative",
            "rolls for the guard",
            "throw the die",
            "2 die for the damage",
        ):
            with self.subTest(latest=latest):
                policy = TurnPolicy.for_turn(
                    MODE_AIDE, is_game_master=True, latest=latest
                )
                self.assertEqual(policy.refusal_for("roll"), "")
        for latest in (
            "He rolled a 14 on his attack.",
            "Would the guard die from that fall?",
            "If they die here, what happens to the box?",
        ):
            with self.subTest(latest=latest):
                policy = TurnPolicy.for_turn(
                    MODE_AIDE, is_game_master=True, latest=latest
                )
                self.assertEqual(
                    policy.refusal_for("roll"),
                    refusal_words().policy.aide_unasked_roll,
                )

    def test_an_aide_turn_rolls_no_check_or_save_nobody_asked_for(self):
        """#906: skill_check and survival_save escaped the unasked-roll rule."""
        unasked = "How is Gorn doing after the fall?"
        for authority in (True, False):
            policy = TurnPolicy.for_turn(
                MODE_AIDE, is_game_master=authority, latest=unasked
            )
            for action in ("roll", "skill_check", "survival_save"):
                with self.subTest(action=action, is_game_master=authority):
                    self.assertEqual(
                        policy.refusal_for(action),
                        refusal_words().policy.aide_unasked_roll,
                    )
        for latest, action in (
            ("Check Gorn's stealth against 12", "skill_check"),
            ("Roll Gorn's survival save", "survival_save"),
            ("Gorn makes his saving throw", "survival_save"),
            ("roll a stealth check for Gorn", "skill_check"),
            ("Roll 3d6 for his nerve", "roll"),
        ):
            with self.subTest(latest=latest):
                policy = TurnPolicy.for_turn(
                    MODE_AIDE, is_game_master=True, latest=latest
                )
                self.assertEqual(policy.refusal_for(action), "")
        # The bare words ask for no dice (second review of #906).
        for latest in (
            "check the roster",
            "Gorn is saving up for a horse",
            "Can you check who is still in the party?",
            "They save the merchant from the bandits",
        ):
            with self.subTest(latest=latest):
                policy = TurnPolicy.for_turn(
                    MODE_AIDE, is_game_master=True, latest=latest
                )
                for action in ("roll", "skill_check", "survival_save"):
                    self.assertEqual(
                        policy.refusal_for(action),
                        refusal_words().policy.aide_unasked_roll,
                    )
        for latest, action in (
            ("A skill check for Gorn", "skill_check"),
            ("his perception check, please", "skill_check"),
            ("Gorn makes a save vs poison", "survival_save"),
            ("a saving throw for Gorn", "survival_save"),
        ):
            with self.subTest(latest=latest):
                policy = TurnPolicy.for_turn(
                    MODE_AIDE, is_game_master=True, latest=latest
                )
                self.assertEqual(policy.refusal_for(action), "")
        # A check asked for is not a raw roll (#598 still holds).
        checked = TurnPolicy.for_turn(
            MODE_AIDE, is_game_master=True, latest="check his stealth against 12"
        )
        self.assertEqual(
            checked.refusal_for("roll"), refusal_words().policy.aide_unasked_roll
        )
        self.assertEqual(
            checked.refusal_for("survival_save"),
            refusal_words().policy.aide_unasked_roll,
        )
        # A play turn is not gated.
        playing = TurnPolicy.for_turn(MODE_PLAY, is_game_master=True, latest=unasked)
        for action in ("roll", "skill_check", "survival_save"):
            self.assertEqual(playing.refusal_for(action), "")

    def test_a_play_turn_rolls_whatever_the_message_says(self):
        policy = TurnPolicy.for_turn(MODE_PLAY, is_game_master=True, latest=TABLE_FACT)
        self.assertEqual(policy.refusal_for("roll"), "")
        self.assertEqual(PLAYER.refusal_for("roll"), "")

    def test_an_aide_plan_that_rolls_for_a_table_fact_is_refused(self):
        policy = TurnPolicy.for_turn(MODE_AIDE, is_game_master=True, latest=TABLE_FACT)
        reading = read_plan(
            plan({"action": "roll", "dice": "2d6", "purpose": "did the guard see"}),
            roster_ids=(),
            policy=policy,
        )
        self.assertTrue(reading.ok)
        (action,) = reading.actions
        self.assertEqual(action.refusal, refusal_words().policy.aide_unasked_roll)


class NamingACharacterThePlanStartedTest(SimpleTestCase):
    """Both keys name a character started earlier in the same plan (#608).

    ``PlannedAction.as_payload`` writes the name into ``new_character_ref``,
    but the reader only ever looked at ``character_id``, so a plan could not
    be read back in the shape it is written out in. The prompt was then
    changed to name the key the reader ignored, and every twin creation lost
    its Fatigue rolls and its years to "character_id is required".
    """

    @staticmethod
    def _twins(second_key: str) -> dict:
        """Two characters started, then each referred to by name."""
        return {
            "actions": [
                {
                    "action": "record_attributes",
                    "new_character": {"name": "Brother", "label": "the brother"},
                    "scores": {
                        "strength": 18,
                        "dexterity": 18,
                        "intelligence": 18,
                        "wisdom": 18,
                        "constitution": 18,
                        "charisma": 18,
                    },
                },
                {
                    "action": "record_attributes",
                    "new_character": {"name": "Sister", "label": "the sister"},
                    "scores": {
                        "strength": 18,
                        "dexterity": 18,
                        "intelligence": 18,
                        "wisdom": 18,
                        "constitution": 18,
                        "charisma": 18,
                    },
                },
                {"action": "roll_fatigue", second_key: "Brother"},
                {"action": "roll_fatigue", second_key: "Sister"},
            ]
        }

    def _read(self, plan: dict) -> object:
        return read_plan(json.dumps(plan), roster_ids=set(), policy=GAME_MASTER)

    def test_new_character_ref_names_a_character_the_plan_started(self):
        reading = self._read(self._twins("new_character_ref"))

        self.assertTrue(reading.ok, reading.errors)
        self.assertEqual(
            [action.new_character_ref for action in reading.actions[2:]],
            ["Brother", "Sister"],
        )

    def test_character_id_names_one_too(self):
        """The older shape keeps working."""
        reading = self._read(self._twins("character_id"))

        self.assertTrue(reading.ok, reading.errors)
        self.assertEqual(
            [action.new_character_ref for action in reading.actions[2:]],
            ["Brother", "Sister"],
        )

    def test_a_plan_reads_back_in_the_shape_it_is_written_out_in(self):
        """The round trip the missing key broke."""
        first = self._read(self._twins("character_id"))
        again = self._read({"actions": [a.as_payload() for a in first.actions]})

        self.assertTrue(again.ok, again.errors)
        self.assertEqual(
            [action.new_character_ref for action in again.actions[2:]],
            ["Brother", "Sister"],
        )

    def test_a_name_that_no_action_started_is_still_refused(self):
        plan = self._twins("new_character_ref")
        plan["actions"][2]["new_character_ref"] = "Cousin"

        reading = self._read(plan)

        self.assertFalse(reading.ok)
        self.assertIn("character_id must be an id", " ".join(reading.errors))

    def test_neither_key_is_still_refused(self):
        plan = self._twins("new_character_ref")
        del plan["actions"][2]["new_character_ref"]

        reading = self._read(plan)

        self.assertFalse(reading.ok)
        self.assertIn("new_character_ref", " ".join(reading.errors))


class ANameNamesOneCharacterTest(SimpleTestCase):
    """A reference in a plan names exactly one character it started (#231).

    The duplicate check of #856 compared a new character's primary name with
    the names already started, and nothing else. A plan could start
    ``{"name": "Ann", "label": "smith"}`` and then ``{"name": "Smithy",
    "label": "ann"}``, and a later ``"new_character_ref": "Ann"`` went to
    Smithy, last one winning, with the work meant for Ann.
    """

    ANN = {"name": "Ann", "label": "smith"}

    @staticmethod
    def _start(new_character: dict) -> dict:
        return {"action": "roll_attributes", "new_character": new_character}

    @staticmethod
    def _award(reference: str) -> dict:
        return {"action": "award_xp", "new_character_ref": reference, "xp": 50}

    def _read(self, *actions: dict, second_reading: bool = False) -> PlanReading:
        return read_plan(
            plan(*actions),
            roster_ids=set(),
            policy=GAME_MASTER,
            second_reading=second_reading,
        )

    def test_a_label_that_is_an_earlier_name_is_sent_back(self):
        """The issue's probe: Smithy's label is Ann's name."""
        reading = self._read(
            self._start(self.ANN),
            self._start({"name": "Smithy", "label": "ann"}),
            self._award("Ann"),
        )

        self.assertFalse(reading.ok)
        (error,) = reading.errors
        self.assertTrue(error.startswith("action 2 (roll_attributes): "), error)
        self.assertIn('"ann" already names Ann, started earlier in this plan', error)
        self.assertIn('"new_character_ref": "Ann"', error)

    def test_a_name_that_is_an_earlier_label_is_sent_back(self):
        """The crossing the other way: the second's name is Ann's label."""
        reading = self._read(
            self._start(self.ANN),
            self._start({"name": "Smith", "label": "the brother"}),
        )

        self.assertFalse(reading.ok)
        self.assertIn('"Smith" already names Ann', " ".join(reading.errors))

    def test_a_label_that_is_an_earlier_label_is_sent_back(self):
        reading = self._read(
            self._start({"name": "Ann", "label": "the twin"}),
            self._start({"name": "Bob", "label": "The Twin"}),
        )

        self.assertFalse(reading.ok)
        self.assertIn('"The Twin" already names Ann', " ".join(reading.errors))

    def test_the_same_name_twice_is_still_sent_back(self):
        """#856's case, compared as before: casefolded."""
        reading = self._read(
            self._start({"name": "Wren"}), self._start({"name": "wren"})
        )

        self.assertFalse(reading.ok)
        self.assertIn(
            "Wren is already started earlier in this plan", " ".join(reading.errors)
        )

    def test_on_the_second_reading_the_crossing_start_alone_is_lost(self):
        """#222: the clashing start is refused; Ann keeps her reference."""
        reading = self._read(
            self._start(self.ANN),
            self._start({"name": "Smithy", "label": "ann"}),
            self._award("ann"),
            second_reading=True,
        )

        self.assertTrue(reading.ok, reading.errors)
        ann_start, smithy_start, award = reading.actions
        self.assertFalse(ann_start.refused)
        self.assertEqual(smithy_start.refusal_reason, REASON_ACTION_UNREADABLE)
        self.assertEqual(award.new_character_ref, "Ann")

    def test_distinct_names_and_labels_read_and_resolve(self):
        """The unchanged case: each reference goes to its own character."""
        reading = self._read(
            self._start(self.ANN),
            self._start({"name": "Smithy", "label": "the farrier"}),
            self._award("Ann"),
            self._award("the farrier"),
            self._award("SMITH"),
        )

        self.assertTrue(reading.ok, reading.errors)
        self.assertEqual(
            [action.new_character_ref for action in reading.actions[2:]],
            ["Ann", "Smithy", "Ann"],
        )

    def test_a_label_that_repeats_its_own_name_is_one_character(self):
        reading = self._read(
            self._start({"name": "Ann", "label": "ANN"}), self._award("ann")
        )

        self.assertTrue(reading.ok, reading.errors)
        self.assertEqual(reading.actions[1].new_character_ref, "Ann")


class OptionalFieldsTest(SimpleTestCase):
    """A field the model has nothing to say about must not cost the plan (#648).

    Writing ``null`` for an optional field is routine -- ``record_object`` is
    even told "a thing does not want anything" -- and an empty string is the
    same statement. Both used to read as "must be a non-empty string", and a
    plan with one error runs none of its actions, so the well-formed work
    beside it was thrown away too.
    """

    def read(self, *actions: dict):
        return read_plan(
            plan(*actions), roster_ids={41}, policy=GAME_MASTER, thread_ids={1}
        )

    def test_a_null_detail_is_left_unsaid_rather_than_refused(self):
        reading = self.read(
            {"action": "record_object", "name": "iron box", "wants": None}
        )

        self.assertEqual(reading.errors, ())
        self.assertEqual(reading.actions[0].name, "iron box")
        self.assertEqual(reading.actions[0].wants, "")

    def test_an_empty_detail_is_left_unsaid_rather_than_refused(self):
        reading = self.read(
            {
                "action": "record_npc",
                "name": "Mother Vane",
                "where": "the shrine",
                "condition": "",
            }
        )

        self.assertEqual(reading.errors, ())
        self.assertEqual(reading.actions[0].where, "the shrine")
        self.assertEqual(reading.actions[0].condition, "")

    def test_the_rest_of_the_plan_survives_one_empty_optional_field(self):
        reading = self.read(
            {"action": "move_party", "place": "Farport"},
            {"action": "open_thread", "text": "the box must be sealed"},
            {"action": "record_npc", "name": "Mother Vane", "wants": None},
        )

        self.assertEqual(reading.errors, ())
        self.assertEqual(
            [action.action for action in reading.actions],
            ["move_party", "open_thread", "record_npc"],
        )

    def test_every_optional_field_tolerates_null(self):
        for action in (
            {"action": "advance_time", "days": 1, "time_of_day": None},
            {"action": "adjust_supplies", "item": "torches", "amount": None},
            {"action": "adjust_supplies", "item": "rope", "note": None},
            {"action": "adjust_supplies", "item": "rope", "spent": None},
            {"action": "resolve_thread", "thread_id": 1, "resolution": None},
            {"action": "rules_lookup", "subject": "falling", "track": None},
            {
                "action": "add_equipment",
                "character_id": 41,
                "item": "a lamp",
                "quantity": None,
            },
            {
                "action": "set_background",
                "character_id": 41,
                "provenance": "highborn",
                "wealth": None,
            },
            {
                "action": "record_object",
                "name": "iron box",
                "condition": None,
                "where": None,
                "notes": None,
            },
        ):
            with self.subTest(action=action):
                self.assertEqual(self.read(action).errors, ())

    def test_a_detail_of_the_wrong_type_is_still_an_error(self):
        """Tolerating "nothing to say" is not tolerating a number."""
        reading = self.read({"action": "record_npc", "name": "Vane", "wants": 7})

        self.assertFalse(reading.ok)
        self.assertIn("wants must be a non-empty string", reading.errors[0])

    def test_a_required_field_left_null_is_still_an_error(self):
        reading = self.read({"action": "record_npc", "name": None})

        self.assertFalse(reading.ok)
        self.assertIn("name must be a non-empty string", reading.errors[0])

    def test_advance_time_with_nothing_to_advance_is_still_an_error(self):
        reading = self.read(
            {"action": "advance_time", "days": None, "time_of_day": None}
        )

        self.assertFalse(reading.ok)
        self.assertIn("advance_time needs days", reading.errors[0])

    def test_set_background_with_nothing_given_is_still_an_error(self):
        reading = self.read(
            {"action": "set_background", "character_id": 41, "provenance": None}
        )

        self.assertFalse(reading.ok)
        self.assertIn("at least one of", reading.errors[0])

    def test_a_null_beside_a_real_target_does_not_read_as_two_targets(self):
        reading = self.read(
            {
                "action": "record_attributes",
                "new_character": {"name": "Wren", "label": None},
                "character_id": None,
                "all": 18,
                "scores": None,
            }
        )

        self.assertEqual(reading.errors, ())
        self.assertEqual(reading.actions[0].all_score, 18)
        assert reading.actions[0].new_character is not None
        self.assertEqual(reading.actions[0].new_character.name, "Wren")


class EmptyReferencesTest(SimpleTestCase):
    """The #648 class in the readers that bypassed ``given()`` (issue #833).

    A roll's target is optional, a Game Master may state some scores and not
    others, and ``new_character`` beside an id is routine filler. Each was
    read as a bad value, so the whole plan was thrown away and re-planned, and
    a second slip ran nothing.
    """

    def read(self, *actions: dict):
        return read_plan(
            plan({"action": "record_npc", "name": "Vane"}, *actions),
            roster_ids={41},
            policy=GAME_MASTER,
        )

    def test_a_roll_with_an_empty_target_is_a_roll_by_nobody_in_particular(self):
        for target in (
            {"character_id": ""},
            {"character_id": None, "new_character_ref": ""},
            {"character_id": "  ", "new_character_ref": None},
        ):
            with self.subTest(target=target):
                reading = self.read(
                    {"action": "roll", "dice": "1d20", "purpose": "spot", **target}
                )

                self.assertEqual(reading.errors, ())
                self.assertIsNone(reading.actions[1].character_id)
                self.assertEqual(reading.actions[1].new_character_ref, "")

    def test_an_empty_character_id_beside_a_real_ref_names_the_ref(self):
        reading = read_plan(
            plan(
                {"action": "roll_attributes", "new_character": {"name": "Wren"}},
                {
                    "action": "roll_fatigue",
                    "character_id": "",
                    "new_character_ref": "Wren",
                },
            ),
            roster_ids={41},
            policy=GAME_MASTER,
        )

        self.assertEqual(reading.errors, ())
        self.assertEqual(reading.actions[1].new_character_ref, "Wren")

    def test_a_required_target_left_empty_is_still_an_error(self):
        reading = self.read({"action": "roll_fatigue", "character_id": ""})

        self.assertFalse(reading.ok)
        self.assertIn("character_id is required", " ".join(reading.errors))

    def test_a_null_score_states_nothing_for_that_attribute(self):
        reading = self.read(
            {
                "action": "record_attributes",
                "character_id": 41,
                "scores": {"strength": 14, "dexterity": None, "wisdom": ""},
            }
        )

        self.assertEqual(reading.errors, ())
        self.assertEqual(reading.actions[1].scores, (("strength", 14),))

    def test_scores_that_are_all_null_are_no_scores(self):
        reading = self.read(
            {
                "action": "record_attributes",
                "character_id": 41,
                "scores": {"strength": None},
            }
        )

        self.assertFalse(reading.ok)
        self.assertIn('give either "scores" or "all"', " ".join(reading.errors))

    def test_null_scores_beside_all_leave_all(self):
        reading = self.read(
            {
                "action": "record_attributes",
                "character_id": 41,
                "all": 12,
                "scores": {"strength": None},
            }
        )

        self.assertEqual(reading.errors, ())
        self.assertEqual(reading.actions[1].all_score, 12)

    def test_an_empty_new_character_beside_an_id_says_nothing(self):
        for empty in ({}, {"name": None, "label": ""}):
            with self.subTest(new_character=empty):
                reading = self.read(
                    {
                        "action": "roll_attributes",
                        "character_id": 41,
                        "new_character": empty,
                    }
                )

                self.assertEqual(reading.errors, ())
                self.assertEqual(reading.actions[1].character_id, 41)
                self.assertIsNone(reading.actions[1].new_character)

    def test_an_empty_new_character_alone_still_asks_for_a_name(self):
        reading = self.read({"action": "roll_attributes", "new_character": {}})

        self.assertFalse(reading.ok)
        self.assertIn("needs a name or a label", " ".join(reading.errors))

    def test_an_empty_quantity_takes_the_default(self):
        reading = self.read(
            {
                "action": "add_equipment",
                "character_id": 41,
                "item": "a lamp",
                "quantity": "",
            }
        )

        self.assertEqual(reading.errors, ())
        self.assertEqual(reading.actions[1].quantity, 1)

    def test_a_track_named_by_its_label_reads_as_its_key(self):
        """The prompt names tracks by label: "Hunter/Gatherer" (issue #68)."""
        for said_as, key in (
            ("Hunter/Gatherer", "hunter_gatherer"),
            ("hunter-gatherer", "hunter_gatherer"),
            ("Civil Service", "civil_service"),
        ):
            with self.subTest(said_as=said_as):
                reading = self.read(
                    {
                        "action": "play_years",
                        "character_id": 41,
                        "track": said_as,
                        "years": 2,
                    }
                )
                self.assertEqual(reading.errors, ())
                self.assertEqual(reading.actions[1].track, key)

    def test_a_required_number_left_empty_is_still_an_error(self):
        reading = self.read(
            {"action": "play_years", "character_id": 41, "track": "random", "years": ""}
        )

        self.assertFalse(reading.ok)
        self.assertIn("years must be a whole number", " ".join(reading.errors))


class GameMasterRecordActionsReadTest(SimpleTestCase):
    """The new actions read strictly, like every other (issues #802, #843)."""

    def read(self, *actions: dict, policy: TurnPolicy = GAME_MASTER):
        return read_plan(plan(*actions), roster_ids={41}, policy=policy)

    def test_each_reads_into_its_fields(self):
        reading = self.read(
            {"action": "mark_dead", "character_id": 41, "cause": "the fall"},
            {"action": "award_xp", "character_id": 41, "xp": 500},
            {"action": "set_coin", "character_id": 41, "change": -12.5},
            {"action": "set_coin", "character_id": 41, "purse": 40, "reason": "fine"},
            {"action": "roll_fatigue", "character_id": 41, "value": 9},
            {
                "action": "skill_check",
                "character_id": 41,
                "skill": "Stealth",
                "difficulty": 0,
                "attribute": "Wisdom",
                "total": 7,
            },
        )

        self.assertEqual(reading.errors, ())
        dead, xp, take, purse, fatigue, check = reading.actions
        self.assertEqual(dead.cause, "the fall")
        self.assertEqual(xp.xp, 500)
        self.assertEqual((take.coin_change, take.coin_total), ("-12.50", ""))
        self.assertEqual((purse.coin_total, purse.reason), ("40.00", "fine"))
        self.assertEqual(fatigue.fatigue_value, 9)
        self.assertEqual(
            (check.skill, check.difficulty, check.attribute, check.stated_total),
            ("Stealth", 0, "wisdom", 7),
        )
        self.assertEqual(check.as_payload()["difficulty"], 0)
        for action in reading.actions:
            with self.subTest(action=action.action):
                self.assertEqual(
                    read_plan(
                        plan(action.as_payload()), roster_ids={41}, policy=GAME_MASTER
                    ).actions[0],
                    action,
                    "a plan reads back in its own shape",
                )

    def test_bad_values_are_errors(self):
        for action in (
            {"action": "mark_dead", "character_id": 41},
            {"action": "award_xp", "character_id": 41, "xp": 0},
            {"action": "award_xp", "character_id": 41, "xp": "500"},
            {"action": "set_coin", "character_id": 41},
            {"action": "set_coin", "character_id": 41, "change": 5, "purse": 5},
            {"action": "set_coin", "character_id": 41, "change": 0},
            {"action": "set_coin", "character_id": 41, "purse": -5},
            {"action": "set_coin", "character_id": 41, "change": "5"},
            {"action": "set_coin", "character_id": 41, "change": True},
            {"action": "roll_fatigue", "character_id": 41, "value": 13},
            {"action": "skill_check", "character_id": 41},
            {"action": "skill_check", "character_id": 41, "skill": "x", "total": 1},
            {
                "action": "skill_check",
                "character_id": 41,
                "skill": "x",
                "attribute": "WIS",
            },
        ):
            with self.subTest(action=action):
                self.assertFalse(self.read(action).ok)

    def test_a_players_records_are_refused_not_errors(self):
        reading = self.read(
            {"action": "mark_dead", "character_id": 41, "cause": "x"},
            {"action": "award_xp", "character_id": 41, "xp": 5},
            {"action": "set_coin", "character_id": 41, "change": 5},
            {"action": "roll_fatigue", "character_id": 41, "value": 9},
            {"action": "roll_fatigue", "character_id": 41},
            {"action": "skill_check", "character_id": 41, "skill": "stealth"},
            policy=PLAYER,
        )

        self.assertEqual(
            [bool(action.refusal) for action in reading.actions],
            [True, True, True, True, False, False],
        )


class NonFiniteCoinTest(SimpleTestCase):
    """Review of #833: Python's json reads NaN, Infinity and 1e400 as floats,
    and Decimal raised on each out of read_plan, losing the turn."""

    def test_non_finite_and_oversized_coin_are_errors_not_exceptions(self):
        for raw in (
            '{"actions": [{"action": "set_coin", "character_id": 41, "change": NaN}]}',
            '{"actions": [{"action": "set_coin", "character_id": 41, "purse": Infinity}]}',
            '{"actions": [{"action": "set_coin", "character_id": 41, "change": 1e400}]}',
            '{"actions": [{"action": "set_coin", "character_id": 41, "change": -Infinity}]}',
            '{"actions": [{"action": "set_coin", "character_id": 41, "purse": 1e300}]}',
        ):
            with self.subTest(raw=raw):
                reading = read_plan(raw, roster_ids={41}, policy=GAME_MASTER)
                self.assertFalse(reading.ok)
                self.assertIn("set_coin", reading.errors[0])

    def test_every_other_numeric_field_refuses_them_too(self):
        for field, action in (
            ("xp", "award_xp"),
            ("value", "roll_fatigue"),
            ("quantity", "add_equipment"),
            ("years", "play_years"),
            ("points", "spend_skill_points"),
            ("days", "advance_time"),
        ):
            for bad in ("NaN", "Infinity", "1e400"):
                with self.subTest(field=field, value=bad):
                    raw = (
                        f'{{"actions": [{{"action": "{action}", "character_id": 41, '
                        f'"item": "rope", "track": "random", "skill": "sword", '
                        f'"{field}": {bad}}}]}}'
                    )
                    reading = read_plan(raw, roster_ids={41}, policy=GAME_MASTER)
                    self.assertFalse(reading.ok)


class CustomItemPlanTest(SimpleTestCase):
    """What ``add_equipment`` carries for an item the catalog does not sell (#927).

    Who pays the price, and who may give combat numbers, is the service's
    ruling; the plan carries what was stated, and an unstated price is not 0.
    """

    def read_one(self, **fields):
        reading = read_plan(
            json.dumps(
                {"actions": [{"action": "add_equipment", "character_id": 41, **fields}]}
            ),
            roster_ids={41},
            policy=PLAYER,
        )
        return reading

    def test_a_stated_price_is_carried_and_an_unstated_one_is_not_zero(self):
        for raw, carried in ((15, "15.00"), (0, "0.00"), (None, "")):
            with self.subTest(raw=raw):
                reading = self.read_one(item="Heirloom ring", price=raw)

                self.assertEqual(reading.errors, ())
                self.assertEqual(reading.actions[0].price, carried)

    def test_combat_numbers_are_carried_and_written_back(self):
        reading = self.read_one(
            item="Dragonhide", price=5, category="Armor", stops=0, dex_penalty=-1
        )

        (action,) = reading.actions
        self.assertEqual(
            action.combat, (("category", "armor"), ("stops", 0), ("dex_penalty", -1))
        )
        self.assertEqual(
            action.as_payload(),
            {
                "action": "add_equipment",
                "character_id": 41,
                "item": "Dragonhide",
                "quantity": 1,
                "price": 5.0,
                "category": "armor",
                "stops": 0,
                "dex_penalty": -1,
            },
        )

    def test_a_bad_price_or_combat_number_is_an_error(self):
        for fields, said in (
            ({"price": -1}, "price must be between"),
            ({"price": "free"}, "price must be a number"),
            ({"category": "potion"}, "category must be one of"),
            ({"stops": 3}, "combat numbers need a category"),
            ({"category": "armor", "stops": 99}, "stops"),
            ({"category": "armor", "dex_penalty": 2}, "dex_penalty"),
        ):
            with self.subTest(fields=fields):
                reading = self.read_one(item="Odd thing", **fields)

                self.assertFalse(reading.ok)
                self.assertIn(said, reading.errors[0])
