"""The adventure dashboard's pages and endpoints (issue #427)."""

import json
import re
from datetime import timedelta
from html import unescape
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from characters.models import Character
from characters.services import CharacterChangeError
from characters.views.characters import pool_value
from common.pagination import PAGE_SIZE
from common.refusal_words import refusal_words as common_refusal_words
from common.test_helpers import create_character, main_of, menu_of
from encounters.generation import TERRAINS
from expeditions import combat, services, views
from expeditions import days as day_count
from expeditions import urls as expedition_urls
from expeditions.events import LOG_LINES_SHOWN
from expeditions.figures import ATTACKS, NUMBER_LEASTS, stats_of
from expeditions.models import (
    KIND_DAYS,
    KIND_DEATH,
    KIND_ENDED,
    KIND_MEMBER_ADDED,
    KIND_MEMBER_REMOVED,
    KIND_POOLS,
    KIND_RENAMED,
    KIND_REOPENED,
    KIND_REVIVE,
    KIND_STARTED,
    KIND_SURVIVAL_SAVE,
    KIND_TERRAIN_SET,
    MAX_DAYS_IN_WILDERNESS,
    NOTES_MAX_LENGTH,
    STARTING_TERRAIN,
    Expedition,
    ExpeditionEvent,
)
from expeditions.panels import ACTION_PANELS, PANEL_TOP_BAR
from expeditions.views import (
    CARD_CHANGE_PANELS,
    PANEL_DAYS,
    PANEL_LOG,
    PANEL_PARTY,
    member_card_name,
)
from expeditions.wording import words
from parties.models import Party, PartyMembership
from parties.pickers import addable_rows
from parties.refusal_words import refusal_words as parties_refusal_words

from .helpers import (
    ExpeditionTestCase,
    pair,
    survival_save_showing,
    with_fixed_wording,
    without_colour,
)
from .test_encounter_views import found as found_in
from .test_refine import form_fields

#: The panels the answer to a change of the roster carries, and to a change
#: of the day count: its own and the log, drawn again from the records.
PARTY_CHANGE = set(views.PARTY_CHANGE_PANELS)
DAYS_CHANGE = {PANEL_DAYS, PANEL_LOG, PANEL_TOP_BAR}
#: What an answer that changed nothing on the days panel draws again: the
#: panel, and the top bar that repeats its count and its terrain (#526).
DAYS_ALONE = {PANEL_DAYS, PANEL_TOP_BAR}


class GatingTest(ExpeditionTestCase):
    """Every page and endpoint is a Game Master's or an admin's alone.

    The addresses are walked off the app's own URL patterns, so one added
    later is held to the gate here without anybody remembering to list it.
    """

    #: What fills each id an address takes.
    METHODS = ("get", "post")

    def setUp(self):
        super().setUp()
        # A monster standing, for the addresses that name an encounter or a
        # figure, and the log as it stood before anybody knocked.
        (self.wolf,) = self.stand()
        # And a pairing, for the addresses that name one.
        self.pairing = pair(
            self.expedition.pk,
            combat.member_ref(self.kael.pk),
            combat.figure_ref(self.wolf.pk),
        )
        self.kinds_before = self.kinds()

    def addresses(self):
        """Every address the app serves, by its URL name."""
        ids = {
            "pk": self.expedition.pk,
            "character_id": self.kael.pk,
            "encounter_id": self.wolf.encounter_id,
            "figure_id": self.wolf.pk,
            "pairing_id": self.pairing.pk,
        }
        found = {}
        for pattern in expedition_urls.urlpatterns:
            takes = pattern.pattern.converters
            found[pattern.name] = reverse(
                f"expeditions:{pattern.name}",
                kwargs={name: ids[name] for name in takes},
            )
        return found

    def answers(self, url):
        """How an address answers a GET and a POST, as ``{method: response}``."""
        return {
            "get": self.client.get(url),
            "post": self.post_json(
                url,
                {
                    "character_id": self.kael.pk,
                    "fatigue": 1,
                    "cause": "x",
                    "step": 1,
                    "field": "notes",
                    "value": "x",
                    "was": "",
                    "terrain": TERRAINS[0],
                    "beast": self.wolf.species,
                    "count": 1,
                    "name": "x",
                },
            ),
        }

    def test_the_walk_finds_the_app_s_addresses(self):
        found = self.addresses()
        self.assertGreater(len(found), 15)
        self.assertLessEqual(
            {
                "list",
                "dashboard",
                "member_pools",
                "expedition_create_character",
                "days",
                "update_field",
                "reopen",
                "encounter_roll",
                "figure_vary",
            },
            set(found),
        )

    def test_anonymous_is_sent_to_sign_in_everywhere(self):
        for name, url in self.addresses().items():
            answers = self.answers(url)
            with self.subTest(address=name):
                for response in answers.values():
                    # A method the address does not take may be refused as
                    # such; nothing else is said to someone signed out.
                    self.assertIn(response.status_code, (302, 405))
                    if response.status_code == 302:
                        self.assertIn("login", response.url)
                self.assertIn(
                    302, [response.status_code for response in answers.values()]
                )
        self.assert_nothing_changed()

    def test_a_player_is_refused_everywhere_and_nothing_changes(self):
        self.login_as(self.player)
        for name, url in self.addresses().items():
            answers = self.answers(url)
            with self.subTest(address=name):
                for response in answers.values():
                    self.assertIn(response.status_code, (403, 405))
                self.assertIn(
                    403, [response.status_code for response in answers.values()]
                )
        self.assert_nothing_changed()

    def assert_nothing_changed(self):
        self.kael.refresh_from_db()
        self.assertEqual(self.kael.fatigue_damage, 0)
        self.assertTrue(self.kael.is_alive)
        self.assertEqual(self.party.memberships.count(), 2)
        self.assertEqual(self.kinds(), self.kinds_before)
        self.wolf.refresh_from_db()
        self.assertEqual(self.wolf.display_name, self.wolf.species)
        self.assertEqual(self.wolf.fatigue_damage, 0)
        self.assertEqual(self.wolf.stats, stats_of(self.wolf.beast))
        self.assertIsNone(self.encounter_of(self.wolf).cleared_at)
        self.assertEqual(self.expedition.figures.count(), 1)
        self.assertEqual(self.expedition.encounters.count(), 1)
        self.expedition.refresh_from_db()
        self.assertTrue(self.expedition.is_under_way)
        self.assertFalse(self.expedition.is_deleted)
        self.assertEqual(self.expedition.terrain, STARTING_TERRAIN)
        self.assertEqual(self.expedition.days_in_wilderness, 0)
        self.assertEqual(self.expedition.notes, "")
        self.assertEqual(self.expedition.name, "Into the Hills")
        self.assertEqual(Expedition.objects.count(), 1)

    def test_a_game_master_and_an_admin_are_let_in_everywhere(self):
        for user in (self.game_master, self.create_admin(username="table-admin")):
            self.switch_to(user)
            for name, url in self.addresses().items():
                with self.subTest(user=user.username, address=name):
                    self.assertNotIn(self.client.get(url).status_code, (302, 403))

    #: The addresses that are pages or reads: a GET shows them. Every other
    #: address changes something, and takes a POST and nothing else.
    READ_BY_GET = frozenset(
        {
            "list",
            "create",
            "party_picker",
            "dashboard",
            "addable_picker",
            "member_sheet",
            # Whether "add a person" would take who is written (#493).
            "person_check",
        }
    )
    #: Of those, the one a POST is also meant for: the form that starts an
    #: expedition.
    ALSO_POSTED = frozenset({"create"})
    #: Reads of a figure that is a person: a GET, and a 404 for a monster.
    READS_A_PERSON = frozenset({"figure_sheet"})

    def test_an_address_that_changes_anything_takes_only_a_post(self):
        """A Game Master's GET of every address: the reads answer, and each
        of the rest refuses the method and changes nothing, so no link, no
        prefetch and no crawler with his session can end an expedition or
        add a member."""
        self.login_as(self.game_master)
        for name, url in self.addresses().items():
            with self.subTest(address=name):
                expected = 200 if name in self.READ_BY_GET else 405
                if name in self.READS_A_PERSON:
                    # The walk's figure is a monster, which has no sheet.
                    expected = 404
                self.assertEqual(self.client.get(url).status_code, expected)
        self.assert_nothing_changed()

    def test_a_read_of_a_person_takes_no_post_either(self):
        self.login_as(self.game_master)
        for name in self.READS_A_PERSON:
            with self.subTest(address=name):
                response = self.post_json(self.addresses()[name], {})
                self.assertEqual(response.status_code, 405)
        self.assert_nothing_changed()

    def test_an_address_that_only_reads_takes_no_post(self):
        self.login_as(self.game_master)
        for name in sorted(self.READ_BY_GET - self.ALSO_POSTED):
            with self.subTest(address=name):
                response = self.post_json(
                    self.addresses()[name], {"character_id": self.kael.pk}
                )
                self.assertEqual(response.status_code, 405)
        self.assert_nothing_changed()

    def test_a_player_s_refusal_at_an_endpoint_is_json_in_words(self):
        self.login_as(self.player)
        response = self.post_json(
            self.url("member_pools", self.kael.pk), {"fatigue": 1}
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            response.json()["error"],
            words().refusals.game_master_only,
        )

    def test_an_address_with_an_id_no_row_could_have_names_nothing(self):
        """A run of digits past the database's range is a 404, never a
        failure of the lookup (the issue #767 class)."""
        self.login_as(self.game_master)
        beyond = 10**30
        self.assertEqual(
            self.client.get(
                reverse("expeditions:dashboard", args=[beyond])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("expeditions:member_sheet", args=[self.expedition.pk, beyond])
            ).status_code,
            404,
        )
        for name, args in (
            ("member_pools", [self.expedition.pk, beyond]),
            ("member_pools", [beyond, self.kael.pk]),
            ("party_remove", [self.expedition.pk, beyond]),
        ):
            with self.subTest(address=name, args=args):
                response = self.post_json(
                    reverse(f"expeditions:{name}", args=args), {"fatigue": 1}
                )
                self.assertEqual(response.status_code, 404)
        self.assertEqual(
            self.client.post(reverse("expeditions:end", args=[beyond])).status_code, 404
        )

    def test_the_menu_offers_the_dashboard_to_a_game_master_only(self):
        link = reverse("expeditions:list")
        self.login_as(self.game_master)
        self.assertIn(link, menu_of(self.client.get(reverse("home")).content.decode()))
        self.switch_to(self.player)
        self.assertNotIn(
            link, menu_of(self.client.get(reverse("home")).content.decode())
        )


