"""A player's figure pushes an enemy back only when the player says so (#385)."""

from __future__ import annotations

import json
from dataclasses import asdict
from unittest import mock

from django.urls import reverse
from tarmar_engine.policy import RetreatChoice

from battle import control, profiles, push_menu, services, turn_menu
from battle.access import Actor
from battle.models import Battle
from battle.refusal_words import refusal_words
from battle.refusals import BattleRefusal
from battle.services import (
    advance_turn,
    create_battle,
    record_player_action,
    rename_combatant,
    set_combatant_control_mode,
    set_hth_agreement,
    surrender,
)
from battle.signals import battle_ended
from battle.views import pending_payload
from common.helpers import SCRIPT_CALLER_HEADERS
from common.test_helpers import BaseTestCase

from .rulings_words import FIXED_WORDS, with_fixed_words

SAID = FIXED_WORDS.push

#: A seed whose second pause-for-a-push comes from a pair in hand-to-hand, and
#: one whose first comes from a pair standing apart.
SEED_IN_CLOSE = 4
SEED_APART = 5
#: Three figures, a push whose enemy was struck, and two sides left standing
#: if the pusher gives up; and five, two of whom may push in one turn.
SEED_OF_THREE = 1
SEED_OF_TWO_PUSHES = 1

#: More pauses than any of these fights takes to reach its first push.
PAUSE_LIMIT = 40


class PushFights(BaseTestCase):
    """A fight played by hand, two figures unless a test says otherwise."""

    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm()

    def start(self, seed: int, count: int = 2) -> Battle:
        """The battle, every choice asked for."""
        battle = create_battle(self.game_master, name="Push", count=count, seed=seed)
        for figure in battle.combatants.all():
            set_combatant_control_mode(battle.pk, figure.pk, control.MANUAL)
        battle, _events = advance_turn(battle.pk)
        return battle

    def at_a_push(self, seed: int, count: int = 2) -> Battle:
        """The battle, stopped at its first question about a push; every
        action until then is the AI's."""
        battle = self.start(seed, count)
        for _pause in range(PAUSE_LIMIT):
            if not battle.pending_input_json:
                battle, _events = advance_turn(battle.pk)
            if push_menu.asks_about_a_push(battle.pending_input_json["candidates"]):
                return battle
            battle, _events = self.act(battle, as_ai=True)
        raise AssertionError("no push was asked about")

    def act(self, battle: Battle, letter: str = "", **choice):
        pending = battle.pending_input_json
        chosen = next(
            (
                candidate
                for candidate in pending["candidates"]
                if candidate["letter"] == letter
            ),
            {},
        )
        return record_player_action(
            battle.pk,
            self.game_master,
            combatant_id=pending["combatant_id"],
            turn=pending["turn"],
            letter=letter,
            target_id=chosen.get("target_id"),
            **choice,
        )

    def figures(self, battle: Battle):
        """The pusher and the enemy the pending menu names, off the board
        the page shows."""
        pending = battle.pending_input_json
        state = profiles.shown_state(battle)
        return (
            state.by_id(pending["combatant_id"]),
            state.by_id(pending["candidates"][0]["target_id"]),
        )

    def after(self, battle: Battle, *figures):
        """The same figures on the board as it is stored now."""
        state = profiles.shown_state(battle)
        return tuple(state.by_id(figure.combatant_id) for figure in figures)

    def said(self, events) -> str:
        return "\n".join(event.message for event in events)


