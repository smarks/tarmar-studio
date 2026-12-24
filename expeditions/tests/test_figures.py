"""A monster's own stat block: the copy, and what may be stored (issue #427)."""

import random

from django.test import SimpleTestCase

from bestiary.generation import catalog_queryset, varied_fields
from characters.combat import ARMOUR_TIERS, MATRIX
from characters.constants import CORE_ATTRIBUTE_FIELDS
from common.test_helpers import BaseTestCase, make_beast
from expeditions.figures import (
    ARMOUR_TIER,
    ATTACK_DAMAGE,
    ATTACK_FIELDS,
    ATTACK_NAME,
    ATTACK_WEAPON_CLASS,
    ATTACKS,
    BLOCK_MARK_LENGTH,
    BODY_POOL,
    FATIGUE_POOL,
    MOVEMENT,
    SPECIAL_ABILITIES,
    STAT_FIELDS,
    STOPS,
    StatsInvalid,
    attribute_readings,
    block_mark,
    stats_of,
    validate_stats,
)


def block(**changes):
    """A valid stat block, the test beast's, with ``changes`` over it."""
    return {**stats_of(make_beast(save=False)), **changes}


class StatsOfTest(SimpleTestCase):
    def test_the_block_is_the_beast_s_own_fields_and_no_others(self):
        beast = make_beast(save=False, stops=3, special_abilities="Howls.")
        stats = stats_of(beast)
        self.assertEqual(set(stats), set(STAT_FIELDS))
        for name in STAT_FIELDS:
            with self.subTest(field=name):
                self.assertEqual(stats[name], getattr(beast, name))

    def test_the_block_shares_nothing_with_the_beast(self):
        beast = make_beast(save=False)
        stats = stats_of(beast)
        stats[ATTACKS][0][ATTACK_NAME] = "Changed"
        stats[ATTACKS].append({})
        self.assertEqual(len(beast.attacks), 1)
        self.assertNotEqual(beast.attacks[0][ATTACK_NAME], "Changed")

    def test_the_six_attributes_are_read_in_the_sheet_s_order(self):
        beast = make_beast(save=False)
        readings = attribute_readings(stats_of(beast))
        self.assertEqual(
            [(reading.short_name, reading.score) for reading in readings],
            [
                (short_name, getattr(beast, field_name))
                for field_name, short_name in CORE_ATTRIBUTE_FIELDS
            ],
        )
        self.assertEqual(len(readings), 6)


class BlockMarkTest(SimpleTestCase):
    def test_the_same_block_has_the_same_mark_however_it_is_ordered(self):
        stats = block()
        reordered = dict(reversed(list(stats.items())))
        self.assertEqual(block_mark(stats), block_mark(reordered))
        self.assertEqual(len(block_mark(stats)), BLOCK_MARK_LENGTH)

    def test_a_block_that_differs_in_anything_has_another_mark(self):
        stats = block()
        marks = {block_mark(stats)}
        changes = [
            {STOPS: stats[STOPS] + 1},
            {FATIGUE_POOL: stats[FATIGUE_POOL] + 1},
            {
                ARMOUR_TIER: next(
                    tier for tier in ARMOUR_TIERS if tier != stats[ARMOUR_TIER]
                )
            },
            {SPECIAL_ABILITIES: stats[SPECIAL_ABILITIES] + " And more."},
            {ATTACKS: []},
            {ATTACKS: [*stats[ATTACKS], dict(stats[ATTACKS][0])]},
            {ATTACKS: [{**stats[ATTACKS][0], ATTACK_DAMAGE: "by the fall"}]},
        ]
        for change in changes:
            with self.subTest(change=sorted(change)):
                marks.add(block_mark(block(**change)))
        self.assertEqual(len(marks), len(changes) + 1)