class ListAndCreateTest(ExpeditionTestCase):
    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def test_those_under_way_come_before_the_ended(self):
        ended = services.create_expedition(self.game_master, "Last Year", self.party)
        services.end_expedition(ended.pk, self.game_master)
        newest = services.create_expedition(self.game_master, "This Week", self.party)

        response = self.client.get(reverse("expeditions:list"))

        self.assertEqual(
            [expedition.pk for expedition in response.context["expeditions"]],
            [newest.pk, self.expedition.pk, ended.pk],
        )

    def test_a_deleted_expedition_is_listed_only_to_be_restored(self):
        services.delete_expedition(self.expedition.pk, self.game_master)
        response = self.client.get(reverse("expeditions:list"))
        self.assertEqual(list(response.context["expeditions"]), [])
        self.assertEqual(
            list(response.context["deleted_expeditions"]), [self.expedition]
        )
        self.assertContains(response, self.url("restore"))

    def test_the_deleted_are_paged_apart_from_the_list(self):
        Expedition.objects.bulk_create(
            Expedition(
                name=f"Old {number}",
                is_deleted=True,
                deleted_at=timezone.now() - timedelta(minutes=number),
            )
            for number in range(PAGE_SIZE + 3)
        )
        first = self.client.get(reverse("expeditions:list"))
        self.assertEqual(len(first.context["deleted_expeditions"]), PAGE_SIZE)
        self.assertTrue(first.context["deleted_is_paginated"])
        self.assertContains(first, f"?{views.DELETED_PAGE_PARAM}=2")
        second = self.client.get(
            reverse("expeditions:list"), {views.DELETED_PAGE_PARAM: "2"}
        )
        self.assertEqual(
            [expedition.name for expedition in second.context["deleted_expeditions"]],
            [f"Old {number}" for number in range(PAGE_SIZE, PAGE_SIZE + 3)],
        )
        # The expeditions themselves are still on their first page.
        self.assertEqual(list(second.context["expeditions"]), [self.expedition])

    def test_the_form_says_the_name_is_seen_by_players(self):
        response = self.client.get(reverse("expeditions:create"))
        self.assertContains(response, escape(words().create_page.name_note))

    def test_a_name_and_an_existing_party_start_an_expedition(self):
        response = self.client.post(
            reverse("expeditions:create"),
            {"name": "North Road", "party": str(self.party.pk)},
        )
        expedition = Expedition.objects.get(name="North Road")
        self.assertRedirects(response, expedition.get_absolute_url())
        self.assertEqual(expedition.party, self.party)
        self.assertEqual(expedition.created_by, self.game_master)

    def test_no_party_chosen_forms_one_of_the_same_name(self):
        self.client.post(reverse("expeditions:create"), {"name": "North Road"})
        expedition = Expedition.objects.get(name="North Road")
        self.assertEqual(expedition.party.name, "North Road")
        self.assertEqual(expedition.party.owner, self.game_master)

    def test_a_party_that_is_not_on_the_list_starts_nothing(self):
        disbanded = Party.objects.create(
            name="Gone", owner=self.player, is_deleted=True
        )
        for raw in (str(disbanded.pk), "999999", "nonsense", "²", str(10**30)):
            with self.subTest(party=raw):
                response = self.client.post(
                    reverse("expeditions:create"), {"name": "North Road", "party": raw}
                )
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, words().refusals.unknown_party)
        self.assertFalse(Expedition.objects.filter(name="North Road").exists())

    def test_a_party_disbanded_as_the_form_is_posted_starts_nothing(self):
        """The picker offers only parties that stand; one disbanded between
        the page and the post is refused by the service in words."""
        self.party.is_deleted = True
        with patch.object(views, "chosen_party", return_value=self.party):
            response = self.client.post(
                reverse("expeditions:create"),
                {"name": "North Road", "party": str(self.party.pk)},
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, words().refusals.unknown_party)
        self.assertFalse(Expedition.objects.filter(name="North Road").exists())

    def test_the_party_chosen_stays_chosen_when_the_form_comes_back(self):
        response = self.client.post(
            reverse("expeditions:create"), {"name": "", "party": str(self.party.pk)}
        )
        picker = response.context["party_picker"]
        self.assertEqual(list(picker.pinned), [self.party])
        self.assertIn(f"party={self.party.pk}", picker.url)
        self.assertIn("new=1", picker.url)

    def test_a_name_is_required(self):
        response = self.client.post(reverse("expeditions:create"), {"name": ""})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Expedition.objects.count(), 1)

    def test_the_form_refuses_a_name_in_the_configured_words(self):
        """The same words the dashboard's name box refuses in: the form that
        starts an expedition and the box that renames one hold a name to one
        rule."""
        longest = Expedition._meta.get_field("name").max_length
        assert longest is not None
        said = words().refusals
        cases = {
            "": said.name_required,
            "   ": said.name_required,
            "n" * (longest + 1): said.name_too_long.format(maximum=longest),
            "Into\nthe Hills": said.name_one_line,
            "Into the\tHills": said.name_one_line,
        }
        for name, refusal in cases.items():
            with self.subTest(name=name[:9]):
                response = self.client.post(
                    reverse("expeditions:create"), {"name": name}
                )
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, escape(refusal))
        self.assertEqual(Expedition.objects.count(), 1)
        self.assertEqual(Party.objects.count(), 1)

    def test_the_party_picker_offers_a_new_party_only_where_asked(self):
        new_option = words().create_page.new_party_option
        picker = reverse("expeditions:party_picker")
        self.assertContains(self.client.get(picker, {"new": "1"}), new_option)
        response = self.client.get(picker)
        self.assertNotContains(response, new_option)
        self.assertContains(response, self.party.name)
        self.assertNotContains(
            self.client.get(picker, {"q": "no such party"}), self.party.name
        )
        # A party named by something that is no id is no party, not a failure.
        for raw in ("²", "9" * 5000, str(10**30), "x"):
            with self.subTest(party=raw[:12]):
                self.assertEqual(
                    self.client.get(picker, {"party": raw}).status_code, 200
                )


