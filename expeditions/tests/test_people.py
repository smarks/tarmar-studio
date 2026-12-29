"""A band of people on the dashboard: split by the group tables, each head
a figure (tarmar-studio #427).

The group tables here are this file's own, written under a real encounter
row's name so the encounter tables can roll it; no canon's rows are read.
"""

import tempfile
from datetime import timedelta
from html import unescape
from pathlib import Path
from unittest import mock

from django.db import IntegrityError, connection, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from battle.generation import generate_character
from battle.models import Battle, BattleCombatant
from bestiary.generation import varied_fields
from characters import services as character_services
from characters.constants import CHARACTER_ATTRIBUTE_FIELDS
from characters.embedding import embedded_sheet_address
from characters.models import Character
from characters.tests.test_locking import record_locked_fetches
from characters.weapon_skill import weapon_skill_name
from common.rolling import Roller, pinned_dice, roll_payload
from common.test_helpers import main_of, make_beast
from encounters.generation import TERRAINS, generate_encounter
from expeditions import encounters, groups, services
from expeditions.cards import (
    encounter_title_name,
    figure_card_name,
    member_card_name,
)
from expeditions.combat import note_sheet_changed
from expeditions.encounters import (
    PAYLOAD_CHARACTER_RETIRED,
    PAYLOAD_CHARACTERS_RETIRED,
    PAYLOAD_ENCOUNTER,
    PAYLOAD_ROLLS,
    encounter_groups,
)
from expeditions.figures import stats_of
from expeditions.groups import GROUPS_PAGE_SLUG, compose_group
from expeditions.models import (
    KIND_FIGURE_POOLS,
    KIND_FIGURE_REMOVED,
    Encounter,
    ExpeditionFigure,
    Pairing,
)
from expeditions.panels import drawn
from expeditions.seating import figure_ref, member_ref
from expeditions.services import TAKEN_AT, TAKEN_CHARACTER
from expeditions.views import CARD_CHANGE_PANELS, PANEL_COMBAT
from expeditions.wording import words
from parties.models import PartyMembership, seat_character

from .helpers import ExpeditionTestCase, pair
from .test_encounter_views import found
from .test_encounters import seed_for

#: The encounter row the page below splits, and one it does not.
SPLIT_ROW = "Bandit band"
PAGE = f"""# Encounter Groups

## {SPLIT_ROW}

| d4  | Band: strength | Led by    | Leader fights as | Each other head rolls on |
| --- | -------------- | --------- | ---------------- | ------------------------ |
| 1−2 | Ragged         | Loudmouth | thug             | Band: ragged             |
| 3−4 | Drilled        | Drillmaster | sergeant       | Band: drilled            |

| d4  | Band: ragged | Fights as |
| --- | ------------ | --------- |
| 1−2 | Footpad      | thug      |
| 3   | Slinger      | archer    |
| 4   | Cur          | Test Wolf |

| d4  | Band: drilled | Fights as |
| --- | ------------- | --------- |
| 1−2 | Pikeman       | soldier   |
| 3   | Bowman        | archer    |
| 4   | War dog       | Test Wolf |
"""


def weapon_skill_points(character: Character) -> int | None:
    """The points a generated fighter holds in the skill of the weapon they
    were dealt; None for one dealt no weapon."""
    weapons = [item["item_id"] for item in character.equipment or []]
    if not weapons:
        return None
    return (character.skills or {}).get(weapon_skill_name(weapons[0]))


def as_the_generator_builds(archetype: str, index: int) -> Character:
    """The ``index``-th fighter of an archetype as the battle app's generator
    builds one, unsaved: what the dashboard's people are held to."""
    return generate_character(None, "x", index, archetypes=(archetype,)).character


def the_split_row(rolled):
    return rolled.entry.name == SPLIT_ROW and (rolled.count or 0) >= 5


class PeopleTestCase(ExpeditionTestCase):
    """The page above as the loaded canon's, the wolf it names, and a band
    rolled from it with the dice pinned."""

    def setUp(self):
        super().setUp()
        self.wolf_beast = make_beast()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        (Path(folder.name) / f"{GROUPS_PAGE_SLUG}.md").write_text(
            PAGE, encoding="utf-8"
        )
        patched = mock.patch.object(groups, "GM_TOOLS_DIR", Path(folder.name))
        patched.start()
        self.addCleanup(patched.stop)
        self.terrain = TERRAINS[0]
        self.seed = seed_for(self.terrain, the_split_row)
        self.characters_before = Character.objects.count()

    def roll(self):
        """Roll the band, and what the tables say of the same dice."""
        with pinned_dice(self.seed):
            event = encounters.roll_encounter(
                self.expedition.pk, self.game_master, self.terrain
            )
        roller = Roller(seed=self.seed)
        rolled = generate_encounter(self.terrain, roller=roller)
        expected = compose_group(SPLIT_ROW, rolled.count or 1, roller)
        assert expected is not None
        encounter = Encounter.objects.get(pk=event.payload[PAYLOAD_ENCOUNTER])
        return event, encounter, rolled, expected

    def people(self, encounter):
        return [figure for figure in encounter.figures.all() if not figure.is_monster]


