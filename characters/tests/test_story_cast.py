"""Issue #18: a spell cast outside a battle, from the record.

casting-spells.md: "Spells cost mana equal to the spell's level" and "Roll:
3d6 ≤ INT or WIS (depending on the spell)"; the very high and very low
totals are the canon's ``casting_failure`` block and success tiers, judged by
the board's own ceiling (``battle.magic_rules.loaded_casting_success_ceiling``).

Most tests seat invented magic rules (``battle.tests.magic_fixtures``), so the
totals they pin hold under any canon; the last class reads the loaded canon's.

The cast's words are the ``[magic]`` table of ``config/characters-refusals.toml``
(tarmar-studio #194), Spencer's to edit, so the classes that read them run under
the fixed words (``characters.tests.fixed_refusals``): each sentence is its own
key, so a line that reaches the player proves which key it was built from.
"""

import re
from dataclasses import replace
from unittest.mock import patch

from django.urls import reverse
from tarmar_engine.magic import CastingSuccessTier
from tarmar_engine.spells import SPELLS

from battle.magic_rules import CASTING_DICE, magic_rules
from battle.tests.magic_fixtures import (
    CASTING_FAILURE_RULES,
    casting_faces,
    seated_rules,
)
from characters.equipment import get_item
from characters.magic import cast_in_story, castable_spells
from characters.refusal_words import game_master_call_note, refusal_words
from characters.services import CharacterChangeError
from characters.skill_checks import injury_penalty
from characters.tests.fixed_refusals import with_fixed_refusals
from characters.views.mechanics import CAST_HISTORY_FIELD
from common.rolling import dice_total_range
from common.test_helpers import BaseTestCase, FacesRoller, create_character

#: The seated rules: a natural 12 or more fails, 12 and 13 spend the mana, 13
#: starts a Runaway (magic_fixtures.CASTING_FAILURE), and a natural 3 or 4 is
#: a bright cast that gives one mana back.
RULES = replace(
    CASTING_FAILURE_RULES,
    casting_success_tiers=(
        CastingSuccessTier(
            key="bright",
            label="Bright cast",
            natural_totals=frozenset({3, 4}),
            effect_bonus=1,
            mana_refund=1,
        ),
    ),
)

#: A level-3 INT spell that must hit, and a WIS spell that need not.
BOLT = SPELLS["lightning_bolt"]
HEAL = SPELLS["heal"]
#: A spell that is learned and never cast (tarmar-studio#208).
COUNTER = SPELLS["counter_1"]
#: Every catalog spell that can be cast: all but the generic counters.
CAST_KEYS = sorted(key for key, spell in SPELLS.items() if not spell.generic_counter)

#: Where the board's seat answers whether the character is fighting.
LIVE_FIGHT = "characters.magic.seated_in_a_live_fight"


def magic_words():
    """The configured words of ``characters.magic`` (``[magic]`` in
    ``config/characters-refusals.toml``), which Spencer may reword."""
    return refusal_words().magic


def faces_for(total: int) -> FacesRoller:
    """A roller whose every roll lands on casting faces summing to ``total``."""
    return FacesRoller(*casting_faces(total))


