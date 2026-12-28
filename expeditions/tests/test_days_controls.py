"""The days panel's controls are there only while using them would do
something, and a line in their place says what is wanting (#490, #582).

The page draws each control from :func:`expeditions.days.days_controls`;
``expedition.js`` works the count's out again as it is typed (its Jest tests
hold that). Here: what the server says of each, and that the panel draws it
so; and that the terrain has no button, its list being the control (#578).
"""

from __future__ import annotations

import re

from django.utils.html import escape

from common.rolling import pinned_dice
from encounters.generation import TERRAINS
from expeditions import days as day_count
from expeditions.models import MAX_DAYS_IN_WILDERNESS, STARTING_TERRAIN, Expedition
from expeditions.wording import words

from .helpers import ControlsReading, with_fixed_wording
from .test_day_encounters import TERRAIN, ChecksPage
from .test_encounter_views import found

#: Each control's id on the panel, and the id of the line that says what is
#: wanting where it is left out.
MORE = "expedition-days-more"
SET = "expedition-days-set"
TERRAIN_LIST = "expedition-days-terrain"
WHY = {
    MORE: "expedition-days-more-why",
    SET: "expedition-days-set-why",
}


class PanelReading(ControlsReading):
    """Reads the days panel's controls off the dashboard, as the Game Master."""

    WHY = WHY


