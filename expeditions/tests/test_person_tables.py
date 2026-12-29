"""The canon's tables for a person met, rolled for a person on the dashboard
(tarmar-studio #427).

The page these tests roll is this file's own, set down where the loaded
canon's would be. One class rolls whichever canon is loaded and asserts by
shape alone: no row of any canon is written here.
"""

import tempfile
from pathlib import Path
from unittest import mock

from django.utils.html import escape

from characters.models import Character
from common.rolling import pinned_dice, roll_payload
from expeditions import encounters, person_tables, services
from expeditions.cards import encounter_title_name, figure_card_name
from expeditions.encounters import PAYLOAD_FIGURE, PAYLOAD_FIGURES, PAYLOAD_ROLLS
from expeditions.models import (
    KIND_PEOPLE_ADDED,
    KIND_PERSON_TABLES_ROLLED,
    KIND_STARTED,
    ExpeditionFigure,
)
from expeditions.person_tables import (
    CELLS,
    DIE,
    FACE,
    PAGE_TITLE,
    ROLLS,
    TABLE,
    page_title,
    person_tables_page,
    roll_person_tables,
    rolled_page,
)
from expeditions.services import PAYLOAD_AFTER, PAYLOAD_BEFORE, ExpeditionRefusal
from expeditions.views import CARD_CHANGE_PANELS
from expeditions.wording import words
from reference.paths import PathOutsideRoot
from ruins import table_rolls
from ruins.table_rolls import NPC_TABLES_SLUG, load_table_page, roll_table_page

from .helpers import ExpeditionTestCase

TITLE = "Who They Are"
PAGE = f"""# {TITLE}

Two tables of this test's own.

## Bearing

| d4  | Carries themself | And yet            |
| --- | ---------------- | ------------------ |
| 1   | Like a soldier   | Flinches at steel  |
| 2   | Like a clerk     | Counts every coin  |
| 3   | Like a <lord>    | Owns nothing       |
| 4   | Like a thief     | Returns what's lost |

## Trade

| d6  | Works as |
| --- | -------- |
| 1−2 | A carter |
| 3−4 | A cooper |
| 5−6 | A cook   |
"""
#: How many columns one roll of the page reads: two of the first table and
#: one of the second.
COLUMNS = 3


class PersonTablesTestCase(ExpeditionTestCase):
    """This file's page as the loaded canon's, and one person standing."""

    page_text: str | None = PAGE

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        if self.page_text is not None:
            (Path(folder.name) / f"{NPC_TABLES_SLUG}.md").write_text(
                self.page_text, encoding="utf-8"
            )
        patched = mock.patch.object(table_rolls, "GM_TOOLS_DIR", Path(folder.name))
        patched.start()
        self.addCleanup(patched.stop)
        self.person = self.a_person()

    def a_person(self) -> ExpeditionFigure:
        event = encounters.add_people(
            self.expedition.pk, self.game_master, calling="guard", count=1
        )
        return ExpeditionFigure.objects.get(pk=event.payload[PAYLOAD_FIGURES][0])

    def roll(self, seed: int = 5, figure: ExpeditionFigure | None = None):
        with pinned_dice(seed):
            return roll_person_tables(
                self.expedition.pk, self.game_master, (figure or self.person).pk
            )

    def kept(self) -> dict | None:
        self.person.refresh_from_db()
        return self.person.person_tables


class ThePageTest(PersonTablesTestCase):
    def test_its_title_is_the_page_s_own(self):
        page = person_tables_page()
        assert page is not None
        self.assertEqual(page.title, TITLE)
        self.assertEqual(page_title(), TITLE)
        self.assertEqual(len(page.tables), 2)