@with_fixed_words
class PushMenuTest(PushFights):
    """The menu, and what each answer does."""

    def test_the_turn_stops_and_nobody_has_moved(self):
        battle = self.at_a_push(SEED_APART)
        pusher, enemy = self.figures(battle)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.turn_number, battle.pending_input_json["turn"] - 1)
        menu = battle.pending_input_json["candidates"]
        self.assertEqual(
            [option["letter"] for option in menu],
            [turn_menu.PUSH_AND_FOLLOW, turn_menu.PUSH_AND_STAND, turn_menu.LET_BE],
        )
        self.assertEqual(
            [option["name"] for option in menu],
            [SAID.follow_name, SAID.stand_name, SAID.let_be_name],
        )
        self.assertEqual([option["ai_choice"] for option in menu], [True, False, False])
        first_hex = menu[0]["destination_bearings"][0]
        self.assertEqual(
            menu[0]["plain"], SAID.follow.format(aimed=enemy.name, bearing=first_hex)
        )
        self.assertEqual(menu[2]["plain"], SAID.let_be.format(aimed=enemy.name))
        # The hexes are counted from the enemy, one step off each.
        self.assertEqual(
            menu[0]["destination_bearings"],
            [
                profiles.tarmar_hex_bearing(enemy.position, tuple(cell))
                for cell in menu[0]["destinations"]
            ],
        )
        self.assertNotIn(list(pusher.position), menu[0]["destinations"])

    def test_in_hand_to_hand_each_push_says_it_parts_them(self):
        battle = self.at_a_push(SEED_IN_CLOSE)
        pusher, enemy = self.figures(battle)
        self.assertIn(enemy.combatant_id, pusher.hth_with)
        follow, stand, let_be = battle.pending_input_json["candidates"]
        for option, sentence in ((follow, SAID.follow), (stand, SAID.stand)):
            line = sentence.format(
                aimed=enemy.name, bearing=option["destination_bearings"][0]
            )
            self.assertEqual(
                option["plain"], SAID.ends_close.format(line=line, aimed=enemy.name)
            )
        self.assertEqual(let_be["plain"], SAID.let_be.format(aimed=enemy.name))

    def test_a_push_followed_moves_both_and_ends_hand_to_hand(self):
        battle = self.at_a_push(SEED_IN_CLOSE)
        pusher, enemy = self.figures(battle)
        goes_to = battle.pending_input_json["candidates"][0]["destinations"][0]
        battle, events = self.act(battle, turn_menu.PUSH_AND_FOLLOW)
        pushed_from = enemy.position
        pusher, enemy = self.after(battle, pusher, enemy)
        self.assertEqual(list(enemy.position), goes_to)
        self.assertEqual(pusher.position, pushed_from)
        self.assertEqual((pusher.hth_with, enemy.hth_with), ([], []))
        self.assertIn(f"forces {enemy.name} back a hex and advances", self.said(events))

    def test_a_push_without_following_leaves_the_pusher_where_it_stood(self):
        battle = self.at_a_push(SEED_IN_CLOSE)
        pusher, enemy = self.figures(battle)
        stood, chosen_hex = (
            pusher.position,
            battle.pending_input_json["candidates"][1]["destinations"][1],
        )
        battle, events = self.act(
            battle, turn_menu.PUSH_AND_STAND, destination=tuple(chosen_hex)
        )
        pusher, enemy = self.after(battle, pusher, enemy)
        self.assertEqual(list(enemy.position), chosen_hex)
        self.assertEqual(pusher.position, stood)
        self.assertEqual((pusher.hth_with, enemy.hth_with), ([], []))
        self.assertNotIn("advances", self.said(events))

    def test_letting_them_be_moves_nobody_and_keeps_hand_to_hand(self):
        battle = self.at_a_push(SEED_IN_CLOSE)
        pusher, enemy = self.figures(battle)
        before = (pusher.position, enemy.position)
        battle, events = self.act(battle, turn_menu.LET_BE)
        pusher, enemy = self.after(battle, pusher, enemy)
        self.assertEqual((pusher.position, enemy.position), before)
        self.assertEqual(pusher.hth_with, [enemy.combatant_id])
        self.assertIn(
            f"{pusher.name} does not push {enemy.name} back", self.said(events)
        )

    def test_the_turn_played_after_the_answer_is_the_turn_shown(self):
        """The answer adds the push and takes nothing back: every line the
        page showed while it asked is in the turn, in the same order."""
        battle = self.at_a_push(SEED_IN_CLOSE)
        shown = [
            event["message"] for event in battle.pending_input_json["events_so_far"]
        ]
        self.assertTrue(shown)
        _battle, events = self.act(battle, turn_menu.LET_BE)
        self.assertEqual([event.message for event in events][: len(shown)], shown)

    def test_handed_to_the_ai_the_enemy_is_pushed_straight_back(self):
        battle = self.at_a_push(SEED_APART)
        _pusher, enemy = self.figures(battle)
        straight_back = battle.pending_input_json["candidates"][0]["destinations"][0]
        battle, _events = self.act(battle, as_ai=True)
        (enemy,) = self.after(battle, enemy)
        self.assertEqual(list(enemy.position), straight_back)

    def test_a_hex_the_menu_does_not_offer_is_refused_and_asked_again(self):
        battle = self.at_a_push(SEED_APART)
        pusher, enemy = self.figures(battle)
        with self.assertRaisesRegex(BattleRefusal, f"cannot move {enemy.name} 1 hex"):
            self.act(battle, turn_menu.PUSH_AND_STAND, destination=pusher.position)
        battle.refresh_from_db()
        self.assertTrue(
            push_menu.asks_about_a_push(battle.pending_input_json["candidates"])
        )

    def test_an_enemy_with_nowhere_to_go_is_pushed_or_let_be(self):
        """Nobody can follow, and no hex is offered: the enemy saves or
        falls, and is not parted from a figure in hand-to-hand with it."""
        battle = self.at_a_push(SEED_IN_CLOSE)
        pusher, enemy = self.figures(battle)
        menu = push_menu.push_menu(
            profiles.shown_state(battle), pusher, enemy, hexes=[], may_follow=[]
        )
        self.assertEqual(
            [(option.letter, option.name, option.plain) for option in menu],
            [
                (
                    turn_menu.PUSH_AND_STAND,
                    SAID.blocked_name,
                    SAID.blocked.format(aimed=enemy.name),
                ),
                (
                    turn_menu.LET_BE,
                    SAID.let_be_name,
                    SAID.let_be.format(aimed=enemy.name),
                ),
            ],
        )
        self.assertEqual(
            push_menu.retreat_choice(menu[0], None),
            RetreatChoice(destination=None, advance=False),
        )
        self.assertIsNone(push_menu.retreat_choice(menu[0], (0, 0)))

    def test_where_the_pusher_cannot_follow_it_is_not_offered(self):
        battle = self.at_a_push(SEED_APART)
        pusher, enemy = self.figures(battle)
        menu = push_menu.push_menu(
            profiles.shown_state(battle), pusher, enemy, hexes=[(0, 0)], may_follow=[]
        )
        self.assertEqual(
            [option.letter for option in menu],
            [turn_menu.PUSH_AND_STAND, turn_menu.LET_BE],
        )

    def test_an_ai_figure_is_never_asked(self):
        battle = create_battle(
            self.game_master, name="Push", count=2, seed=SEED_IN_CLOSE
        )
        while not battle.is_over:
            battle, _events = advance_turn(battle.pk)
            self.assertFalse(battle.pending_input_json)
        self.assertTrue(battle.events.filter(message__contains="back a hex").exists())

    def test_a_pusher_who_surrenders_is_not_asked_again(self):
        battle = self.at_a_push(SEED_APART)
        battle, _events = surrender(
            battle.pk, battle.pending_input_json["combatant_id"]
        )
        self.assertEqual(battle.status, Battle.STATUS_FINISHED)
        self.assertFalse(battle.pending_input_json)

    def test_the_page_is_sent_the_pushs_words_and_no_letters(self):
        battle = self.at_a_push(SEED_APART)
        actor = Actor(user=self.game_master, guest_key="")
        payload = pending_payload(battle, actor)
        assert payload is not None
        self.assertEqual(payload["panel_words"], asdict(FIXED_WORDS.push_panel))
        self.assertIsNone(payload["magic"])
        # The push is the question, not an engaged menu: no engaged line over
        # it, though the pusher still stands beside its foe (the #405 review).
        self.assertEqual(payload["engaged"], "")
        for option in payload["candidates"]:
            self.assertEqual(option[turn_menu.RULES_LETTER_KEY], "")
            self.assertEqual(option[turn_menu.STRIKES_KEY], "")

    def test_the_panels_words_for_a_push_are_the_panels_own(self):
        """Each takes the place of one of the turn panel's, by its key."""
        self.assertLessEqual(
            set(asdict(FIXED_WORDS.push_panel)), set(asdict(FIXED_WORDS.turn_panel))
        )

    def test_an_action_is_asked_about_in_the_panels_own_words(self):
        battle = self.start(SEED_APART)
        payload = pending_payload(battle, Actor(user=self.game_master, guest_key=""))
        assert payload is not None
        self.assertNotIn("panel_words", payload)


