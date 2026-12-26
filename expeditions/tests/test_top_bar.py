"""The dashboard's skeleton (issue #526): the top bar, its menu, the three parts.

The bar across the top says the expedition's name, its party, the day, the
terrain and the turn of a fight that is on; its menu holds the name's box,
End (or Reopen) and Delete, which used to be a panel at the foot of the page.
Under it the panels sit in three parts: who is on the field, the stage, and
the log with the notes.

The bar's facts repeat what the days panel and the combat panel hold, so they
are drawn again with every answer that draws either
(:func:`expeditions.panels.drawn`), and never say a day, a terrain or a turn
the page has moved on from.
"""

from __future__ import annotations

import importlib
import pkgutil
import re
from html import unescape
from typing import Any

from django.templatetags.static import static
from django.test import RequestFactory
from django.utils import timezone
from django.utils.html import escape

import expeditions
from expeditions import combat, encounter_views, initiative, panels, services, views
from expeditions.models import KIND_INITIATIVE_ROLLED, Expedition
from expeditions.panels import (
    PANEL_COMBAT,
    PANEL_DAYS,
    PANEL_ENCOUNTERS,
    PANEL_LOG,
    PANEL_MONSTERS,
    PANEL_PARTY,
    PANEL_TOP_BAR,
    TOP_BAR_REPEATS,
    drawn,
)
from expeditions.views import DAYS_SEEN, DAYS_SEEN_TERRAIN, DAYS_STEP
from expeditions.wording import words

from .helpers import ExpeditionTestCase, with_fixed_wording

#: The suffix every set of panels an answer names is called by.
PANELS_SUFFIX = "_PANELS"
#: The element that says the fight's turn: its id, and its class.
FACT_COMBAT = "expedition-fact-combat"


def panel_mark(name: str) -> str:
    """What marks the element a panel is drawn into."""
    return f'data-expedition-panel="{name}"'


def element_id(name: str) -> str:
    """An element's ``id`` attribute, as the page writes it."""
    return f'id="{name}"'


def every_panel_set() -> dict[str, tuple[str, ...]]:
    """Each ``*_PANELS`` tuple the expeditions app defines, by where it is.

    Read off every module of the app but its tests and migrations, so a set
    added tomorrow is held to the rule the day it is written. A name a module
    imports is the same tuple as the one defined, and is listed once, under
    the first module read that holds it.
    """
    found: dict[str, tuple[str, ...]] = {}
    for module_info in pkgutil.iter_modules(expeditions.__path__):
        if module_info.ispkg:
            continue
        module = importlib.import_module(f"{expeditions.__name__}.{module_info.name}")
        for name, value in vars(module).items():
            if name.endswith(PANELS_SUFFIX) and isinstance(value, tuple):
                if not any(value is seen for seen in found.values()):
                    found[f"{module.__name__}.{name}"] = value
    return found


