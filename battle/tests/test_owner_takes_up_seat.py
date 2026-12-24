"""An owner takes up their character nobody plays in a started battle (#316).

Spencer's #252 ruling keeps another player's character in a player's battle
unplayed by anyone "until their owner joins". The lobby's claim covers open
seats before the start only, so once the battle had a board the owner had
nothing to press. Who may do it, on which path: the owner, and the battle's
runner while he is a Game Master (his override); nobody else. In a Game
Master's battle he chose who plays each of his players' characters (the
2026-12-15 ruling), so the owner waits for him. The battle keeps its control
mode, the seat moves once however many presses arrive, and a figure that has
left the board is not taken up (#412).
"""

from django.urls import reverse

from battle import control
from battle.access import Actor, decides_for
from battle.models import Battle, BattleCombatant, BattleEvent
from battle.refusal_words import refusal_words
from battle.services import create_battle, surrender, take_seat, take_up_seat
from battle.views import seat_summaries
from battle.wording import words
from common.test_helpers import BaseTestCase, create_character
from gm.models import GMSession


class OwnerTakesUpSeatTest(BaseTestCase):
    """A player's battle with another player's character in it, as a copy."""

    def setUp(self):
        super().setUp()
        self.maker = self.create_player(username="maker316")
        self.owner = self.create_player(username="owner316")
        self.stranger = self.create_player(username="stranger316")
        self.own = create_character(self.maker, name="Ilse Varrow")
        self.borrowed = create_character(self.owner, name="Tamsin Reed", is_public=True)

    def players_battle(self, **options) -> Battle:
        """The maker's battle: their own character and the owner's copy."""
        return create_battle(
            self.maker,
            name="Until their owner joins",
            count=2,
            seed=3,
            character_ids=(self.own.pk, self.borrowed.pk),
            auto_start=True,
            **options,
        )

    def seat_of(self, battle: Battle, character=None) -> BattleCombatant:
        return battle.combatants.get(character=character or self.borrowed)

    def offer(self, battle: Battle, user, seat: BattleCombatant) -> dict:
        """The seat's roster summary, as ``user`` (None: a guest) sees it."""
        if user is None:
            self.logout()
        else:
            self.login_as(user)
        state = self.client.get(reverse("battle:state", args=[battle.pk])).json()
        return next(
            summary for summary in state["seats"] if summary["combatant_id"] == seat.pk
        )

    def take_up(self, battle: Battle, user, seat: BattleCombatant):
        """Post the take-up as ``user`` (None: a guest)."""
        if user is None:
            self.logout()
        else:
            self.login_as(user)
        return self.client.post(
            reverse("battle:seat-take-up", args=[battle.pk, seat.pk])
        )

    def assert_refused(self, response, words_said: str) -> None:
        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(response.json()["error"], words_said)

    def test_the_owner_takes_up_the_copy_and_the_ai_keeps_deciding(self):
        battle = self.players_battle()
        seat = self.seat_of(battle)
        self.assertIsNone(seat.player_id)
        self.assertFalse(seat.is_saved_character, "a copy in a player's battle")
        self.assertEqual(seat.control_mode, control.AUTOMATIC)
        take_up_url = reverse("battle:seat-take-up", args=[battle.pk, seat.pk])
        offered = self.offer(battle, self.owner, seat)
        self.assertEqual(offered["take_up_url"], take_up_url)
        self.assertEqual(offered["hand_over_url"], "")
        self.assertEqual(offered["take_seat_url"], "")
        self.assertEqual(offered["return_seat_url"], "")

        taken = self.take_up(battle, self.owner, seat)
        self.assertEqual(taken.status_code, 200, taken.content)
        line = words().services.seat_taken_up.format(
            name=seat.display_name, owner=self.owner.username
        )
        self.assertEqual([event["message"] for event in taken.json()["events"]], [line])
        self.assertTrue(
            BattleEvent.objects.filter(battle=battle, message=line).exists(),
            "the battle log keeps the line",
        )
        seat.refresh_from_db()
        self.assertEqual(seat.player_id, self.owner.pk)
        self.assertEqual(seat.control_mode, control.AUTOMATIC, "the mode is kept")
        # The figure is theirs to hand to themselves now (#308).
        self.assertTrue(decides_for(Actor(self.owner, ""), battle, seat))
        self.assertEqual(self.offer(battle, self.owner, seat)["take_up_url"], "")

        # A second press, as from a page loaded before the first landed, is
        # told the owner plays it already and moves nothing.
        again = self.take_up(battle, self.owner, seat)
        self.assert_refused(
            again,
            refusal_words().services.already_play_seat.format(name=seat.display_name),
        )
        self.assertEqual(
            BattleEvent.objects.filter(battle=battle, message=line).count(), 1
        )

    def test_a_copy_played_by_hand_stays_played_by_hand(self):
        battle = self.players_battle(manual_character_ids=(self.borrowed.pk,))
        seat = self.seat_of(battle)
        self.assertEqual(seat.control_mode, control.MANUAL)
        # Until the owner comes, the maker plays it, and the owner cannot.
        self.assertTrue(decides_for(Actor(self.maker, ""), battle, seat))
        self.assertFalse(decides_for(Actor(self.owner, ""), battle, seat))

        take_up_seat(battle.pk, seat.pk, user=self.owner)
        seat.refresh_from_db()
        self.assertEqual(seat.control_mode, control.MANUAL)
        self.assertEqual(seat.player_id, self.owner.pk)
        self.assertTrue(decides_for(Actor(self.owner, ""), battle, seat))

    def test_nobody_but_the_owner_takes_it_up_in_a_players_battle(self):
        # Every character public and no saved fighters, so a visitor without
        # an account may open the battle at all.
        self.own.is_public = True
        self.own.save(update_fields=["is_public"])
        battle = self.players_battle(keep_generated=False)
        seat = self.seat_of(battle)
        refused = refusal_words().services.take_up_owner_only.format(
            name=seat.display_name
        )
        # The maker is no Game Master: no override.
        for who in (self.maker, self.stranger):
            with self.subTest(who=who.username):
                offered = self.offer(battle, who, seat)
                self.assertEqual(
                    (offered["take_up_url"], offered["hand_over_url"]), ("", "")
                )
                self.assert_refused(self.take_up(battle, who, seat), refused)
        # Nor a visitor without an account, in the same words.
        self.assert_refused(self.take_up(battle, None, seat), refused)
        seat.refresh_from_db()
        self.assertIsNone(seat.player_id)

    def test_the_makers_own_fighters_are_nothing_to_take_up(self):
        """A fighter generated for the fight is saved as the maker's
        character, and nobody's seat: the maker plays it already."""
        battle = self.players_battle()
        fighter = (
            battle.combatants.filter(is_saved_character=False)
            .exclude(character=self.borrowed)
            .exclude(character=None)
            .first()
        )
        assert fighter is not None and fighter.character is not None
        self.assertEqual(fighter.character.user_id, self.maker.pk)
        self.assertEqual(self.offer(battle, self.maker, fighter)["take_up_url"], "")
        self.assert_refused(
            self.take_up(battle, self.maker, fighter),
            refusal_words().services.own_fight_figure.format(name=fighter.display_name),
        )

    def test_a_battle_still_in_its_lobby_has_its_claim_instead(self):
        battle = self.players_battle(player_seats=1)
        self.assertEqual(battle.status, Battle.STATUS_LOBBY)
        seat = self.seat_of(battle)
        self.assertEqual(self.offer(battle, self.owner, seat)["take_up_url"], "")
        self.assert_refused(
            self.take_up(battle, self.owner, seat),
            refusal_words().services.still_in_lobby,
        )

    def test_a_battle_over_is_over(self):
        battle = self.players_battle()
        Battle.objects.filter(pk=battle.pk).update(status=Battle.STATUS_FINISHED)
        seat = self.seat_of(battle)
        self.assertEqual(self.offer(battle, self.owner, seat)["take_up_url"], "")
        self.assert_refused(
            self.take_up(battle, self.owner, seat),
            refusal_words().services.battle_over,
        )

    def test_a_figure_that_surrendered_is_not_taken_up(self):
        battle = self.players_battle(manual_character_ids=(self.borrowed.pk,))
        seat = self.seat_of(battle)
        surrender(battle.pk, seat.pk)
        battle.refresh_from_db()
        self.assertFalse(battle.is_over, "three figures still stand")
        self.assertEqual(self.offer(battle, self.owner, seat)["take_up_url"], "")
        self.assert_refused(
            self.take_up(battle, self.owner, seat),
            refusal_words().services.left_the_board.format(name=seat.display_name),
        )
        seat.refresh_from_db()
        self.assertIsNone(seat.player_id)


