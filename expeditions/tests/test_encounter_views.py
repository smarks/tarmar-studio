"""The encounters and monsters panels and their endpoints (issue #427)."""

import re
from html import unescape
from unittest.mock import patch

from django.template.loader import render_to_string
from django.utils.html import escape

from bestiary.generation import DIFFICULTY_BANDS, catalog_queryset, generate_variant
from bestiary.models import CATEGORY_CHOICES
from common.rolling import pinned_dice
from common.test_helpers import main_of, make_beast
from encounters.generation import TERRAINS, generate_encounter
from expeditions import due, encounters, falls, services, views
from expeditions.cards import figure_card_name
from expeditions.encounter_views import (
    ENCOUNTER_CHANGE_PANELS,
    FIGURES_GONE_PANELS,
)
from expeditions.encounters import MAX_ADDED_AT_ONCE, FigureCard
from expeditions.figures import attribute_readings, stats_of
from expeditions.models import (
    FIGURE_NAME_MAX_LENGTH,
    KIND_BEASTS_ADDED,
    KIND_ENCOUNTER_CLEARED,
    KIND_ENCOUNTER_ROLLED,
    KIND_FIGURE_POOLS,
    KIND_FIGURE_REMOVED,
    KIND_FIGURE_RENAMED,
    KIND_STARTED,
    STARTING_TERRAIN,
    ExpeditionFigure,
)
from expeditions.panels import PANEL_SAVES
from expeditions.seating import figure_ref
from expeditions.views import (
    CARD_CHANGE_PANELS,
    PANEL_DAYS,
    PANEL_ENCOUNTERS,
    PANEL_LOG,
    PANEL_MONSTERS,
)
from expeditions.wording import words

from .helpers import (
    ExpeditionTestCase,
    base_of,
    first_catalog_beast,
    nobody_standing,
    with_fixed_wording,
)
from .test_encounters import a_pack, no_stat_block, seed_for

CARD = '<li class="expedition-figure"'


def found(pattern: str, markup: str) -> str:
    """The one part of ``markup`` a pattern finds, which must be there."""
    match = re.search(pattern, markup, re.S)
    assert match is not None, pattern
    return match.group()


class PanelTestCase(ExpeditionTestCase):
    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def page(self):
        return self.client.get(self.url("dashboard"))

    def content(self) -> str:
        return main_of(self.page().content.decode())