class DrawnTest(ExpeditionTestCase):
    """The one rule that sends the top bar with the panels it repeats."""

    def test_the_bar_goes_with_the_days_panel_and_with_the_combat_panel(self):
        self.assertEqual(TOP_BAR_REPEATS, {PANEL_DAYS, PANEL_COMBAT})
        for names in (
            (PANEL_DAYS,),
            (PANEL_COMBAT,),
            (PANEL_DAYS, PANEL_LOG),
            (PANEL_PARTY, PANEL_MONSTERS, PANEL_COMBAT, PANEL_LOG),
        ):
            with self.subTest(names=names):
                self.assertEqual(drawn(*names), (*names, PANEL_TOP_BAR))

    def test_a_change_that_draws_neither_draws_no_bar(self):
        for names in ((), (PANEL_LOG,), (PANEL_PARTY, PANEL_ENCOUNTERS, PANEL_LOG)):
            with self.subTest(names=names):
                self.assertEqual(drawn(*names), names)

    def test_naming_the_bar_twice_changes_nothing(self):
        """The sets are built by the rule and the rule is applied again where
        the panels are drawn, so it has to leave its own answer alone."""
        for names in ((PANEL_DAYS,), (PANEL_PARTY, PANEL_COMBAT, PANEL_LOG)):
            with self.subTest(names=names):
                once = drawn(*names)
                self.assertEqual(drawn(*once), once)
        self.assertEqual(drawn(PANEL_TOP_BAR), (PANEL_TOP_BAR,))

    def test_the_bar_is_drawn_with_a_panel_it_repeats_whatever_names_are_handed(
        self,
    ):
        """Where the panels are drawn is where the rule is applied, so a bare
        tuple handed to it, by a view written tomorrow or a refusal that
        names its own panels, cannot leave the bar saying what the panel
        under it no longer does."""
        request = RequestFactory().get(self.url("dashboard"))
        request.user = self.game_master
        for names in ((PANEL_DAYS,), (PANEL_COMBAT, PANEL_LOG)):
            with self.subTest(names=names):
                answer = views._panels(request, self.expedition.pk, names)
                self.assertEqual(tuple(answer), (*names, PANEL_TOP_BAR))
                self.assertIn(element_id("expedition-fact-day"), answer[PANEL_TOP_BAR])
        self.assertEqual(
            tuple(views._panels(request, self.expedition.pk, (PANEL_LOG,))),
            (PANEL_LOG,),
        )

    def test_every_set_of_panels_an_answer_names_is_built_by_the_rule(self):
        """Each set says what the answer it is handed to carries, the bar
        included: tests all over the app compare an answer's panels with its
        set, and a set written as a bare tuple would name fewer panels than
        the answer holds."""
        sets = every_panel_set()
        # The reading finds the sets where they are defined: one of each
        # module that defines any.
        for known in (
            panels.UNDO_PANELS,
            views.DAYS_CHANGE_PANELS,
            encounter_views.FIGURES_GONE_PANELS,
        ):
            self.assertTrue(any(known is found for found in sets.values()), known)
        for where, names in sets.items():
            with self.subTest(panels=where):
                asked = tuple(name for name in names if name != PANEL_TOP_BAR)
                self.assertEqual(names, drawn(*asked))

    def test_every_panel_a_set_names_has_a_template_to_draw_it_from(self):
        for where, names in every_panel_set().items():
            with self.subTest(panels=where):
                self.assertLessEqual(set(names), set(views.PANEL_TEMPLATES))