class DashboardPageTest(ExpeditionTestCase):
    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def page(self):
        return self.client.get(self.url("dashboard"))

    def test_a_get_writes_nothing(self):
        before = (self.kinds(), self.expedition.updated_at)
        self.page()
        self.expedition.refresh_from_db()
        self.assertEqual((self.kinds(), self.expedition.updated_at), before)

    def test_each_member_s_figures_are_the_record_s(self):
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.fatigue // 2 + 1
        )
        condition = Character.objects.get(pk=self.kael.pk).condition
        assert condition is not None
        content = main_of(self.page().content.decode())
        self.assertIn(f"{condition.fatigue}/{condition.fatigue_maximum}", content)
        self.assertIn(f"{condition.body}/{condition.body_maximum}", content)
        self.assertIn(self.url("member_sheet", self.kael.pk), content)
        self.assertIn(self.url("member_pools", self.kael.pk), content)

    @with_fixed_wording
    def test_a_dead_member_stays_listed_with_the_cause_and_a_revive(self):
        Character.objects.filter(pk=self.kael.pk).update(
            is_alive=False, death_cause="a fall"
        )
        content = main_of(self.page().content.decode())
        self.assertIn("party_panel.dead_of a fall", content)
        self.assertIn(self.url("member_revive", self.kael.pk), content)
        self.assertNotIn(self.url("member_mark_dead", self.kael.pk), content)

    @with_fixed_wording
    def test_a_soft_deleted_member_is_a_name_and_a_remove_button(self):
        Character.objects.filter(pk=self.kael.pk).update(is_deleted=True)
        content = main_of(self.page().content.decode())
        self.assertIn("Kael", content)
        self.assertIn("party_panel.deleted", content)
        self.assertIn(self.url("party_remove", self.kael.pk), content)
        for control in ("member_sheet", "member_pools", "member_mark_dead"):
            self.assertNotIn(self.url(control, self.kael.pk), content)

    @with_fixed_wording
    def test_an_incomplete_member_says_what_it_needs_and_has_no_pool_controls(self):
        Character.objects.filter(pk=self.mira.pk).update(fatigue_roll=None)
        missing = ", ".join(Character.objects.get(pk=self.mira.pk).missing_parts)
        content = main_of(self.page().content.decode())
        self.assertIn(f"party_panel.incomplete {missing}", content)
        for control in ("member_sheet", "party_remove", "member_mark_dead"):
            self.assertIn(self.url(control, self.mira.pk), content)
        for control in ("member_pools", "member_survival_save", "member_revive"):
            self.assertNotIn(self.url(control, self.mira.pk), content)

    @with_fixed_wording
    def test_an_incomplete_member_who_is_dead_says_so_and_can_be_revived(self):
        Character.objects.filter(pk=self.mira.pk).update(
            fatigue_roll=None, is_alive=False, death_cause="a fever"
        )
        content = main_of(self.page().content.decode())
        self.assertIn("party_panel.dead_of a fever", content)
        self.assertIn("party_panel.incomplete", content)
        self.assertIn(self.url("member_revive", self.mira.pk), content)
        for control in ("member_pools", "member_mark_dead"):
            self.assertNotIn(self.url(control, self.mira.pk), content)

    def test_nobody_is_offered_a_dead_member_s_pools(self):
        """The record refuses a dead character's pools, so the card has no
        control for them; the living member beside it keeps theirs."""
        Character.objects.filter(pk=self.kael.pk).update(
            is_alive=False, death_cause="a fall"
        )
        content = main_of(self.page().content.decode())
        self.assertNotIn(self.url("member_pools", self.kael.pk), content)
        self.assertIn(self.url("member_pools", self.mira.pk), content)

    def test_every_card_and_the_add_part_have_their_own_place_for_a_refusal(self):
        content = main_of(self.page().content.decode())
        # One for the party panel, one on each of the two cards, one by the
        # search; one for the days panel; four in the encounters panel (its
        # own, and one for each way of adding by hand: a beast by name, a
        # beast at random, a person); one for the monsters panel; one for
        # the combat panel and one for its workbench; one for the log, where
        # an Undo from a page gone stale is said once the log is drawn
        # again. Every place has its own scope, and none shows anything yet.
        self.assertEqual(content.count("data-expedition-error "), 13)
        self.assertEqual(content.count("data-expedition-error-scope"), 13)
        self.assertEqual(content.count("data-expedition-error hidden"), 13)

    def test_the_log_can_be_scrolled_from_the_keyboard(self):
        """Long, it scrolls inside its panel: a region that scrolls must take
        the keyboard's focus, and says what it is to a screen reader."""
        log = re.search(
            r'<ol class="expedition-log"[^>]*>', self.page().content.decode()
        )
        assert log is not None
        self.assertIn('tabindex="0"', log.group())
        self.assertIn('aria-labelledby="expedition-log-heading"', log.group())
        self.assertIn('id="expedition-log-heading"', self.page().content.decode())

    def test_the_log_numbers_each_line_with_its_own_place(self):
        ExpeditionEvent.objects.bulk_create(
            ExpeditionEvent(
                expedition=self.expedition,
                sequence=number,
                kind=KIND_MEMBER_ADDED,
                message=f"line {number}",
            )
            for number in range(2, LOG_LINES_SHOWN + 20)
        )
        content = self.page().content.decode()
        newest = LOG_LINES_SHOWN + 19
        self.assertIn(f'value="{newest}"', content)
        self.assertIn(f'value="{newest - LOG_LINES_SHOWN + 1}"', content)
        self.assertEqual(
            re.findall(r'class="expedition-log-entry" value="(\d+)"', content),
            [str(number) for number in range(newest, newest - LOG_LINES_SHOWN, -1)],
        )
        self.assertNotIn("reversed", content)

    def test_two_expeditions_may_share_one_party(self):
        second = services.create_expedition(self.game_master, "Again", self.party)
        for expedition in (self.expedition, second):
            response = self.client.get(self.url("dashboard", expedition=expedition))
            self.assertEqual(
                [row.character.name for row in response.context["members"]],
                ["Kael", "Mira"],
            )
        self.post_json(
            self.url("member_pools", self.kael.pk, expedition=second),
            {"fatigue": self.fatigue - 3},
        )
        # One record, so both dashboards read the same wound; each log holds
        # only what was done on it.
        self.assertEqual(self.kinds(), [KIND_STARTED])
        self.assertEqual(self.kinds(second), [KIND_STARTED, KIND_POOLS])
        first_page = self.client.get(self.url("dashboard")).content.decode()
        self.assertIn(f"{self.fatigue - 3}/{self.fatigue}", first_page)

    def test_the_save_button_is_there_only_for_the_dying(self):
        self.assertNotContains(
            self.page(), self.url("member_survival_save", self.kael.pk)
        )
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.fatigue * 2
        )
        self.assertContains(self.page(), self.url("member_survival_save", self.kael.pk))

    def test_an_ended_expedition_shows_its_record_and_no_controls(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        content = main_of(self.page().content.decode())
        self.assertIn(escape(words().dashboard.ended_notice), content)
        self.assertIn(self.url("member_sheet", self.kael.pk), content)
        for control in ("member_pools", "party_remove", "party_add", "end"):
            args = [self.kael.pk] if control.startswith(("member", "party_r")) else []
            self.assertNotIn(self.url(control, *args), content)
        self.assertIn(self.url("delete"), content)

    def test_a_disbanded_party_leaves_the_page_readable_with_a_way_back(self):
        self.party.is_deleted = True
        self.party.save()
        response = self.page()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["members"], [])
        self.assertContains(
            response, reverse("parties:restore", kwargs={"pk": self.party.pk})
        )
        self.assertNotContains(response, self.url("party_add"))

    def test_a_deleted_party_leaves_the_page_asking_for_another(self):
        self.party.delete()
        response = self.page()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, escape(words().dashboard.no_party_notice))
        self.assertContains(response, self.url("party_choose"))

    def test_an_ended_expedition_with_no_party_is_told_and_not_asked(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        self.party.delete()
        response = self.page()
        self.assertContains(response, escape(words().dashboard.no_party_ended_notice))
        self.assertNotContains(response, escape(words().dashboard.no_party_notice))
        self.assertNotContains(response, self.url("party_choose"))

    def test_another_party_can_be_chosen_by_a_form_post(self):
        self.party.delete()
        others = Party.objects.create(name="The Others", owner=self.player)
        response = self.client.post(self.url("party_choose"), {"party": str(others.pk)})
        self.assertRedirects(response, self.url("dashboard"))
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.party, others)
        # With a party again, another is not chosen over it.
        third = Party.objects.create(name="A Third", owner=self.player)
        self.client.post(self.url("party_choose"), {"party": str(third.pk)})
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.party, others)

    def test_a_party_that_is_not_on_the_list_is_not_chosen(self):
        self.party.delete()
        for raw in ("nonsense", "999999", "", "²", "9" * 5000, str(10**30)):
            with self.subTest(party=raw[:12]):
                response = self.client.post(self.url("party_choose"), {"party": raw})
                self.assertRedirects(response, self.url("dashboard"))
                self.expedition.refresh_from_db()
                self.assertIsNone(self.expedition.party)

    def test_a_deleted_expedition_has_no_page(self):
        services.delete_expedition(self.expedition.pk, self.game_master)
        self.assertEqual(self.page().status_code, 404)

    def test_the_log_shows_its_lines_newest_first(self):
        services.set_member_pools(
            self.expedition.pk, self.game_master, self.kael.pk, fatigue=5
        )
        shown = [event.kind for event in self.page().context["log"].events]
        self.assertEqual(shown, [KIND_POOLS, KIND_STARTED])

    def found(self, query):
        """The character ids the Add a character search offers for ``query``."""
        response = self.client.get(self.url("addable_picker"), {"q": query})
        self.assertEqual(response.status_code, 200)
        return re.findall(
            r'name="character_id" value="(\d+)"', response.content.decode()
        )

    def test_those_who_may_be_added_are_listed_before_anything_is_typed(self):
        """A list and a search both (Spencer, 2026-12-23): the list is there
        when the page opens, newest first, and nobody already in the party
        is on it."""
        tarn = create_character(self.player, name="Tarn")
        vessa = create_character(self.player, name="Vessa")
        page = self.page()
        picker = page.context["addable_picker"]
        self.assertEqual(picker.rows, [vessa, tarn])
        self.assertEqual(picker.total, 2)
        content = main_of(page.content.decode())
        self.assertIn('id="expedition-character-filter"', content)
        offered = re.findall(r'name="character_id" value="(\d+)"', content)
        self.assertEqual(offered, [str(vessa.pk), str(tarn.pk)])
        members = {str(self.kael.pk), str(self.mira.pk)}
        self.assertFalse(members & set(offered))
        for nothing_typed in ("", "   "):
            self.assertEqual(self.found(nothing_typed), offered)
        self.assertEqual(
            set(map(int, offered)),
            set(
                addable_rows(self.game_master, self.party).values_list("pk", flat=True)
            ),
        )

    def test_typing_narrows_that_same_list(self):
        tarn = create_character(self.player, name="Tarn")
        create_character(self.player, name="Vessa")
        self.assertEqual(len(self.found("")), 2)
        self.assertEqual(self.found("tar"), [str(tarn.pk)])
        self.assertEqual(self.found("nobody of that name"), [])

    def test_each_row_s_button_says_who_it_adds_and_the_keys_can_find_it(self):
        tarn = create_character(self.player, name="Tarn <the bold>")
        body = self.client.get(self.url("addable_picker")).content.decode()
        said = words().party_panel
        button = found_in(
            rf'<button type="submit"[^>]*data-focus-key="add-{tarn.pk}"[^>]*>', body
        )
        self.assertIn(
            f'aria-label="{escape(said.add_named.format(name=tarn.name))}"', button
        )
        self.assertIn("data-picker-pick", button)
        # The list the next page is added to, named by the section's heading.
        self.assertIn(
            '<ul class="party-addable expedition-addable" id="expedition-addable-list" '
            'aria-labelledby="expedition-add-heading" data-picker-rows>',
            body,
        )

    @override_settings(EXPEDITION_ADD_SEARCH_RESULTS=3)
    def test_the_count_line_is_a_status_in_the_dashboard_s_own_words(self):
        said = words().party_panel
        for number in range(1, 6):
            create_character(self.player, name=f"Recruit {number}")
        create_character(self.player, name="Tarn")

        def status(query: str) -> str:
            body = self.client.get(self.url("addable_picker"), {"q": query})
            line = found_in(
                r'<p class="picker-status" data-picker-status role="status">.*?</p>',
                body.content.decode(),
            )
            return " ".join(re.sub(r"<[^>]+>", "", line).split())

        self.assertEqual(status(""), said.addable_count.format(count=6))
        self.assertEqual(
            status("Recruit"), said.addable_matching.format(count=5, query="Recruit")
        )
        self.assertEqual(
            status("tarn"), said.addable_matching.format(count=1, query="tarn")
        )
        self.assertEqual(status("zzz"), said.addable_none.format(query="zzz"))
        # Nothing typed and nobody left (the last was added in another tab):
        # there is no search to say nothing matched.
        Character.objects.filter(name__startswith="Recruit").update(is_deleted=True)
        Character.objects.filter(name="Tarn").update(is_deleted=True)
        self.assertEqual(status(""), said.nothing_to_add)
        self.assertEqual(status("   "), said.nothing_to_add)
        self.assertEqual(status("zzz"), said.addable_none.format(query="zzz"))
        self.assertEqual(status("<b>"), escape(said.addable_none.format(query="<b>")))

    def test_the_search_finds_by_character_name_or_by_player(self):
        tarn = create_character(self.player, name="Tarn")
        other = self.create_player(username="second-player")
        vessa = create_character(other, name="Vessa")
        self.assertEqual(self.found("tar"), [str(tarn.pk)])
        self.assertEqual(self.found("second-pl"), [str(vessa.pk)])
        self.assertEqual(set(self.found("table-player")), {str(tarn.pk)})
        self.assertContains(
            self.client.get(self.url("addable_picker"), {"q": "tar"}),
            self.url("party_add"),
        )

    def test_the_search_offers_only_who_the_party_page_would(self):
        """Members, the incomplete and the deleted are not found; everybody
        the party page's own rule would add is."""
        create_character(self.player, name="Search Unfinished", fatigue_roll=None)
        create_character(self.player, name="Search Deleted", is_deleted=True)
        private = create_character(self.player, name="Search Private")
        self.assertEqual(self.found("Kael"), [])
        self.assertEqual(self.found("Search"), [str(private.pk)])
        self.assertEqual(
            {int(found) for found in self.found("a")},
            set(
                addable_rows(self.game_master, self.party)
                .filter(name__icontains="a")
                .values_list("pk", flat=True)
            )
            | set(
                addable_rows(self.game_master, self.party)
                .filter(user__username__icontains="a")
                .values_list("pk", flat=True)
            ),
        )

    @override_settings(EXPEDITION_ADD_SEARCH_RESULTS=3)
    def test_the_list_is_a_short_page_and_grows_a_page_at_a_time(self):
        made = [
            create_character(self.player, name=f"Recruit {number}")
            for number in range(1, 6)
        ]
        newest_first = [str(character.pk) for character in reversed(made)]
        said = words().party_panel
        for query in ("", "Recruit"):
            with self.subTest(query=query):
                self.assertEqual(self.found(query), newest_first[:3])
                first = self.client.get(
                    self.url("addable_picker"), {"q": query}
                ).content.decode()
                # One button for more, naming the next page, and no pager.
                self.assertIn(
                    '<button type="button" class="button secondary picker-more" '
                    f'data-picker-more="2" data-focus-key="picker-more">{escape(said.more_button)}</button>',
                    first,
                )
                self.assertNotIn("picker-pager", first)
                second = self.client.get(
                    self.url("addable_picker"), {"q": query, "page": "2"}
                ).content.decode()
                self.assertEqual(
                    re.findall(r'name="character_id" value="(\d+)"', second),
                    newest_first[3:],
                )
                # The last page offers no more, and says how many in all.
                self.assertNotIn("data-picker-more", second)
                self.assertIn(
                    "5", found_in(r"<p class=\"picker-status\".*?</p>", second)
                )

    def test_the_search_is_read_only(self):
        create_character(self.player, name="Tarn")
        before = (self.kinds(), self.party.memberships.count())
        self.found("Tarn")
        self.assertEqual((self.kinds(), self.party.memberships.count()), before)
        self.assertEqual(
            self.client.post(self.url("addable_picker"), {"q": "Tarn"}).status_code,
            405,
        )

    @with_fixed_wording
    def test_with_nobody_left_to_add_the_panel_says_so_and_has_no_search(self):
        content = main_of(self.page().content.decode())
        self.assertIn("party_panel.nothing_to_add", content)
        self.assertNotIn('id="expedition-character-filter"', content)
        # Create a character is there still: one press makes one.
        self.assertIn(f'action="{self.url("expedition_create_character")}"', content)

    def test_the_add_picker_is_gone_with_the_party_or_the_expedition(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        self.assertEqual(self.client.get(self.url("addable_picker")).status_code, 404)


class SheetDrawerTest(ExpeditionTestCase):
    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def test_the_drawer_is_the_panel_s_sheet_without_a_session_s_controls(self):
        response = self.client.get(self.url("member_sheet", self.kael.pk))
        self.assertTemplateUsed(response, "gm/_panel_sheet.html")
        self.assertEqual(response.context["sheet"].pk, self.kael.pk)
        content = response.content.decode()
        self.assertIn(reverse("characters:edit", args=[self.kael.pk]), content)
        self.assertIn("gm-sheet-attributes", content)
        self.assertNotIn("gm-sheet-detach", content)
        self.assertNotIn("data-popout-item", content)

    def test_the_sheet_of_someone_who_is_not_a_member_is_not_found(self):
        stranger = create_character(self.player, name="Stranger")
        self.assertEqual(
            self.client.get(self.url("member_sheet", stranger.pk)).status_code, 404
        )
        Character.objects.filter(pk=self.kael.pk).update(is_deleted=True)
        self.assertEqual(
            self.client.get(self.url("member_sheet", self.kael.pk)).status_code, 404
        )


class EndpointTest(ExpeditionTestCase):
    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def test_a_change_to_one_member_answers_with_that_member_s_card_and_the_log(self):
        """And nothing else of the party panel: a figure being typed on
        another member's card, or a name in the search, is not drawn over."""
        target = self.fatigue - 4
        response = self.post_json(
            self.url("member_pools", self.kael.pk), {"fatigue": target}
        )
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertTrue(answer["success"])
        self.assertEqual(set(answer["panels"]), set(CARD_CHANGE_PANELS))
        self.assertEqual(set(answer["cards"]), {member_card_name(self.kael.pk)})
        # What the change did, for the page's live status: the line it wrote.
        self.assertEqual(
            answer["said"], self.expedition.events.get(kind=KIND_POOLS).message
        )
        card = answer["cards"][member_card_name(self.kael.pk)]
        self.assertIn(f"{target}/{self.fatigue}", card)
        # One card, whole: it is put in the place of the one on the page.
        self.assertTrue(card.strip().startswith("<li "))
        self.assertTrue(card.strip().endswith("</li>"))
        self.assertEqual(card.count("data-expedition-card="), 1)
        self.assertIn(f'data-expedition-card="{member_card_name(self.kael.pk)}"', card)
        self.assertNotIn(self.mira.name, card)
        self.assertIn(
            escape(self.expedition.events.get(kind=KIND_POOLS).message),
            answer["panels"][PANEL_LOG],
        )

    def test_a_member_gone_before_the_card_was_drawn_answers_with_no_card(self):
        """Removed on another page between the change and the answer: the
        change stands and is said, and there is no card to send."""
        change = services.set_member_pools

        def set_then_removed(*args, **kwargs):
            event = change(*args, **kwargs)
            self.party.memberships.filter(character=self.kael).delete()
            return event

        with patch.object(services, "set_member_pools", side_effect=set_then_removed):
            response = self.post_json(
                self.url("member_pools", self.kael.pk), {"fatigue": 1}
            )
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(answer["cards"], {})
        self.assertEqual(set(answer["panels"]), set(CARD_CHANGE_PANELS))
        self.assertTrue(answer["said"])

    def test_every_change_to_one_member_answers_with_that_card_alone(self):
        Character.objects.filter(pk=self.mira.pk).update(
            fatigue_damage=self.fatigue * 2
        )
        mira = member_card_name(self.mira.pk)
        steps = (
            ("member_survival_save", {"turn": "0", "saves": "0"}),
            ("member_mark_dead", {"cause": "a fall"}),
            ("member_revive", {}),
            ("member_pools", {"fatigue": 1, "body": 1}),
        )
        for name, body in steps:
            # The save is made, on dice named here: left to the dice she
            # sometimes died of it, and marking the dead dead is refused.
            with self.subTest(change=name), survival_save_showing(1, 1, 1):
                response = self.post_json(self.url(name, self.mira.pk), body)
                self.assertEqual(response.status_code, 200)
                answer = response.json()
                self.assertEqual(set(answer["cards"]), {mira})
                self.assertEqual(set(answer["panels"]), set(CARD_CHANGE_PANELS))
                self.assertIn(
                    escape(answer["said"]),
                    without_colour(answer["panels"][PANEL_LOG]),
                )

    def test_a_change_to_the_roster_answers_with_the_party_panel_and_the_log(self):
        tarn = create_character(self.player, name="Tarn")
        added = self.post_json(self.url("party_add"), {"character_id": tarn.pk}).json()
        self.assertEqual(set(added["panels"]), PARTY_CHANGE)
        self.assertNotIn("cards", added)
        removed = self.post_json(self.url("party_remove", tarn.pk), {}).json()
        self.assertEqual(set(removed["panels"]), PARTY_CHANGE)

    def test_add_and_remove_change_the_party_s_roster(self):
        tarn = create_character(self.player, name="Tarn")
        added = self.post_json(self.url("party_add"), {"character_id": tarn.pk})
        self.assertEqual(added.status_code, 200)
        self.assertTrue(self.party.memberships.filter(character=tarn).exists())

        removed = self.post_json(self.url("party_remove", tarn.pk), {})
        self.assertEqual(removed.status_code, 200)
        self.assertFalse(self.party.memberships.filter(character=tarn).exists())
        self.assertEqual(
            self.kinds(), [KIND_STARTED, KIND_MEMBER_ADDED, KIND_MEMBER_REMOVED]
        )

    def test_mark_dead_and_revive(self):
        dead = self.post_json(
            self.url("member_mark_dead", self.kael.pk), {"cause": "a fall"}
        )
        self.assertEqual(dead.status_code, 200)
        self.kael.refresh_from_db()
        self.assertFalse(self.kael.is_alive)
        revived = self.post_json(self.url("member_revive", self.kael.pk), {})
        self.assertEqual(revived.status_code, 200)
        self.kael.refresh_from_db()
        self.assertTrue(self.kael.is_alive)
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_DEATH, KIND_REVIVE])

    @with_fixed_wording
    def test_refusals_are_400_in_words_and_change_nothing(self):
        cases = [
            (self.url("member_pools", self.kael.pk), {"fatigue": "lots"}),
            (self.url("member_pools", self.kael.pk), {"body": self.body + 1}),
            (self.url("member_pools", self.kael.pk), {}),
            (self.url("member_mark_dead", self.kael.pk), {"cause": ""}),
            (self.url("member_mark_dead", self.kael.pk), {"cause": 7}),
            (self.url("member_survival_save", self.kael.pk), {}),
            (self.url("member_revive", self.kael.pk), {}),
            (self.url("party_add"), {"character_id": self.kael.pk}),
            (self.url("party_add"), {"character_id": "Kael"}),
            (self.url("party_add"), {}),
        ]
        for url, body in cases:
            with self.subTest(url=url, body=body):
                response = self.post_json(url, body)
                self.assertEqual(response.status_code, 400)
                self.assertTrue(response.json()["error"])
        # A pool that is no number is refused as the sheet's own control
        # refuses it: one reader for both (characters' pool_value).
        with self.assertRaises(CharacterChangeError) as sheet_refusal:
            pool_value({"fatigue": "lots"}, "fatigue")
        self.assertEqual(
            self.post_json(
                self.url("member_pools", self.kael.pk), {"fatigue": "lots"}
            ).json()["error"],
            str(sheet_refusal.exception),
        )
        self.kael.refresh_from_db()
        self.assertEqual(self.kael.fatigue_damage, 0)
        self.assertTrue(self.kael.is_alive)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_body_that_is_not_a_json_object_is_refused(self):
        urls = (
            self.url("member_pools", self.kael.pk),
            self.url("member_mark_dead", self.kael.pk),
            self.url("party_add"),
        )
        for url in urls:
            for raw in ("[1, 2]", "not json", '"text"'):
                with self.subTest(url=url, body=raw):
                    response = self.client.post(
                        url, raw, content_type="application/json"
                    )
                    self.assertEqual(response.status_code, 400)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_dying_member_s_save_is_rolled_and_its_card_comes_back(self):
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.fatigue * 2
        )
        # The button as drawn says the turn and the saves its page shows.
        form = found_in(
            rf'<form[^>]*{re.escape(self.url("member_survival_save", self.kael.pk))}".*?</form>',
            self.client.get(self.url("dashboard")).content.decode(),
        )
        shown = form_fields(form)
        self.assertEqual(shown, {"turn": "0", "saves": "0"})
        with survival_save_showing(1, 1, 1):
            response = self.post_json(
                self.url("member_survival_save", self.kael.pk), shown
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            set(response.json()["cards"]), {member_card_name(self.kael.pk)}
        )
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_SURVIVAL_SAVE])
        # The card that comes back shows the save it has now seen.
        card = response.json()["cards"][member_card_name(self.kael.pk)]
        self.assertIn('name="saves" value="1"', card)

    def test_a_second_press_of_a_save_s_button_as_first_drawn_rolls_nothing(self):
        """One press of a seen page is one save. The party panel's button,
        pressed twice as it was first drawn (a double press, or a second
        tab), rolls once: the second is refused, with the page drawn again
        showing the save it had not seen. Pressed there, a further save is
        the Game Master's to call."""
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.fatigue * 2
        )
        url = self.url("member_survival_save", self.kael.pk)
        as_drawn = {"turn": "0", "saves": "0"}
        with survival_save_showing(1, 1, 1):
            self.assertEqual(self.post_json(url, as_drawn).status_code, 200)
            again = self.post_json(url, as_drawn)
            answer = self.assert_refused(
                again,
                words().refusals.save_moved_on.format(name="Kael"),
                ACTION_PANELS,
            )
            self.assertEqual(self.kinds(), [KIND_STARTED, KIND_SURVIVAL_SAVE])
            self.assertIn('name="saves" value="1"', answer["panels"][PANEL_PARTY])
            # A page that said nothing of what it showed rolls nothing either.
            for body in ({}, {"turn": "0"}, {"saves": "1"}):
                with self.subTest(body=body):
                    self.assert_refused(
                        self.post_json(url, body), words().refusals.nothing_seen
                    )
            for body in (
                {"turn": "1", "saves": "1"},
                {"turn": "0", "saves": "2"},
                {"turn": "0", "saves": True},
                {"turn": "0", "saves": 1.0},
                {"turn": "0", "saves": "9" * 5000},
                {"turn": "zero", "saves": "1"},
            ):
                with self.subTest(body=body):
                    self.assertEqual(self.post_json(url, body).status_code, 409)
            self.assertEqual(self.kinds(), [KIND_STARTED, KIND_SURVIVAL_SAVE])
            # From the page as it now is, another save is rolled.
            further = self.post_json(url, {"turn": "0", "saves": "1"})
            self.assertEqual(further.status_code, 200)
        self.assertEqual(
            self.kinds(), [KIND_STARTED, KIND_SURVIVAL_SAVE, KIND_SURVIVAL_SAVE]
        )
        bad = self.client.post(url, data="not json", content_type="application/json")
        self.assertEqual(bad.status_code, 400)

    def test_a_right_lost_before_the_service_ran_is_still_a_403(self):
        """The service asks again who is asking; its refusal is answered as
        the endpoint's own is."""
        with patch.object(services, "set_member_pools", side_effect=PermissionDenied):
            response = self.post_json(
                self.url("member_pools", self.kael.pk), {"fatigue": 1}
            )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            response.json()["error"],
            words().refusals.game_master_only,
        )

    def test_someone_who_is_not_a_member_is_404_on_every_row_endpoint(self):
        """One expedition cannot set another's pools, or a stranger's."""
        other_party = Party.objects.create(name="The Others", owner=self.player)
        theirs = create_character(self.player, name="Theirs")
        PartyMembership.objects.create(party=other_party, character=theirs)
        services.create_expedition(self.game_master, "Elsewhere", other_party)
        stranger = create_character(self.player, name="Stranger")
        bodies = {
            "member_pools": {"fatigue": 1},
            "member_survival_save": {},
            "member_mark_dead": {"cause": "a fall"},
            "member_revive": {},
            "party_remove": {},
        }
        for character in (theirs, stranger):
            for name, body in bodies.items():
                with self.subTest(endpoint=name, character=character.name):
                    response = self.post_json(self.url(name, character.pk), body)
                    self.assertEqual(response.status_code, 404)
                    self.assertEqual(
                        response.json()["error"], words().refusals.not_found
                    )
            character.refresh_from_db()
            self.assertEqual(character.fatigue_damage, 0)
            self.assertTrue(character.is_alive)
        self.assertTrue(other_party.memberships.filter(character=theirs).exists())
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_missing_or_deleted_expedition_is_404(self):
        missing = reverse("expeditions:member_pools", args=[999999, self.kael.pk])
        self.assertEqual(self.post_json(missing, {"fatigue": 1}).status_code, 404)
        services.delete_expedition(self.expedition.pk, self.game_master)
        response = self.post_json(
            self.url("member_pools", self.kael.pk), {"fatigue": 1}
        )
        self.assertEqual(response.status_code, 404)

    def test_adding_a_character_nobody_may_add_is_404(self):
        unfinished = create_character(self.player, name="Unfinished", fatigue_roll=None)
        for character_id in (unfinished.pk, 999999):
            with self.subTest(character_id=character_id):
                response = self.post_json(
                    self.url("party_add"), {"character_id": character_id}
                )
                self.assertEqual(response.status_code, 404)

    def test_an_ended_expedition_refuses_every_change(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        response = self.post_json(
            self.url("member_pools", self.kael.pk), {"fatigue": 1}
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], words().refusals.ended)

    def test_a_long_log_says_how_much_it_shows(self):
        for _line in range(LOG_LINES_SHOWN):
            self.post_json(
                self.url("member_pools", self.kael.pk), {"fatigue": self.fatigue}
            )
        response = self.post_json(
            self.url("member_pools", self.kael.pk), {"fatigue": self.fatigue - 1}
        )
        panel = response.json()["panels"][PANEL_LOG]
        self.assertIn(
            words().log.shown.format(shown=LOG_LINES_SHOWN, total=LOG_LINES_SHOWN + 2),
            panel,
        )


