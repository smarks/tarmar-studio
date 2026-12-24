"""Tests for GM beast generation: base picks and bounded variants."""

import math
import random
from unittest import mock

import pytest
from django.db import IntegrityError, connection
from django.test import TestCase

from bestiary import generation
from bestiary.generation import (
    DIFFICULTY_BANDS,
    VARIATION,
    generate_variant,
    pick_base,
    varied_fields,
)
from bestiary.models import Beast
from common.conflicts import CONFLICT_ATTEMPTS
from common.test_helpers import make_beast as shared_make_beast

TEST_WOLF_STATS = {
    "strength": 16,
    "dexterity": 12,
    "constitution": 16,
    "fatigue_pool": 49,
    "body_pool": 33,
    "armour_tier": "Light",
    "stops": 1,
    "attacks": [{"name": "Bite", "damage": "2d6", "weapon_class": "Piercing"}],
    "special_abilities": "Fur stops 1 hit",
    "size_hexes": 1,
    "source_page": 37,
}


def make_beast(**overrides) -> Beast:
    """The generation tests' wolf, from the shared beast factory."""
    return shared_make_beast(**{**TEST_WOLF_STATS, **overrides})


class PickBaseTest(TestCase):
    def setUp(self):
        # These tests reason about a catalog containing exactly the beasts
        # built below, so clear the migration-loaded catalog first (#183).
        Beast.objects.all().delete()
        self.wolf = make_beast()
        self.dragon = make_beast(
            name="Test Dragon",
            slug="test-dragon",
            category="dragons",
            strength=60,
            constitution=60,
        )

    def test_exact_name_case_insensitive(self):
        self.assertEqual(pick_base(name="test wolf"), self.wolf)

    def test_slug_also_matches(self):
        self.assertEqual(pick_base(name="test-dragon"), self.dragon)

    def test_random_within_category(self):
        self.assertEqual(pick_base(category="dragons"), self.dragon)

    def test_random_within_difficulty_band(self):
        self.assertEqual(pick_base(difficulty="deadly"), self.dragon)
        self.assertEqual(pick_base(difficulty="moderate"), self.wolf)

    def test_unknown_difficulty_raises(self):
        with self.assertRaises(ValueError):
            pick_base(difficulty="apocalyptic")

    def test_no_match_raises(self):
        with self.assertRaises(Beast.DoesNotExist):
            pick_base(category="plants")

    def test_generated_variants_are_never_picked(self):
        variant = generate_variant(self.wolf, rng=random.Random(1))
        self.assertTrue(variant.is_generated)
        for _attempt in range(10):
            self.assertFalse(pick_base(category="mammals").is_generated)

    def test_difficulty_bands_cover_all_strengths(self):
        lower_bounds = sorted(
            minimum for minimum, _maximum in DIFFICULTY_BANDS.values()
        )
        self.assertEqual(lower_bounds[0], 1)