class StoryCastTestCase(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(seated_rules(RULES))
        self.caster = create_character(
            self.create_user("story_caster"),
            name="Story Caster",
            intelligence=14,
            wisdom=10,
            dexterity=12,
            free_spell_points=6,
            spells={BOLT.key: 1, HEAL.key: 1},
        )

    def cast(self, spell=BOLT, total=9, *, is_game_master=False, **options):
        return cast_in_story(
            self.caster,
            spell.key,
            is_game_master=is_game_master,
            roller=options.pop("roller") if "roller" in options else faces_for(total),
            **options,
        )


@with_fixed_refusals
class CastingRollTest(StoryCastTestCase):
    def test_a_success_spends_the_spells_level_and_rolls_to_hit(self):
        cast = self.cast(total=9)
        self.assertTrue(cast.succeeded)
        self.assertEqual(cast.ceiling, 11)
        self.assertEqual(
            (cast.mana_spent, cast.mana_left), (BOLT.level, 6 - BOLT.level)
        )
        self.assertEqual(self.caster.mana_spent, BOLT.level)
        words = magic_words()
        against = words.cast_against.format(attribute="INT", score=14)
        # "Magic requiring hitting a target needs an additional DEX roll."
        self.assertEqual(
            cast.hit,
            words.hit_landed.format(rolled_by="", dice="3d6: [6, 2, 1] = 9", target=12),
        )
        self.assertEqual(
            cast.line,
            words.cast_line_succeeded.format(
                spell=BOLT.name,
                dice="3d6: [6, 2, 1] = 9",
                ceiling=11,
                against=against,
            )
            + words.cast_mana_spent.format(
                spent=BOLT.level, refund=0, left=6 - BOLT.level
            )
            + words.cast_hit.format(hit=cast.hit),
        )

    def test_the_aim_is_the_boards_dex_with_worn_armour(self):
        # The board aims under combat_dexterity_without_modifiers: worn
        # armour's own DEX penalty counts (battle.services' seat).
        chainmail = get_item("chainmail")
        assert chainmail is not None, "the loaded catalog carries chainmail"
        penalty = chainmail["dex_penalty"]
        self.assertLess(penalty, 0)
        self.caster.equipment = [
            {"item_id": "chainmail", "quantity": 1, "in_pack": False, "equipped": True}
        ]
        cast = self.cast(total=12 + penalty)
        self.assertEqual(
            cast.hit,
            magic_words().hit_landed.format(
                rolled_by="", dice=cast.dice, target=12 + penalty
            ),
        )
        cast = self.cast(total=12 + penalty + 1)
        self.assertEqual(
            cast.hit,
            magic_words().hit_missed.format(
                rolled_by="", dice=cast.dice, target=12 + penalty
            ),
        )

    def test_the_injury_table_lowers_the_aim_too(self):
        fatigue = self.caster.fatigue
        assert fatigue is not None, "the caster's Fatigue pool is known"
        self.caster.fatigue_damage = fatigue - 3
        cast = self.cast(total=11)
        self.assertEqual(
            cast.hit,
            magic_words().hit_missed.format(rolled_by="", dice=cast.dice, target=10),
        )

    def test_a_spell_that_need_not_hit_rolls_no_dex(self):
        self.assertEqual(self.cast(HEAL, total=6).hit, "")

    def test_the_spells_attribute_is_the_one_rolled_under(self):
        cast = self.cast(HEAL, total=10)
        self.assertEqual((cast.attribute, cast.attribute_score), (HEAL.attribute, 10))
        self.assertTrue(cast.succeeded)
        self.assertFalse(self.cast(HEAL, total=11).succeeded)

    def test_a_failure_over_the_attribute_keeps_the_mana(self):
        self.caster.intelligence = 8
        cast = self.cast(total=10)
        self.assertFalse(cast.succeeded)
        self.assertEqual((cast.mana_spent, self.caster.mana_spent), (0, 0))
        words = magic_words()
        self.assertEqual(
            cast.line,
            words.cast_line_failed.format(
                spell=BOLT.name,
                dice=cast.dice,
                ceiling=8,
                against=words.cast_against.format(attribute="INT", score=8),
            )
            + words.cast_mana_spent.format(spent=0, refund=0, left=6),
        )
        self.assertEqual(cast.hit, "")

    def test_the_fumble_floor_fails_a_total_under_the_attribute_and_spends(self):
        self.caster.intelligence = 18
        cast = self.cast(total=12)
        self.assertEqual(cast.ceiling, 11)
        self.assertFalse(cast.succeeded)
        self.assertEqual(cast.mana_spent, BOLT.level)
        self.assertFalse(cast.runaway)

    def test_the_runaway_total_starts_a_runaway_the_game_master_runs(self):
        self.caster.intelligence = 18
        cast = self.cast(total=13)
        self.assertTrue(cast.runaway)
        self.assertEqual(cast.mana_spent, BOLT.level)
        self.assertIn(magic_words().cast_runaway, cast.line)

    def test_a_success_tier_gives_mana_back(self):
        cast = self.cast(total=4)
        self.assertEqual(cast.tier, "Bright cast")
        self.assertEqual((cast.mana_refund, cast.mana_spent), (1, BOLT.level - 1))
        self.assertEqual(self.caster.mana_spent, BOLT.level - 1)
        words = magic_words()
        self.assertIn(words.cast_tier.format(tier="Bright cast"), cast.line)
        self.assertIn(
            words.cast_mana_spent_after_refund.format(
                spent=BOLT.level - 1, refund=1, left=6 - BOLT.level + 1
            ),
            cast.line,
        )

    def test_the_injury_table_lowers_the_attribute(self):
        fatigue = self.caster.fatigue
        assert fatigue is not None, "the caster's Fatigue pool is known"
        self.caster.fatigue_damage = fatigue - 3
        self.assertEqual(injury_penalty(self.caster), -2)
        cast = self.cast(total=11)
        self.assertEqual(cast.ceiling, 11)
        self.caster.intelligence = 12
        cast = self.cast(total=11)
        self.assertEqual(cast.ceiling, 10)
        self.assertFalse(cast.succeeded)
        self.assertIn(
            magic_words().cast_against_injured.format(
                attribute="INT", score=12, penalty="-2"
            ),
            cast.line,
        )


@with_fixed_refusals
class PlayerHeldToTheRulesTest(StoryCastTestCase):
    def assert_refused(self, reason, **cast_options):
        spent_before = self.caster.mana_spent
        with self.assertRaises(CharacterChangeError) as refused:
            self.cast(**cast_options)
        self.assertIn(reason, str(refused.exception))
        self.assertEqual(self.caster.mana_spent, spent_before)

    def test_a_spell_not_on_the_record_is_refused(self):
        self.assert_refused(
            magic_words().spell_not_castable.format(spell=SPELLS["fire_ball"].name),
            spell=SPELLS["fire_ball"],
        )
        self.caster.spells = {BOLT.key: 0}
        self.assert_refused(magic_words().spell_not_castable.format(spell=BOLT.name))

    def test_the_pool_must_hold_the_whole_cost(self):
        self.caster.mana_spent = 6 - BOLT.level + 1
        self.assert_refused(
            magic_words().pool_short.format(
                spell=BOLT.name, cost=BOLT.level, pool=BOLT.level - 1
            )
        )

    def test_only_a_game_master_states_the_dice(self):
        self.assert_refused(magic_words().stated_dice_game_master_only, stated_total=5)

    def test_an_unconscious_caster_casts_nothing(self):
        self.caster.fatigue_damage = self.caster.fatigue
        self.assert_refused(
            refusal_words().skill_checks.unconscious.format(name=self.caster.name)
        )

    def test_a_dead_caster_casts_nothing_even_for_a_game_master(self):
        self.caster.is_alive = False
        self.assert_refused(
            refusal_words().skill_checks.dead.format(name=self.caster.name),
            is_game_master=True,
        )

    def test_nobody_casts_here_for_a_character_on_a_live_board(self):
        with patch(LIVE_FIGHT, return_value=True):
            self.assert_refused(
                magic_words().cast_on_the_board.format(name=self.caster.name),
                is_game_master=True,
            )

    def test_a_spell_that_must_hit_needs_dex_before_anything_is_rolled(self):
        self.caster.dexterity = None
        self.assert_refused(
            refusal_words().skill_checks.attribute_not_recorded.format(
                attribute="Dexterity"
            ),
            is_game_master=True,
        )
        self.assertEqual(self.cast(HEAL, total=6).mana_spent, HEAL.level)

    def test_an_unknown_spell_and_an_unrecorded_attribute_are_refused(self):
        with self.assertRaises(CharacterChangeError) as refused:
            cast_in_story(self.caster, "wish", is_game_master=True)
        self.assertEqual(
            str(refused.exception),
            magic_words().unknown_spell.format(spell_key="wish"),
        )
        self.caster.intelligence = None
        self.assert_refused(
            refusal_words().skill_checks.attribute_not_recorded.format(
                attribute="Intelligence"
            ),
            is_game_master=True,
        )

    @with_fixed_refusals
    def test_nobody_casts_a_counter_even_one_on_the_record(self):
        # tarmar-studio#208: learned, never cast. A Game Master's override is
        # a cast past a rule, and there is no cast here to make.
        self.assertTrue(COUNTER.generic_counter)
        self.caster.spells = {**self.caster.spells, COUNTER.key: 1}
        never_cast = refusal_words().magic.never_cast.format(spell=COUNTER.name)
        self.assertIn(COUNTER.name, never_cast)
        for is_game_master in (False, True):
            with self.subTest(is_game_master=is_game_master):
                with self.assertRaises(CharacterChangeError) as refused:
                    self.cast(COUNTER, is_game_master=is_game_master)
                self.assertEqual(str(refused.exception), never_cast)
                self.assertEqual(self.caster.mana_spent, 0)
                self.assertEqual(self.caster.dice_log, "")


@with_fixed_refusals
class GameMasterOverridesTest(StoryCastTestCase):
    def test_a_game_master_casts_a_spell_off_the_record_and_it_is_named(self):
        cast = self.cast(SPELLS["fire_ball"], total=9, is_game_master=True)
        self.assertTrue(cast.succeeded)
        off_the_record = magic_words().cast_call_not_on_the_record.format(
            spell="Fire Ball"
        )
        self.assertIn(off_the_record, cast.game_master_call)
        self.assertIn(game_master_call_note(off_the_record), cast.line)

    def test_past_the_pool_spends_only_what_is_there(self):
        self.caster.mana_spent = 5
        cast = self.cast(total=9, is_game_master=True)
        self.assertEqual((cast.mana_spent, self.caster.mana_spent), (1, 6))
        self.assertEqual(cast.mana_left, 0)
        self.assertIn(
            magic_words().cast_call_past_the_pool.format(short=BOLT.level - 1),
            cast.game_master_call,
        )

    def test_a_stated_total_is_judged_as_a_rolled_one(self):
        cast = self.cast(is_game_master=True, stated_total=13, roller=None)
        self.assertEqual(
            cast.dice,
            refusal_words().skill_checks.stated_dice.format(
                dice=CASTING_DICE, total=13
            ),
        )
        self.assertTrue(cast.runaway)
        self.assertIn(magic_words().cast_call_dice_stated, cast.game_master_call)
        lowest, highest = dice_total_range(CASTING_DICE)
        for total in (lowest - 1, highest + 1):
            with self.subTest(total=total), self.assertRaises(CharacterChangeError):
                self.cast(is_game_master=True, stated_total=total, roller=None)

    def test_a_refund_never_returns_mana_that_was_not_spent(self):
        self.caster.mana_spent = 6
        cast = self.cast(HEAL, total=4, is_game_master=True)
        self.assertEqual(cast.tier, "Bright cast")
        self.assertEqual((cast.mana_spent, cast.mana_refund), (0, 0))
        self.assertEqual(self.caster.mana_spent, 6)

    def test_the_aim_after_a_stated_total_says_the_server_rolled_it(self):
        cast = self.cast(is_game_master=True, stated_total=9)
        self.assertEqual(
            cast.hit,
            magic_words().hit_landed.format(
                rolled_by=magic_words().hit_rolled_by_the_server,
                dice="3d6: [6, 2, 1] = 9",
                target=12,
            ),
        )

    def test_a_game_master_calls_a_cast_for_an_unconscious_caster(self):
        self.caster.fatigue_damage = self.caster.fatigue
        cast = self.cast(total=9, is_game_master=True)
        self.assertIn(magic_words().cast_call_unconscious, cast.game_master_call)

    def test_an_ordinary_game_master_cast_names_no_call(self):
        self.assertEqual(self.cast(total=9, is_game_master=True).game_master_call, "")


class LoadedCanonCeilingTest(BaseTestCase):
    """A cast off the board is judged by the loaded canon's casting failure
    block: at the fumble floor it fails whatever the attribute, and one under
    it succeeds."""

    def test_a_cast_at_the_fumble_floor_fails_whatever_the_attribute(self):
        casting_failure = magic_rules().casting_failure
        if casting_failure is None:
            self.skipTest(
                "the loaded canon's casting_failure block is null: no total "
                "fails on its own"
            )
        caster = create_character(
            self.create_user("floor_caster"),
            name="Floor Caster",
            intelligence=30,
            free_spell_points=9,
            spells={BOLT.key: 1},
        )
        floor = casting_failure.fumble_floor
        cast = cast_in_story(
            caster, BOLT.key, is_game_master=False, roller=faces_for(floor)
        )
        self.assertFalse(cast.succeeded)
        self.assertEqual(cast.ceiling, floor - 1)
        expected_spent = BOLT.level if floor in casting_failure.mana_lost_totals else 0
        self.assertEqual(cast.mana_spent, expected_spent)
        self.assertEqual(cast.runaway, floor == casting_failure.runaway_total)
        under = cast_in_story(
            caster, BOLT.key, is_game_master=False, roller=faces_for(floor - 1)
        )
        self.assertTrue(under.succeeded)


@with_fixed_refusals
class CastEndpointTest(BaseTestCase):
    """The sheet's cast control: one locked change, saved whole or not at all."""

    def setUp(self):
        super().setUp()
        self.enterContext(seated_rules(RULES))
        self.owner = self.create_user("sheet_story_caster")
        self.caster = create_character(
            self.owner,
            name="Sheet Story Caster",
            intelligence=14,
            wisdom=10,
            free_spell_points=6,
            spells={HEAL.key: 1, BOLT.key: 1},
        )
        self.url = reverse("characters:cast_spell", args=[self.caster.pk])

    def post(self, body, total=6):
        with patch("characters.dice._DEFAULT_ROLLER", faces_for(total)):
            return self.post_json(self.url, body)

    def test_a_player_casts_and_the_record_keeps_it(self):
        self.login_as(self.owner)
        response = self.post({"spell": HEAL.key})
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertTrue(data["cast"]["succeeded"])
        self.assertEqual(data["current_mana"], 6 - HEAL.level)
        self.assertIn(
            f'<strong id="current-mana">{6 - HEAL.level}</strong>',
            data["injury_thresholds_html"],
        )
        self.caster.refresh_from_db()
        self.assertEqual(self.caster.mana_spent, HEAL.level)
        entry = self.caster.history[-1]
        self.assertEqual(entry["field"], CAST_HISTORY_FIELD)
        self.assertEqual(entry["new"], data["cast"]["line"])
        self.assertIn(
            magic_words().dice_log_cast.format(
                spell=HEAL.name, dice="3d6: [4, 1, 1] = 6"
            ),
            self.caster.dice_log,
        )
        self.assertIn(data["cast"]["line"], data["recent_changes_html"])

    def test_a_refused_cast_writes_nothing(self):
        self.login_as(self.owner)
        before = (self.caster.history or [], self.caster.dice_log)
        for body in ({"spell": "fire_ball"}, {"spell": HEAL.key, "total": 6}):
            with self.subTest(body=body):
                response = self.post(body)
                self.assertEqual(response.status_code, 400)
                self.caster.refresh_from_db()
                self.assertEqual(self.caster.mana_spent, 0)
                self.assertEqual(
                    (self.caster.history or [], self.caster.dice_log), before
                )

    def test_a_game_master_states_the_total_and_it_stays_out_of_the_dice_log(self):
        self.login_as(self.create_dm())
        response = self.post({"spell": "fire_ball", "total": "13"})
        self.assertEqual(response.status_code, 200, response.content)
        cast = response.json()["cast"]
        self.assertTrue(cast["runaway"])
        self.assertIn(
            magic_words().cast_call_not_on_the_record.format(spell="Fire Ball"),
            cast["game_master_call"],
        )
        self.caster.refresh_from_db()
        self.assertNotIn("Fire Ball", self.caster.dice_log)

    def test_another_players_character_is_refused(self):
        self.login_as(self.create_user("stranger"))
        self.assertEqual(self.post({"spell": HEAL.key}).status_code, 403)
        self.caster.refresh_from_db()
        self.assertEqual(self.caster.mana_spent, 0)

    def test_a_spell_that_must_hit_logs_both_rolls(self):
        self.login_as(self.owner)
        response = self.post({"spell": BOLT.key}, total=9)
        self.assertEqual(response.status_code, 200, response.content)
        self.caster.refresh_from_db()
        log_lines = self.caster.dice_log.splitlines()
        words = magic_words()
        self.assertIn(
            words.dice_log_cast.format(spell=BOLT.name, dice="3d6: [6, 2, 1] = 9"),
            log_lines,
        )
        self.assertIn(
            words.dice_log_to_hit.format(spell=BOLT.name, dice="3d6: [6, 2, 1] = 9"),
            log_lines,
        )

    def test_a_stated_total_logs_only_the_aim_the_server_rolled(self):
        self.login_as(self.create_dm())
        response = self.post({"spell": BOLT.key, "total": "9"}, total=9)
        self.assertEqual(response.status_code, 200, response.content)
        self.caster.refresh_from_db()
        log_lines = self.caster.dice_log.splitlines()
        words = magic_words()
        self.assertIn(
            words.dice_log_to_hit.format(spell=BOLT.name, dice="3d6: [6, 2, 1] = 9"),
            log_lines,
        )
        self.assertNotIn(
            words.dice_log_cast.format(spell=BOLT.name, dice="3d6: [6, 2, 1] = 9"),
            log_lines,
        )
        self.assertEqual(len(log_lines), 1)
        entry = self.caster.history[-1]
        self.assertEqual(entry["field"], CAST_HISTORY_FIELD)
        self.assertIn(
            refusal_words().skill_checks.stated_dice.format(dice=CASTING_DICE, total=9),
            entry["new"],
        )
        self.assertIn(words.hit_rolled_by_the_server.strip(), entry["new"])

    def test_a_character_on_a_live_board_is_refused_and_nothing_is_written(self):
        self.login_as(self.owner)
        with patch(LIVE_FIGHT, return_value=True):
            response = self.post({"spell": HEAL.key})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["error"],
            magic_words().cast_on_the_board.format(name=self.caster.name),
        )
        self.caster.refresh_from_db()
        self.assertEqual((self.caster.mana_spent, self.caster.dice_log), (0, ""))
        self.assertFalse(self.caster.history)