class ChoosePartyAsksFirstTest(ExpeditionTestCase):
    """One press would tie the expedition to a real party, another group's
    perhaps, and nothing here undoes it: the form asks first."""

    def test_the_form_carries_the_question_for_the_party_chosen(self):
        self.login_as(self.game_master)
        Expedition.objects.filter(pk=self.expedition.pk).update(party=None)
        content = main_of(self.client.get(self.url("dashboard")).content.decode())
        form = re.search(r"<form[^>]*expedition-choose-party[^>]*>", content)
        assert form is not None
        said = words().dashboard
        self.assertIn("data-expedition-choose-party", form.group())
        self.assertIn(
            f'data-expedition-confirm-sentence="{escape(said.choose_party_confirm)}"',
            form.group(),
        )
        self.assertIn(
            f'data-expedition-confirm-label="{escape(said.choose_party_button)}"',
            form.group(),
        )
        # The party's name is filled in by the page from the list's choice.
        self.assertIn("{party}", said.choose_party_confirm)


class LifecyclePostsTest(ExpeditionTestCase):
    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def test_reopen_lands_on_the_dashboard_and_the_expedition_is_under_way(self):
        self.client.post(self.url("end"))
        self.assertRedirects(
            self.client.post(self.url("reopen")), self.url("dashboard")
        )
        self.expedition.refresh_from_db()
        self.assertTrue(self.expedition.is_under_way)
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_ENDED, KIND_REOPENED])
        # Reopening what is under way changes nothing and lands on the page.
        self.assertRedirects(
            self.client.post(self.url("reopen")), self.url("dashboard")
        )
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_ENDED, KIND_REOPENED])

    def test_an_ended_expedition_offers_reopen_and_one_under_way_does_not(self):
        under_way = main_of(self.client.get(self.url("dashboard")).content.decode())
        self.assertNotIn(self.url("reopen"), under_way)
        self.assertIn(self.url("end"), under_way)
        self.client.post(self.url("end"))
        ended = main_of(self.client.get(self.url("dashboard")).content.decode())
        self.assertIn(f'action="{self.url("reopen")}"', ended)
        self.assertNotIn(f'action="{self.url("end")}"', ended)
        self.assertIn(
            f'data-confirm="{escape(words().dashboard.reopen_confirm)}"', ended
        )
        # Reopened, the controls an ended expedition lacks are back.
        self.client.post(self.url("reopen"))
        again = main_of(self.client.get(self.url("dashboard")).content.decode())
        for back in (self.url("days"), "data-update-url", 'id="expedition-name"'):
            with self.subTest(back=back):
                self.assertIn(back, again)

    def test_end_lands_on_the_dashboard_and_delete_on_the_list(self):
        self.assertRedirects(self.client.post(self.url("end")), self.url("dashboard"))
        # Ending twice changes nothing and lands on the same page.
        self.assertRedirects(self.client.post(self.url("end")), self.url("dashboard"))
        self.assertRedirects(
            self.client.post(self.url("delete")), reverse("expeditions:list")
        )
        self.assertRedirects(
            self.client.post(self.url("restore")), self.url("dashboard")
        )

    def test_a_missing_expedition_is_404(self):
        for name in ("end", "reopen", "delete", "restore", "party_choose"):
            with self.subTest(post=name):
                url = reverse(f"expeditions:{name}", args=[999999])
                self.assertEqual(self.client.post(url).status_code, 404)
        # A party that stands, named for an expedition that is not there.
        missing = reverse("expeditions:party_choose", args=[999999])
        self.assertEqual(
            self.client.post(missing, {"party": str(self.party.pk)}).status_code, 404
        )


