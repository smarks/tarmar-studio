"""The encounters panel beside the days panel (#490): "Generate for" a
terrain, starting at the expedition's own, and the adds by hand, each Add
switched off, saying why beside it, until its form names something to add
(#493). ``expedition.js`` works each Add out again as it is typed in (its
Jest tests hold that). Here: what the server draws, what the forms carry for
the page to work it out from, and the person check it asks.
"""

from __future__ import annotations

import json
import re
from html import escape, unescape
from typing import Any

from django.conf import settings
from django.test import TestCase
from django.urls import reverse

from bestiary.generation import DIFFICULTY_BANDS, catalog_queryset, in_band, pick_base
from bestiary.models import CATEGORY_CHOICES, Beast
from encounters.generation import TERRAINS
from expeditions import encounters
from expeditions.encounter_views import REFUSAL
from expeditions.encounters import (
    MAX_ADDED_AT_ONCE,
    MIN_ADDED_AT_ONCE,
    random_picks_with_a_beast,
)
from expeditions.models import Expedition
from expeditions.wording import words
from gm.foe_people import FOE_NAME_MAX_LENGTH

from .helpers import ControlsReading, nobody_standing, with_fixed_wording
from .test_encounter_views import found

#: Each Add's id, and the id of the line that says what is wanting while it is
#: away.
ADD_WHY = {
    "expedition-beast-add": "expedition-beast-add-why",
    "expedition-random-add": "expedition-random-add-why",
    "expedition-person-add": "expedition-person-add-why",
}
#: The forms the adds are in.
BY_NAME = "expedition-beast-by-name"
AT_RANDOM = "expedition-beast-at-random"
PEOPLE = "expedition-people-by-hand"


def attribute(tag: str, name: str) -> str:
    """The value of one attribute of an opening tag as drawn, unescaped."""
    found = re.search(rf'\s{name}="([^"]*)"', tag)
    assert found is not None, name
    return unescape(found.group(1))