class GameMasterChoseWhoPlaysTest(BaseTestCase):
    """A Game Master's battle: he chose who plays his player's character."""

    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm(username="tablemaster316")
        self.other_master = self.create_dm(username="visitor316")
        self.owner = self.create_player(username="tablemate316")
        self.theirs = create_character(self.owner, name="Wren Ashdown")

    def table(self, **options) -> tuple[Battle, BattleCombatant]:
        """His battle, the player's character unseated: given to the AI or,
        with ``manual_character_ids``, played by him."""
        battle = create_battle(
            self.game_master,
            name="His table",
            count=2,
            seed=4,
            character_ids=(self.theirs.pk,),
            auto_start=True,
            **options,
        )
        return battle, battle.combatants.get(character=self.theirs)

    def offered(self, battle: Battle, user, seat: BattleCombatant) -> tuple[str, str]:
        """The seat's ``take_up_url`` and ``hand_over_url``, as ``user``
        sees them."""
        self.login_as(user)
        state = self.client.get(reverse("battle:state", args=[battle.pk])).json()
        summary = next(
            summary for summary in state["seats"] if summary["combatant_id"] == seat.pk
        )
        return summary["take_up_url"], summary["hand_over_url"]

    def post(self, battle: Battle, user, seat: BattleCombatant):
        self.login_as(user)
        return self.client.post(
            reverse("battle:seat-take-up", args=[battle.pk, seat.pk])
        )

    def test_the_owner_waits_and_the_game_master_hands_it_over(self):
        for mode, options in (
            (control.AUTOMATIC, {}),
            (control.MANUAL, {"manual_character_ids": (self.theirs.pk,)}),
        ):
            with self.subTest(mode=mode):
                battle, seat = self.table(**options)
                self.assertIsNone(seat.player_id)
                self.assertTrue(seat.is_saved_character)
                self.assertEqual(seat.control_mode, mode)

                url = reverse("battle:seat-take-up", args=[battle.pk, seat.pk])
                # Held to the rules: the owner has no button and is refused.
                self.assertEqual(self.offered(battle, self.owner, seat), ("", ""))
                refused = self.post(battle, self.owner, seat)
                self.assertEqual(refused.status_code, 403)
                self.assertEqual(
                    refused.json()["error"],
                    refusal_words().services.game_master_chose_player.format(
                        name=seat.display_name
                    ),
                )
                # Another Game Master is a spectator here.
                self.assertEqual(
                    self.offered(battle, self.other_master, seat), ("", "")
                )
                stranger = self.post(battle, self.other_master, seat)
                self.assertEqual(stranger.status_code, 403)
                self.assertEqual(
                    stranger.json()["error"],
                    refusal_words().services.take_up_owner_only.format(
                        name=seat.display_name
                    ),
                )
                seat.refresh_from_db()
                self.assertIsNone(seat.player_id)

                # His override, in his own button's words: the seat goes to
                # its owner, not to him, and the mode he chose stays.
                self.assertEqual(
                    self.offered(battle, self.game_master, seat), ("", url)
                )
                handed = self.post(battle, self.game_master, seat)
                self.assertEqual(handed.status_code, 200, handed.content)
                seat.refresh_from_db()
                self.assertEqual(seat.player_id, self.owner.pk)
                self.assertEqual(seat.control_mode, mode)
                self.assertEqual(self.offered(battle, self.game_master, seat), ("", ""))
                again = self.post(battle, self.game_master, seat)
                self.assertEqual(again.status_code, 403)
                self.assertEqual(
                    again.json()["error"],
                    refusal_words().services.owner_already_plays.format(
                        owner=self.owner.username, name=seat.display_name
                    ),
                )

    def test_a_figure_he_stands_in_for_goes_back_by_its_return(self):
        battle, seat = self.table()
        BattleCombatant.objects.filter(pk=seat.pk).update(player=self.owner)
        take_seat(battle.pk, seat.pk, game_master=self.game_master)
        self.assertEqual(self.offered(battle, self.owner, seat), ("", ""))
        self.assertEqual(self.offered(battle, self.game_master, seat), ("", ""))
        refused = self.post(battle, self.game_master, seat)
        self.assertEqual(refused.status_code, 403)
        self.assertEqual(
            refused.json()["error"],
            refusal_words().services.taken_over_give_back.format(
                name=seat.display_name
            ),
        )
        seat.refresh_from_db()
        self.assertEqual(seat.player_id, self.game_master.pk)