@with_fixed_words
class TheDiceStandTest(PushFights):
    """The turn stops for a push with every blow of it on the page, so nothing
    a player may do there takes the blows back (#385 review)."""

    def struck(self, battle: Battle, enemy) -> tuple[int, int]:
        """The enemy's Fatigue as the turn began, and as the page shows it."""
        began = profiles.for_battle(battle).load(battle.state_json)
        before = began.by_id(enemy.combatant_id).fatigue
        self.assertLess(enemy.fatigue, before)
        return before, enemy.fatigue

    def battles_heard_to_end(self) -> list[int]:
        """Filled with each battle's id as its end is signalled."""
        heard: list[int] = []

        def hear(battle, **_signal):
            heard.append(battle.pk)

        battle_ended.connect(hear, weak=False, dispatch_uid="push-test")
        self.addCleanup(battle_ended.disconnect, dispatch_uid="push-test")
        return heard

    def assert_the_turn_is_over(self, battle: Battle, turn: int, lines: list[str]):
        battle.refresh_from_db()
        self.assertEqual(battle.turn_number, turn)
        self.assertEqual(battle.turn_inputs_json, {})
        logged = list(
            battle.events.order_by("sequence").values_list("message", flat=True)
        )
        # Every turn opens with the same line: the last is this turn's.
        first = len(logged) - 1 - logged[::-1].index(lines[0])
        self.assertEqual(logged[first : first + len(lines)], lines)

    def shown_lines(self, battle: Battle) -> list[str]:
        return [
            event["message"] for event in battle.pending_input_json["events_so_far"]
        ]

    def test_a_figure_handed_to_the_ai_and_back_keeps_its_wounds(self):
        for whose in ("pusher", "enemy"):
            with self.subTest(whose):
                battle = self.at_a_push(SEED_APART)
                pusher, enemy = self.figures(battle)
                _before, after = self.struck(battle, enemy)
                turn, lines = (
                    battle.pending_input_json["turn"],
                    self.shown_lines(battle),
                )
                figure = pusher if whose == "pusher" else enemy
                for mode in (control.AUTOMATIC, control.MANUAL):
                    set_combatant_control_mode(battle.pk, figure.combatant_id, mode)
                self.assert_the_turn_is_over(battle, turn, lines)
                self.assertEqual(self.after(battle, enemy)[0].fatigue, after)
                self.assertTrue(
                    battle.events.filter(
                        message=FIXED_WORDS.services.push_not_chosen.format(
                            names=pusher.name
                        )
                    ).exists()
                )
                # Nobody chose to push, and nobody is said to have declined.
                self.assertFalse(
                    battle.events.filter(message__contains="does not push").exists()
                )

    def test_another_player_cannot_take_the_push_away(self):
        """Not by handing over their own figure, the enemy's least of all;
        the pusher's own player and a Game Master may."""
        battle = self.at_a_push(SEED_APART)
        pusher, enemy = self.figures(battle)
        theirs, mine = (
            self.create_user(username="enemys"),
            self.create_user(username="pushers"),
        )
        for figure, player in ((enemy, theirs), (pusher, mine)):
            battle.combatants.filter(pk=figure.combatant_id).update(player=player)
        refused = refusal_words().services.push_comes_first.format(
            pusher=pusher.name, name=enemy.name
        )
        with self.assertRaisesMessage(BattleRefusal, refused):
            set_combatant_control_mode(
                battle.pk,
                enemy.combatant_id,
                control.AUTOMATIC,
                by=Actor(user=theirs, guest_key=""),
            )
        battle.refresh_from_db()
        self.assertTrue(
            push_menu.asks_about_a_push(battle.pending_input_json["candidates"])
        )
        self.assertTrue(
            control.is_manual(battle, battle.combatants.get(pk=enemy.combatant_id))
        )
        turn = battle.pending_input_json["turn"]
        set_combatant_control_mode(
            battle.pk,
            pusher.combatant_id,
            control.AUTOMATIC,
            by=Actor(user=mine, guest_key=""),
        )
        battle.refresh_from_db()
        self.assertEqual(battle.turn_number, turn)

    def test_the_page_tells_the_other_player_why(self):
        battle = self.at_a_push(SEED_APART)
        pusher, enemy = self.figures(battle)
        theirs = self.create_user(username="enemys")
        battle.combatants.filter(pk=enemy.combatant_id).update(player=theirs)
        self.login_as(theirs)
        answer = self.client.post(
            reverse("battle:combatant-control", args=[battle.pk, enemy.combatant_id]),
            json.dumps({"control_mode": control.AUTOMATIC}),
            content_type="application/json",
            headers=SCRIPT_CALLER_HEADERS,
        )
        self.assertEqual(answer.status_code, 400)
        self.assertIn(pusher.name, answer.content.decode())

    def test_an_answer_overtaken_by_the_turns_end_plays_no_other_turn(self):
        """The hand-over lands after the answer is stored and before the turn
        resumes: the turn is played once, with the answer in it."""
        battle = self.at_a_push(SEED_APART)
        pusher, enemy = self.figures(battle)
        turn = battle.pending_input_json["turn"]
        resume = services.advance_turn

        def overtaken(battle_id, **resuming):
            set_combatant_control_mode(battle_id, enemy.combatant_id, control.AUTOMATIC)
            return resume(battle_id, **resuming)

        heard = self.battles_heard_to_end()
        with (
            mock.patch("battle.services.advance_turn", side_effect=overtaken),
            mock.patch("battle.services.STALEMATE_TURNS", 0),
            self.captureOnCommitCallbacks(execute=True),
        ):
            battle, events = self.act(battle, turn_menu.PUSH_AND_STAND)
        # It also ended the battle, which is said once.
        self.assertEqual(heard, [battle.pk])
        self.assertEqual(battle.turn_number, turn)
        self.assertIn(f"{pusher.name} forces {enemy.name} back", self.said(events))
        self.assertFalse(
            battle.events.filter(payload__has_key="push_not_chosen").exists()
        )

    def test_a_mode_that_changes_nothing_leaves_the_push_asked(self):
        battle = self.at_a_push(SEED_APART)
        pusher, _enemy = self.figures(battle)
        set_combatant_control_mode(battle.pk, pusher.combatant_id, control.MANUAL)
        battle.refresh_from_db()
        self.assertTrue(
            push_menu.asks_about_a_push(battle.pending_input_json["candidates"])
        )

    def test_a_game_masters_ruling_takes_hold_after_the_turn(self):
        battle = self.at_a_push(SEED_APART)
        _pusher, enemy = self.figures(battle)
        _before, after = self.struck(battle, enemy)
        turn, lines = battle.pending_input_json["turn"], self.shown_lines(battle)
        set_hth_agreement(
            battle.pk,
            Actor(user=self.game_master, guest_key=""),
            agreed=True,
            whole_battle=True,
        )
        self.assert_the_turn_is_over(battle, turn, lines)
        self.assertEqual(self.after(battle, enemy)[0].fatigue, after)
        self.assertTrue(battle.hth_agreement_json)

    def test_a_surrender_the_fight_survives_takes_no_blow_back(self):
        battle = self.at_a_push(SEED_OF_THREE, count=3)
        pusher, enemy = self.figures(battle)
        _before, after = self.struck(battle, enemy)
        turn, lines = battle.pending_input_json["turn"], self.shown_lines(battle)
        battle, events = surrender(battle.pk, pusher.combatant_id)
        self.assertFalse(battle.is_over)
        self.assert_the_turn_is_over(battle, turn, lines)
        self.assertEqual(self.after(battle, enemy)[0].fatigue, after)
        self.assertFalse(
            profiles.for_battle(battle).holds(
                profiles.shown_state(battle), pusher.combatant_id
            )
        )
        # The page is answered with the turn and the surrender.
        self.assertEqual(
            [event.message for event in events][-1],
            FIXED_WORDS.surrender.log_line.format(name=pusher.name),
        )
        self.assertEqual([event.message for event in events][: len(lines)], lines)

    def test_a_surrender_the_turn_overtakes_is_not_made(self):
        """The turn's end drops the figure, or ends the fight: the turn is
        kept, and there is nothing left to surrender."""
        battle = self.at_a_push(SEED_OF_THREE, count=3)
        pusher, _enemy = self.figures(battle)

        def ended(battle):
            Battle.objects.filter(pk=battle.pk).update(status=Battle.STATUS_FINISHED)
            battle.refresh_from_db()
            return battle, []

        with mock.patch("battle.services._finish_turn_at_a_push", side_effect=ended):
            battle, events = surrender(battle.pk, pusher.combatant_id)
        self.assertEqual(events, [])
        self.assertTrue(battle.is_over)
        self.assertFalse(
            battle.combatants.get(pk=pusher.combatant_id).has_surrendered()
        )

    def test_a_turn_that_ends_the_battle_says_so_once_it_is_kept(self):
        battle = self.at_a_push(SEED_APART)
        pusher, _enemy = self.figures(battle)
        heard = self.battles_heard_to_end()
        with (
            mock.patch("battle.services.STALEMATE_TURNS", 0),
            self.captureOnCommitCallbacks(execute=True),
        ):
            set_combatant_control_mode(
                battle.pk, pusher.combatant_id, control.AUTOMATIC
            )
        battle.refresh_from_db()
        self.assertEqual(battle.status, Battle.STATUS_STALEMATE)
        self.assertEqual(heard, [battle.pk])