class EncountersPanelTest(PanelTestCase):
    def test_the_roll_offers_the_tables_own_terrains(self):
        content = self.content()
        self.assertIn(self.url("encounter_roll"), content)
        offered = re.findall(
            r'<option value="([^"]*)"',
            found(r'<select name="terrain".*?</select>', content),
        )
        self.assertEqual(tuple(offered), TERRAINS)

    def test_a_roll_for_another_terrain_leaves_the_expedition_s_chosen(self):
        """Generate for is a one-off: after a roll for another terrain the
        panel starts again from the expedition's own (#490)."""
        self.assertNotEqual(TERRAINS[2], STARTING_TERRAIN)
        encounters.roll_encounter(self.expedition.pk, self.game_master, TERRAINS[2])
        content = self.content()
        selects = re.findall(r'<select name="terrain".*?</select>', content, re.S)
        self.assertTrue(selects)
        for select in selects:
            chosen = re.findall(r'<option value="([^"]*)" selected', select)
            self.assertEqual(chosen, [STARTING_TERRAIN])

    def test_the_names_suggested_are_the_catalog_s_and_no_variant_s(self):
        variant = generate_variant(first_catalog_beast())
        content = self.content()
        suggested = re.findall(
            r'<option value="([^"]*)" data-slug="([^"]*)"></option>',
            found(r'<datalist id="expedition-beast-names">.*?</datalist>', content),
        )
        # Each with its slug, which the add takes as well as the name.
        self.assertEqual(
            suggested,
            [
                (escape(name), escape(slug))
                for name, slug in catalog_queryset()
                .order_by("name")
                .values_list("name", "slug")
            ],
        )
        self.assertNotIn(escape(variant.name), [name for name, _slug in suggested])
        self.assertIn('list="expedition-beast-names"', content)

    def test_a_random_pick_offers_the_bestiary_s_kinds_and_difficulties(self):
        content = self.content()
        kinds = re.findall(
            r'<option value="([^"]*)"',
            found(r'<select name="category".*?</select>', content),
        )
        self.assertEqual(kinds, ["", *(key for key, _label in CATEGORY_CHOICES)])
        difficulties = re.findall(
            r'<option value="([^"]*)"',
            found(r'<select name="difficulty".*?</select>', content),
        )
        self.assertEqual(difficulties, ["", *DIFFICULTY_BANDS])
        # One count for each way of adding by hand: a beast by name, a
        # beast at random, a person.
        self.assertEqual(content.count(f'max="{MAX_ADDED_AT_ONCE}"'), 3)

    def test_the_catalog_s_names_are_the_page_s_and_no_answer_sends_them_again(self):
        beast = first_catalog_beast()
        answer = self.post_json(
            self.url("beasts_add"), {"beast": beast.name, "count": 1}
        ).json()
        for panel in answer["panels"].values():
            self.assertNotIn("<datalist", panel)
        self.assertNotIn(words().encounters_panel.ended, self.content())

    def test_a_change_to_the_party_does_not_read_the_monsters(self):
        """An answer draws its own panels from the records and reads no
        others: the figures are read where a template draws them."""
        self.stand(3)
        with patch.object(
            views, "encounter_groups", wraps=encounters.encounter_groups
        ) as read:
            self.post_json(self.url("member_pools", self.kael.pk), {"fatigue": 1})
            self.assertEqual(read.call_count, 0)
            self.post_days({"step": 1})
            self.assertEqual(read.call_count, 0)
            self.page()
            self.assertEqual(read.call_count, 1)

    def test_with_nothing_standing_the_monsters_panel_says_so(self):
        content = self.content()
        self.assertIn(escape(nobody_standing()), content)
        self.assertNotIn(CARD, content)

    def test_an_ended_expedition_offers_no_way_to_meet_anything(self):
        (wolf,) = self.stand()
        services.end_expedition(self.expedition.pk, self.game_master)
        content = self.content()
        for gone in (
            self.url("encounter_roll"),
            self.url("beasts_add"),
            "expedition-beast-names",
            self.url("encounter_clear", wolf.encounter_id),
            self.url("figure_pools", wolf.pk),
            self.url("figure_rename", wolf.pk),
            self.url("figure_remove", wolf.pk),
        ):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, content)
        self.assertIn(escape(words().encounters_panel.ended), content)
        # What it met is still there to read.
        self.assertEqual(content.count(CARD), 1)
        self.assertIn(escape(wolf.display_name), content)


