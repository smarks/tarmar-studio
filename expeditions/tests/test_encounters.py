"""Encounters and monsters: rolled on the tables, copied from the bestiary,
and every change in the log (issue #427).

Nothing here quotes a table row or a beast's numbers: a roll is held to what
the generator itself says of the same dice, and a figure to the beast it was
copied from.
"""

from unittest.mock import patch

from battle.refusal_words import refusal_words as battle_refusal_words
from battle.services import _beast_display_names, numbered_name
from battle.views import COMBATANT_NAME_MAX_LENGTH, COMBATANT_NAME_PATTERN
from bestiary.generation import (
    DIFFICULTY_BANDS,
    VARIATION,
    catalog_queryset,
    generate_variant,
    in_band,
    pick_base,
    varied_fields,
)
from bestiary.models import CATEGORY_CHOICES, Beast
from characters.services import MAX_POOL_DAMAGE
from common.rolling import Roller, RollerDraws, pinned_dice, roll_payload
from common.test_helpers import make_beast
from encounters.generation import (
    MAIN_TABLES,
    SUBTABLES,
    TERRAINS,
    generate_encounter,
)
from expeditions import days as day_count
from expeditions import encounters, services
from expeditions.encounters import (
    BODY_DAMAGE,
    CATEGORIES,
    FATIGUE_DAMAGE,
    MAX_ADDED_AT_ONCE,
    PAYLOAD_ENCOUNTER,
    PAYLOAD_FIGURE,
    PAYLOAD_FIGURES,
    PAYLOAD_ROLLS,
    RANDOM_BEAST_PURPOSE,
    VARIATION_PURPOSE,
    encounter_groups,
)
from expeditions.figures import (
    ATTACKS,
    BODY_POOL,
    FATIGUE_POOL,
    SPECIAL_ABILITIES,
    StatsInvalid,
    stats_of,
)
from expeditions.groups import load_groups
from expeditions.models import (
    FIGURE_NAME_MAX_LENGTH,
    KIND_BEASTS_ADDED,
    KIND_ENCOUNTER_CLEARED,
    KIND_ENCOUNTER_ROLLED,
    KIND_FIGURE_POOLS,
    KIND_FIGURE_REMOVED,
    KIND_FIGURE_RENAMED,
    KIND_FIGURE_VARIED,
    KIND_STARTED,
    STARTING_TERRAIN,
    Encounter,
    Expedition,
    ExpeditionFigure,
)
from expeditions.services import (
    PAYLOAD_AFTER,
    PAYLOAD_BEFORE,
    PAYLOAD_CHARACTER,
    PAYLOAD_CLOSED,
    PAYLOAD_LAST_SAVE_AFTER,
    PAYLOAD_LAST_SAVE_BEFORE,
    ExpeditionRefusal,
)
from expeditions.wording import words

from .helpers import (
    NO_SAVE,
    ExpeditionTestCase,
    base_of,
    first_catalog_beast,
    with_fixed_wording,
)

#: How many seeds a test looks through for dice of the kind it needs.
SEEDS_SEARCHED = 400


def seed_for(terrain, wanted):
    """The first seed whose encounter for ``terrain`` is of the kind wanted.

    Args:
        terrain: A terrain of the tables.
        wanted: Called with the generated encounter; true for a kind to use.
    """
    for seed in range(1, SEEDS_SEARCHED):
        if wanted(generate_encounter(terrain, seed=seed)):
            return seed
    raise AssertionError(f"no seed under {SEEDS_SEARCHED} rolls that for {terrain}")


def a_pack(rolled):
    """A row with a beast and dice for how many: at least two of them."""
    return rolled.entry.beast_slug is not None and (rolled.count or 0) >= 2


def a_lone_beast(rolled):
    """A row with a beast and no dice of its own."""
    return rolled.entry.beast_slug is not None and rolled.entry.count is None


def no_stat_block(rolled):
    """A row with dice for how many that stands nothing: the bestiary has no
    beast for it, and the loaded canon's group tables no section."""
    return (
        rolled.entry.beast_slug is None
        and rolled.count is not None
        and rolled.entry.name not in load_groups()
    )


def through_a_subtable(rolled):
    """A beast's row reached through more than one table."""
    return (
        len(rolled.steps) >= 2
        and rolled.count is not None
        and rolled.entry.beast_slug is not None
    )