class RolledBandTest(PeopleTestCase):
    def test_the_band_is_the_one_the_tables_make_of_the_same_dice(self):
        event, encounter, rolled, expected = self.roll()
        figures = list(encounter.figures.all())

        self.assertEqual(len(figures), rolled.count)
        self.assertEqual(encounter.strength, expected.strength)
        self.assertTrue(encounter.stood_figures)
        self.assertEqual(encounter.count, rolled.count)
        # Every die of it is kept: the tables', then the band's.
        self.assertEqual(
            event.payload[PAYLOAD_ROLLS][: len(rolled.rolls) + len(expected.rolls)],
            roll_payload([*rolled.rolls, *expected.rolls]),
        )
        # One line for each table, one for how many, one for the strength
        # and one for each other head.
        self.assertEqual(len(encounter.chain), len(rolled.rolls) + len(expected.rolls))
        self.assertEqual(event.lines, encounter.chain)
        for figure, member in zip(figures, expected.members, strict=True):
            with self.subTest(role=member.role):
                self.assertTrue(figure.display_name.startswith(member.role))
                self.assertEqual(
                    figure.is_monster, member.fights_as.beast_slug is not None
                )

    def test_its_people_s_own_dice_are_kept_after_the_tables(self):
        """Every die of the encounter is in its event: after the tables' and
        the band's, the dice each person's attributes were rolled with."""
        event, encounter, rolled, expected = self.roll()
        people = self.people(encounter)
        self.assertTrue(people)
        after_the_band = event.payload[PAYLOAD_ROLLS][
            len(rolled.rolls) + len(expected.rolls) :
        ]
        self.assertGreaterEqual(
            len(after_the_band), len(people) * len(CHARACTER_ATTRIBUTE_FIELDS)
        )

    def test_its_people_are_the_game_master_s_who_rolled_not_who_started_it(self):
        """Two Game Masters may run one table: a person generated belongs to
        the one who rolled, whose list of characters they then appear in."""
        other_game_master = self.create_dm(username="second-gm")
        with pinned_dice(self.seed):
            event = encounters.roll_encounter(
                self.expedition.pk, other_game_master, self.terrain
            )
        encounter = Encounter.objects.get(pk=event.payload[PAYLOAD_ENCOUNTER])
        people = self.people(encounter)
        self.assertTrue(people)
        self.assertEqual(self.expedition.created_by, self.game_master)
        for figure in people:
            assert figure.character is not None
            self.assertEqual(figure.character.user, other_game_master)

    def test_heads_of_one_archetype_are_each_trained_as_the_next_of_their_kind(self):
        """The board's generator varies the weapon skill by which of their
        archetype a fighter is; the dashboard counts per archetype, so two
        of a kind in one band are not twins."""
        _event, encounter, _rolled, expected = self.roll()
        seen: dict[str, int] = {}
        compared = 0
        for figure, member in zip(
            encounter.figures.all(), expected.members, strict=True
        ):
            archetype = member.fights_as.archetype
            if archetype is None:
                continue
            index = seen.get(archetype, 0)
            seen[archetype] = index + 1
            character = figure.character
            assert character is not None
            with self.subTest(figure=figure.display_name, index=index):
                self.assertEqual(
                    weapon_skill_points(character),
                    weapon_skill_points(as_the_generator_builds(archetype, index)),
                )
            compared += 1
        self.assertGreaterEqual(max(seen.values()), 2)
        self.assertGreaterEqual(compared, 2)

    def test_each_head_has_a_name_of_its_own_by_its_role(self):
        _event, encounter, _rolled, expected = self.roll()
        names = [figure.display_name for figure in encounter.figures.all()]
        self.assertEqual(len(set(names)), len(names))
        roles = [member.role for member in expected.members]
        for role in set(roles):
            numbered = [name for name in names if name.startswith(role)]
            self.assertEqual(len(numbered), roles.count(role))
            self.assertIn(role, numbered)

    def test_a_person_is_a_real_generated_character_of_the_game_master_s(self):
        _event, encounter, _rolled, _expected = self.roll()
        people = self.people(encounter)
        self.assertTrue(people)
        for figure in people:
            character = figure.character
            assert character is not None
            with self.subTest(figure=figure.display_name):
                self.assertIsNone(figure.stats)
                self.assertIsNone(figure.beast)
                self.assertEqual(character.user, self.game_master)
                self.assertFalse(character.is_played)
                self.assertFalse(character.is_public)
                self.assertIsNotNone(character.condition)
                self.assertTrue(character.equipment)
                # Their own name, kept on the figure beside the role.
                self.assertTrue(figure.species)
                self.assertIn(figure.species, character.name)
        self.assertEqual(len({figure.character_id for figure in people}), len(people))

    def test_a_head_that_fights_as_a_beast_is_a_monster_like_any_other(self):
        drawn = []

        def keep(base, draws):
            drawn.append(varied_fields(base, draws))
            return drawn[-1]

        with mock.patch.object(encounters, "varied_fields", side_effect=keep):
            _event, encounter, _rolled, _expected = self.roll()
        monsters = [figure for figure in encounter.figures.all() if figure.is_monster]
        # Each arrives varied, by a draw of its own (#598).
        for figure, numbers in zip(
            sorted(monsters, key=lambda figure: figure.pk), drawn, strict=True
        ):
            self.assertEqual(figure.beast, self.wolf_beast)
            self.assertEqual(figure.stats, {**stats_of(self.wolf_beast), **numbers})
            self.assertIsNone(figure.character)

    def test_a_row_the_page_has_no_section_for_stands_nothing_as_before(self):
        seed = seed_for(
            self.terrain,
            lambda rolled: (
                rolled.entry.beast_slug is None
                and rolled.count is not None
                and rolled.entry.name != SPLIT_ROW
            ),
        )
        with pinned_dice(seed):
            event = encounters.roll_encounter(
                self.expedition.pk, self.game_master, self.terrain
            )
        encounter = Encounter.objects.get(pk=event.payload[PAYLOAD_ENCOUNTER])
        self.assertEqual(encounter.figures.count(), 0)
        self.assertFalse(encounter.stood_figures)
        self.assertEqual(encounter.strength, "")
        self.assertEqual(Character.objects.count(), self.characters_before)

    def test_a_refused_roll_leaves_no_character_behind(self):
        with (
            mock.patch.object(
                encounters, "record_event", side_effect=RuntimeError("after the band")
            ),
            self.assertRaises(RuntimeError),
            pinned_dice(self.seed),
        ):
            encounters.roll_encounter(
                self.expedition.pk, self.game_master, self.terrain
            )
        self.assertEqual(ExpeditionFigure.objects.count(), 0)
        self.assertEqual(Character.objects.count(), self.characters_before)

    def test_a_figure_is_never_both_a_person_and_a_beast(self):
        _event, encounter, _rolled, _expected = self.roll()
        person = self.people(encounter)[0]
        with self.assertRaises(IntegrityError), transaction.atomic():
            ExpeditionFigure.objects.filter(pk=person.pk).update(beast=self.wolf_beast)


