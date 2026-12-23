"""The adventure dashboard's pages and endpoints (issue #427)."""

import json
import re
from datetime import timedelta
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
from common.roles import with_role_names
from common.test_helpers import create_character, main_of, menu_of
from expeditions import services, views
from expeditions import urls as expedition_urls
from expeditions.events import LOG_LINES_SHOWN
from expeditions.models import (
    KIND_DEATH,
    KIND_MEMBER_ADDED,
    KIND_MEMBER_REMOVED,
    KIND_POOLS,
    KIND_REVIVE,
    KIND_STARTED,
    KIND_SURVIVAL_SAVE,
    Expedition,
    ExpeditionEvent,
)
from expeditions.views import PANEL_LOG, PANEL_PARTY
from expeditions.wording import words
from parties.models import Party, PartyMembership
from parties.pickers import addable_rows

from .helpers import ExpeditionTestCase, with_fixed_wording


class GatingTest(ExpeditionTestCase):
    """Every page and endpoint is a Game Master's or an admin's alone.

    The addresses are walked off the app's own URL patterns, so one added
    later is held to the gate here without anybody remembering to list it.
    """

    #: What fills each id an address takes.
    METHODS = ("get", "post")

    def addresses(self):
        """Every address the app serves, by its URL name."""
        ids = {"pk": self.expedition.pk, "character_id": self.kael.pk}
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
                url, {"character_id": self.kael.pk, "fatigue": 1, "cause": "x"}
            ),
        }

    def test_the_walk_finds_the_app_s_addresses(self):
        found = self.addresses()
        self.assertGreater(len(found), 15)
        self.assertLessEqual(
            {"list", "dashboard", "member_pools", "party_add_return"}, set(found)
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
        self.assertEqual(self.kinds(), [KIND_STARTED])
        self.expedition.refresh_from_db()
        self.assertTrue(self.expedition.is_under_way)
        self.assertFalse(self.expedition.is_deleted)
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
        }
    )
    #: Of those, the one a POST is also meant for: the form that starts an
    #: expedition.
    ALSO_POSTED = frozenset({"create"})

    def test_an_address_that_changes_anything_takes_only_a_post(self):
        """A Game Master's GET of every address: the reads answer, and each
        of the rest refuses the method and changes nothing, so no link, no
        prefetch and no crawler with his session can end an expedition or
        add a member."""
        self.login_as(self.game_master)
        for name, url in self.addresses().items():
            with self.subTest(address=name):
                expected = 200 if name in self.READ_BY_GET else 405
                self.assertEqual(self.client.get(url).status_code, expected)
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
            with_role_names(words().refusals.game_master_only),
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
        # One for the panel, one on each of the two cards, one by the search.
        self.assertEqual(content.count("data-expedition-error "), 4)
        self.assertEqual(content.count("data-expedition-error-scope"), 4)
        self.assertEqual(content.count("data-expedition-error hidden"), 4)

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
        self.assertNotIn('value="1"', content)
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

    def test_adding_is_a_search_that_shows_nobody_until_something_is_typed(self):
        create_character(self.player, name="Tarn")
        page = self.page()
        picker = page.context["addable_picker"]
        self.assertEqual(picker.rows, [])
        self.assertEqual(picker.total, 0)
        content = main_of(page.content.decode())
        self.assertIn('id="expedition-character-filter"', content)
        self.assertNotIn('name="character_id"', content)
        self.assertNotIn("Tarn", content)
        for nothing_typed in ("", "   "):
            self.assertEqual(self.found(nothing_typed), [])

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
    def test_a_search_shows_a_short_page_and_the_rest_is_a_page_away(self):
        made = [
            create_character(self.player, name=f"Recruit {number}")
            for number in range(1, 6)
        ]
        newest_first = [str(character.pk) for character in reversed(made)]
        self.assertEqual(self.found("Recruit"), newest_first[:3])
        second = self.client.get(
            self.url("addable_picker"), {"q": "Recruit", "page": "2"}
        )
        self.assertEqual(
            re.findall(r'name="character_id" value="(\d+)"', second.content.decode()),
            newest_first[3:],
        )
        # The count says how many match in all, as every picker's does.
        self.assertContains(
            self.client.get(self.url("addable_picker"), {"q": "Recruit"}),
            "5 characters",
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
        self.assertIn(reverse("characters:create"), content)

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

    def test_a_change_answers_with_both_panels_drawn_from_the_records(self):
        target = self.fatigue - 4
        response = self.post_json(
            self.url("member_pools", self.kael.pk), {"fatigue": target}
        )
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertTrue(answer["success"])
        self.assertEqual(set(answer["panels"]), {PANEL_PARTY, PANEL_LOG})
        # What the change did, for the page's live status: the line it wrote.
        self.assertEqual(
            answer["said"], self.expedition.events.get(kind=KIND_POOLS).message
        )
        self.assertIn(f"{target}/{self.fatigue}", answer["panels"][PANEL_PARTY])
        self.assertIn(
            escape(self.expedition.events.get(kind=KIND_POOLS).message),
            answer["panels"][PANEL_LOG],
        )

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

    def test_a_dying_member_s_save_is_rolled_and_both_panels_come_back(self):
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.fatigue * 2
        )
        response = self.post_json(self.url("member_survival_save", self.kael.pk), {})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json()["panels"]), {PANEL_PARTY, PANEL_LOG})
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_SURVIVAL_SAVE])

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
            with_role_names(words().refusals.game_master_only),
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


class LifecyclePostsTest(ExpeditionTestCase):
    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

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
        for name in ("end", "delete", "restore", "party_choose"):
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

    def test_the_panel_in_the_answer_is_the_one_the_page_draws(self):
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

        panel = without_tokens(answer["panels"][PANEL_PARTY])
        page_lines = without_tokens(page)
        self.assertTrue(panel)
        self.assertTrue(all(line in page_lines for line in panel))
        self.assertIsInstance(json.dumps(answer), str)