class MonstersPanelTest(PanelTestCase):
    def headings(self) -> list[str]:
        """The encounters' headings as the page draws them."""
        return [
            unescape(found)
            for found in re.findall(
                r'<h3 class="expedition-encounter-title"[^>]*>(.*?)</h3>',
                self.content(),
                re.S,
            )
        ]

    @with_fixed_wording
    def test_a_heading_counts_who_is_on_the_list_and_names_the_dead(self):
        """Not how many appeared (#591): the log keeps that."""
        wolves = self.stand(4)
        entry = wolves[0].species
        said = words().monsters_panel

        def title(count, dead=0):
            alive = said.encounter_title.format(entry=entry, count=count)
            return (
                said.encounter_title_dead.format(title=alive, dead=dead)
                if dead
                else alive
            )

        self.assertEqual(self.headings(), [title(4)])
        encounters.remove_figure(self.expedition.pk, self.game_master, wolves[0].pk)
        self.assertEqual(self.headings(), [title(3)])
        falls.mark_dead(
            self.expedition.pk, self.game_master, figure_ref(wolves[1].pk), "A fall"
        )
        self.assertEqual(self.headings(), [title(3, dead=1)])
        falls.mark_dead(
            self.expedition.pk, self.game_master, figure_ref(wolves[2].pk), "A fall"
        )
        self.assertEqual(self.headings(), [title(3, dead=2)])
        for wolf in wolves[1:]:
            encounters.remove_figure(self.expedition.pk, self.game_master, wolf.pk)
        self.assertEqual(self.headings(), [title(0)])

    def test_a_figure_s_card_shows_its_own_numbers(self):
        (wolf,) = self.stand(stops=3, special_abilities="Howls at <the> moon.")
        encounters.set_figure_pools(
            self.expedition.pk, self.game_master, wolf.pk, fatigue=11
        )
        content = self.content()
        self.assertEqual(content.count(CARD), 1)
        self.assertIn(f'data-figure-id="{wolf.pk}"', content)
        self.assertIn(f"11/{wolf.fatigue_maximum}", content)
        self.assertIn(f"{wolf.body_maximum}/{wolf.body_maximum}", content)
        for reading in attribute_readings(wolf.stats):
            self.assertInHTML(
                f'<dd data-stat="{reading.short_name}">{reading.score}</dd>', content
            )
        self.assertInHTML('<dd data-stat="stops">3</dd>', content)
        self.assertInHTML(
            f'<dd data-stat="movement">{wolf.stats["movement"]}</dd>', content
        )
        self.assertIn(escape("Howls at <the> moon."), content)
        self.assertNotIn("<the>", content)

    def test_each_control_posts_to_the_figure_s_own_address(self):
        (wolf,) = self.stand()
        content = self.content()
        for name in (
            "figure_pools",
            "figure_rename",
            "figure_refine",
            "figure_remove",
        ):
            with self.subTest(control=name):
                self.assertIn(f'action="{self.url(name, wolf.pk)}"', content)
        self.assertIn(
            f'action="{self.url("encounter_clear", wolf.encounter_id)}"', content
        )
        self.assertIn(f'maxlength="{FIGURE_NAME_MAX_LENGTH}"', content)

    def test_a_figure_whose_beast_is_gone_is_shown_whole(self):
        (wolf,) = self.stand()
        base_of(wolf).delete()
        content = self.content()
        self.assertEqual(content.count(CARD), 1)
        self.assertIn(f"{wolf.fatigue_maximum}/{wolf.fatigue_maximum}", content)
        self.assertIn(self.url("figure_pools", wolf.pk), content)

    def test_a_beast_s_name_is_drawn_as_text(self):
        """A name is the bestiary's, or held to the board's rule when typed;
        either way the page prints it as text."""
        (wolf,) = self.stand(slug="test-marked", name="<b>Marked</b> Wolf")
        content = self.content()
        self.assertIn(escape("<b>Marked</b> Wolf"), content)
        self.assertNotIn("<b>Marked</b>", content)

    def test_a_renamed_figure_still_says_what_it_is(self):
        (wolf,) = self.stand()
        encounters.rename_figure(
            self.expedition.pk, self.game_master, wolf.pk, "Old One-Eye"
        )
        content = self.content()
        self.assertIn("Old One-Eye", content)
        self.assertIn(
            f'<span class="party-member-detail expedition-figure-species">'
            f"{escape(wolf.species)}</span>",
            content,
        )

    def test_a_rolled_encounter_shows_the_dice_that_led_to_it(self):
        terrain = TERRAINS[1]
        with pinned_dice(seed_for(terrain, a_pack)):
            event = encounters.roll_encounter(
                self.expedition.pk, self.game_master, terrain
            )
        content = self.content()
        self.assertTrue(event.lines)
        for line in event.lines:
            # Once under the encounter and once under its line in the log.
            self.assertEqual(content.count(escape(line)), 2)
        self.assertEqual(
            content.count(CARD), len(event.payload[encounters.PAYLOAD_FIGURES])
        )

    def test_a_row_with_no_stat_block_shows_its_count_and_says_so(self):
        terrain = TERRAINS[0]
        seed = seed_for(terrain, no_stat_block)
        expected = generate_encounter(terrain, seed=seed)
        with pinned_dice(seed):
            encounters.roll_encounter(self.expedition.pk, self.game_master, terrain)
        content = self.content()
        said = words().monsters_panel
        self.assertNotIn(CARD, content)
        self.assertIn(escape(said.no_stats), content)
        self.assertIn(
            escape(
                said.encounter_title.format(
                    entry=expected.entry.name, count=expected.count
                )
            ),
            content,
        )
        self.assertNotIn(escape(said.no_figures), content)

    def test_an_encounter_whose_figures_were_all_removed_says_that(self):
        (wolf,) = self.stand()
        encounters.remove_figure(self.expedition.pk, self.game_master, wolf.pk)
        content = self.content()
        said = words().monsters_panel
        self.assertIn(escape(said.no_figures), content)
        self.assertNotIn(escape(said.no_stats), content)

    def test_a_cleared_encounter_is_not_drawn(self):
        (wolf,) = self.stand()
        encounters.clear_encounter(
            self.expedition.pk, self.game_master, wolf.encounter_id
        )
        content = self.content()
        self.assertNotIn(CARD, content)
        self.assertIn(escape(nobody_standing()), content)

    def test_each_encounter_folds_away_and_is_drawn_open(self):
        (wolf,) = self.stand()
        self.assertRegex(
            self.content(),
            rf'<details class="expedition-encounter" open '
            rf'data-expedition-details="encounter-{wolf.encounter_id}"',
        )


