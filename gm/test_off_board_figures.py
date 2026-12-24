"""A figure that has left the board is not in the fight (#412, #414).

A character withdrawn from a session in mid-fight leaves the board, and its
``BattleCombatant`` row stays. Attached to the session again while the fight
goes on, it is held by the session once more, but it is still off the board:
the sheet must not count it as fighting (#414), and the Game Master's panels
must not offer it, nor accept a ruling, a change of player or a stand-in for
it (#412). One rule answers each: the figure is on the board, not "has a row".
"""

from django.urls import reverse

from battle import control, magic_bounds, working_grants
from battle.access import Actor
from battle.models import Battle, BattleCombatant
from battle.persistence import TARMAR_PROFILE
from battle.profiles import figures_on_the_board
from battle.refusal_words import refusal_words
from battle.services import (
    BattleRefusal,
    restart_battle,
    set_combatant_control_mode,
    set_hth_agreement,
    set_magic_bounds_lifted,
    set_working_granted,
    take_seat,
)
from battle.views import (
    hth_agreement_panel,
    magic_bounds_panel,
    players_panel,
    seat_summaries,
)
from battle.wording import words
from characters.services import seated_in_a_live_fight
from common.test_helpers import BaseTestCase, create_character

from .fight import start_fight
from .models import GMSession
from .withdraw import withdraw