@with_fixed_words
class TwoPushesInOneTurnTest(PushFights):
    """Each answer is kept beside the actions while the next is asked."""

    def at_the_second(self) -> tuple[Battle, str]:
        """The battle asking about the turn's second push, and the key of the
        first's answer: pushed, and not followed, which is not the AI's way."""
        battle = self.at_a_push(SEED_OF_TWO_PUSHES, count=5)
        key = push_menu.push_key(battle.pending_input_json["combatant_id"])
        turn = battle.pending_input_json["turn"]
        battle, _events = self.act(battle, turn_menu.PUSH_AND_STAND)
        self.assertEqual(battle.pending_input_json["turn"], turn)
        self.assertTrue(
            push_menu.asks_about_a_push(battle.pending_input_json["candidates"])
        )
        self.assertNotEqual(
            push_menu.push_key(battle.pending_input_json["combatant_id"]), key
        )
        return battle, key

    def test_the_first_answer_is_stored_under_its_own_key(self):
        battle, key = self.at_the_second()
        stored = battle.turn_inputs_json
        self.assertEqual(stored[key]["letter"], turn_menu.PUSH_AND_STAND)
        self.assertIn(str(push_menu.figure_of(key)), stored)
        left = push_menu.without_figure(stored, push_menu.figure_of(key))
        self.assertNotIn(push_menu.figure_of(key), map(push_menu.figure_of, left))
        self.assertTrue(left)

    def test_a_rename_meanwhile_keeps_the_first_answer(self):
        battle, key = self.at_the_second()
        awaited = battle.pending_input_json["combatant_id"]
        stored = dict(battle.turn_inputs_json)
        rename_combatant(battle.pk, push_menu.figure_of(key), "Oddny")
        battle.refresh_from_db()
        self.assertEqual(battle.turn_inputs_json, stored)
        self.assertEqual(battle.pending_input_json["combatant_id"], awaited)
        self.assertIn(
            "Oddny forces",
            "\n".join(
                event["message"] for event in battle.pending_input_json["events_so_far"]
            ),
        )

    def test_an_answer_the_menu_no_longer_offers_is_asked_again(self):
        """By tampering, or an update: the push is asked again and the
        figure's action stands."""
        battle, key = self.at_the_second()
        stale = {**battle.turn_inputs_json}
        stale[key] = {**stale[key], "target_id": 0}
        Battle.objects.filter(pk=battle.pk).update(turn_inputs_json=stale)
        battle, events = advance_turn(battle.pk)
        pusher = push_menu.figure_of(key)
        self.assertEqual(battle.pending_input_json["combatant_id"], pusher)
        self.assertTrue(
            push_menu.asks_about_a_push(battle.pending_input_json["candidates"])
        )
        self.assertNotIn(key, battle.turn_inputs_json)
        self.assertIn(str(pusher), battle.turn_inputs_json)

    def test_an_answered_push_stands_when_the_turn_is_finished_early(self):
        battle, key = self.at_the_second()
        waiting = battle.pending_input_json["combatant_id"]
        lines = [
            event["message"] for event in battle.pending_input_json["events_so_far"]
        ]
        set_combatant_control_mode(battle.pk, waiting, control.AUTOMATIC)
        battle.refresh_from_db()
        logged = list(
            battle.events.order_by("sequence").values_list("message", flat=True)
        )
        # Every turn opens with the same line: the last is this turn's.
        first = len(logged) - 1 - logged[::-1].index(lines[0])
        self.assertEqual(logged[first : first + len(lines)], lines)
        name = battle.combatants.get(pk=push_menu.figure_of(key)).display_name
        self.assertTrue(any(f"{name} forces" in line for line in lines))