class NoPageTest(PersonTablesTestCase):
    page_text = None

    def test_a_canon_without_the_page_has_no_roll_to_offer(self):
        self.assertIsNone(person_tables_page())
        self.assertEqual(page_title(), "")

    def test_a_roll_asked_for_anyway_is_refused_and_writes_nothing(self):
        kinds_before = self.kinds()
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.roll()
        self.assertEqual(str(refused.exception), words().refusals.no_person_tables)
        self.assertIsNone(self.kept())
        self.assertEqual(self.kinds(), kinds_before)

    def test_their_card_offers_no_roll(self):
        self.login_as(self.game_master)
        content = self.client.get(self.url("dashboard")).content.decode()
        self.assertIn(f'data-figure-id="{self.person.pk}"', content)
        self.assertNotIn(self.url("figure_tables_roll", self.person.pk), content)


class PageLinkedOutOfTheCanonTest(PersonTablesTestCase):
    """The page's file is a link to one outside the canon's GM-tools folder."""

    page_text = None

    def setUp(self):
        super().setUp()
        elsewhere = tempfile.TemporaryDirectory()
        self.addCleanup(elsewhere.cleanup)
        outside = Path(elsewhere.name) / "anywhere.md"
        outside.write_text(PAGE, encoding="utf-8")
        (table_rolls.GM_TOOLS_DIR / f"{NPC_TABLES_SLUG}.md").symlink_to(outside)

    def test_the_link_is_not_followed_and_there_is_no_roll_to_offer(self):
        """The table roller refuses such a page, and so does the dashboard:
        it offers nothing, and raises nothing at whoever opens the page."""
        with self.assertRaises(PathOutsideRoot):
            load_table_page(NPC_TABLES_SLUG)
        self.assertIsNone(person_tables_page())
        self.assertEqual(page_title(), "")

    def test_their_card_is_drawn_and_offers_no_roll(self):
        self.login_as(self.game_master)
        response = self.client.get(self.url("dashboard"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn(f'data-figure-id="{self.person.pk}"', content)
        self.assertNotIn(self.url("figure_tables_roll", self.person.pk), content)

    def test_a_roll_asked_for_anyway_is_refused_in_words(self):
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.roll()
        self.assertEqual(str(refused.exception), words().refusals.no_person_tables)
        self.assertIsNone(self.kept())


class NoTableOnThePageTest(PersonTablesTestCase):
    page_text = "# Who They Are\n\nNothing to roll here yet.\n"

    def test_a_page_with_no_table_has_no_roll_to_offer(self):
        self.assertIsNone(person_tables_page())
        self.assertEqual(page_title(), "")


class RollTest(PersonTablesTestCase):
    def test_each_table_is_rolled_once_and_its_row_kept_on_the_figure(self):
        event = self.roll(seed=5)
        expected = roll_table_page(load_table_page(NPC_TABLES_SLUG), seed=5)

        kept = self.kept()
        assert kept is not None
        self.assertEqual(kept, rolled_page(expected))
        self.assertEqual(kept[PAGE_TITLE], TITLE)
        self.assertEqual(len(kept[ROLLS]), 2)
        first, second = kept[ROLLS]
        self.assertEqual(first[TABLE], "Carries themself")
        self.assertEqual(first[DIE], "d4")
        self.assertIn(first[FACE], range(1, 5))
        self.assertEqual(
            [label for label, _text in first[CELLS]], ["Carries themself", "And yet"]
        )
        self.assertEqual([label for label, _text in second[CELLS]], ["Works as"])

        self.assertEqual(event.kind, KIND_PERSON_TABLES_ROLLED)
        self.assertTrue(event.undoable)
        self.assertEqual(
            event.payload,
            {
                PAYLOAD_FIGURE: self.person.pk,
                PAYLOAD_BEFORE: None,
                PAYLOAD_AFTER: kept,
                PAYLOAD_ROLLS: roll_payload(one.roll.record for one in expected.rolls),
            },
        )
        # A line for each column the dice read, in page order.
        self.assertEqual(len(event.lines), COLUMNS)
        for line, (_label, text) in zip(
            event.lines, [*first[CELLS], *second[CELLS]], strict=True
        ):
            self.assertIn(text, line)
        self.assertIn(self.person.display_name, event.message)
        self.assertIn(TITLE, event.message)

    def test_different_dice_read_different_rows(self):
        seen = set()
        for seed in range(12):
            self.roll(seed=seed)
            kept = self.kept()
            assert kept is not None
            seen.add(tuple(roll[FACE] for roll in kept[ROLLS]))
        self.assertGreater(len(seen), 1)

    def test_a_second_roll_replaces_the_first_and_its_event_keeps_both(self):
        self.roll(seed=1)
        first = self.kept()
        event = self.roll(seed=2)
        second = self.kept()
        self.assertEqual(event.payload[PAYLOAD_BEFORE], first)
        self.assertEqual(event.payload[PAYLOAD_AFTER], second)
        self.assertEqual(self.kinds().count(KIND_PERSON_TABLES_ROLLED), 2)

    def test_nothing_of_it_is_written_to_the_character_s_own_record(self):
        """Who they are is the Game Master's reading, some of it hidden: it
        stays on the dashboard's figure, since a character may be handed on."""
        before = Character.objects.filter(pk=self.person.character_id).values()[0]
        self.roll()
        after = Character.objects.filter(pk=self.person.character_id).values()[0]
        self.assertEqual(after, before)

    def test_a_monster_is_refused_and_keeps_nothing(self):
        (wolf,) = self.stand()
        kinds_before = self.kinds()
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.roll(figure=wolf)
        self.assertEqual(
            str(refused.exception),
            words().refusals.tables_monster.format(name=wolf.display_name),
        )
        wolf.refresh_from_db()
        self.assertIsNone(wolf.person_tables)
        self.assertEqual(self.kinds(), kinds_before)

    def test_an_ended_expedition_rolls_nothing(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.roll()
        self.assertEqual(str(refused.exception), words().refusals.ended)
        self.assertIsNone(self.kept())


class CardTest(PersonTablesTestCase):
    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def content(self) -> str:
        return self.client.get(self.url("dashboard")).content.decode()

    def test_their_card_offers_the_roll_by_the_page_s_own_title(self):
        content = self.content()
        said = words().monsters_panel
        self.assertIn(
            f'action="{self.url("figure_tables_roll", self.person.pk)}"', content
        )
        self.assertIn(escape(said.tables_roll_button.format(page=TITLE)), content)
        self.assertNotIn("expedition-person-tables", content)
        # Nothing asks before a first roll: there is nothing to replace.
        self.assertNotIn(
            escape(said.tables_roll_again_button.format(page=TITLE)), content
        )

    def test_a_roll_answers_with_their_card_showing_every_row_it_read(self):
        with pinned_dice(5):
            response = self.post_json(
                self.url("figure_tables_roll", self.person.pk), {}
            )
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        line = self.expedition.events.filter(kind=KIND_PERSON_TABLES_ROLLED).get()
        self.assertEqual(answer["said"], line.message)
        self.assertEqual(set(answer["panels"]), set(CARD_CHANGE_PANELS))
        self.assertEqual(
            set(answer["cards"]),
            {
                figure_card_name(self.person.pk),
                encounter_title_name(self.person.encounter_id),
            },
        )
        card = answer["cards"][figure_card_name(self.person.pk)]
        kept = self.kept()
        assert kept is not None
        self.assertInHTML(
            f'<summary data-focus-key="figure-tables-{self.person.pk}">{TITLE}</summary>',
            card,
        )
        said = words().monsters_panel
        for roll in kept[ROLLS]:
            self.assertIn(
                escape(said.tables_die.format(die=roll[DIE], face=roll[FACE])), card
            )
            for label, text in roll[CELLS]:
                with self.subTest(column=label):
                    self.assertIn(f"<dt>{escape(label)}</dt>", card)
                    self.assertIn(escape(text), card)
        # Rolled once, the button asks before it replaces what is there.
        again = said.tables_roll_again_button.format(page=TITLE)
        self.assertIn(escape(again), card)
        self.assertIn(
            escape(
                said.tables_roll_again_confirm.format(
                    name=self.person.display_name, page=TITLE
                )
            ),
            card,
        )

    def test_a_row_s_markup_is_shown_as_text(self):
        """A canon page is not this site's markup: a row is escaped."""
        for seed in range(40):
            self.roll(seed=seed)
            kept = self.kept()
            assert kept is not None
            if kept[ROLLS][0][FACE] == 3:
                break
        else:
            self.fail("no seed in forty read the row this test is about")
        content = self.content()
        self.assertIn(escape("Like a <lord>"), content)
        self.assertNotIn("<lord>", content)

    def test_a_person_whose_character_was_deleted_is_offered_no_roll(self):
        Character.objects.filter(pk=self.person.character_id).update(is_deleted=True)
        self.assertNotIn(self.url("figure_tables_roll", self.person.pk), self.content())

    def test_a_monster_s_card_offers_no_roll_and_a_post_is_refused(self):
        (wolf,) = self.stand()
        self.assertNotIn(self.url("figure_tables_roll", wolf.pk), self.content())
        response = self.post_json(self.url("figure_tables_roll", wolf.pk), {})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["error"],
            words().refusals.tables_monster.format(name=wolf.display_name),
        )

    def test_a_player_rolls_nothing(self):
        self.switch_to(self.player)
        response = self.post_json(self.url("figure_tables_roll", self.person.pk), {})
        self.assertEqual(response.status_code, 403)
        self.assertIsNone(self.kept())

    def test_an_ended_expedition_shows_what_was_rolled_and_no_button(self):
        self.roll()
        services.end_expedition(self.expedition.pk, self.game_master)
        content = self.content()
        self.assertIn("expedition-person-tables", content)
        self.assertNotIn(self.url("figure_tables_roll", self.person.pk), content)

    def test_one_answer_reads_the_canon_s_page_once_however_many_cards(self):
        people = [self.person, self.a_person(), self.a_person()]
        with mock.patch.object(
            person_tables, "load_table_page", wraps=person_tables.load_table_page
        ) as loaded:
            content = self.content()
        for person in people:
            self.assertIn(self.url("figure_tables_roll", person.pk), content)
        self.assertEqual(loaded.call_count, 1)

    def test_a_page_with_no_person_on_it_does_not_read_the_canon_s_page(self):
        encounters.remove_figure(self.expedition.pk, self.game_master, self.person.pk)
        self.stand()
        with mock.patch.object(
            person_tables, "load_table_page", wraps=person_tables.load_table_page
        ) as loaded:
            self.content()
        loaded.assert_not_called()


class TheLoadedCanonTest(ExpeditionTestCase):
    """Whichever canon is loaded: asserted by shape, quoting none of it."""

    def test_every_table_of_its_page_is_rolled_and_kept(self):
        page = person_tables_page()
        if page is None:
            self.skipTest("the loaded canon has no tables for a person met")
        added = encounters.add_people(
            self.expedition.pk, self.game_master, calling="guard", count=1
        )
        figure = ExpeditionFigure.objects.get(pk=added.payload[PAYLOAD_FIGURES][0])
        event = roll_person_tables(self.expedition.pk, self.game_master, figure.pk)
        figure.refresh_from_db()
        kept = figure.person_tables
        assert kept is not None

        self.assertEqual(kept[PAGE_TITLE], page.title)
        self.assertEqual(
            [roll[TABLE] for roll in kept[ROLLS]],
            [table.title for table in page.tables],
        )
        for roll, table in zip(kept[ROLLS], page.tables, strict=True):
            with self.subTest(table=len(table.rows)):
                self.assertIn(roll[FACE], range(1, table.die_sides + 1))
                self.assertEqual(
                    [list(cell) for cell in table.cells_for_face(roll[FACE])],
                    roll[CELLS],
                )
        self.assertEqual(len(event.payload[PAYLOAD_ROLLS]), len(page.tables))
        self.assertEqual(
            self.kinds(), [KIND_STARTED, KIND_PEOPLE_ADDED, KIND_PERSON_TABLES_ROLLED]
        )
