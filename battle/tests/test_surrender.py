"""A player gives up a fight they do not want to finish (tarmar-studio #411).

A figure that surrenders leaves the board. With one side left that ends the
battle; with more the fight goes on without it. Only a figure a person plays
may, and only whoever acts for it says so.
"""

import json
import re

from django.test import Client
from django.urls import reverse

from battle import control, profiles
from battle.battle_result import result_of
from battle.models import SURRENDERED_KEY, VITALS_KEY, Battle, BattleEvent
from battle.persistence import CLASSIC_PROFILE, TARMAR_PROFILE
from battle.profiles import EVENTS_SO_FAR_KEY, shown_state
from battle.refusal_words import refusal_words
from battle.services import (
    VERDICT_KEYS,
    BattleRefusal,
    advance_turn,
    create_battle,
    may_surrender,
    rename_combatant,
    restart_battle,
    results_recorded,
    set_combatant_control_mode,
    surrender,
    surrendered,
)
from battle.tests.fixed_refusals import with_fixed_refusals
from battle.tests.test_board_at_the_pause import AI_MOVES_FIRST_SEED
from battle.wording import words
from characters.services import seated_in_a_live_fight
from common.helpers import SCRIPT_CALLER_HEADERS
from common.test_helpers import BaseTestCase, create_character


def on_the_board(battle: Battle) -> set[int]:
    """The ids of the figures the battle's board holds."""
    return {figure["combatant_id"] for figure in profiles.view_of(battle)["combatants"]}


class SurrenderCases:
    """The cases both rules profiles share."""

    rules_profile = ""

    def a_battle(self, count: int, *, played: int = 1, **arguments) -> Battle:
        """A battle whose first ``played`` figures a person plays, stopped at
        the first of them the turn comes to."""
        battle = create_battle(
            self.dm,
            name="Giving up",
            count=count,
            seed=AI_MOVES_FIRST_SEED,
            rules_profile=self.rules_profile,
            **arguments,
        )
        self.figures = [row.pk for row in battle.combatants.order_by("pk")]
        for figure in self.figures[:played]:
            set_combatant_control_mode(battle.pk, figure, control.MANUAL)
        battle, _events = advance_turn(battle.pk)
        self.assertTrue(battle.pending_input_json)
        return battle

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()

    def test_with_one_side_left_the_battle_ends_and_they_win(self):
        battle = self.a_battle(2)
        giving_up, other = self.figures
        so_far = battle.pending_input_json[EVENTS_SO_FAR_KEY]
        self.assertTrue(so_far)
        saved = battle.events.count()

        battle, events = surrender(battle.pk, giving_up)

        self.assertEqual(battle.status, Battle.STATUS_FINISHED)
        self.assertEqual(battle.pending_input_json, {})
        self.assertEqual(on_the_board(battle), {other})
        # What the turn had done is kept, then the surrender, then who won.
        logged = list(battle.events.order_by(BattleEvent.SEQUENCE))[saved:]
        self.assertEqual([event.pk for event in logged], [event.pk for event in events])
        self.assertEqual(
            [event.message for event in logged[: len(so_far)]],
            [event["message"] for event in so_far],
        )
        self.assertEqual(logged[len(so_far)].payload[SURRENDERED_KEY], giving_up)
        self.assertTrue(logged[-1].payload.keys() & set(VERDICT_KEYS))
        numbers = [event.sequence for event in battle.events.order_by("pk")]
        self.assertEqual(len(numbers), len(set(numbers)))
        result = result_of(battle)
        assert result is not None
        rows = battle.combatants.in_bulk()
        self.assertIn(rows[other].display_name, result.headline)
        self.assertEqual(
            result.fallen,
            (
                words().battle_result.surrendered.format(
                    name=rows[giving_up].display_name
                ),
            ),
        )

    def test_with_two_sides_left_the_fight_goes_on_without_them(self):
        battle = self.a_battle(3)
        giving_up = self.figures[0]

        battle, _events = surrender(battle.pk, giving_up)

        self.assertFalse(battle.is_over)
        self.assertEqual(on_the_board(battle), set(self.figures[1:]))
        self.assertEqual(list(surrendered(battle)), [giving_up])
        # The turn no longer waits for them: the AI's figures play it out.
        turn = battle.turn_number
        battle, events = advance_turn(battle.pk)
        self.assertEqual(battle.turn_number, turn + 1)
        self.assertEqual(battle.pending_input_json, {})
        name = battle.combatants.get(pk=giving_up).display_name
        self.assertNotIn(name, {event.actor for event in events})

    def test_a_figure_out_of_the_fight_cannot_surrender_again(self):
        battle = self.a_battle(3)
        battle, _events = surrender(battle.pk, self.figures[0])
        self.assertNotIn(self.figures[0], may_surrender(battle))
        with self.assertRaises(BattleRefusal):
            surrender(battle.pk, self.figures[0])

    def test_the_ai_never_surrenders(self):
        battle = self.a_battle(3)
        self.assertEqual(may_surrender(battle), {self.figures[0]})
        with self.assertRaises(BattleRefusal) as refused:
            surrender(battle.pk, self.figures[1])
        name = battle.combatants.get(pk=self.figures[1]).display_name
        self.assertEqual(
            str(refused.exception),
            refusal_words().services.ai_never_surrenders.format(name=name),
        )

    def test_a_battle_over_takes_no_surrender(self):
        battle = self.a_battle(2, played=2)
        battle, _events = surrender(battle.pk, self.figures[0])
        self.assertEqual(may_surrender(battle), frozenset())
        with self.assertRaises(BattleRefusal) as refused:
            surrender(battle.pk, self.figures[1])
        self.assertEqual(str(refused.exception), refusal_words().services.battle_over)

    def test_a_restart_has_everybody_back(self):
        battle = self.a_battle(3)
        battle, _events = surrender(battle.pk, self.figures[0])
        restart_battle(battle.pk, is_game_master=True)
        battle.refresh_from_db()
        self.assertEqual(on_the_board(battle), set(self.figures))
        self.assertEqual(surrendered(battle), {})

    def test_a_figure_gone_can_still_be_renamed(self):
        """The roster keeps its row, and the result its name."""
        battle = self.a_battle(2)
        battle, _events = surrender(battle.pk, self.figures[0])
        rename_combatant(battle.pk, self.figures[0], "Quitter")
        result = result_of(Battle.objects.get(pk=battle.pk))
        assert result is not None
        self.assertEqual(
            result.fallen,
            (words().battle_result.surrendered.format(name="Quitter"),),
        )