class OffTheBoardTest(BaseTestCase):
    """Aldwin withdrawn mid-fight and attached to the session again."""

    def setUp(self) -> None:
        super().setUp()
        self.game_master = self.create_dm(username="dm")
        self.player = self.create_user(username="alice")
        self.aldwin = create_character(self.player, name="Aldwin")
        self.brand = create_character(self.game_master, name="Brand")
        self.session = GMSession.objects.create(user=self.game_master, name="Road")
        self.session.characters.add(self.aldwin, self.brand)
        self.battle = start_fight(self.session, foes_text="a gray wolf", seed=3).battle
        self.seat = self.battle.combatants.get(character=self.aldwin)
        self.foe = self.battle.combatants.get(
            character__isnull=True, beast__isnull=False
        )

    def leave_and_come_back(self) -> None:
        self.assertTrue(withdraw(self.aldwin, self.session.pk, self.player))
        self.session.characters.add(self.aldwin)
        self.battle.refresh_from_db()

    def left_the_board(self) -> str:
        return refusal_words().services.left_the_board.format(
            name=self.seat.display_name
        )

    def actor(self) -> Actor:
        return Actor.for_user_or_guest(self.game_master, "")

    def test_the_board_holds_the_figure_until_it_leaves(self) -> None:
        self.assertIn(self.seat.pk, figures_on_the_board(self.battle) or ())
        self.assertTrue(self.seat.is_on_the_board())
        self.leave_and_come_back()
        self.assertNotIn(self.seat.pk, figures_on_the_board(self.battle) or ())
        self.seat.refresh_from_db()
        self.assertFalse(self.seat.is_on_the_board())

    def test_a_lobby_has_no_board(self) -> None:
        lobby = Battle(rules_profile=TARMAR_PROFILE)
        self.assertIsNone(figures_on_the_board(lobby))
        # As documented: no figure stands on a board a lobby does not have,
        # though every seat there may still be changed.
        self.assertFalse(BattleCombatant(battle=lobby).is_on_the_board())

    def test_a_restart_puts_it_back_and_it_is_offered_again(self) -> None:
        """Back in the session, a restart replays it on the board (#413), so
        the panels offer it once more."""
        self.leave_and_come_back()
        restart_battle(self.battle.pk, is_game_master=True)
        self.battle.refresh_from_db()
        self.seat.refresh_from_db()
        self.assertTrue(self.seat.is_on_the_board())
        shown = magic_bounds_panel(self.battle, self.actor())
        assert shown is not None
        self.assertIn(self.seat.pk, {figure["id"] for figure in shown["combatants"]})

    def test_its_player_has_no_figures_panel_and_is_watching(self) -> None:
        """Aldwin was Alice's only figure: once it has left the board she has
        no "my figures" row, so no panel, and she is a spectator."""
        self.login_as(self.player)
        page = reverse("battle:detail", args=[self.battle.pk])
        before = self.client.get(page)
        self.assertEqual(
            [seat["combatant_id"] for seat in before.context["my_seat_summaries"]],
            [self.seat.pk],
        )
        self.assertContains(before, 'id="battle-my-control"')
        self.assertFalse(before.context["is_spectator"])
        self.leave_and_come_back()
        after = self.client.get(page)
        self.assertEqual(after.context["my_seat_summaries"], [])
        self.assertNotContains(after, 'id="battle-my-control"')
        self.assertTrue(after.context["is_spectator"])

    def test_attached_again_it_is_not_fighting(self) -> None:
        """#414: the session holds it again, and no figure of it is on the board."""
        self.assertTrue(seated_in_a_live_fight(self.aldwin))
        self.leave_and_come_back()
        self.assertTrue(self.session.characters.filter(pk=self.aldwin.pk).exists())
        self.assertFalse(seated_in_a_live_fight(self.aldwin))

    def test_no_ruling_is_made_for_it(self) -> None:
        self.leave_and_come_back()
        bound = magic_bounds.offered_bounds()[0]
        effect = working_grants.grantable_effects()[0]
        rulings = {
            "hand-to-hand by agreement": lambda: set_hth_agreement(
                self.battle.pk,
                self.actor(),
                agreed=True,
                pair=(self.seat.pk, self.foe.pk),
            ),
            "a lifted bound": lambda: set_magic_bounds_lifted(
                self.battle.pk,
                self.actor(),
                combatant_id=self.seat.pk,
                bounds=(bound,),
                lifted=True,
            ),
            "a granted working": lambda: set_working_granted(
                self.battle.pk,
                self.actor(),
                combatant_id=self.seat.pk,
                working_key=effect.key,
                granted=True,
            ),
        }
        for label, ruling in rulings.items():
            with (
                self.subTest(label),
                self.assertRaisesMessage(BattleRefusal, self.left_the_board()),
            ):
                ruling()
        self.battle.refresh_from_db()
        self.assertFalse(magic_bounds.LiftedBounds.of(self.battle).entries)

    def test_a_ruling_made_before_it_left_is_still_taken_back(self) -> None:
        bound = magic_bounds.offered_bounds()[0]
        set_magic_bounds_lifted(
            self.battle.pk,
            self.actor(),
            combatant_id=self.seat.pk,
            bounds=(bound,),
            lifted=True,
        )
        self.leave_and_come_back()
        battle, _event = set_magic_bounds_lifted(
            self.battle.pk,
            self.actor(),
            combatant_id=self.seat.pk,
            bounds=(bound,),
            lifted=False,
        )
        self.assertFalse(magic_bounds.LiftedBounds.of(battle).entries)

    def test_the_ruling_panels_offer_only_figures_on_the_board(self) -> None:
        before = {
            name: panel(self.battle, self.actor())
            for name, panel in (
                ("hth", hth_agreement_panel),
                ("bounds", magic_bounds_panel),
            )
        }
        self.leave_and_come_back()
        for name, panel in (
            ("hth", hth_agreement_panel),
            ("bounds", magic_bounds_panel),
        ):
            with self.subTest(name):
                shown = panel(self.battle, self.actor())
                earlier = before[name]
                assert shown is not None and earlier is not None
                offered = {figure["id"] for figure in shown["combatants"]}
                self.assertNotIn(self.seat.pk, offered)
                self.assertIn(self.foe.pk, offered)
                # The page repaints the form when a figure leaves.
                self.assertNotEqual(shown["record"], earlier["record"])

    def test_its_player_is_not_changed(self) -> None:
        self.leave_and_come_back()
        panel = players_panel(seat_summaries(self.battle, self.actor()))
        self.assertNotIn(
            self.seat.pk, {seat["combatant_id"] for seat in panel["player_rows"]}
        )
        with self.assertRaisesMessage(BattleRefusal, self.left_the_board()):
            set_combatant_control_mode(
                self.battle.pk, self.seat.pk, control.AUTOMATIC, by=self.actor()
            )

    def test_the_count_of_who_is_waited_on_is_of_figures(self) -> None:
        set_combatant_control_mode(self.battle.pk, self.seat.pk, control.MANUAL)
        self.leave_and_come_back()
        on_the_board = figures_on_the_board(self.battle) or frozenset()
        self.assertLess(len(on_the_board), self.battle.combatants.count())
        seats = seat_summaries(self.battle, self.actor())
        waiting = sum(
            1
            for seat in seats
            if seat["is_manual"] and seat["combatant_id"] in on_the_board
        )
        said = words().control
        lede = players_panel(seats)["players_lede"]
        if waiting:
            self.assertEqual(
                lede, said.waiting_count.format(count=waiting, total=len(on_the_board))
            )
        else:
            self.assertEqual(lede, said.nothing_waits.format(advance=said.advance_turn))

    def test_nobody_stands_in_for_it(self) -> None:
        self.leave_and_come_back()
        with self.assertRaisesMessage(BattleRefusal, self.left_the_board()):
            take_seat(self.battle.pk, self.seat.pk, game_master=self.game_master)
        (offer,) = [
            seat
            for seat in seat_summaries(self.battle, self.actor())
            if seat["combatant_id"] == self.seat.pk
        ]
        self.assertEqual(offer["take_seat_url"], "")


class OneOfTwoFiguresLeavesTest(BaseTestCase):
    """A player with two figures in the fight, one of which leaves the board:
    only the one still on it is theirs to change (tarmar-studio #412)."""

    def setUp(self) -> None:
        super().setUp()
        self.game_master = self.create_dm(username="dm")
        self.player = self.create_user(username="alice")
        self.aldwin = create_character(self.player, name="Aldwin")
        self.cerys = create_character(self.player, name="Cerys")
        self.session = GMSession.objects.create(user=self.game_master, name="Road")
        self.session.characters.add(self.aldwin, self.cerys)
        self.battle = start_fight(self.session, foes_text="a gray wolf", seed=3).battle

    def test_the_figures_panel_keeps_only_the_one_on_the_board(self) -> None:
        self.assertTrue(withdraw(self.aldwin, self.session.pk, self.player))
        self.session.characters.add(self.aldwin)
        self.login_as(self.player)
        response = self.client.get(reverse("battle:detail", args=[self.battle.pk]))
        cerys = self.battle.combatants.get(character=self.cerys)
        self.assertEqual(
            [seat["combatant_id"] for seat in response.context["my_seat_summaries"]],
            [cerys.pk],
        )
        self.assertFalse(response.context["is_spectator"])