class TakeUpOfferCostTest(BaseTestCase):
    """The roster asks who runs the fight once a page, not once a seat (the
    #316 review): the take-up offer adds no query for each seat it weighs."""

    #: The roster's queries for any number of seats, by whether the fight is a
    #: Games Master session's and whether the Game Master views it: the
    #: seats, the board's figures, the session lookup (its owner, who runs a
    #: session's fight, comes with it), and the battle's maker read once,
    #: which the Game Master's view of a session's fight never needs.
    QUERIES = {(False, True): 4, (False, False): 4, (True, True): 3, (True, False): 4}

    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm()
        self.players = [
            self.create_player(username=f"player316cost{index}") for index in range(5)
        ]

    def battle_of(self, characters: int, *, in_session: bool) -> Battle:
        """A Game Master's started battle: his own character and the players'
        copies, ``characters`` in all, read afresh as a page reads it; with
        ``in_session``, his Games Master session's fight, which he runs as the
        session's owner."""
        chosen = [create_character(self.game_master, name="Tablemaster's Own")] + [
            create_character(player, name=f"Copy {index}", is_public=True)
            for index, player in enumerate(self.players[: characters - 1])
        ]
        battle = create_battle(
            self.game_master,
            name="Counted",
            count=characters,
            seed=3,
            character_ids=tuple(character.pk for character in chosen),
            auto_start=True,
        )
        if in_session:
            session = GMSession.objects.create(
                user=self.game_master, name="Counted", battle=battle
            )
            session.characters.add(*chosen)
        return Battle.objects.get(pk=battle.pk)

    def test_two_seats_and_six_cost_the_same(self):
        for in_session in (False, True):
            for characters in (2, 6):
                for viewer in (self.game_master, self.players[0]):
                    with self.subTest(
                        in_session=in_session,
                        characters=characters,
                        viewer=viewer.username,
                    ):
                        battle = self.battle_of(characters, in_session=in_session)
                        game_master_views = viewer == self.game_master
                        with self.assertNumQueries(
                            self.QUERIES[in_session, game_master_views]
                        ):
                            summaries = seat_summaries(battle, Actor(viewer, ""))
                        self.assertGreaterEqual(len(summaries), 2 * characters)