@with_fixed_wording
class DaysControlsTest(PanelReading):
    def test_the_count_set_outright_is_folded_and_what_adds_a_day_is_not(self):
        """Issue #553."""
        page = self.drawn_page()
        panel = page.split('data-expedition-panel="days"')[1].split("</section>")[0]
        fold = found(
            r'<details[^>]*data-expedition-details="days-set".*?</details>', panel
        )
        self.assertNotIn(" open", found(r"<details[^>]*>", fold))
        self.assertIn(f">{escape(words().days_panel.set_summary)}</summary>", fold)
        self.assertIn(f'id="{SET}"', fold)
        self.assertIn(f'id="{MORE}"', panel)
        for stays in (MORE, TERRAIN_LIST):
            self.assertNotIn(f'id="{stays}"', fold)

    def test_a_new_expedition_may_add_a_day_and_has_nothing_to_set_yet(self):
        said = words().days_panel
        controls = day_count.days_controls(self.expedition)
        self.assertEqual(controls.more, "")
        self.assertEqual(controls.count_no_terrain, "")
        panel = self.drawn_page()
        self.assert_there(panel, MORE)
        # The box holds the count: nothing to set.
        self.assert_off(panel, SET, said.set_same.format(days=0))
        # The form carries the reasons the page works out again as it is
        # typed in or chosen from.
        self.assertIn(
            f'data-why-invalid="{said.set_invalid.format(maximum=MAX_DAYS_IN_WILDERNESS)}"',
            panel,
        )
        self.assertIn('data-why-no-terrain=""', panel)
        # No day added here is checked (the tests' canon has no page of
        # checks), so any count may be set at once.
        self.assertEqual(controls.count_too_many, "")
        self.assertIsNone(controls.most_added)
        self.assertNotIn("data-most-added", panel)
        self.assertNotIn("data-why-too-many", panel)
        self.assertIn('id="expedition-days-check"', panel)

    def test_with_no_terrain_no_day_may_be_added_and_the_panel_says_why(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(terrain="")
        no_terrain = words().day_encounters.no_terrain
        panel = self.drawn_page()
        self.assert_left_out(panel, MORE, no_terrain)
        # A count set higher says so too, as the box is typed in: the form
        # shows no terrain, which the page reads as none, and carries why.
        self.assertIn('<input type="hidden" name="seen_terrain" value="">', panel)
        self.assertIn(f'data-why-no-terrain="{no_terrain}"', panel)
        # The line under the count would say what the reason beside the
        # button says, so it is left out.
        self.assertNotIn('id="expedition-days-check"', panel)

    def test_the_count_s_box_is_described_by_what_set_wants(self):
        box = found(r'<input[^>]*name="days"[^>]*>', self.drawn_page())
        self.assertIn(f'aria-describedby="{WHY[SET]}"', box)

    def test_the_terrain_s_list_is_its_control_and_it_has_no_button(self):
        """Issue #578. The line under the list is drawn empty: it is for a
        terrain the keyboard has come to and not yet set."""
        said = words().days_panel
        form = found(
            r"<form[^>]*data-expedition-days-terrain.*?</form>", self.drawn_page()
        )
        self.assertIn(f'<option value="{STARTING_TERRAIN}" selected>', form)
        self.assertIn(f'data-terrain-held="{escape(said.terrain_held)}"', form)
        self.assertRegex(form, r'role="status" data-expedition-terrain-held></p>')
        self.assertNotIn("<button", form)
        self.assertNotIn("<noscript", form)

    def test_an_expedition_has_no_terrain_only_while_its_terrain_is_blank(self):
        self.assertFalse(day_count.has_no_terrain(self.expedition))
        self.expedition.terrain = ""
        self.assertTrue(day_count.has_no_terrain(self.expedition))

    def test_the_dashboard_carries_its_line_for_a_control_off_without_reason(self):
        """Every reason the page reads off a form falls back to this line
        (``expedition.js``, closedFor), so a control is never switched on
        for want of words."""
        found = re.search(
            r'<div[^>]*id="expedition-dashboard"[^>]*>', self.drawn_page()
        )
        assert found is not None
        self.assertIn(
            f'data-off-without-reason="{escape(words().dashboard.off_without_reason)}"',
            found.group(0),
        )

    def test_at_the_most_days_no_day_may_be_added(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(
            days_in_wilderness=MAX_DAYS_IN_WILDERNESS
        )
        self.assert_left_out(
            self.drawn_page(),
            MORE,
            words().days_panel.more_at_most.format(maximum=MAX_DAYS_IN_WILDERNESS),
        )

    def test_the_reasons_follow_the_record(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(
            terrain=TERRAINS[1], days_in_wilderness=4
        )
        self.expedition.refresh_from_db()
        controls = day_count.days_controls(self.expedition)
        said = words().days_panel
        self.assertEqual(controls.count_same, said.set_same.format(days=4))

    def test_an_ended_expedition_draws_none_of_them(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(
            ended_at="2026-12-24T00:00:00Z"
        )
        panel = self.drawn_page()
        self.assertNotIn(f'id="{TERRAIN_LIST}"', panel)
        for control in (MORE, SET):
            self.assertNotIn(f'id="{control}"', panel)
            self.assertNotIn(f'id="{WHY[control]}"', panel)


@with_fixed_wording
class TooManyAtOnceTest(ChecksPage, PanelReading):
    """Where days added are checked, the server refuses more set at once than
    may each be checked (days.py, day_encounters.too_many), so the count's
    form carries that most and why, for "Set" to go away past it."""

    def test_the_form_carries_the_most_added_at_once_and_why(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(terrain=TERRAIN)
        self.expedition.refresh_from_db()
        too_many = words().day_encounters.too_many.format(
            maximum=day_count.MAX_DAYS_CHECKED_AT_ONCE
        )
        controls = day_count.days_controls(self.expedition)
        self.assertEqual(controls.count_too_many, too_many)
        self.assertEqual(controls.most_added, day_count.MAX_DAYS_CHECKED_AT_ONCE)
        panel = self.drawn_page()
        self.assertIn(f'data-most-added="{day_count.MAX_DAYS_CHECKED_AT_ONCE}"', panel)
        self.assertIn(f'data-why-too-many="{too_many}"', panel)

    def test_the_count_the_form_allows_is_the_count_the_server_takes(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(terrain=TERRAIN)
        most = day_count.MAX_DAYS_CHECKED_AT_ONCE
        with self.assertRaises(day_count.ExpeditionRefusal) as refused:
            day_count.set_days(
                self.expedition.pk,
                self.game_master,
                most + 1,
                seen_days=0,
                seen_terrain=TERRAIN,
            )
        self.assertEqual(
            str(refused.exception),
            words().day_encounters.too_many.format(maximum=most),
        )
        self.assertEqual(self.shown_days(), 0)
        # Exactly the most is taken, each day checked: the form's limit is
        # the server's, not one short of it.
        with pinned_dice(1):
            day_count.set_days(
                self.expedition.pk,
                self.game_master,
                most,
                seen_days=0,
                seen_terrain=TERRAIN,
            )
        self.assertEqual(self.shown_days(), most)