class NothingKeptInThePageTest(ExpeditionTestCase):
    """The answer's party panel is the page's own, drawn from the records."""

    def test_what_an_answer_carries_is_what_the_page_draws(self):
        self.login_as(self.game_master)
        answer = self.post_json(
            self.url("member_pools", self.kael.pk), {"fatigue": self.fatigue - 3}
        ).json()
        page = self.client.get(self.url("dashboard")).content.decode()

        def without_tokens(markup):
            return [
                line.strip()
                for line in markup.splitlines()
                if line.strip() and "csrfmiddlewaretoken" not in line
            ]

        card = without_tokens(answer["cards"][member_card_name(self.kael.pk)])
        page_lines = without_tokens(page)
        self.assertTrue(card)
        self.assertTrue(all(line in page_lines for line in card))
        # And the roster's own answer is the panel the page draws.
        tarn = create_character(self.player, name="Tarn")
        added = self.post_json(self.url("party_add"), {"character_id": tarn.pk}).json()
        page_lines = without_tokens(
            self.client.get(self.url("dashboard")).content.decode()
        )
        panel = without_tokens(added["panels"][PANEL_PARTY])
        self.assertTrue(panel)
        self.assertTrue(all(line in page_lines for line in panel))
        self.assertIsInstance(json.dumps(answer), str)