class ValidateStatsTest(SimpleTestCase):
    def test_the_test_beast_s_block_is_valid(self):
        validate_stats(block())

    def test_an_attack_s_damage_may_be_prose_or_nothing(self):
        """Many catalog attacks carry words beyond dice, and some no dice at
        all; none are demanded of a figure either."""
        for damage in ("three heads, 1d6-1 per head", "see below", ""):
            with self.subTest(damage=damage):
                validate_stats(
                    block(
                        attacks=[
                            {
                                ATTACK_NAME: "Bite",
                                ATTACK_DAMAGE: damage,
                                ATTACK_WEAPON_CLASS: next(iter(MATRIX)),
                            }
                        ]
                    )
                )

    def test_a_figure_may_have_no_attack_and_stand_still(self):
        validate_stats(block(attacks=[], movement=0, stops=0, special_abilities=""))

    def test_every_tier_and_every_weapon_class_the_rules_name_is_taken(self):
        for tier in ARMOUR_TIERS:
            with self.subTest(tier=tier):
                validate_stats(block(armour_tier=tier))
        for weapon_class in MATRIX:
            with self.subTest(weapon_class=weapon_class):
                validate_stats(
                    block(
                        attacks=[
                            {
                                ATTACK_NAME: "x",
                                ATTACK_DAMAGE: "1d6",
                                ATTACK_WEAPON_CLASS: weapon_class,
                            }
                        ]
                    )
                )

    def test_what_is_not_a_stat_block_is_refused(self):
        whole = block()
        short = {name: value for name, value in whole.items() if name != STOPS}
        attack = whole[ATTACKS][0]
        cases = {
            "not a dictionary": [whole],
            "nothing": None,
            "a key missing": short,
            "a key too many": {**whole, "name": "Wolf"},
            "a pool of nothing": block(**{FATIGUE_POOL: 0}),
            "a body of nothing": block(**{BODY_POOL: 0}),
            "an attribute of nothing": block(strength=0),
            "a number below nothing": block(**{STOPS: -1}),
            "movement below nothing": block(**{MOVEMENT: -1}),
            "a number that is text": block(dexterity="14"),
            "a number that is a fraction": block(dexterity=14.0),
            "a number that is a truth": block(**{STOPS: True}),
            "a size of nothing": block(size_hexes=0),
            "a tier the rules do not name": block(**{ARMOUR_TIER: "Adamant"}),
            "abilities that are not text": block(**{SPECIAL_ABILITIES: None}),
            "attacks that are text": block(attacks="Bite"),
            "attacks that are a dictionary": block(attacks=attack),
            "an attack that is text": block(attacks=["Bite"]),
            "an attack with a key missing": block(
                attacks=[{ATTACK_NAME: "Bite", ATTACK_DAMAGE: "1d6"}]
            ),
            "an attack with a key too many": block(attacks=[{**attack, "reach": 2}]),
            "an attack whose damage is a number": block(
                attacks=[{**attack, ATTACK_DAMAGE: 6}]
            ),
            "an attack whose name is nothing": block(
                attacks=[{**attack, ATTACK_NAME: None}]
            ),
            "an attack of a class the matrix lacks": block(
                attacks=[{**attack, ATTACK_WEAPON_CLASS: "Breath"}]
            ),
            "a second attack that is wrong": block(
                attacks=[attack, {**attack, ATTACK_WEAPON_CLASS: ""}]
            ),
        }
        for case, stats in cases.items():
            with self.subTest(case=case), self.assertRaises(StatsInvalid):
                validate_stats(stats)

    def test_an_attack_holds_exactly_what_the_catalog_writes(self):
        self.assertEqual(
            set(ATTACK_FIELDS), {ATTACK_NAME, ATTACK_DAMAGE, ATTACK_WEAPON_CLASS}
        )


class TheWholeCatalogTest(BaseTestCase):
    """Under whichever canon is loaded, nothing the bestiary holds is refused."""

    def test_the_catalog_is_there_to_be_read(self):
        self.assertGreater(catalog_queryset().count(), 200)

    def test_every_catalog_beast_makes_a_valid_block(self):
        for beast in catalog_queryset():
            with self.subTest(beast=beast.slug):
                stats = stats_of(beast)
                validate_stats(stats)
                self.assertEqual(stats[ATTACKS], beast.attacks)

    def test_every_catalog_beast_varied_is_still_a_valid_block(self):
        rng = random.Random(427)
        for beast in catalog_queryset():
            with self.subTest(beast=beast.slug):
                validate_stats({**stats_of(beast), **varied_fields(beast, rng)})