class TarmarSurrenderTest(SurrenderCases, BaseTestCase):
    rules_profile = TARMAR_PROFILE


class ClassicSurrenderTest(SurrenderCases, BaseTestCase):
    rules_profile = CLASSIC_PROFILE


class SurrenderOnTheRecordTest(BaseTestCase):
    """A fight that writes to records writes what the surrender left."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.character = create_character(self.create_user("player"), name="Aldwin")

    def stopped_mid_turn_hurt(self, count: int) -> Battle:
        """A battle stopped for Aldwin, on whose board they have lost 4 fatigue
        this turn: a wound no saved turn holds."""
        battle = create_battle(
            self.dm,
            name="On the record",
            count=count,
            seed=AI_MOVES_FIRST_SEED,
            character_ids=(self.character.pk,),
        )
        self.seat = battle.combatants.get(character=self.character)
        set_combatant_control_mode(battle.pk, self.seat.pk, control.MANUAL)
        battle, _events = advance_turn(battle.pk)
        profile = profiles.for_battle(battle)
        pending = battle.pending_input_json
        (figure,) = [
            figure
            for figure in pending["board"]["combatants"]
            if figure["combatant_id"] == self.seat.pk
        ]
        figure["fatigue"] -= 4
        battle.save()
        self.left_with = profile.figure_vitals(shown_state(battle))[self.seat.pk]
        return battle

    def recorded(self) -> tuple[int | None, int | None]:
        self.character.refresh_from_db()
        return self.character.current_fatigue, self.character.current_body

    def test_the_wounds_of_the_turn_so_far_reach_the_record(self):
        for count in (1, 2):
            with self.subTest(ends=count == 1):
                battle = self.stopped_mid_turn_hurt(count)
                before = len(self.character.history)
                battle, _events = surrender(battle.pk, self.seat.pk)
                self.assertEqual(battle.is_over, count == 1)
                self.assertEqual(
                    self.recorded(), (self.left_with.fatigue, self.left_with.body)
                )
                self.assertTrue(results_recorded(battle))
                self.assertEqual(len(self.character.history), before + 1)
                # The Game Master's restart hands the wounds back.
                restart_battle(battle.pk, is_game_master=True)
                fatigue, _body = self.recorded()
                assert fatigue is not None
                self.assertEqual(fatigue - 4, self.left_with.fatigue)

    def test_the_sheet_is_free_again_though_the_fight_goes_on(self):
        """Off the board, so its next survival save is the sheet's to roll."""
        battle = self.stopped_mid_turn_hurt(2)
        self.assertTrue(seated_in_a_live_fight(self.character))
        battle, _events = surrender(battle.pk, self.seat.pk)
        self.assertFalse(battle.is_over)
        self.assertFalse(seated_in_a_live_fight(self.character))
        restart_battle(battle.pk, is_game_master=True)
        self.assertTrue(seated_in_a_live_fight(self.character))

    def test_a_figure_gone_is_renamed_while_the_records_have_moved(self):
        """The turn can't be run then, so the stored board alone is renamed."""
        other = create_character(self.create_user("another"), name="Brand")
        battle = create_battle(
            self.dm,
            name="Moved records",
            count=1,
            seed=AI_MOVES_FIRST_SEED,
            character_ids=(self.character.pk, other.pk),
        )
        seats = [
            battle.combatants.get(character=character)
            for character in (self.character, other)
        ]
        for seat in seats:
            set_combatant_control_mode(battle.pk, seat.pk, control.MANUAL)
        advance_turn(battle.pk)
        leaving, staying = seats
        battle, _events = surrender(battle.pk, leaving.pk)
        self.assertEqual(battle.pending_input_json["combatant_id"], staying.pk)
        other.refresh_from_db()
        other.fatigue_damage = (other.fatigue_damage or 0) + 1
        other.save()

        battle, renamed = rename_combatant(battle.pk, leaving.pk, "Quitter")

        self.assertEqual(renamed.display_name, "Quitter")
        self.assertEqual(battle.pending_input_json["combatant_id"], staying.pk)