@with_fixed_wording
class TopBarPageTest(ExpeditionTestCase):
    """The page as the Game Master is shown it."""

    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def content(self) -> str:
        return self.client.get(self.url("dashboard")).content.decode()

    def set_on_the_record(self, **fields: object) -> None:
        Expedition.objects.filter(pk=self.expedition.pk).update(**fields)

    def top_bar(self, content: str | None = None) -> str:
        """The top bar's element, whole: the menu is the last thing in it."""
        page = self.content() if content is None else content
        start = page.index('<div class="expedition-top-bar"')
        menu_end = page.index("</details>", start)
        closing = "</div>"
        return page[start : page.index(closing, menu_end) + len(closing)]

    def menu(self, content: str | None = None) -> str:
        """The menu's markup, from its opening tag to its closing one."""
        bar = self.top_bar(content)
        start = bar.index(element_id("expedition-menu"))
        return bar[start : bar.index("</details>", start)]

    def test_the_bar_says_the_name_the_party_the_day_and_the_terrain(self):
        self.set_on_the_record(days_in_wilderness=6, terrain="forest")
        bar = self.top_bar()
        self.assertInHTML("<h1 data-expedition-name>Into the Hills</h1>", bar)
        said = words().top_bar
        party_line = re.search(r'id="expedition-party-line">(.*?)</p>', bar, re.S)
        assert party_line is not None
        self.assertIn(self.party.get_absolute_url(), party_line.group(1))
        self.assertIn("The Grey Company", party_line.group(1))
        self.assertInHTML(
            '<span class="expedition-fact" id="expedition-fact-day" data-day="6">'
            f"{escape(said.day.format(day=6))}</span>",
            bar,
        )
        self.assertInHTML(
            '<span class="expedition-fact" id="expedition-fact-terrain"'
            ' data-terrain="forest">'
            f"{escape(said.terrain.format(terrain='Forest'))}</span>",
            bar,
        )

    def test_an_expedition_with_no_terrain_says_so_in_the_bar(self):
        self.set_on_the_record(terrain="")
        bar = self.top_bar()
        self.assertInHTML(
            '<span class="expedition-fact" id="expedition-fact-terrain"'
            f' data-terrain="">{escape(words().top_bar.no_terrain)}</span>',
            bar,
        )

    def test_the_turn_is_in_the_bar_only_while_a_fight_is_on(self):
        self.assertNotIn(FACT_COMBAT, self.top_bar())
        self.set_on_the_record(turn=3)
        self.assertInHTML(
            '<span class="expedition-fact expedition-fact-combat"'
            ' id="expedition-fact-combat" data-turn="3">'
            f"{escape(words().top_bar.in_combat.format(turn=3))}</span>",
            self.top_bar(),
        )

    def test_a_fight_whose_first_initiative_is_rolled_is_on_at_turn_nothing(self):
        """The combat panel shows the fight from its first roll, before any
        turn is counted (issue #540): so does the bar. Figures standing with
        none rolled are no fight yet."""
        self.stand()
        self.assertNotIn(FACT_COMBAT, self.top_bar())
        self.roll_initiative_as_shown()
        self.assertInHTML(
            f'<span class="expedition-fact {FACT_COMBAT}"'
            f' id="{FACT_COMBAT}" data-turn="0">'
            f"{escape(words().top_bar.in_combat.format(turn=0))}</span>",
            self.top_bar(),
        )

    def test_an_ended_expedition_s_bar_names_no_fight_until_it_is_reopened(self):
        """Ending keeps the turn and the initiative, so that reopening goes
        on with the fight; meanwhile the bar does not say one is on (issue
        #543), at turn nothing as at any later one."""
        self.stand()
        self.roll_initiative_as_shown()
        for turn in (0, 1):
            with self.subTest(turn=turn):
                if turn:
                    combat.next_turn(self.expedition.pk, self.game_master, turn - 1)
                in_combat = f'id="{FACT_COMBAT}" data-turn="{turn}"'
                self.assertIn(in_combat, self.top_bar())
                self.expedition.refresh_from_db()
                kept = (self.expedition.turn, self.expedition.initiative)

                services.end_expedition(self.expedition.pk, self.game_master)
                self.assertNotIn(FACT_COMBAT, self.top_bar())
                self.expedition.refresh_from_db()
                self.assertEqual(
                    (self.expedition.turn, self.expedition.initiative), kept
                )

                services.reopen_expedition(self.expedition.pk, self.game_master)
                self.assertIn(in_combat, self.top_bar())

    def test_the_facts_are_in_the_element_a_change_draws_them_into(self):
        bar = self.top_bar()
        drawn_into = bar.index(panel_mark(PANEL_TOP_BAR))
        self.assertLess(drawn_into, bar.index(element_id("expedition-fact-day")))
        self.assertLess(
            bar.index(element_id("expedition-fact-terrain")),
            bar.index(element_id("expedition-menu")),
        )
        # The name and the party line are not drawn again with them: the
        # name is repainted where it is marked, and the party cannot change
        # without the page being loaded again.
        self.assertLess(bar.index("data-expedition-name"), drawn_into)
        self.assertLess(bar.index(element_id("expedition-party-line")), drawn_into)

    def test_the_menu_holds_the_name_then_end_then_delete(self):
        menu = self.menu()
        self.assertRegex(
            menu,
            r'<summary class="button secondary expedition-menu-button"'
            rf' id="expedition-menu-button">{re.escape(words().top_bar.menu_button)}'
            r"</summary>",
        )
        # Shut until its button is pressed, and marked for the script that
        # shuts it on Escape and on a press elsewhere.
        opening = menu[: menu.index(">") + 1]
        self.assertNotRegex(opening, r"\bopen\b")
        self.assertIn(" data-expedition-menu", opening)
        places = [
            menu.index(mark)
            for mark in (
                'data-field="name"',
                element_id("expedition-name"),
                element_id("expedition-name-note"),
                f'action="{self.url("end")}"',
                element_id("expedition-end"),
                f'action="{self.url("delete")}"',
                element_id("expedition-delete"),
            )
        ]
        self.assertEqual(places, sorted(places))
        self.assertNotIn(self.url("reopen"), menu)

    def test_the_page_loads_the_menu_s_script_after_the_dashboard_s(self):
        """The menu's script asks the dashboard's for the sheet drawer's id."""
        content = self.content()
        scripts = [
            content.index(f'<script src="{static(script)}"></script>')
            for script in ("js/expedition.js", "js/expedition-menu.js")
        ]
        self.assertEqual(scripts, sorted(scripts))

    def test_each_of_the_menu_s_controls_is_on_the_page_once_and_in_the_menu(self):
        """Moved, not copied: the panel that held them at the foot of the
        page is gone."""
        content = self.content()
        menu = self.menu(content)
        for control in (
            element_id("expedition-name"),
            element_id("expedition-end"),
            element_id("expedition-delete"),
            f'action="{self.url("end")}"',
            f'action="{self.url("delete")}"',
        ):
            with self.subTest(control=control):
                self.assertEqual(content.count(control), 1)
                self.assertIn(control, menu)
        self.assertNotIn("expedition-manage", content)

    def test_delete_asks_first_beside_itself_and_end_does_too(self):
        said = words().dashboard
        menu = unescape(self.menu())
        for address, question, label, danger in (
            (self.url("end"), said.end_confirm, said.end_button, False),
            (self.url("delete"), said.delete_confirm, said.delete_button, True),
        ):
            with self.subTest(address=address):
                form = re.search(rf'<form[^>]*action="{address}"[^>]*>', menu, re.S)
                assert form is not None
                self.assertIn(f'data-confirm="{question}"', form.group(0))
                self.assertIn(f'data-confirm-label="{label}"', form.group(0))
                self.assertIn('data-confirm-beside="true"', form.group(0))
                self.assertEqual('data-confirm-danger="true"' in form.group(0), danger)

    def test_an_ended_expedition_s_menu_offers_reopen_and_delete_and_no_name(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        menu = self.menu()
        places = [
            menu.index(mark)
            for mark in (
                f'action="{self.url("reopen")}"',
                element_id("expedition-reopen"),
                f'action="{self.url("delete")}"',
                element_id("expedition-delete"),
            )
        ]
        self.assertEqual(places, sorted(places))
        for gone in (element_id("expedition-name"), self.url("end")):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, menu)

    def test_the_three_parts_hold_the_panels_in_the_order_they_are_laid_out(self):
        content = self.content()
        said = words().top_bar
        marks = (
            element_id("expedition-top-bar"),
            # On the field: the party, then the monsters and people.
            element_id("expedition-zone-field"),
            f">{said.field_zone}</p>",
            panel_mark(PANEL_PARTY),
            panel_mark(PANEL_MONSTERS),
            # The stage: the days, the encounters, the combat.
            element_id("expedition-zone-stage"),
            f">{said.stage_zone}</p>",
            panel_mark(PANEL_DAYS),
            panel_mark(PANEL_ENCOUNTERS),
            panel_mark(PANEL_COMBAT),
            # The log (Undo is its first control) and then the notes.
            element_id("expedition-zone-side"),
            f">{said.side_zone}</summary>",
            panel_mark(PANEL_LOG),
            element_id("expedition-notes-heading"),
            element_id("expedition-notes"),
            # After the parts: the drawer and the edit panel.
            element_id("expedition-sheet-drawer"),
        )
        places = [content.index(mark) for mark in marks]
        self.assertEqual(places, sorted(places))

    def test_each_part_is_named_by_its_title(self):
        content = self.content()
        for part in ("field", "stage", "side"):
            with self.subTest(part=part):
                self.assertRegex(
                    content,
                    rf'<section class="expedition-zone expedition-zone-{part}"'
                    rf' id="expedition-zone-{part}"'
                    rf' aria-labelledby="expedition-zone-{part}-title">',
                )
                self.assertEqual(
                    content.count(element_id(f"expedition-zone-{part}-title")), 1
                )

    def test_the_log_and_the_notes_are_in_a_fold_drawn_open(self):
        content = self.content()
        fold = content.index('<details class="expedition-zone-fold"')
        self.assertRegex(content[fold : content.index(">", fold)], r"\bopen$")
        self.assertLess(fold, content.index(panel_mark(PANEL_LOG)))
        self.assertLess(
            content.index(element_id("expedition-notes")),
            content.index("</details>", fold),
        )

    def test_every_panel_an_answer_can_draw_has_one_element_on_the_page(self):
        content = self.content()
        for name in views.PANEL_TEMPLATES:
            with self.subTest(panel=name):
                self.assertEqual(content.count(panel_mark(name)), 1)