class GenerateVariantTest(TestCase):
    def setUp(self):
        self.base = make_beast()

    def test_a_saved_variant_s_numbers_are_the_shared_arithmetic_s(self):
        """``varied_fields`` is the variation in one place: a saved variant
        holds exactly what it gives for the same draws, and it saves nothing
        itself (the adventure dashboard keeps its monsters' numbers on rows
        of its own, tarmar-studio #427)."""
        beasts_before = Beast.objects.count()
        numbers = varied_fields(self.base, random.Random(42))
        self.assertEqual(Beast.objects.count(), beasts_before)
        variant = generate_variant(self.base, rng=random.Random(42))
        for field_name, value in numbers.items():
            with self.subTest(field=field_name):
                self.assertEqual(getattr(variant, field_name), value)
        self.assertEqual(
            set(numbers),
            {
                "strength",
                "dexterity",
                "intelligence",
                "wisdom",
                "constitution",
                "charisma",
                "movement",
                "stops",
                "fatigue_pool",
                "body_pool",
                "armour_tier",
            },
        )

    def test_str_is_the_name(self):
        self.assertEqual(str(self.base), "Test Wolf")

    def test_variant_is_flagged_and_linked(self):
        variant = generate_variant(self.base, rng=random.Random(42))
        self.assertTrue(variant.is_generated)
        self.assertEqual(variant.base_beast, self.base)
        self.assertEqual(variant.category, self.base.category)
        self.assertEqual(variant.attacks, self.base.attacks)
        self.assertEqual(variant.source_page, self.base.source_page)
        self.assertIn("variant", variant.name)
        self.assertNotEqual(variant.slug, self.base.slug)

    def test_stats_stay_within_variation_bounds(self):
        for seed in range(25):
            variant = generate_variant(self.base, rng=random.Random(seed))
            for stat in (
                "strength",
                "dexterity",
                "intelligence",
                "wisdom",
                "constitution",
                "charisma",
                "movement",
                "stops",
            ):
                base_value = getattr(self.base, stat)
                varied_value = getattr(variant, stat)
                low = max(1, round(base_value * (1 - VARIATION)))
                high = round(base_value * (1 + VARIATION))
                self.assertGreaterEqual(varied_value, min(low, base_value), stat)
                self.assertLessEqual(varied_value, max(high, base_value), stat)

    def test_pools_rederived_from_varied_stats(self):
        variant = generate_variant(self.base, rng=random.Random(7))
        expected_fatigue = (
            variant.constitution
            + variant.wisdom
            + variant.intelligence
            + max(variant.dexterity, variant.strength)
            + 7
        )
        self.assertEqual(variant.fatigue_pool, expected_fatigue)
        self.assertEqual(variant.body_pool, math.ceil(expected_fatigue * 2 / 3))

    def test_zero_stays_zero(self):
        rooted = make_beast(name="Test Plant", slug="test-plant", movement=0, stops=0)
        variant = generate_variant(rooted, rng=random.Random(3))
        self.assertEqual(variant.movement, 0)
        self.assertEqual(variant.stops, 0)
        self.assertEqual(variant.armour_tier, "None")

    def test_variant_slugs_stay_unique(self):
        first = generate_variant(self.base, rng=random.Random(1))
        second = generate_variant(self.base, rng=random.Random(1))
        self.assertNotEqual(first.slug, second.slug)

    def assert_a_slug_lost_in_a_race_is_picked_again(self):
        """Two variants of one beast generated at once (tarmar-studio #480):
        the other request inserts the slug this one just picked, after the
        pick and before the insert. The unique column refuses the insert, and
        generating must carry on with the next free slug, not fail."""
        real_pick = generation._unique_slug
        rivals: list[Beast] = []

        def pick_then_lose_the_race(base_slug: str) -> str:
            slug = real_pick(base_slug)
            if not rivals:
                rivals.append(make_beast(name="Rival", slug=slug))
            return slug

        with mock.patch.object(
            generation, "_unique_slug", side_effect=pick_then_lose_the_race
        ):
            variant = generate_variant(self.base, rng=random.Random(1))

        self.assertEqual(variant.slug, f"{self.base.slug}-variant-2")
        self.assertEqual(rivals[0].slug, f"{self.base.slug}-variant-1")
        self.assertTrue(Beast.objects.filter(pk=variant.pk).exists())

    def test_a_slug_taken_between_the_pick_and_the_insert_is_picked_again(self):
        self.assert_a_slug_lost_in_a_race_is_picked_again()

    @pytest.mark.postgres
    def test_a_lost_slug_race_leaves_the_transaction_usable_on_postgres(self):
        """On Postgres a refused insert aborts the whole transaction unless it
        ran in a savepoint, which SQLite does not need, so only here is the
        savepoint proven. CI and the gate run it (#436); by hand, against a
        throwaway server, with the ``prod`` group::

            DATABASE_URL=postgres://user@127.0.0.1:5499/postgres \\
                uv run --group prod pytest -m postgres -n0 --no-cov
        """
        self.assertEqual(connection.vendor, "postgresql", "run it on Postgres")
        self.assert_a_slug_lost_in_a_race_is_picked_again()

    def test_a_writer_that_never_finds_a_free_slug_raises_after_its_tries(self):
        """Every try finds the slug taken: the writer gives up with the last
        refusal, so a slug check that stopped working fails here instead of
        looping."""
        taken = make_beast(name="Taken", slug=f"{self.base.slug}-variant-1")
        with mock.patch.object(
            generation, "_unique_slug", return_value=taken.slug
        ) as picks:
            with self.assertRaises(IntegrityError):
                generate_variant(self.base, rng=random.Random(1))
        self.assertEqual(picks.call_count, CONFLICT_ATTEMPTS)