class EveryAttackPrintedWholeTest(ExpeditionTestCase):
    """Every attack of every catalog beast, and its special abilities, are
    on its card as the bestiary writes them: what a figure does beyond its
    dice is the Game Master's to apply, so none of it may be cut."""

    def card_of(self, beast) -> str:
        figure = ExpeditionFigure(
            pk=1,
            expedition=self.expedition,
            species=beast.name,
            display_name=beast.name,
            stats=stats_of(beast),
        )
        said = words()
        return render_to_string(
            "expeditions/_figure_card.html",
            {
                "card": FigureCard(
                    figure=figure,
                    attributes=attribute_readings(figure.stats),
                ),
                "expedition": self.expedition,
                "can_change": False,
                # Nobody owes a survival save.
                "bench_drawn": lambda: due.bench_drawn(self.expedition, self.player),
                "monsters_words": said.monsters_panel,
                "party_words": said.party_panel,
                "words": said.dashboard,
            },
        )

    def test_every_catalog_beast_s_attacks_and_abilities_are_on_its_card(self):
        said = words().monsters_panel
        attacks_seen = 0
        for beast in catalog_queryset():
            with self.subTest(beast=beast.slug):
                card = self.card_of(beast)
                for attack in beast.attacks:
                    attacks_seen += 1
                    sentence = (
                        said.attack if attack["damage"] else said.attack_no_damage
                    )
                    self.assertIn(escape(sentence.format(**attack)), card)
                    for part in attack.values():
                        self.assertIn(escape(part), card)
                self.assertEqual(card.count("<li>"), len(beast.attacks))
                if beast.special_abilities:
                    self.assertIn(escape(beast.special_abilities), card)
        self.assertGreater(attacks_seen, catalog_queryset().count())

    def test_an_attack_with_no_damage_is_printed_without_empty_brackets(self):
        beast = make_beast(
            save=False,
            attacks=[{"name": "Grapple", "damage": "", "weapon_class": "Striking"}],
        )
        card = self.card_of(beast)
        self.assertIn(
            escape(
                words().monsters_panel.attack_no_damage.format(
                    name="Grapple", weapon_class="Striking"
                )
            ),
            card,
        )
        self.assertNotIn("()", card)