class DaysAndNotesPageTest(ExpeditionTestCase):
    """The day count, the notes and the name box as the dashboard draws them."""

    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def page(self):
        return self.client.get(self.url("dashboard"))

    def content(self) -> str:
        return main_of(self.page().content.decode())

    def set_on_the_record(self, **fields):
        Expedition.objects.filter(pk=self.expedition.pk).update(**fields)

    def test_the_count_shown_is_the_record_s(self):
        self.set_on_the_record(days_in_wilderness=17)
        content = self.content()
        self.assertInHTML(
            '<p class="expedition-days-count" id="expedition-days-count">17</p>',
            content,
        )
        # The box that sets it starts from the same figure.
        self.assertRegex(content, r'name="days"[^>]*\bvalue="17"')
        self.assertIn(f'max="{MAX_DAYS_IN_WILDERNESS}"', content)

    def test_there_is_a_day_more_and_no_day_fewer(self):
        """A day added by mistake is taken back by Undo (Spencer,
        2026-12-23): the panel's only step is one day more, and the one
        form that sends a step sends that."""
        for days in (0, 1):
            with self.subTest(days=days):
                self.set_on_the_record(days_in_wilderness=days)
                content = self.content()
                more = re.search(r"<button[^>]*expedition-days-more[^>]*>", content)
                assert more is not None
                self.assertNotIn(" disabled", more.group())
                self.assertEqual(
                    re.findall(r'name="step" value="([^"]*)"', content),
                    [str(day_count.DAY_STEP)],
                )

    def test_at_the_most_days_there_is_no_day_to_add(self):
        self.set_on_the_record(days_in_wilderness=MAX_DAYS_IN_WILDERNESS)
        more = re.search(r"<button[^>]*expedition-days-more[^>]*>", self.content())
        assert more is not None
        self.assertIn(" disabled", more.group())

    def test_the_notes_are_shown_in_their_box_as_text(self):
        notes = "The ford is out </textarea><script>alert(1)</script> & more"
        self.set_on_the_record(notes=notes)
        content = self.content()
        self.assertIn(escape(notes), content)
        self.assertNotIn("<script>alert(1)</script>", content)
        self.assertIn(f'maxlength="{NOTES_MAX_LENGTH}"', content)

    def test_a_first_blank_line_of_the_notes_survives_the_page(self):
        """A browser drops one line break after the box's opening tag, so
        the page writes one of its own ahead of the notes."""
        self.set_on_the_record(notes="\nsecond line")
        self.assertRegex(self.content(), r"<textarea[^>]*>\n\nsecond line</textarea>")

    def test_the_boxes_that_save_themselves_say_where_and_what(self):
        response = self.page()
        content = main_of(response.content.decode())
        self.assertIn(f'data-update-url="{self.url("update_field")}"', content)
        self.assertEqual(content.count('class="autosave"'), 2)
        self.assertIn('data-field="notes"', content)
        self.assertIn('data-field="name"', content)
        self.assertRegex(content, r'id="expedition-name"[^>]*value="Into the Hills"')
        longest = Expedition._meta.get_field("name").max_length
        self.assertRegex(content, rf'id="expedition-name"[^>]*maxlength="{longest}"')
        # The name is the players' to read; the box says so, as the form
        # that starts an expedition does.
        self.assertIn(escape(words().create_page.name_note), content)
        self.assertIn(words().dashboard.saves_note, content)

    def test_the_page_is_not_kept_by_the_browser(self):
        """Stepping back to it asks the server, so the pools, the count and
        the notes shown are the ones the records hold."""
        self.assertIn("no-store", self.page()["Cache-Control"])

    def test_the_name_is_marked_wherever_a_rename_repaints_it(self):
        self.assertInHTML(
            "<h1 data-expedition-name>Into the Hills</h1>", self.content()
        )

    def test_no_box_of_a_panel_is_refilled_by_the_browser(self):
        """A figure typed and not sent must not come back after a reload as
        if the record held it: every box a panel's form sends says so."""
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=1)
        (wolf,) = self.stand()
        forms = "".join(
            re.findall(
                r"<form[^>]*data-expedition-action.*?</form>", self.content(), re.S
            )
        )
        boxes = re.findall(r'<input type="(?:number|text)"[^>]*>', forms)
        attacks = len(wolf.stats[ATTACKS])
        # Fatigue, Body and the cause of death for each of two members; the
        # day count; the beast's name, who to add and the three counts of
        # the encounters panel; a monster's Fatigue, Body, name and the
        # cause of its death; and its Refine form: a box for each whole
        # number of its stat block, and a name and a damage for each attack
        # and for the spare one. And the rolls for initiative the two members
        # and the monster owe.
        self.assertEqual(
            len(boxes), 6 + 1 + 5 + 4 + len(NUMBER_LEASTS) + 2 * (attacks + 1) + 3
        )
        for box in boxes:
            with self.subTest(box=box):
                self.assertIn('autocomplete="off"', box)
        # A list chosen from is put back by a browser as a box is: the days
        # panel's terrain; the encounters panel's terrain, the kind and the
        # difficulty; on the Refine form the armour tier and each attack's
        # weapon class; and the combat workbench's Select actor and Select
        # target.
        selects = re.findall(r"<select[^>]*>", self.content())
        self.assertEqual(len(selects), 1 + 3 + 1 + attacks + 1 + 2)
        for select in selects:
            with self.subTest(select=select):
                self.assertIn('autocomplete="off"', select)
        # And so is a longer text: the special abilities.
        (abilities,) = re.findall(r"<textarea[^>]*>", forms)
        self.assertIn('autocomplete="off"', abilities)

    def test_the_questions_before_ending_and_deleting_are_the_configured_ones(self):
        content = self.content()
        said = words().dashboard
        self.assertIn(f'data-confirm="{escape(said.end_confirm)}"', content)
        self.assertIn(f'data-confirm="{escape(said.delete_confirm)}"', content)

    def test_an_ended_expedition_shows_its_count_and_notes_and_changes_neither(self):
        self.set_on_the_record(
            days_in_wilderness=5, notes="first line\n\nlast <b>line</b>"
        )
        services.end_expedition(self.expedition.pk, self.game_master)
        response = self.page()
        content = main_of(response.content.decode())
        self.assertInHTML(
            '<p class="expedition-days-count" id="expedition-days-count">5</p>',
            content,
        )
        self.assertIn("first line", content)
        self.assertIn(escape("last <b>line</b>"), content)
        self.assertNotIn("<b>line</b>", content)
        for gone in (
            "data-update-url",
            'class="autosave"',
            "<textarea",
            'id="expedition-name"',
            self.url("days"),
            "expedition-days-more",
        ):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, content)

    def test_an_ended_expedition_with_no_notes_says_so(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        self.assertIn(words().notes_panel.none, self.content())


class DaysEndpointTest(ExpeditionTestCase):
    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def days(self) -> int:
        self.expedition.refresh_from_db()
        return self.expedition.days_in_wilderness

    def out_of_range(self) -> str:
        return words().refusals.days_out_of_range.format(maximum=MAX_DAYS_IN_WILDERNESS)

    def test_a_step_answers_with_the_count_and_the_line_it_wrote(self):
        response = self.post_days({"step": "1"})
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(self.days(), 1)
        # The count's own panel and the log: the party, where a figure may
        # be half typed, is not sent and so is not drawn again.
        self.assertEqual(set(answer["panels"]), DAYS_CHANGE)
        self.assertNotIn("cards", answer)
        line = self.expedition.events.get(kind=KIND_DAYS).message
        self.assertEqual(answer["said"], line)
        self.assertInHTML(
            '<p class="expedition-days-count" id="expedition-days-count">1</p>',
            answer["panels"][PANEL_DAYS],
        )
        self.assertIn(escape(line), answer["panels"][PANEL_LOG])

    def test_a_step_is_read_as_the_page_s_form_sends_it_or_as_a_number(self):
        for sent, expected in (("1", 1), (1, 2)):
            with self.subTest(sent=sent):
                response = self.post_days({"step": sent})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(self.days(), expected)

    def test_a_whole_number_off_a_body_is_read_however_long_it_is(self):
        """``int`` refuses a run of thousands of digits, in nobody's words.
        One that long is read as a number past every range instead."""
        from expeditions.views import WHOLE_NUMBER_DIGITS, whole_number

        past = 10**WHOLE_NUMBER_DIGITS
        for given, read in (
            ("7", 7),
            (" -3 ", -3),
            ("+12", 12),
            ("0", 0),
            ("9" * WHOLE_NUMBER_DIGITS, 10**WHOLE_NUMBER_DIGITS - 1),
            # The sign is no digit: the longest run is as long below nothing.
            ("-" + "9" * WHOLE_NUMBER_DIGITS, 1 - 10**WHOLE_NUMBER_DIGITS),
            ("9" * (WHOLE_NUMBER_DIGITS + 1), past),
            ("-" + "9" * (WHOLE_NUMBER_DIGITS + 1), -past),
            ("+" + "1" * 5000, past),
            ("-" + "1" * 5000, -past),
            # Anything else as it came, for the service to refuse.
            (7, 7),
            (True, True),
            (None, None),
            ("", ""),
            ("seven", "seven"),
            ("1.5", "1.5"),
            ("--1", "--1"),
            (1.5, 1.5),
        ):
            with self.subTest(given=str(given)[:24]):
                found = whole_number(given)
                self.assertEqual(found, read)
                self.assertIs(type(found), type(read))

    def test_the_count_is_set_outright(self):
        for sent, expected in (("12", 12), (3, 3), ("0", 0)):
            with self.subTest(sent=sent):
                response = self.post_days({"days": sent})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(self.days(), expected)
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_DAYS, KIND_DAYS, KIND_DAYS])

    def test_a_step_that_is_not_one_day_is_refused_in_words(self):
        for sent in (
            "2",
            "0",
            "-1",
            -1,
            "+1",
            " 1",
            "1.0",
            1.0,
            2,
            True,
            None,
            "",
            "x",
            [1],
            {},
        ):
            with self.subTest(sent=sent):
                response = self.post_days({"step": sent})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.json()["error"], words().day_encounters.step_unknown
                )
        self.assertEqual(self.days(), 0)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_count_that_is_no_count_is_refused_in_words(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(days_in_wilderness=4)
        for sent in (
            "",
            "x",
            "-1",
            -1,
            "1.5",
            1.5,
            "²",
            "٣",
            True,
            None,
            [3],
            str(MAX_DAYS_IN_WILDERNESS + 1),
            "9" * 400,
        ):
            with self.subTest(sent=str(sent)[:12]):
                response = self.post_days({"days": sent})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], self.out_of_range())
        nothing = self.post_json(self.url("days"), {})
        self.assertEqual(nothing.status_code, 400)
        self.assertEqual(nothing.json()["error"], self.out_of_range())
        self.assertEqual(self.days(), 4)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_count_below_none_is_refused_and_says_the_range(self):
        response = self.post_days({"days": "-1"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], self.out_of_range())

    def test_the_count_set_to_what_it_is_is_said_plainly_and_is_no_refusal(self):
        self.post_days({"days": "3"})
        response = self.post_days({"days": "3"})
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertIs(answer["success"], True)
        self.assertNotIn("error", answer)
        self.assertEqual(answer["said"], words().days_panel.already.format(days=3))
        # Its panel is drawn again, so the box shows the record's figure,
        # and the log is not: nothing was written to it.
        self.assertEqual(set(answer["panels"]), DAYS_ALONE)
        self.assertInHTML(
            '<p class="expedition-days-count" id="expedition-days-count">3</p>',
            answer["panels"][PANEL_DAYS],
        )
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_DAYS])

    def assert_stale(self, response, count: int) -> None:
        """Refused as a count gone stale: nothing written, and the days
        panel drawn again showing the record's count."""
        self.assertEqual(response.status_code, 409)
        answer = response.json()
        self.assertIs(answer["success"], False)
        self.assertEqual(
            answer["error"], words().days_panel.changed_since.format(days=count)
        )
        self.assertEqual(set(answer["panels"]), DAYS_ALONE)
        self.assertInHTML(
            f'<p class="expedition-days-count" id="expedition-days-count">{count}</p>',
            answer["panels"][PANEL_DAYS],
        )
        self.assertRegex(
            answer["panels"][PANEL_DAYS], rf'name="seen_days" value="{count}"'
        )

    def test_a_step_sent_twice_counts_one_day(self):
        """A press repeated after its answer was lost carries the count the
        page showed before the first, and is refused."""
        body = {
            "step": "1",
            views.DAYS_SEEN: self.shown_days(),
            views.DAYS_SEEN_TERRAIN: self.shown_terrain(),
        }
        self.assertEqual(self.post_json(self.url("days"), body).status_code, 200)
        self.assert_stale(self.post_json(self.url("days"), body), 1)
        self.assertEqual(self.days(), 1)
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_DAYS])

    def test_a_count_set_from_a_stale_tab_is_refused(self):
        self.post_days({"days": "5"})
        stale = self.post_json(
            self.url("days"),
            {
                "days": "2",
                views.DAYS_SEEN: 0,
                views.DAYS_SEEN_TERRAIN: STARTING_TERRAIN,
            },
        )
        self.assert_stale(stale, 5)
        self.assertEqual(self.days(), 5)
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_DAYS])

    def test_a_day_post_with_no_count_seen_is_refused_as_stale(self):
        """A count that is not the record's is a page gone stale, whatever
        was sent for it. A page that sent none at all is refused too, in
        the sentence every press that says nothing of its page gets."""
        terrain_seen = {views.DAYS_SEEN_TERRAIN: STARTING_TERRAIN}
        for change in ({"step": "1"}, {"days": "3"}):
            with self.subTest(seen="none sent", change=change):
                self.assert_refused(
                    self.post_json(self.url("days"), {**change, **terrain_seen}),
                    words().refusals.nothing_seen,
                )
        for seen in (
            {views.DAYS_SEEN: ""},
            {views.DAYS_SEEN: "x"},
            # Neither is a count a page was shown, though Python holds each
            # equal to 1; nor is a run of digits too long to be a number.
            {views.DAYS_SEEN: True},
            {views.DAYS_SEEN: 1.0},
            {views.DAYS_SEEN: "9" * 5000},
        ):
            for change in ({"step": "1"}, {"days": "3"}):
                with self.subTest(seen=seen, change=change):
                    self.assert_stale(
                        self.post_json(
                            self.url("days"), {**change, **seen, **terrain_seen}
                        ),
                        0,
                    )
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def assert_terrain_stale(self, response) -> None:
        """Refused as a terrain gone stale: the days panel drawn again
        showing the record's terrain."""
        self.assertEqual(response.status_code, 409)
        answer = response.json()
        self.assertIs(answer["success"], False)
        self.assertEqual(answer["error"], words().days_panel.terrain_changed_since)
        self.assertEqual(set(answer["panels"]), DAYS_ALONE)
        self.assertIn(
            f'name="seen_terrain" value="{self.shown_terrain()}"',
            answer["panels"][PANEL_DAYS],
        )

    def test_a_change_from_a_terrain_set_since_in_another_tab_is_refused(self):
        """Tab A shows the first terrain; tab B sets the second; every
        change tab A asks for is refused, and no day is counted or
        checked in a terrain tab A never showed. Neither is the terrain
        the expedition starts on, so each is a change."""
        first, second = TERRAINS[1], TERRAINS[2]
        self.post_days({"terrain": first})
        tab_a = {views.DAYS_SEEN_TERRAIN: first}
        self.post_days({"terrain": second})
        with patch.object(day_count, "Roller", side_effect=AssertionError):
            for change in (
                {"step": "1", views.DAYS_SEEN: 0},
                {"days": "3", views.DAYS_SEEN: 0},
                {"terrain": first},
                {"terrain": TERRAINS[3]},
            ):
                with self.subTest(change=change):
                    self.assert_terrain_stale(
                        self.post_json(self.url("days"), {**change, **tab_a})
                    )
        self.assertEqual(self.days(), 0)
        self.assertEqual(self.shown_terrain(), second)
        self.assertEqual(
            self.kinds(), [KIND_STARTED, KIND_TERRAIN_SET, KIND_TERRAIN_SET]
        )

    def test_the_terrain_set_already_is_refused_when_the_page_did_not_show_it(self):
        """Asking for the terrain the record holds is no change only when
        the page showed it: from a page that sent none, or a stale one, it
        is refused like any other change."""
        first, second = TERRAINS[0], TERRAINS[1]
        self.post_days({"terrain": second})
        self.assert_terrain_stale(
            self.post_json(
                self.url("days"), {"terrain": second, views.DAYS_SEEN_TERRAIN: first}
            )
        )
        self.assert_refused(
            self.post_json(self.url("days"), {"terrain": second}),
            words().refusals.nothing_seen,
        )
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_TERRAIN_SET])

    def test_the_count_seen_is_read_as_the_form_sends_it_or_as_a_number(self):
        """The page's form sends the count it shows as text. Either is the
        count; neither is a page gone stale."""
        as_the_form = {views.DAYS_SEEN: "0", views.DAYS_SEEN_TERRAIN: STARTING_TERRAIN}
        self.assertEqual(
            self.post_json(self.url("days"), {"step": "1", **as_the_form}).status_code,
            200,
        )
        as_a_number = {views.DAYS_SEEN: 1, views.DAYS_SEEN_TERRAIN: STARTING_TERRAIN}
        self.assertEqual(
            self.post_json(self.url("days"), {"days": "4", **as_a_number}).status_code,
            200,
        )
        self.assertEqual(self.days(), 4)

    def test_a_day_post_with_no_terrain_seen_is_refused_as_stale(self):
        """A terrain that is not the record's is a page gone stale. A page
        that sent none at all (or null, which is none) is refused in the
        sentence every press that says nothing of its page gets."""
        changes = (
            {"step": "1", views.DAYS_SEEN: 0},
            {"days": "3", views.DAYS_SEEN: 0},
            {"terrain": TERRAINS[0]},
        )
        for change in changes:
            with self.subTest(seen=3, change=change):
                self.assert_terrain_stale(
                    self.post_json(
                        self.url("days"), {**change, views.DAYS_SEEN_TERRAIN: 3}
                    )
                )
            for seen in ({}, {views.DAYS_SEEN_TERRAIN: None}):
                with self.subTest(seen=seen, change=change):
                    self.assert_refused(
                        self.post_json(self.url("days"), {**change, **seen}),
                        words().refusals.nothing_seen,
                    )
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_the_panel_sends_the_count_it_shows_with_each_change(self):
        self.post_days({"days": "7"})
        content = self.client.get(self.url("dashboard")).content.decode()
        forms = re.findall(
            r'<form[^>]*action="' + re.escape(self.url("days")) + r'".*?</form>',
            content,
            re.S,
        )
        changes = [form for form in forms if 'name="terrain"' not in form]
        self.assertEqual(len(changes), 2)
        for form in changes:
            self.assertIn('name="seen_days" value="7"', form)
        # All three, the terrain's included, carry the terrain shown.
        self.post_days({"terrain": TERRAINS[1]})
        content = self.client.get(self.url("dashboard")).content.decode()
        forms = re.findall(
            r'<form[^>]*action="' + re.escape(self.url("days")) + r'".*?</form>',
            content,
            re.S,
        )
        self.assertEqual(len(forms), 3)
        for form in forms:
            self.assertIn(f'name="seen_terrain" value="{TERRAINS[1]}"', form)

    def test_a_body_that_is_not_json_is_refused(self):
        response = self.client.post(
            self.url("days"), "step=1", content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.days(), 0)

    def test_an_ended_or_deleted_expedition_is_not_counted_on(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        ended = self.post_days({"step": "1"})
        self.assertEqual(ended.status_code, 400)
        self.assertEqual(ended.json()["error"], words().refusals.ended)
        services.delete_expedition(self.expedition.pk, self.game_master)
        self.assertEqual(self.post_days({"step": "1"}).status_code, 404)
        self.assertEqual(self.kinds(), [KIND_STARTED, "ended"])


class UpdateFieldEndpointTest(ExpeditionTestCase):
    """The autosave endpoint, in the shape ``autosave.js`` sends and reads."""

    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def save(self, field, value, was=None):
        """Save from a page that shows what the record holds, unless ``was``
        says its box started from something else."""
        if was is None:
            was = getattr(self.stored(), field)
        return self.post_json(
            self.url("update_field"), {"field": field, "value": value, "was": was}
        )

    def stored(self) -> Expedition:
        self.expedition.refresh_from_db()
        return self.expedition

    def test_the_notes_are_saved_as_typed_and_answered_as_stored(self):
        response = self.save("notes", " wolves at dusk ")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(), {"success": True, "value": " wolves at dusk "}
        )
        self.assertEqual(self.stored().notes, " wolves at dusk ")
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_page_gone_stale_is_refused_and_newer_notes_stand(self):
        self.save("notes", "written in the other tab")
        stale = self.save("notes", "written in this one", was="")
        self.assertEqual(stale.status_code, 400)
        self.assertEqual(stale.json()["error"], words().refusals.changed_elsewhere)
        self.assertEqual(self.stored().notes, "written in the other tab")

    def test_what_the_box_started_from_must_be_said(self):
        """A save that does not say is not taken on trust: it could be a
        stale page's."""
        views_words = parties_refusal_words().views
        for body in (
            {"field": "notes", "value": "x"},
            {"field": "notes", "value": "x", "was": None},
            {"field": "notes", "value": "x", "was": 0},
            {"field": "name", "value": "x", "was": ["Into the Hills"]},
        ):
            with self.subTest(body=body):
                response = self.post_json(self.url("update_field"), body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.json()["error"], views_words.text_value_required
                )
        stored = self.stored()
        self.assertEqual((stored.name, stored.notes), ("Into the Hills", ""))

    def test_the_page_draws_the_notes_so_that_its_box_starts_from_what_is_stored(self):
        """The round trip a save depends on: what the page puts in the box,
        read as a browser reads it, is the stored text to the character."""
        for stored in ("plain", "\nfirst line blank", "ends in a space \n", "a\n\nb"):
            with self.subTest(stored=stored):
                Expedition.objects.filter(pk=self.expedition.pk).update(notes=stored)
                page = self.client.get(self.url("dashboard")).content.decode()
                drawn = re.search(
                    r'<textarea id="expedition-notes"[^>]*>(.*?)</textarea>', page, re.S
                )
                assert drawn is not None
                # A browser drops one line break after the opening tag.
                in_the_box = unescape(drawn.group(1).removeprefix("\n"))
                self.assertEqual(in_the_box, stored)
                self.assertEqual(
                    self.save("notes", "next", was=in_the_box).status_code, 200
                )

    def test_a_rename_answers_with_its_line_and_the_log_alone(self):
        """Only the log is drawn again: the party panel may hold a figure
        the Game Master is in the middle of typing."""
        response = self.save("name", "Over the Pass")
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(answer["value"], "Over the Pass")
        line = self.expedition.events.get(kind=KIND_RENAMED).message
        self.assertEqual(answer["said"], line)
        self.assertEqual(set(answer["panels"]), {PANEL_LOG})
        self.assertIn(escape(line), answer["panels"][PANEL_LOG])
        self.assertEqual(self.stored().name, "Over the Pass")

    def test_a_name_saved_as_it_was_answers_with_the_value_alone(self):
        response = self.save("name", "Into the Hills")
        self.assertEqual(response.json(), {"success": True, "value": "Into the Hills"})

    def test_the_new_name_is_the_page_s_from_then_on(self):
        self.save("name", "Over <the> Pass")
        page = self.client.get(self.url("dashboard")).content.decode()
        self.assertIn(f"<title>{escape('Over <the> Pass')}</title>", page)
        self.assertInHTML(
            f"<h1 data-expedition-name>{escape('Over <the> Pass')}</h1>", page
        )
        self.assertNotIn("Over <the> Pass", page)
        listed = self.client.get(self.url_list()).content.decode()
        self.assertIn(escape("Over <the> Pass"), listed)

    def url_list(self) -> str:
        return reverse("expeditions:list")

    def test_a_refusal_is_answered_as_the_box_reads_it(self):
        views_words = parties_refusal_words().views
        cases = {
            "an empty name": (
                {"field": "name", "value": "  ", "was": "Into the Hills"},
                words().refusals.name_required,
            ),
            "a name of two lines": (
                {"field": "name", "value": "Into\nthe Hills", "was": "Into the Hills"},
                words().refusals.name_one_line,
            ),
            "notes too long": (
                {"field": "notes", "value": "n" * (NOTES_MAX_LENGTH + 1), "was": ""},
                words().refusals.notes_too_long.format(maximum=NOTES_MAX_LENGTH),
            ),
            "a field that is not saved this way": (
                {"field": "days_in_wilderness", "value": "9", "was": "0"},
                views_words.field_not_editable,
            ),
            "no field": ({"value": "x", "was": ""}, views_words.field_not_editable),
            "a field that is no text": (
                {"field": ["name"], "value": "x", "was": ""},
                views_words.field_not_editable,
            ),
            "a value that is no text": (
                {"field": "notes", "value": 7, "was": ""},
                views_words.text_value_required,
            ),
            "no value": (
                {"field": "notes", "was": ""},
                views_words.text_value_required,
            ),
            "a value that is a list": (
                {"field": "notes", "value": ["x"], "was": ""},
                views_words.text_value_required,
            ),
        }
        for case, (body, expected) in cases.items():
            with self.subTest(case=case):
                response = self.post_json(self.url("update_field"), body)
                # What autosave.js judges a save by (api.js postForSuccess):
                # no success flag and a status that is not a 2xx is a save
                # that was not kept, and the error is shown beside the box.
                self.assertEqual(response.status_code, 400)
                answer = response.json()
                self.assertNotIn("success", answer)
                self.assertEqual(answer["error"], expected)
        stored = self.stored()
        self.assertEqual((stored.name, stored.notes), ("Into the Hills", ""))
        self.assertEqual(stored.days_in_wilderness, 0)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_body_that_is_not_json_is_refused(self):
        response = self.client.post(
            self.url("update_field"), "{field", content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["error"], common_refusal_words().requests.invalid_json
        )

    def test_an_ended_or_deleted_expedition_saves_nothing(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        ended = self.save("notes", "later")
        self.assertEqual(ended.status_code, 400)
        self.assertEqual(ended.json()["error"], words().refusals.ended)
        services.delete_expedition(self.expedition.pk, self.game_master)
        self.assertEqual(self.save("notes", "later").status_code, 404)
        self.assertEqual(self.stored().notes, "")
