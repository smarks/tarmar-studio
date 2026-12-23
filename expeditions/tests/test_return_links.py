"""The way back to a dashboard from the character pages (issue #427).

"Create a character" sends the Game Master to the creator and on to the new
character's sheet. Each page offers the way back in the dashboard's own words,
and the sheet's takes the new character into the party on the way, through
the service and the gate the panel's own Add uses.
"""

from urllib.parse import quote

from django.urls import reverse
from django.utils.html import escape

from characters.models import Character
from common.test_helpers import create_character, main_of
from expeditions import services
from expeditions.models import KIND_MEMBER_ADDED, KIND_STARTED
from expeditions.wording import words
from parties.pickers import addable_rows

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

    def test_the_panel_s_create_link_carries_the_dashboard_as_the_way_back(self):
        content = self.client.get(self.dashboard).content.decode()
        self.assertIn(
            f"{reverse('characters:create')}?next={quote(self.dashboard)}", content
        )

    def test_the_creator_names_the_dashboard_and_not_the_battle_setup(self):
        response = self.client.get(
            reverse("characters:create"), {"next": self.dashboard}
        )
        link = response.context["return_link"]
        said = words().return_link
        self.assertEqual(
            (link.url, link.label, link.note), (self.dashboard, said.back, said.note)
        )
        # Nothing to take back yet: the character is not made.
        self.assertEqual(link.action_url, "")
        content = main_of(response.content.decode())
        self.assertIn(escape(said.back), content)
        self.assertNotIn("battle setup", content)

    def test_a_created_character_lands_on_its_sheet_with_the_way_back(self):
        response = self.client.post(
            reverse("characters:create"),
            {"method": "roll", "name": "Fresh", "next": self.dashboard},
        )
        self.assertEqual(response.status_code, 302)
        sheet = self.client.get(response.url)
        link = sheet.context["return_link"]
        fresh = Character.objects.get(name="Fresh")
        self.assertEqual(link.url, self.dashboard)
        self.assertEqual(link.action_url, self.url("party_add_return"))
        self.assertEqual(
            link.action_label, words().return_link.add.format(name="Fresh")
        )
        content = main_of(sheet.content.decode())
        self.assertIn(f'action="{self.url("party_add_return")}"', content)
        self.assertIn(f'name="character_id" value="{fresh.pk}"', content)
        self.assertIn(f'href="{self.dashboard}"', content)

    def test_following_the_plain_link_adds_nobody(self):
        self.sheet()
        self.client.get(self.dashboard)
        self.assertEqual(self.party.memberships.count(), 2)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_the_way_back_adds_the_character_as_the_panel_s_add_does(self):
        response = self.client.post(
            self.url("party_add_return"), {"character_id": self.tarn.pk}
        )
        self.assertRedirects(response, self.dashboard)
        membership = self.party.memberships.get(character=self.tarn)
        self.assertEqual(membership.added_by, self.game_master)
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_MEMBER_ADDED])

    def test_no_action_is_offered_where_the_add_would_be_refused(self):
        unfinished = create_character(
            self.game_master, name="Unfinished", fatigue_roll=None
        )
        cases = {
            "already a member": lambda: self.sheet(self.kael),
            "not complete": lambda: self.sheet(unfinished),
        }
        for why, page in cases.items():
            with self.subTest(why=why):
                self.assertEqual(page().context["return_link"].action_url, "")
        services.end_expedition(self.expedition.pk, self.game_master)
        ended = self.sheet().context["return_link"]
        self.assertEqual(
            (ended.action_url, ended.label), ("", words().return_link.back)
        )

    def test_no_action_without_a_party(self):
        self.party.is_deleted = True
        self.party.save()
        self.assertEqual(self.sheet().context["return_link"].action_url, "")
        self.party.is_deleted = False
        self.party.save()
        self.assertTrue(self.sheet().context["return_link"].action_url)

    def test_a_player_is_offered_no_way_to_add_their_own_character(self):
        """A character the party page's rule would let its owner add, and
        that is not a member: only the Game Master's gate stands between the
        player and the action, so it is the gate this holds."""
        stray = create_character(self.player, name="Stray")
        self.assertTrue(
            addable_rows(self.player, self.party).filter(pk=stray.pk).exists()
        )
        # The same character does get the action for the Game Master.
        self.assertTrue(self.sheet(stray).context["return_link"].action_url)

        self.switch_to(self.player)
        theirs = self.client.get(
            reverse("characters:edit", args=[stray.pk]), {"next": self.dashboard}
        )
        link = theirs.context["return_link"]
        self.assertEqual(link.action_url, "")
        self.assertEqual(link.label, words().return_link.back)
        self.assertNotContains(theirs, self.url("party_add_return"))
        # And the endpoint refuses them, whatever a page offered.
        refused = self.client.post(
            self.url("party_add_return"), {"character_id": stray.pk}
        )
        self.assertEqual(refused.status_code, 403)
        self.assertFalse(self.party.memberships.filter(character=stray).exists())

    def test_a_dashboard_that_is_not_there_gets_the_plain_way_back(self):
        services.delete_expedition(self.expedition.pk, self.game_master)
        link = self.sheet().context["return_link"]
        self.assertEqual(link.action_url, "")
        self.assertNotEqual(link.label, words().return_link.back)

    def test_a_refused_add_lands_on_the_dashboard_and_says_why(self):
        again = self.client.post(
            self.url("party_add_return"), {"character_id": self.kael.pk}
        )
        self.assertEqual(again.status_code, 400)
        self.assertTemplateUsed(again, "expeditions/dashboard.html")
        refusal = words().refusals.already_member.format(name="Kael")
        self.assertContains(again, escape(refusal), status_code=400)
        self.assertEqual(again.context["panel_error"], refusal)

        unfinished = create_character(
            self.game_master, name="Unfinished", fatigue_roll=None
        )
        for character_id in (unfinished.pk, 999999):
            with self.subTest(character_id=character_id):
                response = self.client.post(
                    self.url("party_add_return"), {"character_id": character_id}
                )
                self.assertEqual(response.status_code, 404)
                self.assertEqual(
                    response.context["panel_error"], words().refusals.not_found
                )
        for nonsense in ("", "Tarn", "²"):
            with self.subTest(character_id=nonsense):
                response = self.client.post(
                    self.url("party_add_return"), {"character_id": nonsense}
                )
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.party.memberships.count(), 2)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_the_way_back_to_an_ended_expedition_adds_nobody(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        response = self.client.post(
            self.url("party_add_return"), {"character_id": self.tarn.pk}
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.context["panel_error"], words().refusals.ended)
        self.assertEqual(self.party.memberships.count(), 2)