@with_fixed_words
class WhomAnOptionStrikesTest(BaseTestCase):
    """Two attacks of one name at two enemies are headed apart (#415)."""

    def struck(self, letter: str, target_name: str | None = "Wren") -> str:
        return turn_menu.struck_by(
            {"letter": letter, "name": "NAME", "target_name": target_name}
        )

    def test_an_option_that_strikes_somebody_names_them(self):
        for letter in (
            *("j", "b", "b_yield", "charge_hth", "f", "l", "t", "o", "y"),
            *("attack", "charge_attack", "shift_attack", "hth_attack"),
            *("missile_attack", "one_last_shot"),
        ):
            with self.subTest(letter=letter):
                self.assertEqual(self.struck(letter), "Wren")

    def test_an_option_that_strikes_nobody_does_not(self):
        for letter in (
            *("a", "a_yield", "sprint", "sprint_yield", "c", "c_yield"),
            *("move", "half_move", "crawl", "dodge", "do_nothing", "pass"),
            *("kneel", "go_prone", "stand_up", "disengage", "shift_defend"),
            *("ready_weapon", "change_weapons", "pick_up"),
            *sorted(turn_menu.PUSH_OPTIONS),
        ):
            with self.subTest(letter=letter):
                self.assertEqual(self.struck(letter), "")

    def test_an_option_aimed_at_nobody_names_nobody(self):
        self.assertEqual(self.struck("j", None), "")
