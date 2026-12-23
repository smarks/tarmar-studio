"""Lobby and remote-play endpoints (#250): the who-may-do-what matrix."""

import json

from django.urls import reverse
from django.utils.html import escape

from battle.models import Battle
from battle.refusal_words import refusal_words
from battle.services import (
    MENU_TOKEN_KEY,
    advance_turn,
    claim_seat,
    create_battle,
    set_seat_ready,
    start_battle,
)
from battle.tests.choice_bodies import pause_answered
from battle.tests.fixed_refusals import with_fixed_refusals
from battle.wording import words
from common.test_helpers import BaseTestCase


class LobbyViewTestMixin(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.player = self.create_player()

    def open_battle(
        self, *, seats=1, count=1, auto_start=False, seed=9, rules_profile=None
    ):
        return create_battle(
            self.dm,
            name="Open Arena",
            count=count,
            seed=seed,
            player_seats=seats,
            auto_start=auto_start,
            **({"rules_profile": rules_profile} if rules_profile else {}),
        )

    def open_seat(self, battle):
        return battle.combatants.filter(is_open_seat=True, player=None).first()


class LobbyPageTest(LobbyViewTestMixin):
    def test_open_lobby_is_visible_to_any_player(self):
        battle = self.open_battle()
        self.login_as(self.player)
        response = self.client.get(reverse("battle:detail", args=[battle.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, words().services.open_seat.format(number=1))
        self.assertContains(response, words().lobby.take_place)

    def test_the_start_asks_first_while_places_are_open(self):
        """The start removes every open place, so the form says so (#398)."""
        lobby_words = words().lobby
        for seats, question, button in (
            (1, lobby_words.start_open_one, lobby_words.start_open_one_button),
            (
                2,
                lobby_words.start_open_many.format(count=2),
                lobby_words.start_open_many_button,
            ),
        ):
            with self.subTest(open_places=seats):
                battle = self.open_battle(seats=seats)
                self.login_as(self.dm)
                response = self.client.get(reverse("battle:detail", args=[battle.pk]))
                self.assertContains(response, f'data-confirm="{escape(question)}"')
                self.assertContains(response, f'data-confirm-label="{escape(button)}"')

    def test_a_start_is_refused_while_more_places_are_open_than_it_was_shown(self):
        """A place given up after the page loaded is not dropped unasked (#398)."""
        battle = self.open_battle(count=2)
        self.login_as(self.dm)
        start = reverse("battle:start", args=[battle.pk])
        for shown in (
            {"open_places": "0"},
            {},
            {"open_places": "lots"},
            # isdecimal() let these through to int(): a 500 (#442).
            {"open_places": "²"},
            {"open_places": "9" * 5000},
        ):
            with self.subTest(posted=shown):
                response = self.client.post(start, shown)
                self.assertContains(
                    response,
                    escape(refusal_words().services.place_opened),
                    status_code=400,
                )
                # The page it answers with asks about the place as it stands.
                self.assertEqual(response.context["open_places"], 1)
                self.assertEqual(
                    response.context["start_question"], words().lobby.start_open_one
                )
                self.assertIsNotNone(self.open_seat(battle))

        self.assertRedirects(
            self.client.post(start, {"open_places": "1"}),
            reverse("battle:detail", args=[battle.pk]),
        )
        self.assertIsNone(self.open_seat(battle))

    def test_the_start_asks_nothing_once_every_place_is_taken(self):
        battle = self.open_battle()
        claim_seat(
            battle.pk, self.open_seat(battle).pk, self.player, archetype="archer"
        )
        self.login_as(self.dm)
        response = self.client.get(reverse("battle:detail", args=[battle.pk]))
        self.assertEqual(response.context["start_question"], "")
        self.assertNotContains(response, words().lobby.start_open_one)

    def test_the_lede_invites_a_claim_while_a_seat_is_open(self):
        battle = self.open_battle()
        self.login_as(self.player)
        response = self.client.get(reverse("battle:detail", args=[battle.pk]))
        self.assertContains(response, words().lobby.lede_open)

    def test_the_lede_says_every_seat_is_taken_once_none_is_open(self):
        """It used to invite a claim with no seat left (issue #339, item 25)."""
        battle = self.open_battle()
        claim_seat(
            battle.pk, self.open_seat(battle).pk, self.player, archetype="archer"
        )
        outsider = self.create_user(username="latecomer")
        self.login_as(outsider)

        response = self.client.get(reverse("battle:detail", args=[battle.pk]))

        self.assertContains(response, words().lobby.lede_full)
        self.assertNotContains(response, words().lobby.lede_open)

    def test_a_game_master_is_offered_an_open_seat(self):
        """The claim form was hidden from a GM though the server allowed it (issue #339, item 26)."""
        other_dm = self.create_dm(username="visiting_gm")
        battle = self.open_battle()
        self.login_as(other_dm)

        response = self.client.get(reverse("battle:detail", args=[battle.pk]))

        self.assertContains(response, words().lobby.take_place)

    def test_a_game_master_can_claim_the_seat(self):
        other_dm = self.create_dm(username="visiting_gm")
        battle = self.open_battle()
        seat = self.open_seat(battle)
        self.login_as(other_dm)

        response = self.client.post(
            reverse("battle:seat-claim", args=[battle.pk, seat.pk]),
            {"archetype": "archer"},
        )

        self.assertEqual(response.status_code, 302)
        seat.refresh_from_db()
        self.assertEqual(seat.player, other_dm)

    def test_open_lobby_appears_on_a_players_list(self):
        battle = self.open_battle()
        self.login_as(self.player)
        response = self.client.get(reverse("battle:list"))
        self.assertContains(response, battle.name)

    def test_seated_player_keeps_access_after_start(self):
        battle = self.open_battle()
        seat = self.open_seat(battle)
        seat = claim_seat(battle.pk, seat.pk, self.player, archetype="archer")
        set_seat_ready(battle.pk, seat.pk, self.player, ready=True)
        start_battle(battle.pk)
        self.login_as(self.player)
        response = self.client.get(reverse("battle:detail", args=[battle.pk]))
        self.assertEqual(response.status_code, 200)
        # An outsider gets in too — as a spectator, watching read-only.
        outsider = self.create_user(username="outsider")
        self.switch_to(outsider)
        response = self.client.get(reverse("battle:detail", args=[battle.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Watching")

    def test_dm_creates_an_open_battle_through_the_setup_flow(self):
        from battle.models import BattleDraft

        self.login_as(self.dm)
        draft = BattleDraft.objects.create(created_by=self.dm)
        add_url = reverse("battle:setup-add", args=[draft.pk])
        self.client.post(add_url, {"kind": "fighter", "archetype": "archer"})
        for _seat in range(2):
            self.client.post(add_url, {"kind": "open_seat"})
        response = self.client.post(
            reverse("battle:setup-start", args=[draft.pk]),
            {"name": "Form Lobby", "seed": "4", "auto_start": "on"},
        )
        battle = Battle.objects.get(name="Form Lobby")
        self.assertRedirects(response, reverse("battle:detail", args=[battle.pk]))
        self.assertEqual(battle.status, Battle.STATUS_LOBBY)
        self.assertTrue(battle.auto_start)
        self.assertEqual(battle.combatants.filter(is_open_seat=True).count(), 2)


class LobbyRulesNoticeTest(LobbyViewTestMixin):
    """The muster names the rules being joined (#251).

    A lobby is where a player chooses what to bring, and under classic rules
    what they bring is rebuilt when the battle starts. The profile is
    therefore part of the offer, not a detail discoverable afterwards from
    the crossing log.
    """

    def test_a_classic_lobby_says_what_the_crossing_will_do(self):
        from battle.persistence import CLASSIC_PROFILE

        battle = self.open_battle(rules_profile=CLASSIC_PROFILE)
        self.login_as(self.player)
        response = self.client.get(reverse("battle:detail", args=[battle.pk]))
        self.assertContains(response, "Classic Melee")
        self.assertContains(response, "crosses into classic figures")

    def test_a_tarmar_lobby_names_its_own_rules_and_promises_no_crossing(self):
        battle = self.open_battle()
        self.login_as(self.player)
        response = self.client.get(reverse("battle:detail", args=[battle.pk]))
        self.assertContains(response, "Tarmar")
        self.assertNotContains(response, "crosses into classic figures")


class SeatEndpointTest(LobbyViewTestMixin):
    def test_player_claims_readies_and_releases(self):
        battle = self.open_battle(seats=2)
        seat = self.open_seat(battle)
        self.login_as(self.player)
        response = self.client.post(
            reverse("battle:seat-claim", args=[battle.pk, seat.pk]),
            {"archetype": "archer"},
        )
        self.assertRedirects(response, reverse("battle:detail", args=[battle.pk]))
        seat.refresh_from_db()
        self.assertEqual(seat.player, self.player)

        response = self.client.post(
            reverse("battle:seat-ready", args=[battle.pk, seat.pk]),
            {"ready": "true"},
        )
        self.assertRedirects(response, reverse("battle:detail", args=[battle.pk]))
        seat.refresh_from_db()
        self.assertTrue(seat.is_ready)

        response = self.client.post(
            reverse("battle:seat-release", args=[battle.pk, seat.pk])
        )
        self.assertRedirects(response, reverse("battle:detail", args=[battle.pk]))
        seat.refresh_from_db()
        self.assertIsNone(seat.player)

    def test_claiming_a_taken_seat_reports_the_error(self):
        battle = self.open_battle()
        seat = self.open_seat(battle)
        claim_seat(battle.pk, seat.pk, self.player, archetype="archer")
        rival = self.create_user(username="rival")
        self.login_as(rival)
        response = self.client.post(
            reverse("battle:seat-claim", args=[battle.pk, seat.pk]),
            {"archetype": "wizard"},
        )
        # The lobby's controls are plain forms, so a refusal comes back as
        # the page with the reason on it, never as raw JSON (#339, item 2).
        self.assertEqual(response.status_code, 400)
        self.assertContains(
            response,
            escape(refusal_words().services.seat_already_taken),
            status_code=400,
        )
        self.assertTemplateUsed(response, "battle/battle_detail.html")

    def test_only_a_dm_starts_the_battle(self):
        battle = self.open_battle()
        seat = self.open_seat(battle)
        seat = claim_seat(battle.pk, seat.pk, self.player, archetype="archer")
        set_seat_ready(battle.pk, seat.pk, self.player, ready=True)
        self.login_as(self.player)
        response = self.client.post(reverse("battle:start", args=[battle.pk]))
        self.assertContains(
            response, escape(refusal_words().views.start_denied), status_code=403
        )
        self.switch_to(self.dm)
        response = self.client.post(reverse("battle:start", args=[battle.pk]))
        self.assertRedirects(response, reverse("battle:detail", args=[battle.pk]))
        battle.refresh_from_db()
        self.assertEqual(battle.status, Battle.STATUS_SETUP)

    def test_a_dms_lobby_is_not_readable_to_a_guest(self):
        """A guest cannot claim a seat in a battle they cannot even open —
        this one holds the DM's private generated characters (#273/#305).
        The guest's own lobby is exercised in ``test_guest_play``."""
        battle = self.open_battle()
        seat = self.open_seat(battle)
        response = self.client.post(
            reverse("battle:seat-claim", args=[battle.pk, seat.pk]),
            {"archetype": "archer"},
        )
        self.assertEqual(response.status_code, 404)


class ActAndStateEndpointTest(LobbyViewTestMixin):
    def awaiting_battle(self):
        battle = self.open_battle()
        seat = self.open_seat(battle)
        seat = claim_seat(battle.pk, seat.pk, self.player, archetype="archer")
        set_seat_ready(battle.pk, seat.pk, self.player, ready=True)
        start_battle(battle.pk)
        battle, _events = advance_turn(battle.pk)
        return battle, seat

    def act(self, battle, payload):
        """POST one action, bound to the pause the battle is actually on.

        ``combatant_id``/``turn`` are required of every client since #644;
        a case that wants to submit an unbound or stale choice overrides
        them in its own payload.
        """
        pending = battle.pending_input_json or {}
        body = pause_answered(pending)
        body.update(payload)
        return self.client.post(
            reverse("battle:act", args=[battle.pk]),
            json.dumps(body),
            content_type="application/json",
        )

    def test_the_awaited_player_acts_and_the_turn_completes(self):
        battle, _seat = self.awaiting_battle()
        chosen = battle.pending_input_json["candidates"][0]
        self.login_as(self.player)
        response = self.act(
            battle,
            {
                "letter": chosen["letter"],
                "target_id": chosen.get("target_id"),
                "spell_key": chosen.get("spell_key") or "",
            },
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["turn"], 1)
        self.assertIsNone(data["pending"])
        self.assertTrue(data["events"])
        self.assertTrue(
            any(event["event_type"] == "decision" for event in data["events"])
        )

    def test_an_unbound_submission_is_refused(self):
        """Every client names the pause it answered (#644). A body with no
        ``combatant_id``/``turn`` is the old shape, and the old shape is what
        let one figure's choice land on another."""
        battle, _seat = self.awaiting_battle()
        chosen = battle.pending_input_json["candidates"][0]
        self.login_as(self.player)
        response = self.client.post(
            reverse("battle:act", args=[battle.pk]),
            json.dumps({"letter": chosen["letter"]}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn(
            refusal_words().views.choice_combatant_id, response.json()["error"]
        )

    @with_fixed_refusals
    def test_a_submission_naming_another_combatant_is_refused(self):
        battle, seat = self.awaiting_battle()
        chosen = battle.pending_input_json["candidates"][0]
        other = battle.combatants.exclude(pk=seat.pk).first()
        self.login_as(self.player)
        response = self.act(
            battle,
            {
                "combatant_id": other.pk,
                "letter": chosen["letter"],
                "target_id": chosen.get("target_id"),
                "spell_key": chosen.get("spell_key") or "",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("services.stale_choice", response.json()["error"])
        battle.refresh_from_db()
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.turn_inputs_json, {})

    @with_fixed_refusals
    def test_a_submission_naming_another_turn_is_refused(self):
        battle, _seat = self.awaiting_battle()
        chosen = battle.pending_input_json["candidates"][0]
        self.login_as(self.player)
        response = self.act(
            battle,
            {
                "turn": battle.pending_input_json["turn"] + 1,
                "letter": chosen["letter"],
                "target_id": chosen.get("target_id"),
                "spell_key": chosen.get("spell_key") or "",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("services.stale_choice", response.json()["error"])

    @with_fixed_refusals
    def test_a_submission_made_on_a_menu_since_rebuilt_is_refused(self):
        """A ruling can rebuild the awaited figure's menu on the same figure
        and turn (#215), so the choice names its menu too (#215 review)."""
        battle, _seat = self.awaiting_battle()
        chosen = battle.pending_input_json["candidates"][0]
        self.login_as(self.player)
        response = self.act(
            battle,
            {
                "letter": chosen["letter"],
                "target_id": chosen.get("target_id"),
                "spell_key": chosen.get("spell_key") or "",
                MENU_TOKEN_KEY: "a menu no longer offered",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("services.stale_menu", response.json()["error"])
        battle.refresh_from_db()
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.turn_inputs_json, {})

    def post_without_a_menu(self, battle, payload):
        """POST a choice naming the figure and turn but no menu, as a tab
        still running a battle.js from before the token does."""
        pending = battle.pending_input_json
        body = {"combatant_id": pending["combatant_id"], "turn": pending["turn"]}
        return self.client.post(
            reverse("battle:act", args=[battle.pk]),
            json.dumps(body | payload),
            content_type="application/json",
        )

    @with_fixed_refusals
    def test_a_submission_with_no_menu_is_refused_when_the_pause_has_one(self):
        """The page answers a pause with a token by sending it back (#215
        review); a body without one comes from a page loaded before the
        update that added it, which no new choice can fix, so the endpoint
        asks for a reload. The service, which scripts call with no menu,
        does not refuse."""
        battle, _seat = self.awaiting_battle()
        chosen = battle.pending_input_json["candidates"][0]
        self.login_as(self.player)
        for label, payload in (
            ("a choice", {"letter": chosen["letter"]}),
            ("a hand-off to the AI", {"ai": True}),
        ):
            with self.subTest(label):
                response = self.post_without_a_menu(battle, payload)

                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn(
                    "services.page_from_before_update", response.json()["error"]
                )
                self.assertNotIn("services.stale_menu", response.json()["error"])
                battle.refresh_from_db()
                self.assertEqual(battle.status, Battle.STATUS_AWAITING)
                self.assertEqual(battle.turn_inputs_json, {})

    def test_a_pause_stored_with_no_menu_takes_a_choice_with_none(self):
        """A pause stored before the token existed is held to the figure and
        turn alone, at the endpoint as in the service."""
        battle, _seat = self.awaiting_battle()
        pending = dict(battle.pending_input_json)
        del pending[MENU_TOKEN_KEY]
        Battle.objects.filter(pk=battle.pk).update(pending_input_json=pending)
        battle.refresh_from_db()
        chosen = pending["candidates"][0]
        self.login_as(self.player)

        response = self.post_without_a_menu(
            battle,
            {
                "letter": chosen["letter"],
                "target_id": chosen.get("target_id"),
                "spell_key": chosen.get("spell_key") or "",
            },
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertIsNone(response.json()["pending"])

    def test_the_poll_carries_the_menu_token_and_the_page_sends_it_back(self):
        battle, _seat = self.awaiting_battle()
        self.login_as(self.player)
        pending = self.client.get(reverse("battle:state", args=[battle.pk])).json()[
            "pending"
        ]
        self.assertEqual(
            pending[MENU_TOKEN_KEY], battle.pending_input_json[MENU_TOKEN_KEY]
        )
        chosen = pending["candidates"][0]
        response = self.act(
            battle,
            {
                "letter": chosen["letter"],
                "target_id": chosen.get("target_id"),
                "spell_key": chosen.get("spell_key") or "",
                MENU_TOKEN_KEY: pending[MENU_TOKEN_KEY],
            },
        )
        self.assertEqual(response.status_code, 200, response.content)

    def test_another_player_may_not_act(self):
        battle, _seat = self.awaiting_battle()
        chosen = battle.pending_input_json["candidates"][0]
        rival = self.create_user(username="rival")
        self.login_as(rival)
        response = self.act(battle, {"letter": chosen["letter"]})
        # Watchable since the spectator flow — but never theirs to act in. A
        # 403, before the body is read (#182).
        self.assertEqual(response.status_code, 403)
        self.assertIn(
            refusal_words().services.not_your_combatant, response.json()["error"]
        )

    def test_a_bystander_may_not_hand_the_choice_to_the_ai(self):
        """Narrowed to bystanders by #308.

        This used to read "the DM may, players may not" — a rule that made
        sense while the DM was the only person who could run a battle. Two
        things moved it. Ownership replaced role (#305), so whoever made a
        battle runs it and a guest-made battle has no DM to unstick it; and
        control became a mode the seat's own player may change (#308), of
        which "let the AI take this one decision" is the smallest version.
        So the seat's player and the battle's owner may both stand the AI
        in — and somebody with no part in the battle still may not.
        """
        battle, _seat = self.awaiting_battle()
        rival = self.create_user(username="ai-rival")
        self.login_as(rival)
        response = self.act(battle, {"ai": True})
        # Refused before the body is read (#182), so the sentence is the one
        # every stranger gets, not the hand-off's own.
        self.assertEqual(response.status_code, 403)
        self.assertIn(
            refusal_words().services.not_your_combatant, response.json()["error"]
        )

    def test_the_seats_own_player_may_stand_the_ai_in_for_one_decision(self):
        battle, _seat = self.awaiting_battle()
        self.login_as(self.player)
        response = self.act(battle, {"ai": True})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["turn"], 1)

    def test_the_dm_may_hand_the_choice_to_the_ai(self):
        battle, _seat = self.awaiting_battle()
        self.login_as(self.dm)
        response = self.act(battle, {"ai": True})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["turn"], 1)

    def test_state_poll_shows_pending_and_filters_events(self):
        battle, seat = self.awaiting_battle()
        self.login_as(self.player)
        response = self.client.get(reverse("battle:state", args=[battle.pk]))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["status"], "awaiting")
        self.assertEqual(data["pending"]["combatant_id"], seat.pk)
        self.assertTrue(data["pending"]["is_you"])
        self.assertTrue(data["pending"]["candidates"])
        self.assertEqual(data["events"], [])
        seats_by_id = {s["combatant_id"]: s for s in data["seats"]}
        self.assertTrue(seats_by_id[seat.pk]["is_you"])

        chosen = data["pending"]["candidates"][0]
        self.act(
            battle,
            {
                "letter": chosen["letter"],
                "target_id": chosen.get("target_id"),
                "spell_key": chosen.get("spell_key") or "",
            },
        )
        response = self.client.get(
            reverse("battle:state", args=[battle.pk]), {"after": "0"}
        )
        data = response.json()
        self.assertEqual(data["turn"], 1)
        self.assertTrue(data["events"])
        top = max(event["sequence"] for event in data["events"])
        response = self.client.get(
            reverse("battle:state", args=[battle.pk]), {"after": str(top)}
        )
        self.assertEqual(response.json()["events"], [])

    def test_candidates_hide_from_bystanders(self):
        """A second seated player sees who is awaited, not their options."""
        battle = self.open_battle(seats=2, count=0, seed=12)
        seats = list(battle.combatants.filter(is_open_seat=True))
        seat_one = claim_seat(battle.pk, seats[0].pk, self.player, archetype="archer")
        other = self.create_player(username="secondplayer")
        claim_seat(battle.pk, seats[1].pk, other, archetype="wizard")
        set_seat_ready(battle.pk, seat_one.pk, self.player, ready=True)
        set_seat_ready(battle.pk, seats[1].pk, other, ready=True)
        start_battle(battle.pk)
        battle, _events = advance_turn(battle.pk)
        awaited_id = battle.pending_input_json["combatant_id"]
        bystander = other if awaited_id == seat_one.pk else self.player
        self.login_as(bystander)
        response = self.client.get(reverse("battle:state", args=[battle.pk]))
        pending = response.json()["pending"]
        self.assertFalse(pending["is_you"])
        self.assertEqual(pending["candidates"], [])
        self.switch_to(self.dm)
        response = self.client.get(reverse("battle:state", args=[battle.pk]))
        self.assertTrue(response.json()["pending"]["candidates"])