class EncounterEndpointsTest(PanelTestCase):
    def test_a_roll_answers_with_the_figures_and_the_line_it_wrote(self):
        terrain = TERRAINS[1]
        seed = seed_for(terrain, a_pack)
        expected = generate_encounter(terrain, seed=seed)
        with pinned_dice(seed):
            response = self.post_json(self.url("encounter_roll"), {"terrain": terrain})
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        # Not the days panel: the roll leaves the terrain its days are
        # checked in (#490).
        self.assertEqual(tuple(answer["panels"]), ENCOUNTER_CHANGE_PANELS)
        self.assertNotIn(PANEL_DAYS, answer["panels"])
        self.assertEqual(answer["panels"][PANEL_MONSTERS].count(CARD), expected.count)
        line = self.expedition.events.get(kind=KIND_ENCOUNTER_ROLLED)
        self.assertEqual(answer["said"], line.message)
        self.assertIn(escape(line.message), answer["panels"][PANEL_LOG])
        for under in line.lines:
            self.assertIn(escape(under), answer["panels"][PANEL_LOG])
            self.assertIn(escape(under), answer["panels"][PANEL_MONSTERS])
        # Generate for starts again from the expedition's own terrain.
        self.assertIn(
            f'<option value="{STARTING_TERRAIN}" selected',
            answer["panels"][PANEL_ENCOUNTERS],
        )
        self.assertNotIn(
            f'<option value="{terrain}" selected', answer["panels"][PANEL_ENCOUNTERS]
        )

    def test_a_terrain_that_is_none_is_refused_in_words(self):
        for body in ({}, {"terrain": "swamp"}, {"terrain": 3}, {"terrain": None}):
            with self.subTest(body=body):
                response = self.post_json(self.url("encounter_roll"), body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.json()["error"], words().refusals.unknown_terrain
                )
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_beast_is_added_by_name(self):
        beast = first_catalog_beast()
        response = self.post_json(
            self.url("beasts_add"), {"beast": beast.name, "count": "2"}
        )
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(tuple(answer["panels"]), ENCOUNTER_CHANGE_PANELS)
        self.assertEqual(answer["panels"][PANEL_MONSTERS].count(CARD), 2)
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_BEASTS_ADDED])
        self.assertEqual(
            set(self.expedition.figures.values_list("beast", flat=True)), {beast.pk}
        )

    def test_with_no_name_a_beast_is_picked_at_random_among_what_was_asked(self):
        key, _label = CATEGORY_CHOICES[0]
        response = self.post_json(
            self.url("beasts_add_random"),
            {"category": key, "difficulty": "", "count": 1},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(tuple(response.json()["panels"]), ENCOUNTER_CHANGE_PANELS)
        figure = self.expedition.figures.get()
        assert figure.beast is not None
        self.assertEqual(figure.beast.category, key)

    def test_the_by_name_address_never_picks_a_beast_itself(self):
        """Blank, spaces, a number, or no field at all: refused in the
        configured words, whatever else the body carries. Only the random
        form's own address picks at random."""
        key, _label = CATEGORY_CHOICES[0]
        for body in (
            {"count": 1},
            {"beast": "", "count": 1},
            {"beast": "   ", "count": 1},
            {"beast": 5, "count": 1},
            {"beast": None, "count": 1},
            {"beast": ["Wolf"], "count": 1},
            {"category": key, "difficulty": "", "count": 1},
        ):
            with self.subTest(body=body):
                response = self.post_json(self.url("beasts_add"), body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.json()["error"], words().refusals.beast_name_required
                )
        self.assertEqual(self.expedition.figures.count(), 0)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_each_way_of_adding_posts_to_its_own_address(self):
        content = self.content()
        by_name = found(r'<form[^>]*id="expedition-beast-by-name"[^>]*>', content)
        at_random = found(r'<form[^>]*id="expedition-beast-at-random"[^>]*>', content)
        self.assertIn(f'action="{self.url("beasts_add")}"', by_name)
        self.assertIn(f'action="{self.url("beasts_add_random")}"', at_random)

    def test_an_add_that_cannot_be_made_is_refused_in_words(self):
        beast = first_catalog_beast()
        said = words().refusals
        out_of_range = said.count_out_of_range.format(maximum=MAX_ADDED_AT_ONCE)
        cases = {
            "no count": ({"beast": beast.name}, out_of_range),
            "a count of none": ({"beast": beast.name, "count": 0}, out_of_range),
            "a count past the most": (
                {"beast": beast.name, "count": MAX_ADDED_AT_ONCE + 1},
                out_of_range,
            ),
            "a count that is no number": (
                {"beast": beast.name, "count": "many"},
                out_of_range,
            ),
            "a count below none": ({"beast": beast.name, "count": "-2"}, out_of_range),
            "a count that is a fraction": (
                {"beast": beast.name, "count": 1.5},
                out_of_range,
            ),
            "a name the bestiary lacks": (
                {"beast": "No Such Beast", "count": 1},
                said.unknown_beast.format(name="No Such Beast"),
            ),
        }
        for case, (body, refusal) in cases.items():
            with self.subTest(case=case):
                response = self.post_json(self.url("beasts_add"), body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], refusal)
        self.assertEqual(self.expedition.figures.count(), 0)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_random_pick_that_cannot_be_made_is_refused_in_words(self):
        said = words().refusals
        out_of_range = said.count_out_of_range.format(maximum=MAX_ADDED_AT_ONCE)
        cases = {
            "a kind the bestiary lacks": (
                {"category": "robots", "count": 1},
                said.unknown_kind,
            ),
            "a difficulty the bestiary lacks": (
                {"difficulty": "impossible", "count": 1},
                said.unknown_kind,
            ),
            "no count": ({}, out_of_range),
            "a count past the most": ({"count": MAX_ADDED_AT_ONCE + 1}, out_of_range),
        }
        for case, (body, refusal) in cases.items():
            with self.subTest(case=case):
                response = self.post_json(self.url("beasts_add_random"), body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], refusal)
        self.assertEqual(self.expedition.figures.count(), 0)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_an_encounter_is_cleared(self):
        (wolf,) = self.stand()
        response = self.post_json(self.url("encounter_clear", wolf.encounter_id), {})
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(tuple(answer["panels"]), FIGURES_GONE_PANELS)
        self.assertNotIn(CARD, answer["panels"][PANEL_MONSTERS])
        self.assertEqual(self.kinds()[-1], KIND_ENCOUNTER_CLEARED)
        again = self.post_json(self.url("encounter_clear", wolf.encounter_id), {})
        self.assertEqual(again.status_code, 404)

    def test_a_body_that_is_not_json_is_refused(self):
        for name in ("encounter_roll", "beasts_add", "beasts_add_random", "people_add"):
            with self.subTest(address=name):
                response = self.client.post(
                    self.url(name), "terrain=forest", content_type="application/json"
                )
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_an_ended_or_deleted_expedition_meets_nothing(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        ended = self.post_json(self.url("encounter_roll"), {"terrain": TERRAINS[0]})
        self.assertEqual(ended.status_code, 400)
        self.assertEqual(ended.json()["error"], words().refusals.ended)
        services.delete_expedition(self.expedition.pk, self.game_master)
        gone = self.post_json(self.url("encounter_roll"), {"terrain": TERRAINS[0]})
        self.assertEqual(gone.status_code, 404)


class FigureEndpointsTest(PanelTestCase):
    def setUp(self):
        super().setUp()
        self.wolf, self.mate = self.stand(2)

    def fresh(self):
        self.wolf.refresh_from_db()
        return self.wolf

    def assert_said_and_logged(self, response, kind):
        """The answer says the line the change wrote and draws the log."""
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        line = self.expedition.events.filter(kind=kind).last()
        assert line is not None
        self.assertEqual(answer["said"], line.message)
        self.assertIn(escape(line.message), answer["panels"][PANEL_LOG])
        return answer

    def assert_answers_with_the_figure_s_card_and_the_log(self, response, kind):
        """A change to a figure that stays: its card alone, and the log, so
        what is being typed on its packmate's card is not drawn over."""
        answer = self.assert_said_and_logged(response, kind)
        name = figure_card_name(self.wolf.pk)
        self.assertEqual(set(answer["panels"]), set(CARD_CHANGE_PANELS))
        self.assertEqual(set(answer["cards"]), {name})
        card = answer["cards"][name]
        self.assertTrue(card.strip().startswith("<li "))
        self.assertTrue(card.strip().endswith("</li>"))
        self.assertEqual(card.count("data-expedition-card="), 1)
        self.assertIn(f'data-expedition-card="{name}"', card)
        self.assertNotIn(f'data-figure-id="{self.mate.pk}"', card)
        return card

    def assert_answers_with_the_monsters_and_the_log(self, response, kind):
        """A change that takes a figure off the page: the panel, and the log."""
        answer = self.assert_said_and_logged(response, kind)
        self.assertEqual(tuple(answer["panels"]), FIGURES_GONE_PANELS)
        self.assertNotIn("cards", answer)
        return answer["panels"][PANEL_MONSTERS]

    def test_a_figure_s_pools_are_set_as_the_form_sends_them(self):
        response = self.post_json(
            self.url("figure_pools", self.wolf.pk), {"fatigue": "9", "body": ""}
        )
        card = self.assert_answers_with_the_figure_s_card_and_the_log(
            response, KIND_FIGURE_POOLS
        )
        self.assertEqual(self.fresh().current_fatigue, 9)
        self.assertEqual(self.fresh().body_damage, 0)
        self.assertIn(f"9/{self.wolf.fatigue_maximum}", card)

    def test_a_pool_that_is_no_number_is_refused_as_a_member_s_is(self):
        response = self.post_json(
            self.url("figure_pools", self.wolf.pk), {"fatigue": "lots"}
        )
        self.assertEqual(response.status_code, 400)
        member = self.post_json(
            self.url("member_pools", self.kael.pk), {"fatigue": "lots"}
        )
        self.assertEqual(response.json()["error"], member.json()["error"])
        nothing = self.post_json(self.url("figure_pools", self.wolf.pk), {})
        self.assertEqual(nothing.status_code, 400)
        self.assertEqual(nothing.json()["error"], words().refusals.pools_nothing_given)
        self.assertEqual(self.fresh().fatigue_damage, 0)

    def test_a_figure_is_renamed(self):
        response = self.post_json(
            self.url("figure_rename", self.wolf.pk), {"name": "Old One-Eye"}
        )
        card = self.assert_answers_with_the_figure_s_card_and_the_log(
            response, KIND_FIGURE_RENAMED
        )
        self.assertIn("Old One-Eye", card)
        self.assertEqual(self.fresh().display_name, "Old One-Eye")

    def test_a_name_that_is_none_is_refused_in_words(self):
        for body in ({}, {"name": ""}, {"name": 7}, {"name": ["x"]}):
            with self.subTest(body=body):
                response = self.post_json(self.url("figure_rename", self.wolf.pk), body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.json()["error"], words().refusals.figure_name_required
                )
        taken = self.post_json(
            self.url("figure_rename", self.wolf.pk), {"name": self.mate.display_name}
        )
        self.assertEqual(taken.status_code, 400)
        self.assertEqual(self.fresh().display_name, self.wolf.species)

    def test_rename_with_the_name_unchanged_is_said_plainly_and_is_no_refusal(self):
        response = self.post_json(
            self.url("figure_rename", self.wolf.pk), {"name": self.wolf.display_name}
        )
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertIs(answer["success"], True)
        self.assertEqual(
            answer["said"],
            words().monsters_panel.name_unchanged.format(name=self.wolf.display_name),
        )
        # The card is drawn again and the log is not: nothing was written. The
        # survival saves are, since the card has a line that leads to them.
        self.assertEqual(set(answer["cards"]), {figure_card_name(self.wolf.pk)})
        self.assertEqual(set(answer["panels"]), {PANEL_SAVES})
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_BEASTS_ADDED])

    def test_a_figure_gone_before_its_card_was_drawn_answers_with_no_card(self):
        """Another Game Master removed it between the change and the answer:
        the change stands and is said, and there is no card to send."""
        change = encounters.set_figure_pools

        def set_then_removed(*args, **kwargs):
            event = change(*args, **kwargs)
            encounters.remove_figure(self.expedition.pk, self.game_master, self.wolf.pk)
            return event

        with patch.object(encounters, "set_figure_pools", side_effect=set_then_removed):
            response = self.post_json(
                self.url("figure_pools", self.wolf.pk), {"fatigue": "9"}
            )
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(answer["cards"], {})
        self.assertEqual(set(answer["panels"]), set(CARD_CHANGE_PANELS))
        self.assertTrue(answer["said"])

    def test_the_card_in_an_answer_is_the_card_the_page_draws(self):
        answer = self.post_json(
            self.url("figure_pools", self.wolf.pk), {"fatigue": "9"}
        ).json()
        page = self.page().content.decode()

        def lines(markup):
            return [line.strip() for line in markup.splitlines() if line.strip()]

        card = lines(answer["cards"][figure_card_name(self.wolf.pk)])
        page_lines = lines(page)
        self.assertTrue(card)
        self.assertTrue(all(line in page_lines for line in card))

    def test_a_figure_is_removed(self):
        response = self.post_json(self.url("figure_remove", self.wolf.pk), {})
        monsters = self.assert_answers_with_the_monsters_and_the_log(
            response, KIND_FIGURE_REMOVED
        )
        self.assertEqual(monsters.count(CARD), 1)
        self.assertNotIn(f'data-figure-id="{self.wolf.pk}"', monsters)
        self.assertIn(f'data-figure-id="{self.mate.pk}"', monsters)

    def test_a_figure_that_does_not_stand_here_is_a_404_at_every_address(self):
        other = services.create_expedition(self.game_master, "Elsewhere", self.party)
        (theirs,) = self.stand(expedition=other)
        (cleared,) = self.stand()
        encounters.clear_encounter(
            self.expedition.pk, self.game_master, cleared.encounter_id
        )
        kinds_before = self.kinds()
        for whose, figure in (
            ("another expedition's", theirs.pk),
            ("a cleared encounter's", cleared.pk),
            ("nobody's", 999_999),
            ("past the database's range", 10**30),
        ):
            for name in (
                "figure_pools",
                "figure_rename",
                "figure_refine",
                "figure_tables_roll",
                "figure_remove",
            ):
                with self.subTest(whose=whose, address=name):
                    response = self.post_json(
                        self.url(name, figure), {"fatigue": 1, "name": "Mine"}
                    )
                    self.assertEqual(response.status_code, 404)
                    self.assertEqual(
                        response.json()["error"], words().refusals.not_found
                    )
        self.assertEqual(self.kinds(), kinds_before)
        theirs.refresh_from_db()
        self.assertEqual(theirs.display_name, theirs.species)
        self.assertEqual(theirs.fatigue_damage, 0)
        for encounter in (theirs.encounter_id, 999_999):
            with self.subTest(encounter=encounter):
                response = self.post_json(self.url("encounter_clear", encounter), {})
                self.assertEqual(response.status_code, 404)

    def test_a_body_that_is_not_json_is_refused(self):
        for name in ("figure_pools", "figure_rename", "figure_refine"):
            with self.subTest(address=name):
                response = self.client.post(
                    self.url(name, self.wolf.pk),
                    "name=Mine&fatigue=1",
                    content_type="application/json",
                )
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.fresh().display_name, self.wolf.species)
        self.assertEqual(self.fresh().fatigue_damage, 0)

    def test_an_ended_expedition_s_figures_are_changed_no_more(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        stats_before = dict(self.wolf.stats)
        for name in (
            "figure_pools",
            "figure_rename",
            "figure_refine",
            "figure_tables_roll",
            "figure_remove",
        ):
            with self.subTest(address=name):
                response = self.post_json(
                    self.url(name, self.wolf.pk),
                    {"fatigue": 1, "name": "Mine", "stops": 9},
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], words().refusals.ended)
        self.assertEqual(self.fresh().fatigue_damage, 0)
        self.assertEqual(self.fresh().stats, stats_before)
        self.assertEqual(self.expedition.figures.count(), 2)