class PersonFigureTest(PeopleTestCase):
    def setUp(self):
        super().setUp()
        _event, self.encounter, _rolled, _expected = self.roll()
        self.person = self.people(self.encounter)[0]
        self.login_as(self.game_master)

    def character(self) -> Character:
        return Character.objects.get(pk=self.person.character_id)

    def card(self):
        (group,) = encounter_groups(self.expedition)
        return next(card for card in group.cards if card.figure.pk == self.person.pk)

    def page(self) -> str:
        return main_of(self.client.get(self.url("dashboard")).content.decode())

    def test_their_card_reads_their_character_s_own_record(self):
        card = self.card()
        assert card.person is not None and card.person.condition is not None
        self.assertTrue(card.person.shown)
        self.assertEqual(card.attributes, [])
        condition = self.character().condition
        assert condition is not None
        self.assertEqual(card.person.condition.fatigue, condition.fatigue)
        content = self.page()
        self.assertIn(f"{condition.fatigue}/{condition.fatigue_maximum}", content)
        self.assertIn(self.encounter.strength, content)

    def test_their_name_opens_their_sheet_in_the_edit_panel(self):
        """As a member's name does (#576)."""
        name = found(
            rf'<a [^>]*data-focus-key="figure-sheet-{self.person.pk}"[^>]*>',
            unescape(self.page()),
        )
        character_id = self.person.character_id
        said = words().edit_panel
        for written in (
            f'href="{reverse("characters:edit", args=[character_id])}"',
            f'data-expedition-edit-panel="{embedded_sheet_address(character_id)}"',
            f'data-expedition-edit-panel-name="{self.person.display_name}"',
            f'aria-label="{said.open_editor.format(name=self.person.display_name)}"',
            f'data-edit-cue="{said.name_cue}"',
        ):
            with self.subTest(written=written):
                self.assertIn(written, name)

    def test_their_card_names_their_character_and_where_it_is_drawn_again_from(self):
        """What the edit panel and the page's script read off the card."""
        card = found(
            rf'<li [^>]*data-expedition-card="figure-{self.person.pk}"[^>]*>',
            self.page(),
        )
        self.assertIn(f'data-character-id="{self.person.character_id}"', card)
        self.assertIn(
            "data-expedition-repaint="
            f'"{self.url("figure_sheet_changed", self.person.pk)}"',
            card,
        )

    def sheet_changed(self, figure_id: int, **where):
        """Say a figure's sheet was saved in the edit panel."""
        return self.client.post(self.url("figure_sheet_changed", figure_id, **where))

    def test_a_save_of_their_sheet_draws_their_card_and_the_combat_panel(self):
        condition = self.character().condition
        assert condition is not None
        character_services.set_current_pools(
            self.person.character_id, fatigue=condition.fatigue - 1, is_game_master=True
        )
        kinds = self.kinds()
        response = self.sheet_changed(self.person.pk)
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(
            list(answer["cards"]),
            [
                figure_card_name(self.person.pk),
                encounter_title_name(self.encounter.pk),
            ],
        )
        self.assertIn(
            f"{condition.fatigue - 1}/{condition.fatigue_maximum}",
            answer["cards"][figure_card_name(self.person.pk)],
        )
        self.assertEqual(list(answer["panels"]), list(drawn(PANEL_COMBAT)))
        # No log line is written, and none is said.
        self.assertNotIn("said", answer)
        self.assertEqual(self.kinds(), kinds)

    def test_a_death_recorded_on_their_sheet_is_counted_in_the_heading(self):
        """Only their card is drawn again for a sheet saved, and the heading
        that counts the dead is not on it (#591)."""
        Character.objects.filter(pk=self.person.character_id).update(is_alive=False)
        answer = self.sheet_changed(self.person.pk).json()
        heading = answer["cards"][encounter_title_name(self.encounter.pk)]
        (group,) = encounter_groups(self.expedition)
        self.assertEqual(group.dead, 1)
        said = words().monsters_panel
        self.assertIn(
            escape(
                said.encounter_title_dead.format(
                    title=said.encounter_title.format(
                        entry=self.encounter.entry_name, count=group.listed
                    ),
                    dead=1,
                )
            ),
            heading,
        )

    def test_a_save_of_their_sheet_marks_the_dice_held_with_them(self):
        with mock.patch("expeditions.views.note_sheet_changed") as noted:
            self.sheet_changed(self.person.pk)
        noted.assert_called_once_with(self.expedition, self.person.character_id)
        (wolf,) = self.stand()
        ours, theirs = figure_ref(self.person.pk), figure_ref(wolf.pk)
        held = [
            pair(self.expedition.pk, ours, theirs),
            pair(self.expedition.pk, theirs, ours),
        ]
        no_dice = pair(self.expedition.pk, member_ref(self.kael.pk), theirs)
        Pairing.objects.filter(pk__in=[one.pk for one in held]).update(stated=[1])
        assert self.person.character_id is not None
        self.assertEqual(
            note_sheet_changed(self.expedition, self.person.character_id), len(held)
        )
        for pairing in (*held, no_dice):
            pairing.refresh_from_db()
            with self.subTest(pairing=pairing.pk):
                self.assertEqual(pairing.sheet_changed_while_held, pairing in held)

    def test_a_player_may_not_say_their_sheet_was_saved(self):
        self.switch_to(self.player)
        self.assertEqual(self.sheet_changed(self.person.pk).status_code, 403)

    def test_a_monster_has_no_sheet_to_be_saved(self):
        monster = next(f for f in self.encounter.figures.all() if f.is_monster)
        for figure_id in (monster.pk, 999_999):
            with self.subTest(figure=figure_id):
                self.assertEqual(self.sheet_changed(figure_id).status_code, 404)

    def test_their_pools_are_set_on_their_own_record(self):
        condition = self.character().condition
        assert condition is not None
        target = condition.fatigue_maximum - 4
        response = self.post_json(
            self.url("figure_pools", self.person.pk), {"fatigue": target}
        )
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(self.character().fatigue_damage, 4)
        event = self.expedition.events.filter(kind=KIND_FIGURE_POOLS).last()
        assert event is not None
        self.assertTrue(event.undoable)
        self.assertEqual(answer["said"], event.message)
        self.assertEqual(set(answer["panels"]), set(CARD_CHANGE_PANELS))
        card = answer["cards"][figure_card_name(self.person.pk)]
        self.assertIn(f"{target}/{condition.fatigue_maximum}", card)
        self.assertIn("expedition-person", card)
        # The character's own history holds the change, as a member's does.
        self.assertTrue(self.character().history)
        # Above its maximum is the character service's own refusal.
        over = self.post_json(
            self.url("figure_pools", self.person.pk),
            {"fatigue": condition.fatigue_maximum + 1},
        )
        self.assertEqual(over.status_code, 400)

    def test_removed_their_generated_character_goes_with_them(self):
        event = encounters.remove_figure(
            self.expedition.pk, self.game_master, self.person.pk
        )
        self.assertEqual(event.kind, KIND_FIGURE_REMOVED)
        self.assertIs(event.payload[PAYLOAD_CHARACTER_RETIRED], True)
        self.assertFalse(ExpeditionFigure.objects.filter(pk=self.person.pk).exists())
        character = self.character()
        self.assertTrue(character.is_deleted)
        self.assertIsNotNone(character.deleted_at)

    def test_their_character_is_deleted_by_the_sheet_s_own_soft_delete(self):
        """One function sets a character's soft-delete columns
        (``characters.services.soft_delete``), and the dashboard's removal
        goes through it, as the sheet's Delete does."""
        with mock.patch.object(
            character_services, "soft_delete", wraps=character_services.soft_delete
        ) as deleted:
            encounters.remove_figure(
                self.expedition.pk, self.game_master, self.person.pk
            )
        (call,) = deleted.call_args_list
        self.assertEqual(call.args[0].pk, self.person.character_id)
        self.assertTrue(self.character().is_deleted)

    def test_a_character_left_alone_does_not_reach_the_soft_delete(self):
        Character.objects.filter(pk=self.person.character_id).update(is_played=True)
        with mock.patch.object(
            character_services, "soft_delete", wraps=character_services.soft_delete
        ) as deleted:
            encounters.remove_figure(
                self.expedition.pk, self.game_master, self.person.pk
            )
        deleted.assert_not_called()
        self.assertFalse(self.character().is_deleted)

    def test_a_character_somebody_has_taken_up_is_left_alone(self):
        cases = {
            "played": lambda character: Character.objects.filter(
                pk=character.pk
            ).update(is_played=True),
            "in a party": lambda character: PartyMembership.objects.create(
                party=self.party, character=character
            ),
        }
        people = self.people(self.encounter)
        for (case, take_up), figure in zip(cases.items(), people, strict=False):
            assert figure.character is not None
            take_up(figure.character)
            event = encounters.remove_figure(
                self.expedition.pk, self.game_master, figure.pk
            )
            with self.subTest(case=case):
                self.assertIs(event.payload[PAYLOAD_CHARACTER_RETIRED], False)
                self.assertFalse(
                    Character.objects.get(pk=figure.character_id).is_deleted
                )
        self.assertGreaterEqual(len(people), 2)

    def test_a_monster_removed_says_nothing_of_a_character(self):
        monster = next(f for f in self.encounter.figures.all() if f.is_monster)
        event = encounters.remove_figure(
            self.expedition.pk, self.game_master, monster.pk
        )
        self.assertNotIn(PAYLOAD_CHARACTER_RETIRED, event.payload)

    def test_a_character_seated_in_a_battle_is_left_alone(self):
        battle = Battle.objects.create(name="A fight elsewhere", seed=1)
        BattleCombatant.objects.create(battle=battle, character=self.character())
        event = encounters.remove_figure(
            self.expedition.pk, self.game_master, self.person.pk
        )
        self.assertIs(event.payload[PAYLOAD_CHARACTER_RETIRED], False)
        self.assertFalse(self.character().is_deleted)

    def other_dashboard_s_figure(self) -> ExpeditionFigure:
        """The same character standing as a figure on another expedition."""
        other = services.create_expedition(self.game_master, "Elsewhere", self.party)
        encounter = Encounter.objects.create(
            expedition=other, entry_name="Met again", stood_figures=True
        )
        return ExpeditionFigure.objects.create(
            expedition=other,
            encounter=encounter,
            character=self.character(),
            species=self.person.species,
            display_name="Met again",
        )

    def test_a_character_standing_on_another_dashboard_is_left_alone(self):
        self.other_dashboard_s_figure()
        event = encounters.remove_figure(
            self.expedition.pk, self.game_master, self.person.pk
        )
        self.assertIs(event.payload[PAYLOAD_CHARACTER_RETIRED], False)
        self.assertFalse(self.character().is_deleted)

    def test_a_figure_of_an_encounter_cleared_elsewhere_holds_nobody(self):
        """Only a figure still standing counts as the character being in
        use: a cleared encounter keeps its figures' rows as a record."""
        elsewhere = self.other_dashboard_s_figure()
        Encounter.objects.filter(pk=elsewhere.encounter_id).update(
            cleared_at=timezone.now()
        )
        event = encounters.remove_figure(
            self.expedition.pk, self.game_master, self.person.pk
        )
        self.assertIs(event.payload[PAYLOAD_CHARACTER_RETIRED], True)
        self.assertTrue(self.character().is_deleted)

    def test_clearing_the_encounter_retires_its_people_as_removing_them_does(self):
        people = self.people(self.encounter)
        self.assertGreaterEqual(len(people), 2)
        played, *untouched = people
        Character.objects.filter(pk=played.character_id).update(is_played=True)

        event = encounters.clear_encounter(
            self.expedition.pk, self.game_master, self.encounter.pk
        )

        retired = [figure.character_id for figure in untouched]
        self.assertEqual(
            sorted(event.payload[PAYLOAD_CHARACTERS_RETIRED]), sorted(retired)
        )
        self.assertEqual(
            set(
                Character.objects.filter(
                    pk__in=[figure.character_id for figure in people], is_deleted=True
                ).values_list("pk", flat=True)
            ),
            set(retired),
        )
        # The one somebody took up stays, and so does every figure's row.
        self.assertFalse(Character.objects.get(pk=played.character_id).is_deleted)
        self.assertEqual(
            self.encounter.figures.count(),
            len(people) + sum(f.is_monster for f in self.encounter.figures.all()),
        )

    def test_clearing_an_encounter_of_monsters_retires_nobody(self):
        (wolf,) = self.stand()
        event = encounters.clear_encounter(
            self.expedition.pk, self.game_master, wolf.encounter_id
        )
        self.assertEqual(event.payload[PAYLOAD_CHARACTERS_RETIRED], [])
        self.assertFalse(self.character().is_deleted)

    def test_the_question_before_clearing_says_what_happens_to_its_people(self):
        (wolf,) = self.stand()
        page = self.page()
        said = words().monsters_panel
        self.assertIn(
            escape(said.clear_confirm_people.format(entry=self.encounter.entry_name)),
            page,
        )
        self.assertIn(escape(said.clear_confirm.format(entry=wolf.species)), page)
        self.assertIn(
            escape(said.remove_person_confirm.format(name=self.person.display_name)),
            page,
        )

    def test_deleting_the_expedition_retires_its_people_and_restoring_brings_them_back(
        self,
    ):
        people = self.people(self.encounter)
        played, *untouched = people
        Character.objects.filter(pk=played.character_id).update(is_played=True)
        retired = sorted(figure.character_id for figure in untouched)

        services.delete_expedition(self.expedition.pk, self.game_master)

        self.expedition.refresh_from_db()
        self.assertEqual(self.taken_by_the_delete(), retired)
        # Each with the moment its own record says it was deleted.
        for entry in self.expedition.characters_deleted_with_it:
            deleted_at = Character.objects.get(pk=entry[TAKEN_CHARACTER]).deleted_at
            assert deleted_at is not None
            self.assertEqual(entry[TAKEN_AT], deleted_at.isoformat())
        for figure in untouched:
            character = Character.objects.get(pk=figure.character_id)
            self.assertTrue(character.is_deleted)
            self.assertIsNotNone(character.deleted_at)
        self.assertFalse(Character.objects.get(pk=played.character_id).is_deleted)

        services.restore_expedition(self.expedition.pk, self.game_master)

        self.expedition.refresh_from_db()
        self.assertIsNone(self.expedition.characters_deleted_with_it)
        for figure in people:
            character = Character.objects.get(pk=figure.character_id)
            self.assertFalse(character.is_deleted)
            self.assertIsNone(character.deleted_at)
        # Their cards are whole again.
        self.assertTrue(
            all(
                card.person is not None and card.person.shown
                for card in self.cards_of_people()
            )
        )

    def test_a_restore_brings_back_only_what_its_own_delete_took(self):
        """A character deleted before the expedition was, on its sheet or by
        a figure's removal, was not this delete's to take or to give back."""
        mine, *_others = self.people(self.encounter)
        Character.objects.filter(pk=mine.character_id).update(
            is_deleted=True, deleted_at=timezone.now()
        )
        services.delete_expedition(self.expedition.pk, self.game_master)
        self.expedition.refresh_from_db()
        self.assertNotIn(mine.character_id, self.taken_by_the_delete())
        services.restore_expedition(self.expedition.pk, self.game_master)
        self.assertTrue(Character.objects.get(pk=mine.character_id).is_deleted)

    def test_a_character_restored_and_deleted_again_by_hand_stays_deleted(self):
        """The delete took her; her sheet's own Restore brought her back and
        its own Delete took her again. That second delete was somebody's own
        hand, and restoring the expedition does not undo it: only a
        character still deleted at the very moment the expedition's delete
        wrote is its to give back."""
        hers, *others = self.people(self.encounter)
        services.delete_expedition(self.expedition.pk, self.game_master)
        self.expedition.refresh_from_db()
        self.assertIn(hers.character_id, self.taken_by_the_delete())
        character = Character.objects.get(pk=hers.character_id)
        taken_at = character.deleted_at
        assert taken_at is not None
        character_services.restore_deleted(character)
        # Deleted again a little later, at a moment named here: two clock
        # readings in one test may be the same reading.
        Character.objects.filter(pk=character.pk).update(
            is_deleted=True, deleted_at=taken_at + timedelta(seconds=5)
        )

        services.restore_expedition(self.expedition.pk, self.game_master)

        self.assertTrue(Character.objects.get(pk=hers.character_id).is_deleted)
        # The others, untouched since, are back.
        self.assertTrue(others)
        for figure in others:
            self.assertFalse(Character.objects.get(pk=figure.character_id).is_deleted)

    def test_one_restored_by_hand_meanwhile_is_left_as_she_is(self):
        hers, *_others = self.people(self.encounter)
        services.delete_expedition(self.expedition.pk, self.game_master)
        character_services.restore_deleted(Character.objects.get(pk=hers.character_id))
        services.restore_expedition(self.expedition.pk, self.game_master)
        character = Character.objects.get(pk=hers.character_id)
        self.assertFalse(character.is_deleted)
        self.assertIsNone(character.deleted_at)

    def test_the_question_before_deleting_says_what_goes_with_it(self):
        said = words().dashboard
        self.assertIn(
            f'data-confirm="{escape(said.delete_confirm_people)}"', self.page()
        )
        for figure in self.people(self.encounter):
            encounters.remove_figure(self.expedition.pk, self.game_master, figure.pk)
        # Monsters only: nothing of anybody's goes with it.
        self.assertIn(f'data-confirm="{escape(said.delete_confirm)}"', self.page())

    def retiring_reads_under_a_lock(self, retire) -> None:
        """Hold a path that retires a character to reading it under a row
        lock inside its own transaction: the party add locks the same row
        (``parties.models.seat_character``), and the two serialise only if
        both do."""
        outer_depth = len(connection.savepoint_ids)
        with record_locked_fetches() as locked_fetches:
            retire()
        depths = [depth for model, depth in locked_fetches if model is Character]
        self.assertTrue(depths, "the character was not read with select_for_update()")
        for depth in depths:
            self.assertGreater(depth, outer_depth)
        self.assertTrue(self.character().is_deleted)

    def test_removing_a_person_reads_their_character_under_a_lock(self):
        self.retiring_reads_under_a_lock(
            lambda: encounters.remove_figure(
                self.expedition.pk, self.game_master, self.person.pk
            )
        )

    def test_clearing_an_encounter_reads_each_character_under_a_lock(self):
        self.retiring_reads_under_a_lock(
            lambda: encounters.clear_encounter(
                self.expedition.pk, self.game_master, self.encounter.pk
            )
        )

    def test_deleting_the_expedition_reads_each_character_under_a_lock(self):
        self.retiring_reads_under_a_lock(
            lambda: services.delete_expedition(self.expedition.pk, self.game_master)
        )

    def test_people_of_a_cleared_encounter_are_not_the_delete_s_to_take(self):
        played, *_others = self.people(self.encounter)
        Character.objects.filter(pk=played.character_id).update(is_played=True)
        encounters.clear_encounter(
            self.expedition.pk, self.game_master, self.encounter.pk
        )
        Character.objects.filter(pk=played.character_id).update(is_played=False)
        services.delete_expedition(self.expedition.pk, self.game_master)
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.characters_deleted_with_it, [])
        self.assertFalse(Character.objects.get(pk=played.character_id).is_deleted)

    def test_ending_the_expedition_leaves_its_people_s_characters(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        self.assertFalse(self.character().is_deleted)

    def taken_by_the_delete(self) -> list[int]:
        """The characters the expedition's delete says it took, in order."""
        self.expedition.refresh_from_db()
        return [
            entry[TAKEN_CHARACTER]
            for entry in self.expedition.characters_deleted_with_it
        ]

    def cards_of_people(self):
        (group,) = encounter_groups(self.expedition)
        return [card for card in group.cards if card.person is not None]

    def test_a_sheet_saved_is_a_404_for_a_figure_that_does_not_stand_here(self):
        other = services.create_expedition(self.game_master, "Elsewhere", self.party)
        self.assertEqual(
            self.sheet_changed(self.person.pk, expedition=other).status_code, 404
        )
        self.assertEqual(self.sheet_changed(self.person.pk).status_code, 200)
        # Cleared, with the character somebody has taken up still there: the
        # figure no longer stands, so it has no card to draw.
        Character.objects.filter(pk=self.person.character_id).update(is_played=True)
        encounters.clear_encounter(
            self.expedition.pk, self.game_master, self.encounter.pk
        )
        self.assertFalse(self.character().is_deleted)
        self.assertEqual(self.sheet_changed(self.person.pk).status_code, 404)

    def test_a_person_deleted_in_the_panel_is_drawn_as_the_dashboard_draws_them(self):
        Character.objects.filter(pk=self.person.character_id).update(is_deleted=True)
        response = self.sheet_changed(self.person.pk)
        self.assertEqual(response.status_code, 200)
        card = response.json()["cards"][figure_card_name(self.person.pk)]
        self.assertIn("expedition-member-gone", card)
        self.assertIn(card.strip(), self.page())

    def test_a_person_whose_character_was_deleted_is_a_name_and_a_remove(self):
        Character.objects.filter(pk=self.person.character_id).update(is_deleted=True)
        card = self.card()
        assert card.person is not None
        self.assertFalse(card.person.shown)
        self.assertIsNone(card.person.condition)
        content = self.page()
        self.assertIn(escape(words().monsters_panel.person_gone), content)
        self.assertNotIn(embedded_sheet_address(self.person.character_id), content)
        self.assertNotIn(self.url("figure_sheet_changed", self.person.pk), content)
        self.assertNotIn(self.url("figure_pools", self.person.pk), content)
        self.assertIn(self.url("figure_remove", self.person.pk), content)
        gone = self.post_json(self.url("figure_pools", self.person.pk), {"fatigue": 1})
        self.assertEqual(gone.status_code, 404)
        event = encounters.remove_figure(
            self.expedition.pk, self.game_master, self.person.pk
        )
        self.assertIs(event.payload[PAYLOAD_CHARACTER_RETIRED], False)

    def test_a_person_whose_character_is_gone_for_good_is_a_name_too(self):
        Character.objects.filter(pk=self.person.character_id).delete()
        self.person.refresh_from_db()
        self.assertIsNone(self.person.character)
        card = self.card()
        assert card.person is not None
        self.assertFalse(card.person.shown)
        self.assertIn(escape(words().monsters_panel.person_gone), self.page())
        gone = self.post_json(self.url("figure_pools", self.person.pk), {"fatigue": 1})
        self.assertEqual(gone.status_code, 404)

    def test_a_person_is_renamed_like_any_figure(self):
        response = self.post_json(
            self.url("figure_rename", self.person.pk), {"name": "Black Tom"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "Black Tom", response.json()["cards"][figure_card_name(self.person.pk)]
        )

    def test_an_ended_expedition_shows_its_people_and_changes_none(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        content = self.page()
        self.assertIn(self.person.display_name, content)
        self.assertNotIn(self.url("figure_pools", self.person.pk), content)
        self.assertNotIn(self.url("figure_remove", self.person.pk), content)


class PersonInThePartyTest(PeopleTestCase):
    """A character can be a person met and a member of the party at once, so
    every answer that draws one card of theirs draws the other and the heading
    that counts the dead (#591)."""

    def setUp(self):
        super().setUp()
        _event, self.encounter, _rolled, _expected = self.roll()
        self.person = self.people(self.encounter)[0]
        assert self.person.character_id is not None
        self.character_id = self.person.character_id
        seat_character(self.expedition.party, self.character_id, by=self.game_master)
        self.login_as(self.game_master)

    def assert_draws_both(self, response, dead: int = 0) -> dict[str, str]:
        """The answer holds their row, their card among the monsters and the
        heading, which counts ``dead`` of them."""
        self.assertEqual(response.status_code, 200, response.content)
        cards = response.json()["cards"]
        title_name = encounter_title_name(self.encounter.pk)
        self.assertEqual(
            set(cards),
            {
                member_card_name(self.character_id),
                figure_card_name(self.person.pk),
                title_name,
            },
        )
        (group,) = encounter_groups(self.expedition)
        said = words().monsters_panel
        title = said.encounter_title.format(
            entry=self.encounter.entry_name, count=group.listed
        )
        if dead:
            title = said.encounter_title_dead.format(title=title, dead=dead)
        heading = cards[title_name].split("</h3>")[0].rsplit(">", 1)[1]
        self.assertEqual(unescape(heading), title)
        return cards

    def member(self, name: str, data=None):
        return self.post_json(self.url(name, self.character_id), data or {})

    def figure(self, name: str, data=None):
        return self.post_json(self.url(name, self.person.pk), data or {})

    def maximum_fatigue(self) -> int:
        condition = Character.objects.get(pk=self.character_id).condition
        assert condition is not None
        return condition.fatigue_maximum

    def test_from_their_row_a_death_and_a_revive(self):
        self.assert_draws_both(
            self.member("member_mark_dead", {"cause": "A fall"}), dead=1
        )
        self.assert_draws_both(self.member("member_revive"))

    def test_from_their_row_their_pools(self):
        maximum = self.maximum_fatigue()
        cards = self.assert_draws_both(
            self.member("member_pools", {"fatigue": maximum - 1})
        )
        self.assertIn(
            f"{maximum - 1}/{maximum}", cards[figure_card_name(self.person.pk)]
        )

    def test_from_their_row_their_sheet_saved(self):
        Character.objects.filter(pk=self.character_id).update(is_alive=False)
        self.assert_draws_both(self.member("member_sheet_changed"), dead=1)

    def test_from_their_figure_their_sheet_saved(self):
        Character.objects.filter(pk=self.character_id).update(is_alive=False)
        self.assert_draws_both(self.figure("figure_sheet_changed"), dead=1)

    def test_from_their_figure_their_pools(self):
        maximum = self.maximum_fatigue()
        cards = self.assert_draws_both(
            self.figure("figure_pools", {"fatigue": maximum - 1})
        )
        self.assertIn(
            f"{maximum - 1}/{maximum}", cards[member_card_name(self.character_id)]
        )

    def test_from_their_figure_a_new_name(self):
        self.assert_draws_both(self.figure("figure_rename", {"name": "Black Tom"}))

    def test_from_their_figure_the_tables_rolled(self):
        with pinned_dice(5):
            response = self.figure("figure_tables_roll")
        self.assert_draws_both(response)


class DeletedDeadTest(PeopleTestCase):
    """A death outlasts the sheet: the list still names them, so the heading
    still counts them (#591)."""

    def setUp(self):
        super().setUp()
        _event, self.encounter, _rolled, _expected = self.roll()
        self.person = self.people(self.encounter)[0]
        self.login_as(self.game_master)

    def card(self):
        (group,) = encounter_groups(self.expedition)
        return next(card for card in group.cards if card.figure.pk == self.person.pk)

    def dead(self) -> int:
        (group,) = encounter_groups(self.expedition)
        return group.dead

    def drawn(self) -> str:
        response = self.post_json(self.url("figure_sheet_changed", self.person.pk), {})
        return response.json()["cards"][figure_card_name(self.person.pk)]

    def mark(self, **fields):
        Character.objects.filter(pk=self.person.character_id).update(**fields)

    def test_dead_and_deleted_is_still_counted_and_said(self):
        self.mark(is_alive=False, is_deleted=True)
        self.assertEqual(self.dead(), 1)
        card = self.drawn()
        self.assertIn(words().combat_panel.dead, card)
        self.assertIn(escape(words().monsters_panel.person_gone), card)
        # Nothing is offered that a deleted character would refuse.
        self.assertNotIn("/combat/revive/", card)
        self.assertNotIn("/combat/mark-dead/", card)

    def test_deleted_alive_is_not_counted(self):
        self.mark(is_deleted=True)
        self.assertEqual(self.dead(), 0)
        self.assertIsNone(self.card().fall)

    def test_dead_and_unfinished_is_counted_and_said_and_can_be_revived(self):
        self.mark(is_alive=False, strength=None)
        character = Character.objects.get(pk=self.person.character_id)
        self.assertFalse(character.is_complete)
        self.assertEqual(self.dead(), 1)
        card = self.drawn()
        self.assertIn(words().combat_panel.dead, card)
        self.assertIn("/combat/revive/", card)
        response = self.post_json(
            self.url("fighter_revive"), {"fighter": figure_ref(self.person.pk)}
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.dead(), 0)
