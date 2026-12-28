"""The way back from a live battle to the dashboard it was reached from.

The dashboard's note on a fighter links the battle that holds them, to be
finished, deleted or surrendered in; each of the three leads back to the
dashboard (tarmar-studio #573). A battle reached any other way offers none.
"""

import html
import re
from urllib.parse import parse_qs, urlsplit

from django.urls import reverse
from django.utils.html import escape

from battle import control
from battle.models import Battle
from battle.return_links import battle_address
from battle.services import create_battle, set_combatant_control_mode
from expeditions import services
from expeditions.wording import words

from .helpers import LiveBoard
from .test_encounter_views import found
from .test_refine import form_fields

#: Where nobody may be sent.
ELSEWHERE = "https://evil.example/"


class BattleWayBackTest(LiveBoard):
    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)
        self.battle = self.on_a_live_board(self.mira, self.kael)
        self.dashboard = self.url("dashboard")
        self.plain = reverse("battle:detail", args=[self.battle.pk])
        self.reached = battle_address(self.battle.pk, self.expedition.pk)

    def page(self, address: str) -> str:
        return self.client.get(address).content.decode()

    def delete_form(self, page: str) -> dict[str, str]:
        action = reverse("battle:delete", args=[self.battle.pk])
        return form_fields(
            found(rf'<form method="post" action="{action}".*?</form>', page)
        )

    def delete_from(self, address: str):
        return self.client.post(
            reverse("battle:delete", args=[self.battle.pk]),
            self.delete_form(self.page(address)),
        )

    def assert_offered(self, page: str) -> None:
        self.assertRegex(page, rf'<a href="{self.dashboard}"[^>]*id="battle-way-back"')
        self.assertIn(escape(words().return_link.back), page)

    def test_the_dashboard_s_link_names_its_expedition(self):
        self.assertIn(self.link_to(self.battle), self.page(self.dashboard))

    def test_deleted_it_goes_back_to_the_dashboard(self):
        self.assertRedirects(self.delete_from(self.reached), self.dashboard)
        self.battle.refresh_from_db()
        self.assertTrue(self.battle.is_deleted)

    def test_reached_any_other_way_it_goes_to_the_list_and_offers_nothing(self):
        self.assertNotIn("battle-way-back", self.page(self.plain))
        self.assertRedirects(self.delete_from(self.plain), reverse("battle:list"))

    def test_the_way_back_stands_while_it_is_fought_and_once_it_is_over(self):
        for status in (Battle.STATUS_AWAITING, Battle.STATUS_FINISHED):
            with self.subTest(status=status):
                Battle.objects.filter(pk=self.battle.pk).update(status=status)
                self.assert_offered(self.page(self.reached))

    def test_a_surrender_comes_back_to_a_page_that_offers_it(self):
        seat = self.battle.combatants.get(character=self.mira)
        set_combatant_control_mode(self.battle.pk, seat.pk, control.MANUAL)
        action = reverse("battle:combatant-surrender", args=[self.battle.pk, seat.pk])
        form = found(
            rf'<form method="post" action="{action}".*?</form>',
            self.page(self.reached),
        )
        answer = self.client.post(action, form_fields(form))
        self.assertRedirects(answer, self.reached)
        self.assert_offered(self.page(answer.url))

    def test_who_plays_a_figure_changed_the_page_still_offers_it(self):
        """And so does the page that answers a refusal, whose own address is
        the endpoint's."""
        seat = self.battle.combatants.get(character=self.mira)
        action = reverse("battle:combatant-control", args=[self.battle.pk, seat.pk])
        fields = {"next": self.reached}
        changed = self.client.post(action, {**fields, "control_mode": control.MANUAL})
        self.assertRedirects(changed, self.reached)
        refused = self.client.post(action, {**fields, "control_mode": "nobody"})
        self.assertEqual(refused.status_code, 400)
        page = refused.content.decode()
        self.assert_offered(page)
        self.assertEqual(self.delete_form(page)["next"], self.reached)

    def refused_page(self) -> str:
        """The page answering a refused change of who plays Mira, drawn under
        the endpoint's address, which takes only a post."""
        seat = self.battle.combatants.get(character=self.mira)
        refused = self.client.post(
            reverse("battle:combatant-control", args=[self.battle.pk, seat.pk]),
            {"next": self.reached, "control_mode": "nobody"},
        )
        self.assertEqual(refused.status_code, 400)
        return refused.content.decode()

    def test_after_a_refusal_every_form_and_the_poll_come_back_to_the_battle(self):
        for member in (self.mira, self.kael):
            seat = self.battle.combatants.get(character=member)
            set_combatant_control_mode(self.battle.pk, seat.pk, control.MANUAL)
        page = self.refused_page()
        self.assert_every_form_comes_back(page)
        self.assertEqual(self.page_urls(page), {self.reached})

        # A ruling, then a surrender, each as that page's form sends it.
        ruling = reverse("battle:hth-agreement", args=[self.battle.pk])
        seat = self.battle.combatants.get(character=self.mira)
        surrender = reverse(
            "battle:combatant-surrender", args=[self.battle.pk, seat.pk]
        )
        for action in (ruling, surrender):
            with self.subTest(action=action):
                answer = self.client.post(action, self.form_of(action, page))
                self.assertRedirects(answer, self.reached)
                self.assert_offered(self.page(answer.url))

    def form_of(self, action: str, page: str) -> dict[str, str]:
        return form_fields(
            found(rf'<form method="post"\s+action="{action}".*?</form>', page)
        )

    def page_urls(self, page: str) -> set[str]:
        """What battle.js is told the page's own address is."""
        return {
            html.unescape(address)
            for address in re.findall(r'data-page-url="([^"]*)"', page)
        }

    def assert_every_form_comes_back(self, page: str) -> None:
        """Each form that posts to this battle sends the page's own address."""
        forms = re.findall(
            rf'<form method="post"\s+action="{self.plain}[^"]*".*?</form>', page, re.S
        )
        self.assertTrue(forms)
        for form in forms:
            self.assertEqual(form_fields(form).get("next"), self.reached, form)

    def test_the_poll_s_address_keeps_it_and_the_whole_log(self):
        whole = battle_address(self.battle.pk, self.expedition.pk, log="all")
        for address in (self.plain, self.reached, whole):
            with self.subTest(address=address):
                self.assertEqual(self.page_urls(self.page(address)), {address})

    def test_restored_it_comes_back_to_a_page_that_offers_it(self):
        self.delete_from(self.reached)
        restore = reverse("battle:restore", args=[self.battle.pk])
        answer = self.client.post(
            restore, self.form_of(restore, self.page(self.reached))
        )
        self.assertRedirects(answer, self.reached)
        self.assert_offered(self.page(answer.url))
        self.battle.refresh_from_db()
        self.assertFalse(self.battle.is_deleted)

    def test_every_post_from_a_lobby_keeps_it(self):
        self.battle = create_battle(
            self.game_master, name="Muster", count=2, seed=3, player_seats=1
        )
        self.plain = reverse("battle:detail", args=[self.battle.pk])
        self.reached = battle_address(self.battle.pk, self.expedition.pk)
        seat = self.battle.combatants.get(is_open_seat=True)
        start = reverse("battle:start", args=[self.battle.pk])

        # Refused: more places are open than the page is said to have shown.
        refused = self.client.post(start, {"next": self.reached, "open_places": "0"})
        self.assertEqual(refused.status_code, 400)
        page = refused.content.decode()
        self.assert_offered(page)
        self.assert_every_form_comes_back(page)
        self.assertEqual(self.page_urls(page), {self.reached})
        create = found(
            rf'href="{reverse("characters:create")}\?next=[^"]*"', page
        ).split('"')[1]
        self.assertEqual(
            parse_qs(urlsplit(html.unescape(create)).query)["next"], [self.reached]
        )

        for step in ("seat-claim", "seat-ready", "seat-release", "start"):
            with self.subTest(step=step):
                seats = [] if step == "start" else [seat.pk]
                action = reverse(f"battle:{step}", args=[self.battle.pk, *seats])
                form = self.form_of(action, self.page(self.reached))
                answer = self.client.post(action, form)
                self.assertRedirects(answer, self.reached)
        self.battle.refresh_from_db()
        self.assertNotEqual(self.battle.status, Battle.STATUS_LOBBY)

    def test_the_whole_log_s_links_keep_it(self):
        context = self.client.get(self.reached).context
        for name in ("full_log_url", "windowed_log_url"):
            with self.subTest(link=name):
                asked = parse_qs(urlsplit(context[name]).query)
                self.assertEqual(asked["expedition"], [str(self.expedition.pk)])

    def test_nobody_is_sent_to_an_address_a_form_names(self):
        """Only an expedition's id is read from what a delete sends."""
        for sent in (
            ELSEWHERE,
            "//evil.example/",
            "http://[",
            f"{self.plain}?expedition={ELSEWHERE}",
            f"{self.plain}?expedition=-1",
            f"{self.plain}?expedition={10**30}",
            f"{self.plain}?expedition=999999",
        ):
            with self.subTest(sent=sent):
                Battle.objects.filter(pk=self.battle.pk).update(is_deleted=False)
                answer = self.client.post(
                    reverse("battle:delete", args=[self.battle.pk]), {"next": sent}
                )
                self.assertRedirects(answer, reverse("battle:list"))
        # Another site's address that names a real one still goes to ours.
        Battle.objects.filter(pk=self.battle.pk).update(is_deleted=False)
        answer = self.client.post(
            reverse("battle:delete", args=[self.battle.pk]),
            {"next": f"{ELSEWHERE}?expedition={self.expedition.pk}"},
        )
        self.assertRedirects(answer, self.dashboard)

    def test_a_player_who_may_open_no_dashboard_is_offered_none(self):
        self.login_as(self.player)
        self.assertNotIn("battle-way-back", self.page(self.reached))

    def test_a_deleted_expedition_is_not_gone_back_to(self):
        services.delete_expedition(self.expedition.pk, self.game_master)
        self.assertNotIn("battle-way-back", self.page(self.reached))
        self.assertRedirects(self.delete_from(self.reached), reverse("battle:list"))
