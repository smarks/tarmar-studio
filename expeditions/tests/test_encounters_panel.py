"""The encounters panel beside the days panel (#490): "Generate for" a
terrain, starting at the expedition's own, and the adds by hand, each Add
switched off, saying why beside it, until its form names something to add
(#493). ``expedition.js`` works each Add out again as it is typed in (its
Jest tests hold that). Here: what the server draws.
"""

from __future__ import annotations

import re
from html import unescape

from encounters.generation import TERRAINS
from expeditions.encounters import MAX_ADDED_AT_ONCE
from expeditions.models import Expedition
from expeditions.wording import words

from .helpers import ExpeditionTestCase, with_fixed_wording

#: Each Add's id, and the id of the line beside it that says why it is off.
ADD_WHY = {
    "expedition-beast-add": "expedition-beast-add-why",
    "expedition-random-add": "expedition-random-add-why",
    "expedition-person-add": "expedition-person-add-why",
}


@with_fixed_wording
class EncountersPanelTest(ExpeditionTestCase):
    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def page(self) -> str:
        return self.client.get(self.url("dashboard")).content.decode()

    def button(self, page: str, control: str) -> str:
        found = re.search(rf'<button[^>]*id="{control}"[^>]*>', page)
        assert found is not None, control
        return found.group(0)

    def why(self, page: str, control: str) -> tuple[bool, str]:
        """Whether the Add's reason is hidden, and what it says."""
        found = re.search(
            rf'<p class="control-why" id="{ADD_WHY[control]}"([^>]*)>(.*?)</p>',
            page,
            re.S,
        )
        assert found is not None, control
        return "hidden" in found.group(1), unescape(found.group(2)).strip()

    def form(self, page: str, form_id: str) -> str:
        """A form's opening tag."""
        found = re.search(rf'<form[^>]*id="{form_id}"[^>]*>', page, re.S)
        assert found is not None, form_id
        return unescape(found.group(0))

    def test_generate_starts_at_the_expedition_s_terrain(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(terrain=TERRAINS[2])
        page = self.page()
        said = words().encounters_panel
        generate = page.split('class="expedition-control-form expedition-generate"')[1]
        generate = generate.split("</form>")[0]
        self.assertIn(said.generate_label, generate)
        self.assertIn(said.roll_button, generate)
        self.assertIn(f'<option value="{TERRAINS[2]}" selected>', generate)
        # The button may always be pressed: every terrain listed is one the
        # tables have.
        self.assertNotIn(" disabled", self.button(page, "expedition-encounter-roll"))

    def test_the_days_come_first_then_what_to_generate_then_what_stands(self):
        page = self.page()
        order = [
            page.index(f'data-expedition-panel="{panel}"')
            for panel in ("days", "encounters", "monsters")
        ]
        self.assertEqual(order, sorted(order))

    def test_each_add_by_name_is_drawn_off_saying_why_and_carries_its_reasons(self):
        refusals = words().refusals
        why_count = refusals.count_out_of_range.format(maximum=MAX_ADDED_AT_ONCE)
        page = self.page()
        for control, reason in (
            ("expedition-beast-add", refusals.beast_name_required),
            ("expedition-person-add", refusals.person_required),
        ):
            with self.subTest(control=control):
                self.assertIn(" disabled", self.button(page, control))
                self.assertIn(
                    f'aria-describedby="{ADD_WHY[control]}"', self.button(page, control)
                )
                self.assertEqual(self.why(page, control), (False, reason))
        by_name = self.form(page, "expedition-beast-by-name")
        self.assertIn(f'data-why-empty="{refusals.beast_name_required}"', by_name)
        self.assertIn(f'data-why-unknown="{refusals.unknown_beast}"', by_name)
        self.assertIn(f'data-why-count="{why_count}"', by_name)
        people = self.form(page, "expedition-people-by-hand")
        self.assertIn(f'data-why-empty="{refusals.person_required}"', people)
        self.assertIn(f'data-why-count="{why_count}"', people)

    def test_add_at_random_is_drawn_on_with_its_count_s_reason_carried(self):
        page = self.page()
        self.assertNotIn(" disabled", self.button(page, "expedition-random-add"))
        self.assertEqual(self.why(page, "expedition-random-add"), (True, ""))
        why_count = words().refusals.count_out_of_range.format(
            maximum=MAX_ADDED_AT_ONCE
        )
        self.assertIn(
            f'data-why-count="{why_count}"',
            self.form(page, "expedition-beast-at-random"),
        )

    def test_an_ended_expedition_draws_none_of_them(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(
            ended_at="2026-12-24T00:00:00Z"
        )
        page = self.page()
        for control, line in ADD_WHY.items():
            self.assertNotIn(f'id="{control}"', page)
            self.assertNotIn(f'id="{line}"', page)
        self.assertNotIn('id="expedition-encounter-roll"', page)
