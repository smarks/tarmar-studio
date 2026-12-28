"""People stood on the dashboard by hand (tarmar-studio #427): a calling and
a count, each person a character the site's generator rolls."""

import re
from html import unescape
from unittest import mock

from battle.generation import ARCHETYPES
from characters.constants import CHARACTER_ATTRIBUTE_FIELDS
from characters.embedding import embedded_sheet_address
from characters.models import Character
from common.rolling import pinned_dice
from expeditions import encounters, services
from expeditions.encounter_views import ENCOUNTER_CHANGE_PANELS
from expeditions.encounters import (
    MAX_ADDED_AT_ONCE,
    PAYLOAD_ENCOUNTER,
    PAYLOAD_FIGURES,
    PAYLOAD_ROLLS,
    PERSON_NAME_PURPOSE,
    person_asked_for,
)
from expeditions.models import KIND_PEOPLE_ADDED, Encounter, ExpeditionFigure
from expeditions.services import ExpeditionRefusal
from expeditions.views import PANEL_ENCOUNTERS, PANEL_LOG, PANEL_MONSTERS
from expeditions.wording import words
from gm.foe_people import FOE_NAME_MAX_LENGTH, PERSON_ARCHETYPES, PersonFoe, person_foe

from .helpers import ExpeditionTestCase
from .test_encounter_views import PanelTestCase, found
from .test_people import as_the_generator_builds, weapon_skill_points

#: A calling the site knows, and what it calls one of them.
CALLING = "bandits"
ONE_OF_THEM = "Bandit"