@with_fixed_wording
class EncountersPanelTest(ControlsReading):
    WHY = ADD_WHY

    def test_generate_starts_at_the_expedition_s_terrain(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(terrain=TERRAINS[2])
        page = self.drawn_page()
        said = words().encounters_panel
        generate = page.split('class="expedition-control-form expedition-generate"')[1]
        generate = generate.split("</form>")[0]
        self.assertIn(said.generate_label, generate)
        self.assertIn(said.roll_button, generate)
        self.assertIn(f'<option value="{TERRAINS[2]}" selected>', generate)
        # The button may always be pressed: every terrain listed is one the
        # tables have.
        self.assertNotIn(" disabled", self.button(page, "expedition-encounter-roll"))

    def test_with_nobody_standing_the_monsters_panel_names_the_generate_button(self):
        page = self.drawn_page()
        line = re.search(
            r'<p class="party-none" id="expedition-no-monsters">(.*?)</p>', page, re.S
        )
        button = re.search(
            r'<button[^>]*id="expedition-encounter-roll"[^>]*>(.*?)</button>',
            page,
            re.S,
        )
        assert line is not None and button is not None
        drawn_label = unescape(button.group(1)).strip()
        self.assertEqual(unescape(line.group(1)), nobody_standing(drawn_label))

    def test_what_stands_is_on_the_field_then_the_days_then_what_to_generate(self):
        """What stands is with the party, in the part before the stage
        (issue #526); on the stage the days come before what to generate."""
        page = self.drawn_page()
        order = [
            page.index(f'data-expedition-panel="{panel}"')
            for panel in ("monsters", "days", "encounters")
        ]
        self.assertEqual(order, sorted(order))

    def test_each_way_by_hand_is_folded_and_the_roll_is_not(self):
        """Issue #553: each shut under a line of its own, its refusal inside
        with its form."""
        page = self.drawn_page()
        said = words().encounters_panel
        folds = {
            form_id: found(
                rf'<details[^>]*data-expedition-details="{name}".*?</details>', page
            )
            for form_id, name in (
                (BY_NAME, "beast-by-name"),
                (AT_RANDOM, "beast-at-random"),
                (PEOPLE, "people-by-hand"),
            )
        }
        for (form_id, fold), summary in zip(
            folds.items(),
            (said.by_hand_summary, said.random_summary, said.person_summary),
            strict=True,
        ):
            with self.subTest(form=form_id):
                opening = found(r"<details[^>]*>", fold)
                self.assertNotIn(" open", opening)
                self.assertIn("data-expedition-error-scope", opening)
                # A heading, for a reader who moves by them.
                self.assertRegex(
                    fold,
                    r"<summary[^>]*><h3[^>]*>"
                    rf"{re.escape(escape(summary))}</h3></summary>",
                )
                self.assertIn("data-expedition-error-text", fold)
                self.assertIn(f'id="{form_id}"', fold)
                self.assertNotIn("expedition-encounter-roll", fold)

    def test_each_add_by_name_is_drawn_away_saying_why_and_carries_its_reasons(self):
        refusals = words().refusals
        why_count = refusals.count_out_of_range.format(maximum=MAX_ADDED_AT_ONCE)
        page = self.drawn_page()
        for control, reason in (
            ("expedition-beast-add", refusals.beast_name_required),
            ("expedition-person-add", refusals.person_required),
        ):
            with self.subTest(control=control):
                self.assert_off(page, control, reason)
        by_name = self.form(page, BY_NAME)
        # Only a name from the bestiary's list is taken there; a person is
        # written freely, so the people's form carries no such mark.
        self.assertIn(" data-list-only ", by_name)
        self.assertNotIn("data-list-only", self.form(page, PEOPLE))
        self.assertEqual(
            attribute(by_name, "data-why-empty"), refusals.beast_name_required
        )
        self.assertEqual(attribute(by_name, "data-why-unknown"), refusals.unknown_beast)
        self.assertEqual(attribute(by_name, "data-why-count"), why_count)
        people = self.form(page, PEOPLE)
        self.assertEqual(attribute(people, "data-why-empty"), refusals.person_required)
        self.assertEqual(attribute(people, "data-why-count"), why_count)

    def test_each_count_box_takes_the_counts_the_server_does(self):
        page = self.drawn_page()
        for form_id in (BY_NAME, AT_RANDOM, PEOPLE):
            with self.subTest(form=form_id):
                form = page.split(f'id="{form_id}"')[1].split("</form>")[0]
                box = re.search(r'<input type="number" name="count"[^>]*>', form)
                assert box is not None
                self.assertIn(f'min="{MIN_ADDED_AT_ONCE}"', box.group(0))
                self.assertIn(f'max="{MAX_ADDED_AT_ONCE}"', box.group(0))
                # What is wanting is read with the box, the button being away.
                for line in re.findall(r'<p class="control-why" id="([^"]+)"', form):
                    self.assertIn(f'aria-describedby="{line}"', box.group(0))
        for count in (MIN_ADDED_AT_ONCE, MAX_ADDED_AT_ONCE):
            encounters._check_count(count)
        for count in (MIN_ADDED_AT_ONCE - 1, MAX_ADDED_AT_ONCE + 1):
            with self.assertRaises(encounters.ExpeditionRefusal):
                encounters._check_count(count)

    def test_add_at_random_is_drawn_on_with_its_reasons_carried(self):
        page = self.drawn_page()
        self.assert_on(page, "expedition-random-add")
        refusals = words().refusals
        random = self.form(page, AT_RANDOM)
        self.assertEqual(
            attribute(random, "data-why-count"),
            refusals.count_out_of_range.format(maximum=MAX_ADDED_AT_ONCE),
        )
        self.assertEqual(
            attribute(random, "data-why-no-beast"), refusals.no_beast_matches
        )
        self.assertEqual(
            attribute(random, "data-why-unreadable"),
            words().encounters_panel.picks_unreadable,
        )

    def test_add_at_random_carries_the_picks_the_server_finds_a_beast_among(self):
        carried = json.loads(
            attribute(self.form(self.drawn_page(), AT_RANDOM), "data-random-picks")
        )
        self.assertEqual([tuple(pick) for pick in carried], random_picks_with_a_beast())

    def test_the_person_s_form_carries_its_check_and_why_it_waits(self):
        people = self.form(self.drawn_page(), PEOPLE)
        self.assertEqual(
            attribute(people, "data-person-check"), self.url("person_check")
        )
        self.assertEqual(
            attribute(people, "data-why-checking"),
            words().encounters_panel.person_checking,
        )

    def test_an_ended_expedition_draws_none_of_them(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(
            ended_at="2026-12-24T00:00:00Z"
        )
        page = self.drawn_page()
        for control, line in ADD_WHY.items():
            self.assertNotIn(f'id="{control}"', page)
            self.assertNotIn(f'id="{line}"', page)
        self.assertNotIn('id="expedition-encounter-roll"', page)
        self.assertNotIn("data-random-picks", page)
        self.assertNotIn("data-person-check", page)


class RandomPicksTest(TestCase):
    """The picks the page offers are exactly those the pick finds a beast
    among: every kind and difficulty, blank for any, asked of the bestiary
    with the filters :func:`bestiary.generation.pick_base` uses."""

    def test_the_picks_are_exactly_the_pairs_some_beast_is(self):
        expected = []
        for kind in ("", *(key for key, _label in CATEGORY_CHOICES)):
            for difficulty in ("", *DIFFICULTY_BANDS):
                among = catalog_queryset()
                if kind:
                    among = among.filter(category=kind)
                if difficulty:
                    among = in_band(among, difficulty)
                if among.exists():
                    expected.append((kind, difficulty))
        picks = random_picks_with_a_beast()
        self.assertEqual(picks, sorted(expected))
        # The catalog the tests load has gaps, so the page has pairs to
        # switch Add off for, and a beast for any kind at any difficulty.
        self.assertIn(("", ""), picks)
        everything = (len(CATEGORY_CHOICES) + 1) * (len(DIFFICULTY_BANDS) + 1)
        self.assertLess(len(picks), everything)

    def test_each_pick_offered_finds_a_beast_and_none_left_out_does(self):
        picks = set(random_picks_with_a_beast())
        for kind in ("", *(key for key, _label in CATEGORY_CHOICES)):
            for difficulty in ("", *DIFFICULTY_BANDS):
                with self.subTest(kind=kind, difficulty=difficulty):
                    try:
                        pick_base(category=kind or None, difficulty=difficulty or None)
                    except Beast.DoesNotExist:
                        found = False
                    else:
                        found = True
                    self.assertEqual(found, (kind, difficulty) in picks)

    def test_the_picks_cost_one_query_for_each_band_and_one_for_any(self):
        with self.assertNumQueries(len(DIFFICULTY_BANDS) + 1):
            random_picks_with_a_beast()


@with_fixed_wording
class PersonCheckTest(ControlsReading):
    """The person check answers with what "add a person" would refuse for who
    is written, or "", and changes nothing."""

    def check(self, written: str | None) -> Any:
        """Ask the check about ``written``, or ask it nothing at all."""
        query = {} if written is None else {"person": written}
        return self.client.get(self.url("person_check"), query)

    def test_it_answers_with_the_add_s_own_refusal_or_none(self):
        refusals = words().refusals
        too_long = "g" * (FOE_NAME_MAX_LENGTH + 1)
        for written in (
            "guard",
            "  a   scarred bandit ",
            "Guards",
            "xyzzy",
            "",
            None,
            too_long,
        ):
            with self.subTest(written=written):
                try:
                    encounters.person_asked_for(written or "")
                except encounters.ExpeditionRefusal as refusal:
                    expected = str(refusal)
                else:
                    expected = ""
                response = self.check(written)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {REFUSAL: expected})
        self.assertEqual(self.check("guard").json(), {REFUSAL: ""})
        self.assertEqual(self.check("").json(), {REFUSAL: refusals.person_required})
        self.assertNotEqual(self.check("xyzzy").json()[REFUSAL], "")

    def test_it_changes_nothing(self):
        before = list(self.expedition.events.values_list("pk", flat=True))
        self.check("guard")
        self.check("xyzzy")
        self.assertEqual(
            list(self.expedition.events.values_list("pk", flat=True)), before
        )
        self.assertFalse(self.expedition.figures.exists())

    def test_only_a_game_master_may_ask_and_only_by_get(self):
        self.assertEqual(self.client.post(self.url("person_check")).status_code, 405)
        self.switch_to(self.player)
        self.assertEqual(self.check("guard").status_code, 403)
        self.logout()
        signed_out = self.check("guard")
        self.assertEqual(signed_out.status_code, 302)
        self.assertTrue(signed_out.url.startswith(settings.LOGIN_URL))

    def test_an_expedition_that_is_not_there_is_not_found(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(is_deleted=True)
        self.assertEqual(self.check("guard").status_code, 404)
        missing = reverse("expeditions:person_check", args=[self.expedition.pk + 999])
        self.assertEqual(self.client.get(missing, {"person": "guard"}).status_code, 404)
