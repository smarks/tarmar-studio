"""The days panel's controls are on only while pressing them is a valid
choice, and one that is off says why beside it (Spencer, 2026-12-24, #490).

The page draws each control from :func:`expeditions.days.days_controls`;
``expedition.js`` works the count's and the terrain's out again as they are
typed or chosen (its Jest tests hold that). Here: what the server says of
each, and that the panel draws it so.
"""

from __future__ import annotations

import re
from html import unescape

from encounters.generation import TERRAINS
from expeditions import days as day_count
from expeditions.models import MAX_DAYS_IN_WILDERNESS, STARTING_TERRAIN, Expedition
from expeditions.wording import words

from .helpers import ExpeditionTestCase, with_fixed_wording

#: Each control's id on the panel, and the id of the line that says why it
#: is off.
MORE = "expedition-days-more"
SET = "expedition-days-set"
TERRAIN_SET = "expedition-days-terrain-set"
WHY = {
    MORE: "expedition-days-more-why",
    SET: "expedition-days-set-why",
    TERRAIN_SET: "expedition-days-terrain-why",
}


@with_fixed_wording
class DaysControlsTest(ExpeditionTestCase):
    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def panel(self) -> str:
        return self.client.get(self.url("dashboard")).content.decode()

    def button(self, panel: str, control: str) -> str:
        """The control's opening tag."""
        found = re.search(rf'<button[^>]*id="{control}"[^>]*>', panel)
        assert found is not None, control
        return found.group(0)

    def why(self, panel: str, control: str) -> tuple[bool, str]:
        """Whether the control's reason is hidden, and what it says."""
        found = re.search(
            rf'<p class="expedition-why" id="{WHY[control]}"([^>]*)>(.*?)</p>',
            panel,
            re.S,
        )
        assert found is not None, control
        return "hidden" in found.group(1), unescape(found.group(2)).strip()

    def assert_on(self, panel: str, control: str) -> None:
        self.assertNotIn(" disabled", self.button(panel, control))
        self.assertIn(f'aria-describedby="{WHY[control]}"', self.button(panel, control))
        self.assertEqual(self.why(panel, control), (True, ""))

    def assert_off(self, panel: str, control: str, why: str) -> None:
        self.assertIn(" disabled", self.button(panel, control))
        self.assertIn(f'aria-describedby="{WHY[control]}"', self.button(panel, control))
        self.assertEqual(self.why(panel, control), (False, why))

    def test_a_new_expedition_may_add_a_day_and_has_nothing_to_set_yet(self):
        said = words().days_panel
        controls = day_count.days_controls(self.expedition)
        self.assertEqual(controls.more, "")
        self.assertEqual(controls.count_no_terrain, "")
        panel = self.panel()
        self.assert_on(panel, MORE)
        # The box holds the count and the list the terrain: nothing to set.
        self.assert_off(panel, SET, said.set_same.format(days=0))
        self.assert_off(
            panel, TERRAIN_SET, said.terrain_same.format(terrain=STARTING_TERRAIN)
        )
        # The form carries the reasons the page works out again as it is
        # typed in or chosen from.
        self.assertIn(
            f'data-why-invalid="{said.set_invalid.format(maximum=MAX_DAYS_IN_WILDERNESS)}"',
            panel,
        )
        self.assertIn('data-why-no-terrain=""', panel)
        self.assertIn(f'data-why-choose="{said.terrain_choose}"', panel)
        self.assertIn('id="expedition-days-check"', panel)

    def test_with_no_terrain_no_day_may_be_added_and_the_panel_says_why(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(terrain="")
        no_terrain = words().day_encounters.no_terrain
        panel = self.panel()
        self.assert_off(panel, MORE, no_terrain)
        self.assert_off(panel, TERRAIN_SET, words().days_panel.terrain_choose)
        # A count set higher says so too, as the box is typed in.
        self.assertIn(f'data-why-no-terrain="{no_terrain}"', panel)
        self.assertIn('data-why-same=""', panel)
        # The line under the count would say what the reason beside the
        # button says, so it is left out.
        self.assertNotIn('id="expedition-days-check"', panel)

    def test_at_the_most_days_no_day_may_be_added(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(
            days_in_wilderness=MAX_DAYS_IN_WILDERNESS
        )
        self.assert_off(
            self.panel(),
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
        self.assertEqual(
            controls.terrain, said.terrain_same.format(terrain=TERRAINS[1])
        )

    def test_an_ended_expedition_draws_none_of_them(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(
            ended_at="2026-12-24T00:00:00Z"
        )
        panel = self.panel()
        for control in (MORE, SET, TERRAIN_SET):
            self.assertNotIn(f'id="{control}"', panel)
            self.assertNotIn(f'id="{WHY[control]}"', panel)