@with_fixed_refusals
class SurrenderEndpointTest(BaseTestCase):
    """Who may, and what the page gets back."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.battle = create_battle(
            self.dm, name="Asked over the wire", count=3, seed=AI_MOVES_FIRST_SEED
        )
        self.figure, self.other, self.third = self.battle.combatants.order_by("pk")
        set_combatant_control_mode(self.battle.pk, self.figure.pk, control.MANUAL)
        advance_turn(self.battle.pk)

    def post(self, figure, client=None, **headers):
        return (client or self.client).post(
            reverse("battle:combatant-surrender", args=[self.battle.pk, figure.pk]),
            headers=headers,
        )

    def state(self, client=None, **query) -> dict:
        response = (client or self.client).get(
            reverse("battle:state", args=[self.battle.pk]), query
        )
        return json.loads(response.content)

    def test_the_runner_is_offered_it_and_the_page_drops_the_figure(self):
        self.login_as(self.dm)
        (seat,) = [seat for seat in self.state()["seats"] if seat["surrender"]]
        self.assertEqual(seat["combatant_id"], self.figure.pk)
        url = seat["surrender_button"]["url"]
        page = self.client.get(reverse("battle:detail", args=[self.battle.pk]))
        self.assertContains(page, f'action="{url}"')
        self.assertIn(url, self.state()["surrender_html"])

        response = self.post(self.figure, **SCRIPT_CALLER_HEADERS)

        self.assertEqual(response.status_code, 200)
        body = json.loads(response.content)
        self.assertEqual(body["surrender_html"], "")
        self.assertIn(
            words().surrender.log_line.format(name=self.figure.display_name),
            json.dumps(body["events"]),
        )
        self.battle.refresh_from_db()
        self.assertNotIn(self.figure.pk, on_the_board(self.battle))

    def test_every_row_has_the_button_hidden_until_the_figure_may(self):
        """So a figure handed to a person later gets it without a reload."""
        self.login_as(self.dm)
        page = self.client.get(reverse("battle:detail", args=[self.battle.pk]))
        rows = re.findall(
            r'<form[^>]*class="battle-surrender-form"\s+data-combatant="(\d+)"([^>]*)>',
            page.content.decode(),
        )
        self.assertEqual(
            {int(figure) for figure, rest in rows if rest.endswith(" hidden")},
            {self.other.pk, self.third.pk},
        )

    def test_the_line_tells_no_viewer_the_figures_mana_or_debt(self):
        """The payload keeps its vitals, for a restart; the page never has them."""
        stranger = Client()
        stranger.force_login(self.create_user("stranger"))
        surrender(self.battle.pk, self.figure.pk)
        saved = self.battle.events.get(payload__has_key=SURRENDERED_KEY)
        self.assertIn("mana", saved.payload[VITALS_KEY])
        told = [
            event["payload"]
            for event in self.state(stranger, after=0)["events"]
            if SURRENDERED_KEY in event["payload"]
        ]
        self.assertEqual(told, [{SURRENDERED_KEY: self.figure.pk}])

    def test_a_form_post_goes_back_to_the_page(self):
        self.login_as(self.dm)
        response = self.post(self.figure)
        self.assertRedirects(response, reverse("battle:detail", args=[self.battle.pk]))
        page = self.client.get(response["Location"])
        self.assertContains(
            page, words().surrender.log_line.format(name=self.figure.display_name)
        )

    def test_nobody_else_may(self):
        """Not a stranger, signed in or not, and they are not offered it."""
        stranger = Client()
        stranger.force_login(self.create_user("stranger"))
        for client in (stranger, Client()):
            with self.subTest(client=client.session.items()):
                self.assertIn(self.post(self.figure, client).status_code, (403, 404))
                self.battle.refresh_from_db()
                self.assertIn(self.figure.pk, on_the_board(self.battle))
        self.assertFalse(
            any(seat["surrender"] for seat in self.state(stranger)["seats"])
        )

    def test_a_held_seat_is_its_players_to_give_up(self):
        player, rival = self.create_user("holder"), self.create_user("rival")
        self.battle.combatants.filter(pk=self.figure.pk).update(player=player)
        for user, expected in ((rival, 403), (player, 302)):
            with self.subTest(user=user.username):
                client = Client()
                client.force_login(user)
                self.assertEqual(self.post(self.figure, client).status_code, expected)

    def test_what_cannot_be_is_refused_in_words(self):
        self.login_as(self.dm)
        response = self.post(self.other, **SCRIPT_CALLER_HEADERS)
        self.assertEqual(response.status_code, 400)
        self.assertIn("ai_never_surrenders", response.content.decode())
        gone = self.client.post(
            reverse("battle:combatant-surrender", args=[self.battle.pk, 0])
        )
        self.assertEqual(gone.status_code, 404)

    def test_the_question_says_when_it_would_end_the_battle(self):
        self.login_as(self.dm)
        asked = words().surrender
        self.assertEqual(
            self.state()["seats"][0]["surrender"]["question"],
            asked.question.format(name=self.figure.display_name),
        )
        set_combatant_control_mode(self.battle.pk, self.other.pk, control.MANUAL)
        surrender(self.battle.pk, self.other.pk)
        self.assertEqual(
            self.state()["seats"][0]["surrender"]["question"],
            asked.question_ends.format(name=self.figure.display_name),
        )

    def test_the_command_bar_offers_the_figure_awaited_or_the_only_one(self):
        self.login_as(self.dm)
        self.assertIn(f"/{self.figure.pk}/", self.state()["surrender_html"])
        # Two played, with neither awaited: each has its own row's button.
        set_combatant_control_mode(self.battle.pk, self.other.pk, control.MANUAL)
        Battle.objects.filter(pk=self.battle.pk).update(pending_input_json={})
        self.assertEqual(self.state()["surrender_html"], "")