class TopBarWordsTest(ExpeditionTestCase):
    """The words as the repository's configuration has them."""

    def test_the_menu_s_button_is_words_alone(self):
        """The mark that says the button opens something is drawn by the page
        (static/css/expedition.css), so a screen reader is not read a symbol
        out of the label."""
        label = words().top_bar.menu_button
        self.assertTrue(label.strip())
        self.assertTrue(
            all(letter.isalpha() or letter == " " for letter in label), label
        )


@with_fixed_wording
class TopBarDrawnAgainTest(ExpeditionTestCase):
    """A change's answer carries the bar as the records now stand."""

    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def bar_after(self, response: Any, status: int = 200) -> str:
        """The top bar an answer carries."""
        self.assertEqual(response.status_code, status)
        return response.json()["panels"][PANEL_TOP_BAR]

    def undo_last(self) -> str:
        """Press Undo, and return the bar the answer carries."""
        return self.bar_after(
            self.post_json(self.url("undo"), {"sequence": self.shown_undo()})
        )

    def test_a_day_added_is_in_the_bar_of_the_same_answer(self):
        bar = self.bar_after(self.post_days({"step": "1"}))
        self.assertIn('data-day="1"', bar)
        self.assertIn(escape(words().top_bar.day.format(day=1)), bar)

    def test_a_terrain_set_is_in_the_bar_of_the_same_answer(self):
        bar = self.bar_after(self.post_days({"terrain": "forest"}))
        self.assertIn('data-terrain="forest"', bar)
        self.assertIn(escape(words().top_bar.terrain.format(terrain="Forest")), bar)

    def test_a_day_taken_back_by_undo_is_out_of_the_bar(self):
        self.post_days({"step": "1"})
        self.assertIn('data-day="0"', self.undo_last())

    def test_a_stale_page_is_answered_with_the_bar_as_it_now_stands(self):
        """A press from a tab the count has left behind is refused, and the
        panels it is answered with show the count as it is: the bar too."""
        seen = {DAYS_SEEN: self.shown_days(), DAYS_SEEN_TERRAIN: self.shown_terrain()}
        self.post_days({DAYS_STEP: "1"})
        refused = self.post_json(self.url("days"), {DAYS_STEP: "1", **seen})
        bar = self.bar_after(refused, status=409)
        self.assertIn('data-day="1"', bar)

    def test_the_turn_comes_into_the_bar_with_the_fight_and_leaves_with_it(self):
        self.stand()
        begun = self.bar_after(self.post_json(self.url("next_turn"), {"turn": "0"}))
        self.assertIn('data-turn="1"', begun)
        self.assertIn(escape(words().top_bar.in_combat.format(turn=1)), begun)
        ended = self.bar_after(self.post_json(self.url("end_combat"), {}))
        self.assertNotIn(FACT_COMBAT, ended)

    def roll_initiative(self) -> str:
        """Press Roll initiative as the combat panel offers it, and return
        the bar the answer carries."""
        expedition = Expedition.objects.get(pk=self.expedition.pk)
        shown = combat.combat_table(expedition)
        return self.bar_after(
            self.post_json(
                self.url("roll_initiative"),
                {
                    "turn": str(shown.turn),
                    "fighters": shown.initiative.joined_refs,
                },
            )
        )

    def test_the_first_initiative_brings_the_fight_and_its_undo_takes_it_away(self):
        """Issue #540: the turn is still nothing, and the fight is on."""
        self.stand()
        rolled = self.roll_initiative()
        self.assertIn(f'id="{FACT_COMBAT}" data-turn="0"', rolled)
        self.assertIn(escape(words().top_bar.in_combat.format(turn=0)), rolled)
        self.assertNotIn(FACT_COMBAT, self.undo_last())

    def test_a_fight_ended_before_its_first_turn_leaves_the_bar(self):
        """End combat sets the turn to nothing, which it was already, and the
        log keeps the initiative's line: neither is a fight."""
        self.stand()
        self.assertIn(FACT_COMBAT, self.roll_initiative())
        ended = self.bar_after(self.post_json(self.url("end_combat"), {}))
        self.assertNotIn(FACT_COMBAT, ended)
        self.assertIn(KIND_INITIATIVE_ROLLED, self.kinds())

    def test_a_turn_whose_initiative_is_undone_is_a_fight_still(self):
        self.stand()
        self.post_json(self.url("next_turn"), {"turn": "0"})
        self.assertIn(f'id="{FACT_COMBAT}" data-turn="1"', self.undo_last())
        self.assertIsNone(
            initiative.of_turn(Expedition.objects.get(pk=self.expedition.pk))
        )


class FightIsOnTest(ExpeditionTestCase):
    """The one test of whether a fight is on, which the bar and End combat
    read (``expeditions.initiative.fight_is_on``)."""

    def test_a_turn_counted_or_initiative_rolled_for_the_turn(self):
        rolled = {initiative.ROLLED_FOR: 0, initiative.ORDER: []}
        for turn, kept, on in (
            (0, {}, False),
            (0, rolled, True),
            (0, {**rolled, initiative.ROLLED_FOR: 2}, False),
            (2, {}, True),
            (2, rolled, True),
        ):
            with self.subTest(turn=turn, kept=kept):
                expedition = Expedition(turn=turn, initiative=kept)
                with self.assertNumQueries(0):
                    self.assertIs(initiative.fight_is_on(expedition), on)
                # Whatever it was left holding, none is on once it has ended.
                expedition.ended_at = timezone.now()
                with self.assertNumQueries(0):
                    self.assertIs(initiative.fight_is_on(expedition), False)
