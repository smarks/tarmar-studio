"""The way back to a dashboard from the character pages (issue #427).

A character page reached with a dashboard as ``?next=`` offers the way back
in the dashboard's own words. The party panel's "Create a character" makes a
character in place (2026-12-23), so the way back takes nobody with it: the
add-and-return action it once offered is gone.
"""

from urllib.parse import quote

from django.urls import reverse
from django.utils.html import escape

from common.test_helpers import create_character, main_of
from expeditions import services
from expeditions.models import KIND_STARTED
from expeditions.wording import words

from .helpers import ExpeditionTestCase


class WayBackTest(ExpeditionTestCase):
    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)
        self.dashboard = self.url("dashboard")
        self.tarn = create_character(self.game_master, name="Tarn")

    def sheet(self, character=None, **query):
        target = character or self.tarn
        return self.client.get(
            reverse("characters:edit", args=[target.pk]),
            {"next": self.dashboard, **query},
        )

    def test_the_panel_sends_nobody_to_the_creator(self):
        """Its Create a character makes one in place (Spencer, 2026-12-23):
        the way back below is for a creator reached with the dashboard as
        ?next= some other way."""
        content = self.client.get(self.dashboard).content.decode()
        self.assertNotIn(f"{reverse('characters:create')}?next=", content)
        self.assertNotIn(quote(self.dashboard, safe=""), content)

    def test_the_creator_names_the_dashboard_and_not_the_battle_setup(self):
        response = self.client.get(
            reverse("characters:create"), {"next": self.dashboard}
        )
        link = response.context["return_link"]
        said = words().return_link
        self.assertEqual(
            (link.url, link.label, link.note), (self.dashboard, said.back, said.note)
        )
        content = main_of(response.content.decode())
        self.assertIn(escape(said.back), content)
        self.assertNotIn("battle setup", content)

    def test_a_created_character_lands_on_its_sheet_with_the_plain_way_back(self):
        response = self.client.post(
            reverse("characters:create"),
            {"method": "roll", "name": "Fresh", "next": self.dashboard},
        )
        self.assertEqual(response.status_code, 302)
        sheet = self.client.get(response.url)
        link = sheet.context["return_link"]
        said = words().return_link
        self.assertEqual(
            (link.url, link.label, link.note), (self.dashboard, said.back, said.note)
        )
        content = main_of(sheet.content.decode())
        self.assertIn(f'href="{self.dashboard}"', content)
        self.assertNotIn('name="character_id"', content)

    def test_following_the_plain_link_adds_nobody(self):
        self.sheet()
        self.client.get(self.dashboard)
        self.assertEqual(self.party.memberships.count(), 2)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_the_add_and_return_address_is_gone(self):
        response = self.client.post(
            f"{self.dashboard}party/add-and-return/", {"character_id": self.tarn.pk}
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.party.memberships.count(), 2)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_dashboard_that_is_not_there_gets_the_plain_way_back(self):
        services.delete_expedition(self.expedition.pk, self.game_master)
        link = self.sheet().context["return_link"]
        self.assertNotEqual(link.label, words().return_link.back)