class RollTest(ExpeditionTestCase):
    """An encounter is the tables' own, rolled with the site's roller."""

    def roll(self, terrain, seed):
        """Roll with the dice pinned, and what the generator says of them."""
        with pinned_dice(seed):
            event = encounters.roll_encounter(
                self.expedition.pk, self.game_master, terrain
            )
        encounter = Encounter.objects.get(pk=event.payload[PAYLOAD_ENCOUNTER])
        return event, encounter, generate_encounter(terrain, seed=seed)

    def test_a_pack_is_the_row_s_beast_as_many_times_as_its_dice_said(self):
        terrain = TERRAINS[1]
        event, encounter, expected = self.roll(terrain, seed_for(terrain, a_pack))
        beast = catalog_queryset().get(slug=expected.entry.beast_slug)
        figures = list(encounter.figures.all())

        self.assertEqual(len(figures), expected.count)
        self.assertEqual(encounter.entry_name, expected.entry.name)
        self.assertEqual(encounter.count, expected.count)
        self.assertEqual(encounter.terrain, terrain)
        self.assertEqual(encounter.note, expected.entry.note or "")
        self.assertTrue(encounter.stood_figures)
        self.assertFalse(encounter.by_hand)
        self.assertEqual(encounter.created_by, self.game_master)
        for figure in figures:
            self.assertEqual(figure.beast, beast)
            self.assertEqual(figure.species, beast.name)
            self.assertEqual(figure.stats, stats_of(beast))
            self.assertEqual((figure.fatigue_damage, figure.body_damage), (0, 0))
            self.assertEqual(figure.expedition, self.expedition)
        self.assertEqual(
            event.payload[PAYLOAD_FIGURES], [figure.pk for figure in figures]
        )

    def test_the_dice_recorded_are_the_dice_thrown(self):
        """The stored chain is the roll itself, not something worked out
        again later from tables that may have changed."""
        terrain = TERRAINS[0]
        event, encounter, expected = self.roll(
            terrain, seed_for(terrain, through_a_subtable)
        )
        self.assertEqual(
            event.payload[PAYLOAD_ROLLS],
            [
                {
                    "purpose": record.purpose,
                    "specification": record.specification,
                    "faces": list(record.faces),
                    "total": record.total,
                }
                for record in expected.rolls
            ],
        )
        # One line for each roll: each table consulted, then how many.
        self.assertEqual(len(encounter.chain), len(expected.rolls))
        self.assertEqual(len(encounter.chain), len(expected.steps) + 1)
        self.assertEqual(event.lines, encounter.chain)
        self.assertEqual(event.kind, KIND_ENCOUNTER_ROLLED)
        self.assertTrue(event.undoable)

    @with_fixed_wording
    def test_each_line_of_the_chain_is_the_log_s_sentence_filled(self):
        terrain = TERRAINS[0]
        event, encounter, expected = self.roll(
            terrain, seed_for(terrain, through_a_subtable)
        )
        said = words().log
        lines = [
            said.table_roll.format(
                table=step.table.capitalize(),
                dice=record.specification,
                roll=record.total,
                entry=step.entry_name,
            )
            for step, record in zip(expected.steps, expected.rolls, strict=False)
        ]
        count_roll = expected.rolls[-1]
        lines.append(
            said.count_roll.format(
                dice=count_roll.specification,
                faces=", ".join(str(face) for face in count_roll.faces),
                total=count_roll.total,
            )
        )
        self.assertEqual(encounter.chain, lines)
        self.assertEqual(
            event.message,
            said.encounter_rolled.format(
                terrain=terrain, entry=expected.entry.name, count=expected.count
            ),
        )

    def test_a_row_with_no_dice_of_its_own_is_one_figure(self):
        terrain = TERRAINS[2]
        _event, encounter, expected = self.roll(
            terrain, seed_for(terrain, a_lone_beast)
        )
        self.assertIsNone(encounter.count)
        self.assertEqual(encounter.figures.count(), 1)
        self.assertEqual(len(encounter.chain), len(expected.steps))

    def test_a_row_the_bestiary_has_no_beast_for_keeps_its_count_and_note(self):
        terrain = TERRAINS[0]
        event, encounter, expected = self.roll(
            terrain, seed_for(terrain, no_stat_block)
        )
        self.assertEqual(encounter.figures.count(), 0)
        self.assertEqual(event.payload[PAYLOAD_FIGURES], [])
        self.assertFalse(encounter.stood_figures)
        self.assertEqual(encounter.entry_name, expected.entry.name)
        self.assertEqual(encounter.count, expected.count)
        self.assertEqual(encounter.note, expected.entry.note or "")
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_ENCOUNTER_ROLLED])

    def test_every_row_s_beast_is_in_the_catalog_this_database_holds(self):
        """Every row of every table, not only the ones forty throws reach:
        a row naming a beast this database's catalog lacks would fail the
        roll that lands on it. (``encounters``' own guard holds the rows to
        the fixture file; this holds them to the rows the migration loaded.)"""
        named = {
            (entry.name, entry.beast_slug)
            for per_terrain in (MAIN_TABLES, *SUBTABLES.values())
            for entries in per_terrain.values()
            for entry in entries
            if entry.beast_slug is not None
        }
        self.assertGreater(len(named), 20)
        for name, slug in sorted(named):
            with self.subTest(row=name):
                beast = encounters._catalog_beast(name, slug)
                self.assertFalse(beast.is_generated)

    def test_every_terrain_rolls_whatever_the_dice(self):
        """Forty throws on each terrain: every one is recorded, and stands
        exactly what the generator says those dice name."""
        split_by_the_tables = load_groups()
        for terrain in TERRAINS:
            for seed in range(1, 41):
                with self.subTest(terrain=terrain, seed=seed):
                    _event, encounter, expected = self.roll(terrain, seed)
                    stands = 0
                    if (
                        expected.entry.beast_slug is not None
                        or expected.entry.name in split_by_the_tables
                    ):
                        stands = expected.count or 1
                    self.assertEqual(encounter.figures.count(), stands)

    def test_the_roll_is_made_with_the_site_s_roller(self):
        """Unseeded, so the dice are the site's own: the same dice the
        browser tests pin, and no seed of the dashboard's choosing."""
        with patch.object(
            encounters, "generate_encounter", wraps=generate_encounter
        ) as generated:
            encounters.roll_encounter(self.expedition.pk, self.game_master, TERRAINS[0])
        (call,) = generated.call_args_list
        self.assertEqual(call.args, (TERRAINS[0],))
        self.assertEqual(set(call.kwargs), {"roller"})
        self.assertIsNone(call.kwargs["roller"]._seeded_source)

    def test_the_terrain_rolled_for_is_a_one_off(self):
        """The expedition stays in the terrain its days are checked in;
        only the days panel sets it (#490)."""
        self.assertEqual(self.expedition.terrain, STARTING_TERRAIN)
        self.roll(TERRAINS[3], 1)
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.terrain, STARTING_TERRAIN)
        self.assertNotEqual(TERRAINS[3], STARTING_TERRAIN)

    def test_the_encounter_is_dated_by_the_day_count(self):
        day_count.set_days(self.expedition.pk, self.game_master, 6, **self.shown())
        _event, encounter, _expected = self.roll(TERRAINS[0], 1)
        self.assertEqual(encounter.day, 6)

    def test_a_terrain_the_tables_do_not_have_is_refused(self):
        for terrain in ("", "swamp", "Forest", " forest"):
            with (
                self.subTest(terrain=terrain),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                encounters.roll_encounter(self.expedition.pk, self.game_master, terrain)
            self.assertEqual(str(refused.exception), words().refusals.unknown_terrain)
        self.assertEqual(self.expedition.encounters.count(), 0)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_row_naming_a_beast_the_catalog_lacks_fails_saying_which(self):
        terrain = TERRAINS[1]
        seed = seed_for(terrain, a_pack)
        expected = generate_encounter(terrain, seed=seed)
        catalog_queryset().filter(slug=expected.entry.beast_slug).delete()
        with self.assertRaises(Beast.DoesNotExist) as missing, pinned_dice(seed):
            encounters.roll_encounter(self.expedition.pk, self.game_master, terrain)
        self.assertIn(expected.entry.beast_slug, str(missing.exception))
        # Nothing of the failed roll is kept.
        self.assertEqual(self.expedition.encounters.count(), 0)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_an_ended_or_deleted_expedition_meets_nothing(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        with self.assertRaises(ExpeditionRefusal) as refused:
            encounters.roll_encounter(self.expedition.pk, self.game_master, TERRAINS[0])
        self.assertEqual(str(refused.exception), words().refusals.ended)
        services.delete_expedition(self.expedition.pk, self.game_master)
        with self.assertRaises(Expedition.DoesNotExist):
            encounters.roll_encounter(self.expedition.pk, self.game_master, TERRAINS[0])
        self.assertEqual(Encounter.objects.count(), 0)


class NamesTest(ExpeditionTestCase):
    """Repeats are numbered as the board numbers them, and no two figures
    standing share a name."""

    def names(self):
        return [figure.display_name for figure in self.expedition.figures.all()]

    def test_a_pack_is_numbered_as_the_board_numbers_repeats(self):
        figures = self.stand(4)
        beast = base_of(figures[0])
        self.assertEqual(
            [figure.display_name for figure in figures],
            _beast_display_names([beast] * 4),
        )
        self.assertEqual(figures[0].display_name, beast.name)

    def test_the_first_keeps_the_bare_name_and_the_rest_are_numbered(self):
        self.assertEqual(numbered_name("Cougar", 1), "Cougar")
        self.assertNotEqual(numbered_name("Cougar", 2), "Cougar")
        self.assertIn("2", numbered_name("Cougar", 2))
        self.assertTrue(COMBATANT_NAME_PATTERN.match(numbered_name("Cougar", 12)))

    def test_a_second_pack_goes_on_from_the_first(self):
        first = self.stand(2)
        second = self.stand(2)
        beast = base_of(first[0])
        self.assertEqual(
            [figure.display_name for figure in first + second],
            _beast_display_names([beast] * 4),
        )

    def test_a_name_a_standing_figure_has_is_passed_over(self):
        one, two = self.stand(2)
        encounters.rename_figure(
            self.expedition.pk, self.game_master, one.pk, "Old One-Eye"
        )
        (third,) = self.stand(1)
        # The bare name is free again; the second's is not.
        self.assertEqual(third.display_name, one.species)
        (fourth,) = self.stand(1)
        self.assertNotIn(fourth.display_name, {two.display_name, third.display_name})
        self.assertEqual(len(set(self.names())), 4)

    def test_a_cleared_encounter_s_names_are_free_again(self):
        first = self.stand(2)
        encounters.clear_encounter(
            self.expedition.pk, self.game_master, first[0].encounter_id
        )
        second = self.stand(2)
        self.assertEqual(
            [figure.display_name for figure in second],
            [figure.display_name for figure in first],
        )

    def test_another_expedition_s_figures_take_no_names_here(self):
        other = services.create_expedition(self.game_master, "Elsewhere", self.party)
        self.stand(3, expedition=other)
        (mine,) = self.stand(1)
        self.assertEqual(mine.display_name, mine.species)

    def test_two_species_are_numbered_apart(self):
        wolves = self.stand(2)
        boars = self.stand(2, slug="test-boar", name="Test Boar")
        self.assertEqual(boars[0].display_name, "Test Boar")
        self.assertEqual(wolves[0].display_name, wolves[0].species)


class AddByHandTest(ExpeditionTestCase):
    def add(self, **asked):
        """Add by name when a name is given, and at random when none is."""
        asked.setdefault("count", 1)
        add = encounters.add_beasts if "name" in asked else encounters.add_random_beasts
        event = add(self.expedition.pk, self.game_master, **asked)
        encounter = Encounter.objects.get(pk=event.payload[PAYLOAD_ENCOUNTER])
        return event, encounter

    def setUp(self):
        super().setUp()
        self.beast: Beast = first_catalog_beast()

    def test_a_beast_named_is_the_catalog_s_own(self):
        event, encounter = self.add(name=self.beast.name, count=3)
        figures = list(encounter.figures.all())
        self.assertEqual(len(figures), 3)
        for figure in figures:
            self.assertEqual(figure.beast, self.beast)
            self.assertEqual(figure.stats, stats_of(self.beast))
        self.assertTrue(encounter.by_hand)
        self.assertTrue(encounter.stood_figures)
        self.assertEqual(encounter.entry_name, self.beast.name)
        self.assertEqual(encounter.count, 3)
        self.assertEqual(encounter.chain, [])
        self.assertEqual(event.kind, KIND_BEASTS_ADDED)
        self.assertEqual(event.lines, [])
        self.assertTrue(event.undoable)
        self.assertEqual(
            event.message,
            words().log.beasts_added.format(name=self.beast.name, count=3),
        )

    def test_a_name_is_found_whatever_its_case_or_by_its_slug(self):
        for name in (
            self.beast.name.upper(),
            self.beast.name.lower(),
            f"  {self.beast.name} ",
            self.beast.slug,
        ):
            with self.subTest(name=name):
                _event, encounter = self.add(name=name)
                figure = encounter.figures.get()
                self.assertEqual(figure.beast, self.beast)

    def test_adding_by_name_never_picks_a_beast_itself(self):
        """A blank name is refused in words. Only the random form picks at
        random, so a slip on this one cannot stand a stranger's monster."""
        for name in ("", "   ", "\t"):
            with self.subTest(name=name), self.assertRaises(ExpeditionRefusal) as no:
                self.add(name=name)
            self.assertEqual(str(no.exception), words().refusals.beast_name_required)
        self.assertEqual(ExpeditionFigure.objects.count(), 0)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_block_that_is_not_one_is_never_stood(self):
        """The figures of an add are written many at once, which passes the
        model's own check by; the path that stands them checks the block."""
        broken = {**stats_of(self.beast), "stops": -1}
        with (
            patch.object(encounters, "stats_of", return_value=broken),
            self.assertRaises(StatsInvalid),
        ):
            self.add(name=self.beast.name, count=3)
        self.assertEqual(ExpeditionFigure.objects.count(), 0)
        self.assertEqual(Encounter.objects.count(), 0)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_the_random_pick_is_one_die_of_the_site_s_roller(self):
        """Pinned as a browser test pins a roll: the beast is the one the
        bestiary's own pick names for that die, and the die is kept."""
        expected_draws = RollerDraws(Roller(seed=77), purpose=RANDOM_BEAST_PURPOSE)
        expected = pick_base(rng=expected_draws)
        with pinned_dice(77):
            event, encounter = self.add(count=2)
        self.assertEqual(
            {figure.beast for figure in encounter.figures.all()}, {expected}
        )
        self.assertEqual(
            event.payload[PAYLOAD_ROLLS], roll_payload(expected_draws.records)
        )
        (die,) = event.payload[PAYLOAD_ROLLS]
        self.assertEqual(die["specification"], f"1d{catalog_queryset().count()}")
        self.assertEqual(die["purpose"], RANDOM_BEAST_PURPOSE)

    def test_a_beast_named_rolls_no_die(self):
        event, _encounter = self.add(name=self.beast.name)
        self.assertNotIn(PAYLOAD_ROLLS, event.payload)

    def test_a_name_the_bestiary_lacks_is_refused(self):
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.add(name="No Such Beast")
        self.assertEqual(
            str(refused.exception),
            words().refusals.unknown_beast.format(name="No Such Beast"),
        )
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_generated_variant_is_not_offered_by_its_name(self):
        """Only the catalog's own beasts: a figure's ``beast`` is always
        what Vary may start from."""
        variant = generate_variant(self.beast)
        with self.assertRaises(ExpeditionRefusal):
            self.add(name=variant.name)
        with self.assertRaises(ExpeditionRefusal):
            self.add(name=variant.slug)

    def test_the_count_is_held_between_one_and_the_most(self):
        for count in (0, -1, MAX_ADDED_AT_ONCE + 1, 10_000):
            with (
                self.subTest(count=count),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                self.add(name=self.beast.name, count=count)
            self.assertEqual(
                str(refused.exception),
                words().refusals.count_out_of_range.format(maximum=MAX_ADDED_AT_ONCE),
            )
        self.assertEqual(ExpeditionFigure.objects.count(), 0)
        _event, encounter = self.add(name=self.beast.name, count=MAX_ADDED_AT_ONCE)
        self.assertEqual(encounter.figures.count(), MAX_ADDED_AT_ONCE)

    def test_a_random_pick_is_of_the_kind_and_the_difficulty_asked_for(self):
        for category in sorted(CATEGORIES):
            for difficulty in DIFFICULTY_BANDS:
                pool = in_band(catalog_queryset().filter(category=category), difficulty)
                if not pool.exists():
                    continue
                with self.subTest(category=category, difficulty=difficulty):
                    _event, encounter = self.add(
                        category=category, difficulty=difficulty
                    )
                    figure = encounter.figures.get()
                    assert figure.beast is not None
                    self.assertIn(figure.beast, pool)
                    self.assertEqual(figure.stats, stats_of(figure.beast))

    def test_a_random_pick_among_everything_is_a_catalog_beast(self):
        event, encounter = self.add(count=2)
        first, second = encounter.figures.all()
        assert first.beast is not None
        self.assertFalse(first.beast.is_generated)
        # One pick, stood twice: a pack is one kind of beast.
        self.assertEqual(first.beast, second.beast)
        self.assertEqual(len(event.lines), 1)
        self.assertEqual(encounter.chain, event.lines)

    @with_fixed_wording
    def test_the_log_says_what_a_random_pick_was_picked_among(self):
        category = sorted(CATEGORIES)[0]
        difficulty = next(
            band
            for band in DIFFICULTY_BANDS
            if in_band(catalog_queryset().filter(category=category), band).exists()
        )
        event, _encounter = self.add(category=category, difficulty=difficulty)
        said = words()
        self.assertEqual(
            event.lines,
            [
                said.log.random_pick.format(
                    kind=dict(CATEGORY_CHOICES)[category],
                    difficulty=difficulty,
                )
            ],
        )
        open_event, _encounter = self.add()
        self.assertEqual(
            open_event.lines,
            [
                said.log.random_pick.format(
                    kind=said.encounters_panel.any_kind,
                    difficulty=said.encounters_panel.any_difficulty,
                )
            ],
        )

    def test_a_kind_or_a_difficulty_the_bestiary_lacks_is_refused(self):
        for asked in (
            {"category": "robots"},
            {"difficulty": "impossible"},
            {"category": sorted(CATEGORIES)[0], "difficulty": "Easy"},
        ):
            with (
                self.subTest(asked=asked),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                self.add(**asked)
            self.assertEqual(str(refused.exception), words().refusals.unknown_kind)

    def test_a_kind_with_no_beast_of_a_difficulty_is_refused_in_words(self):
        catalog_queryset().filter(category=self.beast.category).delete()
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.add(category=self.beast.category)
        self.assertEqual(str(refused.exception), words().refusals.no_beast_matches)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_an_ended_expedition_takes_no_beast(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.add(name=self.beast.name)
        self.assertEqual(str(refused.exception), words().refusals.ended)


class ClearTest(ExpeditionTestCase):
    def test_a_cleared_encounter_leaves_the_dashboard_and_stays_on_record(self):
        figures = self.stand(2)
        encounter = self.encounter_of(figures[0])
        event = encounters.clear_encounter(
            self.expedition.pk, self.game_master, encounter.pk
        )
        encounter.refresh_from_db()
        self.assertIsNotNone(encounter.cleared_at)
        self.assertEqual(encounter_groups(self.expedition), [])
        # The rows are kept, and so is every line about them.
        self.assertEqual(encounter.figures.count(), 2)
        self.assertEqual(event.kind, KIND_ENCOUNTER_CLEARED)
        self.assertFalse(event.undoable)
        self.assertEqual(
            self.kinds(), [KIND_STARTED, KIND_BEASTS_ADDED, KIND_ENCOUNTER_CLEARED]
        )
        self.assertEqual(
            event.message,
            words().log.encounter_cleared.format(entry=encounter.entry_name),
        )

    def test_it_is_cleared_once(self):
        (figure,) = self.stand()
        encounters.clear_encounter(
            self.expedition.pk, self.game_master, figure.encounter_id
        )
        with self.assertRaises(Encounter.DoesNotExist):
            encounters.clear_encounter(
                self.expedition.pk, self.game_master, figure.encounter_id
            )

    def test_one_encounter_cleared_leaves_the_others_standing(self):
        (first,) = self.stand()
        (second,) = self.stand()
        encounters.clear_encounter(
            self.expedition.pk, self.game_master, first.encounter_id
        )
        (group,) = encounter_groups(self.expedition)
        self.assertEqual(group.encounter.pk, second.encounter_id)

    def test_another_expedition_s_encounter_is_not_this_one_s_to_clear(self):
        other = services.create_expedition(self.game_master, "Elsewhere", self.party)
        (theirs,) = self.stand(expedition=other)
        with self.assertRaises(Encounter.DoesNotExist):
            encounters.clear_encounter(
                self.expedition.pk, self.game_master, theirs.encounter_id
            )
        self.assertIsNone(self.encounter_of(theirs).cleared_at)

    def test_ending_the_expedition_leaves_its_monsters_to_be_read(self):
        self.stand(2)
        services.end_expedition(self.expedition.pk, self.game_master)
        (group,) = encounter_groups(self.expedition)
        self.assertEqual(len(group.cards), 2)
        with self.assertRaises(ExpeditionRefusal):
            encounters.clear_encounter(
                self.expedition.pk, self.game_master, group.encounter.pk
            )


class FigureTestCase(ExpeditionTestCase):
    """A wolf and its packmate standing, for the tests of one figure."""

    def setUp(self):
        super().setUp()
        self.wolf, self.mate = self.stand(2)

    def fresh(self, figure=None):
        target = figure or self.wolf
        target.refresh_from_db()
        return target

    def not_standing_here(self):
        """Figures this expedition's services must not find, by name."""
        other = services.create_expedition(self.game_master, "Elsewhere", self.party)
        (theirs,) = self.stand(expedition=other)
        (cleared,) = self.stand()
        encounters.clear_encounter(
            self.expedition.pk, self.game_master, cleared.encounter_id
        )
        return {"another expedition's": theirs, "a cleared encounter's": cleared}


class RenameTest(FigureTestCase):
    def rename(self, name, figure=None):
        return encounters.rename_figure(
            self.expedition.pk, self.game_master, (figure or self.wolf).pk, name
        )

    def test_a_figure_takes_another_name_and_the_log_says_so(self):
        before = self.wolf.display_name
        event = self.rename("  Old One-Eye ")
        assert event is not None
        self.assertEqual(self.fresh().display_name, "Old One-Eye")
        self.assertEqual(event.kind, KIND_FIGURE_RENAMED)
        self.assertEqual(
            event.payload,
            {
                PAYLOAD_FIGURE: self.wolf.pk,
                PAYLOAD_BEFORE: before,
                PAYLOAD_AFTER: "Old One-Eye",
            },
        )
        self.assertEqual(
            event.message,
            words().log.figure_renamed.format(before=before, after="Old One-Eye"),
        )
        # What it is stays what the catalog called it.
        self.assertEqual(self.fresh().species, base_of(self.wolf).name)

    def test_a_name_is_refused_in_words(self):
        said = words().refusals
        long_name = "n" * (FIGURE_NAME_MAX_LENGTH + 1)
        cases = {
            "": said.figure_name_required,
            "   ": said.figure_name_required,
            long_name: said.figure_name_too_long.format(maximum=FIGURE_NAME_MAX_LENGTH),
            self.mate.display_name: said.figure_name_taken.format(
                name=self.mate.display_name
            ),
            # The board's rule for a combatant's name, in the board's words.
            "<b>One-Eye</b>": battle_refusal_words().views.name_characters,
            "One;Eye": battle_refusal_words().views.name_characters,
            "One\nEye": battle_refusal_words().views.name_characters,
        }
        for name, refusal in cases.items():
            with (
                self.subTest(name=name[:12]),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                self.rename(name)
            self.assertEqual(str(refused.exception), refusal)
        self.assertEqual(self.fresh().display_name, self.wolf.species)
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_BEASTS_ADDED])

    def test_its_own_name_unchanged_is_no_fault_and_no_change(self):
        for name in (self.wolf.display_name, f"  {self.wolf.display_name} "):
            with self.subTest(name=name):
                self.assertIsNone(self.rename(name))
        self.assertEqual(self.fresh().display_name, self.wolf.species)
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_BEASTS_ADDED])

    def test_a_bestiary_name_the_board_s_rule_would_refuse_stands_unchanged(self):
        """The catalog has names with a typographic apostrophe, which the
        rule for a typed name refuses. A figure keeps such a name, and
        Rename pressed without typing is not refused for it."""
        (figure,) = self.stand(slug="test-man-o-war", name="Man o’ War")
        self.assertFalse(COMBATANT_NAME_PATTERN.match(figure.display_name))
        self.assertIsNone(self.rename(figure.display_name, figure))
        self.assertEqual(self.fresh(figure).display_name, "Man o’ War")
        # Typed anew, the rule holds: the same character is refused.
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.rename("Man o’ War the Elder", figure)
        self.assertEqual(
            str(refused.exception), battle_refusal_words().views.name_characters
        )
        self.rename("Man o' War the Elder", figure)
        self.assertEqual(self.fresh(figure).display_name, "Man o' War the Elder")

    def test_the_longest_name_is_taken(self):
        self.rename("n" * FIGURE_NAME_MAX_LENGTH)
        self.assertEqual(len(self.fresh().display_name), FIGURE_NAME_MAX_LENGTH)

    def test_a_name_the_board_would_take_is_taken_here(self):
        for name in (
            "Old One-Eye",
            "Sir Bob Jr.",
            "Ødegård's Wolf",
            "Wolf (the big one)",
        ):
            with self.subTest(name=name):
                self.rename(name)
                self.assertEqual(self.fresh().display_name, name)
                self.assertTrue(COMBATANT_NAME_PATTERN.match(name))

    def test_a_figure_s_name_is_as_long_as_a_combatant_s_may_be(self):
        self.assertEqual(FIGURE_NAME_MAX_LENGTH, COMBATANT_NAME_MAX_LENGTH)

    def test_a_name_only_a_cleared_figure_has_is_free(self):
        (gone,) = self.stand(slug="test-boar", name="Test Boar")
        encounters.clear_encounter(
            self.expedition.pk, self.game_master, gone.encounter_id
        )
        self.rename("Test Boar")
        self.assertEqual(self.fresh().display_name, "Test Boar")

    def test_a_figure_that_does_not_stand_here_is_not_found(self):
        for whose, figure in self.not_standing_here().items():
            with (
                self.subTest(whose=whose),
                self.assertRaises(ExpeditionFigure.DoesNotExist),
            ):
                self.rename("Mine", figure)
            self.assertNotEqual(self.fresh(figure).display_name, "Mine")


class FigurePoolsTest(FigureTestCase):
    def set_pools(self, figure=None, **pools):
        return encounters.set_figure_pools(
            self.expedition.pk, self.game_master, (figure or self.wolf).pk, **pools
        )

    def test_a_monster_s_pools_are_set_and_kept_as_what_it_has_lost(self):
        fatigue_maximum = self.wolf.fatigue_maximum
        body_maximum = self.wolf.body_maximum
        event = self.set_pools(fatigue=fatigue_maximum - 7, body=body_maximum - 2)
        wolf = self.fresh()
        self.assertEqual((wolf.fatigue_damage, wolf.body_damage), (7, 2))
        self.assertEqual(wolf.current_fatigue, fatigue_maximum - 7)
        self.assertEqual(wolf.current_body, body_maximum - 2)
        self.assertEqual(event.kind, KIND_FIGURE_POOLS)
        self.assertTrue(event.undoable)
        self.assertEqual(
            event.payload,
            {
                PAYLOAD_FIGURE: wolf.pk,
                PAYLOAD_CHARACTER: None,
                PAYLOAD_BEFORE: {FATIGUE_DAMAGE: 0, BODY_DAMAGE: 0},
                PAYLOAD_AFTER: {FATIGUE_DAMAGE: 7, BODY_DAMAGE: 2},
                PAYLOAD_LAST_SAVE_BEFORE: NO_SAVE,
                PAYLOAD_LAST_SAVE_AFTER: NO_SAVE,
            },
        )
        self.assertEqual(
            event.message,
            words().log.figure_pools.format(
                name=wolf.display_name,
                fatigue=fatigue_maximum - 7,
                fatigue_maximum=fatigue_maximum,
                body=body_maximum - 2,
                body_maximum=body_maximum,
            ),
        )
        # Its packmate is another figure, with numbers of its own.
        self.assertEqual(self.fresh(self.mate).fatigue_damage, 0)

    def test_one_pool_set_leaves_the_other_as_it_was(self):
        self.set_pools(body=1)
        self.set_pools(fatigue=3)
        wolf = self.fresh()
        self.assertEqual(wolf.current_body, 1)
        self.assertEqual(wolf.current_fatigue, 3)

    def test_a_pool_may_go_below_nothing_and_back_to_unhurt(self):
        self.set_pools(fatigue=-5, body=0)
        wolf = self.fresh()
        self.assertEqual((wolf.current_fatigue, wolf.current_body), (-5, 0))
        self.set_pools(fatigue=wolf.fatigue_maximum, body=wolf.body_maximum)
        wolf = self.fresh()
        self.assertEqual((wolf.fatigue_damage, wolf.body_damage), (0, 0))

    def test_a_pool_is_refused_in_words(self):
        said = words()
        fatigue_maximum = self.wolf.fatigue_maximum
        body_maximum = self.wolf.body_maximum
        too_far = body_maximum - MAX_POOL_DAMAGE - 1
        cases = {
            "neither given": ({}, said.refusals.pools_nothing_given),
            "Fatigue above its maximum": (
                {"fatigue": fatigue_maximum + 1},
                said.refusals.pool_above_maximum.format(
                    pool=said.party_panel.fatigue,
                    maximum=fatigue_maximum,
                    given=fatigue_maximum + 1,
                ),
            ),
            "Body above its maximum": (
                {"fatigue": 1, "body": body_maximum + 4},
                said.refusals.pool_above_maximum.format(
                    pool=said.party_panel.body,
                    maximum=body_maximum,
                    given=body_maximum + 4,
                ),
            ),
            "Body further down than a record holds": (
                {"body": too_far},
                said.refusals.pool_too_far.format(
                    pool=said.party_panel.body, given=too_far
                ),
            ),
        }
        for case, (pools, refusal) in cases.items():
            with (
                self.subTest(case=case),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                self.set_pools(**pools)
            self.assertEqual(str(refused.exception), refusal)
        wolf = self.fresh()
        self.assertEqual((wolf.fatigue_damage, wolf.body_damage), (0, 0))
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_BEASTS_ADDED])

    def test_the_furthest_a_record_holds_is_taken(self):
        self.set_pools(body=self.wolf.body_maximum - MAX_POOL_DAMAGE)
        self.assertEqual(self.fresh().body_damage, MAX_POOL_DAMAGE)

    def test_a_figure_that_does_not_stand_here_is_not_found(self):
        for whose, figure in self.not_standing_here().items():
            with (
                self.subTest(whose=whose),
                self.assertRaises(ExpeditionFigure.DoesNotExist),
            ):
                self.set_pools(figure, fatigue=1)
            self.assertEqual(self.fresh(figure).fatigue_damage, 0)


class VaryTest(FigureTestCase):
    def vary(self, figure=None):
        return encounters.vary_figure(
            self.expedition.pk, self.game_master, (figure or self.wolf).pk
        )

    def assert_within_the_bounds_of(self, base, stats):
        """Every varied number is within the bestiary's bound of the base's."""
        for name in ("strength", "dexterity", "constitution", "movement"):
            with self.subTest(stat=name):
                value = getattr(base, name)
                low = round(value * (1 - VARIATION))
                high = round(value * (1 + VARIATION))
                self.assertGreaterEqual(stats[name], min(low, high))
                self.assertLessEqual(stats[name], max(low, high))

    def test_a_varied_figure_is_within_the_bestiary_s_bounds_of_its_beast(self):
        base = base_of(self.wolf)
        event = self.vary()
        wolf = self.fresh()
        self.assert_within_the_bounds_of(base, wolf.stats)
        self.assertEqual(event.kind, KIND_FIGURE_VARIED)
        self.assertTrue(event.undoable)
        self.assertEqual(event.payload[PAYLOAD_BEFORE], stats_of(base))
        self.assertEqual(event.payload[PAYLOAD_AFTER], wolf.stats)
        # Nothing was saved to the bestiary, and its beast is untouched.
        self.assertEqual(Beast.objects.filter(is_generated=True).count(), 0)
        self.assertEqual(stats_of(Beast.objects.get(pk=base.pk)), stats_of(base))
        # Its packmate keeps the catalog's numbers.
        self.assertEqual(self.fresh(self.mate).stats, stats_of(base))

    def test_the_variation_is_drawn_with_the_site_s_roller_and_every_die_kept(self):
        """Pinned as a browser test pins a roll: the figure's numbers are
        the bestiary generator's for those dice, and the dice are in the
        event. A Vary that changed nothing, or drew from anywhere else,
        fails this."""
        base = base_of(self.wolf)
        expected_draws = RollerDraws(Roller(seed=31), purpose=VARIATION_PURPOSE)
        expected = varied_fields(base, expected_draws)
        self.assertNotEqual({**stats_of(base), **expected}, stats_of(base))

        with pinned_dice(31):
            event = self.vary()

        self.assertEqual(self.fresh().stats, {**stats_of(base), **expected})
        self.assertEqual(
            event.payload[PAYLOAD_ROLLS], roll_payload(expected_draws.records)
        )
        self.assertTrue(event.payload[PAYLOAD_ROLLS])
        for die in event.payload[PAYLOAD_ROLLS]:
            self.assertEqual(die["purpose"], VARIATION_PURPOSE)
        # The same dice again give the same figure: nothing else was drawn on.
        with pinned_dice(31):
            self.vary()
        self.assertEqual(self.fresh().stats, {**stats_of(base), **expected})

    def test_a_number_with_one_value_it_could_come_to_rolls_no_die(self):
        """A stat too small to vary (its band is a single number) is not
        rolled for, so no die is shown that decided nothing."""
        (small,) = self.stand(
            slug="test-mite",
            name="Test Mite",
            strength=2,
            dexterity=2,
            intelligence=1,
            wisdom=1,
            constitution=2,
            charisma=1,
            movement=2,
        )
        base = base_of(small)
        self.assertEqual(base.stops, 0)
        with pinned_dice(5):
            event = self.vary(small)
        # Every one of its numbers has a band of one value; nothing to roll.
        self.assertEqual(event.payload[PAYLOAD_ROLLS], [])
        self.assertEqual(
            {name: self.fresh(small).stats[name] for name in ("strength", "movement")},
            {"strength": 2, "movement": 2},
        )

    def test_what_is_varied_is_the_bestiary_generator_s_own_arithmetic(self):
        base = base_of(self.wolf)
        varied = {
            "strength": base.strength + 1,
            "dexterity": base.dexterity,
            "intelligence": base.intelligence,
            "wisdom": base.wisdom,
            "constitution": base.constitution,
            "charisma": base.charisma,
            "movement": base.movement,
            "stops": base.stops,
            FATIGUE_POOL: base.fatigue_pool + 2,
            BODY_POOL: base.body_pool,
            "armour_tier": base.armour_tier,
        }
        with patch.object(encounters, "varied_fields", return_value=varied) as vary:
            event = self.vary()
        ((asked_of, _rng),) = (call.args for call in vary.call_args_list)
        self.assertEqual(asked_of, base)
        self.assertEqual(self.fresh().stats, {**stats_of(base), **varied})
        # One line for each number that changed, and none for the rest.
        self.assertEqual(len(event.lines), 2)

    @with_fixed_wording
    def test_the_log_names_each_number_that_changed(self):
        base = base_of(self.wolf)
        varied = {
            **{
                name: getattr(base, name)
                for name in (
                    "strength",
                    "dexterity",
                    "intelligence",
                    "wisdom",
                    "constitution",
                    "charisma",
                    "movement",
                    "stops",
                    BODY_POOL,
                    "armour_tier",
                )
            },
            FATIGUE_POOL: base.fatigue_pool + 2,
        }
        with patch.object(encounters, "varied_fields", return_value=varied):
            event = self.vary()
        said = words()
        self.assertEqual(
            event.lines,
            [
                said.log.stat_change.format(
                    stat=said.party_panel.fatigue,
                    before=base.fatigue_pool,
                    after=base.fatigue_pool + 2,
                )
            ],
        )
        self.assertEqual(
            event.message,
            said.log.figure_varied.format(
                name=self.wolf.display_name, species=base.name
            ),
        )

    def test_varying_again_starts_from_the_catalog_and_never_compounds(self):
        base = base_of(self.wolf)
        for _again in range(25):
            self.vary()
            self.assert_within_the_bounds_of(base, self.fresh().stats)

    def test_its_attacks_abilities_and_wounds_stay_as_they_were(self):
        encounters.set_figure_pools(
            self.expedition.pk, self.game_master, self.wolf.pk, fatigue=4
        )
        lost = self.fresh().fatigue_damage
        self.vary()
        wolf = self.fresh()
        self.assertEqual(wolf.stats[ATTACKS], base_of(self.wolf).attacks)
        self.assertEqual(
            wolf.stats[SPECIAL_ABILITIES], base_of(self.wolf).special_abilities
        )
        self.assertEqual(wolf.fatigue_damage, lost)
        self.assertEqual(wolf.display_name, self.wolf.display_name)

    def test_a_figure_whose_beast_is_gone_keeps_its_numbers_and_is_not_varied(self):
        before = dict(self.wolf.stats)
        base_of(self.wolf).delete()
        wolf = self.fresh()
        self.assertIsNone(wolf.beast)
        self.assertEqual(wolf.stats, before)
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.vary()
        self.assertEqual(
            str(refused.exception),
            words().refusals.vary_no_base.format(name=wolf.display_name),
        )
        # It still fights from its own numbers: its pools are still its own.
        encounters.set_figure_pools(
            self.expedition.pk, self.game_master, wolf.pk, body=1
        )
        self.assertEqual(self.fresh().current_body, 1)
        (group,) = encounter_groups(self.expedition)
        self.assertEqual([card.can_vary for card in group.cards], [False, False])

    def test_a_figure_that_does_not_stand_here_is_not_found(self):
        for whose, figure in self.not_standing_here().items():
            before = dict(figure.stats)
            with (
                self.subTest(whose=whose),
                self.assertRaises(ExpeditionFigure.DoesNotExist),
            ):
                self.vary(figure)
            self.assertEqual(self.fresh(figure).stats, before)


class RemoveTest(FigureTestCase):
    def test_a_figure_removed_is_gone_and_its_packmate_stays(self):
        name = self.wolf.display_name
        event = encounters.remove_figure(
            self.expedition.pk, self.game_master, self.wolf.pk
        )
        self.assertFalse(ExpeditionFigure.objects.filter(pk=self.wolf.pk).exists())
        self.assertTrue(ExpeditionFigure.objects.filter(pk=self.mate.pk).exists())
        self.assertEqual(event.kind, KIND_FIGURE_REMOVED)
        self.assertEqual(
            event.payload, {PAYLOAD_FIGURE: self.wolf.pk, PAYLOAD_CLOSED: []}
        )
        self.assertEqual(event.message, words().log.figure_removed.format(name=name))
        # The beast it was copied from is the bestiary's, and stays.
        self.assertTrue(Beast.objects.filter(pk=self.wolf.beast_id).exists())

    def test_an_encounter_with_no_figure_left_still_stands_until_cleared(self):
        for figure in (self.wolf, self.mate):
            encounters.remove_figure(self.expedition.pk, self.game_master, figure.pk)
        (group,) = encounter_groups(self.expedition)
        self.assertEqual(group.cards, [])
        self.assertTrue(group.encounter.stood_figures)

    def test_a_figure_that_does_not_stand_here_is_not_found(self):
        for whose, figure in self.not_standing_here().items():
            with (
                self.subTest(whose=whose),
                self.assertRaises(ExpeditionFigure.DoesNotExist),
            ):
                encounters.remove_figure(
                    self.expedition.pk, self.game_master, figure.pk
                )
            self.assertTrue(ExpeditionFigure.objects.filter(pk=figure.pk).exists())


class GroupsTest(ExpeditionTestCase):
    def test_the_newest_encounter_is_first_and_each_card_reads_its_figure(self):
        (first,) = self.stand()
        second = self.stand(2, slug="test-boar", name="Test Boar")
        newest, oldest = encounter_groups(self.expedition)
        self.assertEqual(newest.encounter.pk, second[0].encounter_id)
        self.assertEqual(oldest.encounter.pk, first.encounter_id)
        self.assertEqual(
            [card.figure.pk for card in newest.cards],
            [figure.pk for figure in second],
        )
        card = oldest.cards[0]
        self.assertTrue(card.can_vary)
        self.assertEqual(
            [reading.score for reading in card.attributes],
            [
                make_beast(save=False).strength,
                make_beast(save=False).dexterity,
                make_beast(save=False).intelligence,
                make_beast(save=False).wisdom,
                make_beast(save=False).constitution,
                make_beast(save=False).charisma,
            ],
        )

    def test_an_encounter_and_a_figure_are_named_by_what_the_page_calls_them(self):
        (wolf,) = self.stand()
        self.assertEqual(str(wolf), wolf.display_name)
        self.assertEqual(str(self.encounter_of(wolf)), wolf.species)

    def test_no_figure_is_saved_with_a_block_that_is_not_one(self):
        (wolf,) = self.stand()
        for broken in (
            {**wolf.stats, "stops": -1},
            {name: value for name, value in wolf.stats.items() if name != "stops"},
            {**wolf.stats, "armour_tier": "Adamant"},
        ):
            wolf.stats = broken
            with (
                self.subTest(block=sorted(broken)[:2]),
                self.assertRaises(StatsInvalid),
            ):
                wolf.save()
        wolf.refresh_from_db()
        self.assertEqual(wolf.stats, stats_of(base_of(wolf)))

    def test_reading_the_groups_writes_nothing(self):
        self.stand(2)
        kinds = self.kinds()
        self.expedition.refresh_from_db()
        updated = self.expedition.updated_at
        encounter_groups(self.expedition)
        self.expedition.refresh_from_db()
        self.assertEqual((self.kinds(), self.expedition.updated_at), (kinds, updated))

    def test_another_expedition_s_monsters_are_not_shown_here(self):
        other = services.create_expedition(self.game_master, "Elsewhere", self.party)
        self.stand(2, expedition=other)
        self.assertEqual(encounter_groups(self.expedition), [])
        self.assertEqual(len(encounter_groups(other)), 1)