class WhoWasAskedForTest(ExpeditionTestCase):
    def test_an_archetype_is_asked_for_by_its_own_name(self):
        for archetype in ARCHETYPES:
            with self.subTest(archetype=archetype):
                asked = person_asked_for(f"  {archetype.upper()} ")
                self.assertEqual(asked.archetype, archetype)
                self.assertEqual(asked.label.lower(), archetype)

    def test_a_calling_is_read_as_a_fight_and_the_group_tables_read_it(self):
        for written in ("guard", "two scarred bandits", "Men-at-arms"):
            with self.subTest(written=written):
                self.assertEqual(person_asked_for(written), person_foe(written))
        self.assertEqual(
            person_asked_for(CALLING),
            PersonFoe(label=ONE_OF_THEM, archetype=PERSON_ARCHETYPES["bandit"]),
        )

    def test_nothing_written_is_refused_as_such(self):
        for written in ("", "   ", "\n"):
            with (
                self.subTest(written=written),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                person_asked_for(written)
            self.assertEqual(str(refused.exception), words().refusals.person_required)

    def test_no_one_the_site_can_build_is_refused_naming_what_it_builds(self):
        for written in ("guard dog", "ant soldier", "a thing"):
            with (
                self.subTest(written=written),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                person_asked_for(written)
            self.assertEqual(
                str(refused.exception),
                words().refusals.unknown_person.format(
                    name=written, archetypes=", ".join(ARCHETYPES)
                ),
            )

    def test_more_than_a_name_holds_is_refused(self):
        with self.assertRaises(ExpeditionRefusal) as refused:
            person_asked_for("scarred " * 20 + "bandit")
        self.assertEqual(
            str(refused.exception),
            words().refusals.figure_name_too_long.format(maximum=FOE_NAME_MAX_LENGTH),
        )


class AddPeopleTest(ExpeditionTestCase):
    def setUp(self):
        super().setUp()
        self.characters_before = Character.objects.count()

    def add(self, calling: str = CALLING, count: int = 3):
        event = encounters.add_people(
            self.expedition.pk, self.game_master, calling=calling, count=count
        )
        encounter = Encounter.objects.get(pk=event.payload[PAYLOAD_ENCOUNTER])
        return event, encounter, list(encounter.figures.all())

    def assert_nothing_made(self, kinds_before):
        self.assertEqual(Character.objects.count(), self.characters_before)
        self.assertEqual(self.expedition.encounters.count(), 0)
        self.assertEqual(self.expedition.figures.count(), 0)
        self.assertEqual(self.kinds(), kinds_before)

    def test_they_stand_together_as_one_encounter_added_by_hand(self):
        event, encounter, figures = self.add()

        self.assertTrue(encounter.by_hand)
        self.assertTrue(encounter.stood_figures)
        self.assertEqual(encounter.entry_name, ONE_OF_THEM)
        self.assertEqual(encounter.count, 3)
        self.assertEqual(encounter.day, self.expedition.days_in_wilderness)
        self.assertEqual(
            [figure.display_name for figure in figures],
            [ONE_OF_THEM, f"{ONE_OF_THEM} (2)", f"{ONE_OF_THEM} (3)"],
        )
        self.assertEqual(event.kind, KIND_PEOPLE_ADDED)
        self.assertTrue(event.undoable)
        self.assertEqual(
            event.payload[PAYLOAD_FIGURES], [figure.pk for figure in figures]
        )
        # One line for each, saying who they are; the panel shows the same.
        self.assertEqual(len(event.lines), 3)
        self.assertEqual(event.lines, encounter.chain)
        for line, figure in zip(event.lines, figures, strict=True):
            self.assertIn(figure.species, line)

    def test_each_is_a_real_generated_character_of_the_game_master_s(self):
        _event, _encounter, figures = self.add()
        for figure in figures:
            character = figure.character
            assert character is not None
            with self.subTest(figure=figure.display_name):
                self.assertFalse(figure.is_monster)
                self.assertIsNone(figure.beast)
                self.assertEqual(character.user, self.game_master)
                self.assertFalse(character.is_played)
                self.assertFalse(character.is_public)
                self.assertFalse(character.is_deleted)
                self.assertTrue(character.is_complete)
                self.assertIsNotNone(character.condition)
                self.assertTrue(character.equipment)
                self.assertIn(figure.species, character.name)
        self.assertEqual(len({figure.character_id for figure in figures}), 3)
        self.assertEqual(len({figure.species for figure in figures}), 3)
        self.assertEqual(Character.objects.count(), self.characters_before + 3)

    def test_the_same_dice_make_the_same_people_and_every_die_is_kept(self):
        with pinned_dice(41):
            first, _encounter, first_people = self.add(count=2)
        with pinned_dice(41):
            second, _encounter, second_people = self.add(count=2)

        rolls = first.payload[PAYLOAD_ROLLS]
        self.assertEqual(rolls, second.payload[PAYLOAD_ROLLS])
        # At the least, each one's six attributes were rolled.
        self.assertGreaterEqual(len(rolls), 2 * len(CHARACTER_ATTRIBUTE_FIELDS))
        # And their names, which are drawn with the same dice: a given name's
        # two parts and an epithet each.
        named = [roll for roll in rolls if roll["purpose"] == PERSON_NAME_PURPOSE]
        self.assertGreaterEqual(len(named), 2 * 3)
        self.assertEqual(
            [person.species for person in first_people],
            [person.species for person in second_people],
        )
        for one, other in zip(first_people, second_people, strict=True):
            for attribute in CHARACTER_ATTRIBUTE_FIELDS:
                with self.subTest(figure=one.display_name, attribute=attribute):
                    self.assertEqual(
                        getattr(one.character, attribute),
                        getattr(other.character, attribute),
                    )

    def test_other_dice_name_them_otherwise(self):
        seen = set()
        for seed in range(6):
            with pinned_dice(seed):
                _event, _encounter, (person,) = self.add(count=1)
            seen.add(person.species)
        self.assertGreater(len(seen), 1)

    def test_no_die_is_thrown_that_the_event_does_not_keep(self):
        """Nothing about a person is drawn beside the roller: with a
        generator of one's own and a bare choice both made to fail, they are
        still built. (The roller's dice are the module's ``randint``.)"""
        with (
            mock.patch("random.Random", side_effect=AssertionError("unrecorded")),
            mock.patch("random.choice", side_effect=AssertionError("unrecorded")),
        ):
            _event, _encounter, people = self.add(count=2)
        self.assertEqual(len(people), 2)

    def test_they_are_the_game_master_s_who_added_them(self):
        other_game_master = self.create_dm(username="second-gm")
        event = encounters.add_people(
            self.expedition.pk, other_game_master, calling=CALLING, count=1
        )
        (figure,) = Encounter.objects.get(
            pk=event.payload[PAYLOAD_ENCOUNTER]
        ).figures.all()
        self.assertEqual(self.expedition.created_by, self.game_master)
        assert figure.character is not None
        self.assertEqual(figure.character.user, other_game_master)

    def test_each_is_trained_as_the_next_of_their_kind(self):
        _event, _encounter, figures = self.add(count=4)
        archetype = PERSON_ARCHETYPES["bandit"]
        points = []
        for index, figure in enumerate(figures):
            assert figure.character is not None
            with self.subTest(index=index):
                self.assertEqual(
                    weapon_skill_points(figure.character),
                    weapon_skill_points(as_the_generator_builds(archetype, index)),
                )
            points.append(weapon_skill_points(figure.character))
        # Not all alike, or the count above would prove nothing.
        self.assertGreater(len(set(points)), 1)

    def test_a_name_a_standing_figure_has_is_passed_over(self):
        self.add(count=1)
        _event, _encounter, (second,) = self.add(count=1)
        self.assertEqual(second.display_name, f"{ONE_OF_THEM} (2)")

    def test_no_one_the_site_can_build_makes_nothing(self):
        kinds_before = self.kinds()
        for written in ("", "guard dog", "scarred " * 20 + "bandit"):
            with self.subTest(written=written), self.assertRaises(ExpeditionRefusal):
                self.add(calling=written)
        self.assert_nothing_made(kinds_before)

    def test_the_count_is_held_to_its_range(self):
        kinds_before = self.kinds()
        for count in (0, -1, MAX_ADDED_AT_ONCE + 1):
            with (
                self.subTest(count=count),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                self.add(count=count)
            self.assertEqual(
                str(refused.exception),
                words().refusals.count_out_of_range.format(maximum=MAX_ADDED_AT_ONCE),
            )
        self.assert_nothing_made(kinds_before)

    def test_an_ended_expedition_takes_no_one(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        kinds_before = self.kinds()
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.add()
        self.assertEqual(str(refused.exception), words().refusals.ended)
        self.assert_nothing_made(kinds_before)


class PeopleByHandPageTest(PanelTestCase):
    def test_the_box_suggests_what_the_site_builds_then_every_calling(self):
        content = self.content()
        suggested = re.findall(
            r'<option value="([^"]*)"></option>',
            found(r'<datalist id="expedition-person-callings">.*?</datalist>', content),
        )
        self.assertEqual(suggested, [*ARCHETYPES, *sorted(PERSON_ARCHETYPES)])
        box = found(r'<input type="text" name="person"[^>]*>', content)
        self.assertIn('list="expedition-person-callings"', box)
        self.assertIn(f'maxlength="{FOE_NAME_MAX_LENGTH}"', box)
        self.assertIn(f'action="{self.url("people_add")}"', content)

    def test_adding_answers_with_the_panels_and_each_person_s_card(self):
        response = self.post_json(
            self.url("people_add"), {"person": "city guards", "count": "2"}
        )
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(tuple(answer["panels"]), ENCOUNTER_CHANGE_PANELS)
        line = self.expedition.events.filter(kind=KIND_PEOPLE_ADDED).get()
        self.assertEqual(answer["said"], line.message)
        monsters = answer["panels"][PANEL_MONSTERS]
        people = ExpeditionFigure.objects.filter(expedition=self.expedition)
        self.assertEqual(people.count(), 2)
        self.assertEqual(monsters.count("expedition-person"), 2)
        for figure in people:
            with self.subTest(figure=figure.display_name):
                self.assertIn(
                    embedded_sheet_address(figure.character_id), unescape(monsters)
                )
        # The box is drawn empty for the next, and no answer sends the
        # suggestions again.
        self.assertNotIn("city guards", answer["panels"][PANEL_ENCOUNTERS])
        for panel in answer["panels"].values():
            self.assertNotIn("<datalist", panel)
        self.assertIn(PANEL_LOG, answer["panels"])

    def test_a_refusal_is_said_in_the_configured_words_and_makes_no_one(self):
        before = Character.objects.count()
        for body, refusal in (
            ({"person": "guard dog", "count": 1}, None),
            ({"count": 1}, words().refusals.person_required),
            ({"person": ["guard"], "count": 1}, words().refusals.person_required),
            (
                {"person": "guard", "count": "many"},
                words().refusals.count_out_of_range.format(maximum=MAX_ADDED_AT_ONCE),
            ),
        ):
            with self.subTest(body=body):
                response = self.post_json(self.url("people_add"), body)
                self.assertEqual(response.status_code, 400)
                if refusal is not None:
                    self.assertEqual(response.json()["error"], refusal)
        self.assertEqual(Character.objects.count(), before)
        self.assertEqual(self.expedition.figures.count(), 0)

    def test_a_player_adds_no_one(self):
        before = Character.objects.count()
        self.switch_to(self.player)
        response = self.post_json(
            self.url("people_add"), {"person": "guard", "count": 1}
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Character.objects.count(), before)

    def test_an_ended_expedition_offers_no_box(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        content = self.content()
        self.assertNotIn(self.url("people_add"), content)
        self.assertNotIn("expedition-person-callings", content)