class CastControlOnTheSheetTest(BaseTestCase):
    """The sheet offers a player the spells they can cast, a Game Master all."""

    def test_the_control_lists_the_castable_spells(self):
        owner = self.create_user("control_caster")
        # A Counter on the record is listed for nobody (tarmar-studio#208).
        caster = create_character(
            owner,
            name="Control Caster",
            spells={HEAL.key: 1, BOLT.key: 0, COUNTER.key: 1},
        )
        url = reverse("characters:edit", args=[caster.pk])
        self.login_as(owner)
        page = self.client.get(url).content.decode()
        options = re.findall(r'<option value="(\w+)">[^<]*mana, ', page)
        self.assertEqual(options, [HEAL.key])
        self.assertNotIn("rolled at the table for the cast", page)
        self.logout()
        self.login_as(self.create_dm())
        page = self.client.get(url).content.decode()
        options = re.findall(r'<option value="(\w+)">[^<]*mana, ', page)
        self.assertEqual(sorted(options), CAST_KEYS)
        self.assertNotIn(COUNTER.key, options)
        self.assertLess(len(CAST_KEYS), len(SPELLS))
        self.assertIn("rolled at the table for the cast", page)

    def test_a_player_who_knows_only_a_counter_has_no_control(self):
        owner = self.create_user("counter_only_caster")
        caster = create_character(owner, name="Counter Only", spells={COUNTER.key: 1})
        self.assertEqual(castable_spells(caster, is_game_master=False), [])
        self.login_as(owner)
        page = self.client.get(reverse("characters:edit", args=[caster.pk]))
        self.assertNotContains(page, 'id="cast-spell"')

    def test_a_character_with_no_spell_has_no_control(self):
        owner = self.create_user("no_spell_caster")
        caster = create_character(owner, name="No Spells")
        self.login_as(owner)
        page = self.client.get(reverse("characters:edit", args=[caster.pk]))
        self.assertNotContains(page, 'id="cast-spell"')
