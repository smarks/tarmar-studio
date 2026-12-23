"""An engaged figure's menu says who engages it (tarmar-studio #360).

In battle 26 a mage's menu offered only the engaged options, and nothing on
the page said the mage was engaged, by whom, or that running comes back once
it disengages. The rules profile now names the enemies engaging the figure,
and the pending payload carries one configured line naming them to whoever
sees the menu.
"""

import json

from django.test import SimpleTestCase
from django.urls import reverse
from hexarena.hex import Hex
from tarmar_engine import hexes
from tarmar_engine.classic.facing import facing_toward
from tarmar_engine.classic.figure import Posture
from tarmar_engine.state import WeaponState

from battle import profiles
from battle.engine.state import BattleState
from battle.models import Battle
from battle.persistence import CLASSIC_PROFILE, TARMAR_PROFILE
from battle.profiles import PAUSED_BOARD_KEY, Engagement
from battle.services import advance_turn
from battle.tests.test_classic_adaptation import team_state
from battle.tests.test_lobby import started_battle_with_player
from battle.tests.test_viewmodel import tarmar_combatant
from battle.wording import listed, words
from common.test_helpers import BaseTestCase

#: What an armed enemy holds, since only an armed enemy engages anyone.
SWORD = WeaponState(
    name="Broadsword", weapon_class="Striking", damage="2d6", item_id="broadsword"
)


def ringed_board(**wren) -> BattleState:
    """Wren in the centre; Ebba to the east and Odo to the west, both facing
    her and armed, against her; Pell far off, against her too."""
    return BattleState(
        arena_radius=4,
        combatants=[
            tarmar_combatant(
                combatant_id=1, name="Wren", team="Red", q=0, r=0, facing=0, **wren
            ),
            tarmar_combatant(
                combatant_id=2,
                name="Ebba",
                team="Blue",
                q=1,
                r=0,
                facing=3,
                weapon=SWORD,
            ),
            tarmar_combatant(
                combatant_id=3,
                name="Odo",
                team="Blue",
                q=-1,
                r=0,
                facing=0,
                weapon=SWORD,
            ),
            tarmar_combatant(
                combatant_id=4,
                name="Pell",
                team="Blue",
                q=3,
                r=-3,
                facing=3,
                weapon=SWORD,
            ),
        ],
    )


def names(engagement) -> tuple[str, ...] | None:
    return None if engagement is None else engagement.names


def engaging_spots(body: set, count: int) -> list[tuple[int, int, int]]:
    """``count`` one-hex places ``(q, r, facing)`` beside ``body``, apart from
    each other, each facing part of it: as many one-hex engagers."""
    spots: list[tuple[int, int, int]] = []
    taken = set(body)
    for q in range(-4, 5):
        for r in range(-4, 5):
            if (q, r) in taken or abs(q + r) > 4:
                continue
            for facing in range(6):
                if hexes.front_hexes((q, r), facing, 1) & body:
                    spots.append((q, r, facing))
                    taken |= {(q, r), *hexes.neighbors((q, r))}
                    break
            if len(spots) == count:
                return spots
    raise AssertionError(f"no room for {count} engagers")


def big_board(engagers: int) -> BattleState:
    """Brute, a 3-hex figure, at the centre, and ``engagers`` armed one-hex
    enemies each facing part of its body."""
    brute = tarmar_combatant(
        combatant_id=1, name="Brute", team="Red", q=0, r=0, facing=0, size_hexes=3
    )
    spots = engaging_spots(set(brute.footprint), engagers)
    return BattleState(
        arena_radius=5,
        combatants=[
            brute,
            *(
                tarmar_combatant(
                    combatant_id=10 + index,
                    name=f"Foe {index}",
                    team="Blue",
                    q=q,
                    r=r,
                    facing=facing,
                    weapon=SWORD,
                )
                for index, (q, r, facing) in enumerate(spots)
            ),
        ],
    )


def hemmed_board() -> BattleState:
    """Wren on a one-ring board, Ebba and Odo engaging her and her own side
    filling every other hex: nowhere to step."""
    board = ringed_board()
    board.arena_radius = 1
    board.combatants = [
        figure for figure in board.combatants if figure.combatant_id != 4
    ]
    free = [(0, -1), (1, -1), (-1, 1), (0, 1)]
    board.combatants.extend(
        tarmar_combatant(
            combatant_id=20 + index, name=f"Ally {index}", team="Red", q=q, r=r
        )
        for index, (q, r) in enumerate(free)
    )
    return board


class TarmarEngagementTest(SimpleTestCase):
    """Who engages a Tarmar figure, read through the engine's menu facts."""

    def setUp(self):
        self.profile = profiles.PROFILES[TARMAR_PROFILE](Battle())

    def test_each_enemy_that_engages_it_is_named_and_no_other(self):
        engagement = self.profile.engagement(ringed_board(), 1)
        self.assertEqual(
            engagement, Engagement(("Ebba", "Odo"), profiles.ENGAGED_MAY_DISENGAGE)
        )

    def test_an_enemy_facing_away_does_not_engage_it(self):
        board = ringed_board()
        board.by_id(3).facing = 3
        self.assertEqual(names(self.profile.engagement(board, 1)), ("Ebba",))

    def test_an_unarmed_or_prone_enemy_does_not(self):
        board = ringed_board()
        board.by_id(2).prone = True
        board.by_id(3).weapon = WeaponState(name="Fists")
        self.assertIsNone(self.profile.engagement(board, 1))

    def test_a_figure_nobody_engages_has_nobody(self):
        self.assertIsNone(self.profile.engagement(ringed_board(), 4))

    def test_a_hold_on_either_side_or_a_partner_beside_it_gives_no_line(self):
        """Its menu is the hold's or the hand-to-hand table, which the
        engine builds from these same facts (policy._attack_facts)."""
        for wren in ({"hth_with": [2]}, {"grappled_by": 2}, {"grappling": 2}):
            with self.subTest(wren=wren):
                self.assertIsNone(self.profile.engagement(ringed_board(**wren), 1))

    def test_a_stale_hand_to_hand_partner_far_off_holds_nobody_in(self):
        """``hth_with`` naming a partner no longer beside the figure is not
        hand-to-hand (movement.in_hand_to_hand): the menu is the engaged
        one, and so is the line."""
        self.assertEqual(
            names(self.profile.engagement(ringed_board(hth_with=[4]), 1)),
            ("Ebba", "Odo"),
        )

    def test_a_beast_is_never_in_hand_to_hand(self):
        board = ringed_board(hth_with=[2], is_beast=True)
        self.assertEqual(names(self.profile.engagement(board, 1)), ("Ebba", "Odo"))

    def test_a_prone_figure_is_told_why_it_must_get_up(self):
        engagement = self.profile.engagement(ringed_board(prone=True), 1)
        assert engagement is not None
        self.assertEqual(engagement.way_out, profiles.ENGAGED_DOWN)

    def test_a_figure_with_no_free_hex_is_not_told_to_disengage(self):
        engagement = self.profile.engagement(hemmed_board(), 1)
        self.assertEqual(
            engagement, Engagement(("Ebba", "Odo"), profiles.ENGAGED_NO_FREE_HEX)
        )

    def test_a_three_hex_figure_needs_two_one_hex_engagers(self):
        self.assertIsNone(self.profile.engagement(big_board(1), 1))
        self.assertEqual(
            names(self.profile.engagement(big_board(2), 1)), ("Foe 0", "Foe 1")
        )


class ClassicEngagementTest(BaseTestCase):
    """Who engages a classic figure: the classic engine's own test."""

    def setUp(self):
        super().setUp()
        self.profile = profiles.PROFILES[CLASSIC_PROFILE](Battle())
        self.state = team_state(
            (1, "Wren", "Red"), (2, "Ebba", "Blue"), (3, "Pell", "Blue")
        )
        self.layout = self.state.arena.layout
        self.wren, self.ebba, self.pell = self.state.figures
        # Pell, an enemy too, stands off where he engages nobody.
        self.wren.position, self.ebba.position, self.pell.position = (
            Hex(4, 4),
            Hex(5, 4),
            Hex(1, 1),
        )
        self.face(self.wren, self.ebba)
        self.face(self.ebba, self.wren)

    def face(self, figure, other) -> None:
        figure.facing = facing_toward(self.layout, figure.position, other.position)

    def test_an_enemy_facing_it_beside_it_is_named_and_no_other(self):
        self.assertEqual(
            self.profile.engagement(self.state, 1),
            Engagement(("Ebba",), profiles.ENGAGED_MAY_DISENGAGE),
        )

    def test_an_enemy_far_off_is_not(self):
        self.ebba.position = Hex(1, 1)
        self.assertIsNone(self.profile.engagement(self.state, 1))

    def grapple(self) -> None:
        """Wren and Ebba in hand-to-hand, in one hex, as classic has it."""
        self.ebba.position = self.wren.position
        self.wren.hth_opponents = [self.ebba.uid]
        self.ebba.hth_opponents = [self.wren.uid]

    def test_a_figure_in_hand_to_hand_alone_is_answered_with_nobody(self):
        self.grapple()
        self.assertIsNone(self.profile.engagement(self.state, 1))

    def test_a_figure_in_hand_to_hand_engaged_by_a_third_is_told_so(self):
        """The classic menu reads only the engagement, so a grappled figure
        a third enemy engages gets the engaged menu, and its line (the #405
        review; tarmar-engine #152 asks whether it should)."""
        self.grapple()
        self.pell.position = Hex(5, 4)
        self.face(self.pell, self.wren)
        engagement = self.profile.engagement(self.state, 1)
        assert engagement is not None
        self.assertEqual(engagement.names, ("Pell",))

    def test_a_figure_down_is_told_why_it_must_get_up(self):
        self.wren.posture = Posture.KNEELING
        engagement = self.profile.engagement(self.state, 1)
        assert engagement is not None
        self.assertEqual(engagement.way_out, profiles.ENGAGED_DOWN)

    def test_a_figure_hemmed_in_is_told_it_has_no_hex_to_step_into(self):
        """The classic menu leaves DISENGAGE out with no free hex beside the
        figure, so the line must not offer it (the #405 review)."""
        state = team_state(
            (1, "Wren", "Red"),
            (2, "Ebba", "Blue"),
            *((10 + index, f"Ally {index}", "Red") for index in range(6)),
        )
        wren, ebba, *allies = state.figures
        wren.position = Hex(4, 4)
        free = [
            spot
            for spot in state.arena.neighbors(wren.position)
            if state.arena.contains(spot)
        ]
        ebba.position, *rest = free
        for ally, spot in zip(allies, rest, strict=False):
            ally.position = spot
        layout = state.arena.layout
        wren.facing = facing_toward(layout, wren.position, ebba.position)
        ebba.facing = facing_toward(layout, ebba.position, wren.position)
        self.assertEqual(state.free_adjacent_hexes(wren), [])
        self.assertEqual(
            self.profile.engagement(state, 1),
            Engagement(("Ebba",), profiles.ENGAGED_NO_FREE_HEX),
        )

    def test_a_giant_needs_two(self):
        self.wren.needs_two_to_engage = True
        self.assertIsNone(self.profile.engagement(self.state, 1))
        # Pell comes round to Wren's other side, facing her.
        self.pell.position = Hex(3, 4)
        self.face(self.pell, self.wren)
        self.assertEqual(
            names(self.profile.engagement(self.state, 1)), ("Ebba", "Pell")
        )


class EngagedLineInThePendingPayloadTest(BaseTestCase):
    """The line reaches whoever sees the menu, and nobody else."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.player = self.create_player()

    def awaiting(self, *, beside: bool):
        """The player's fighter awaited, then the AI's fighter set beside them
        and facing them, or far off, on the board the turn stopped on: the one
        the menu was built on (tarmar-studio #330)."""
        battle, seat = started_battle_with_player(self)
        battle, _events = advance_turn(battle.pk)
        self.assertEqual(battle.pending_input_json["combatant_id"], seat.pk)
        foe_place = (
            {"q": 1, "r": 0, "facing": 3} if beside else {"q": 3, "r": -3, "facing": 3}
        )
        for entry in battle.pending_input_json[PAUSED_BOARD_KEY]["combatants"]:
            entry.update(
                {"q": 0, "r": 0, "facing": 0}
                if entry["combatant_id"] == seat.pk
                else foe_place
            )
        battle.save(update_fields=["pending_input_json"])
        foe = battle.combatants.exclude(pk=seat.pk).get()
        return battle, seat, foe

    def pending_seen_by(self, battle, user) -> dict:
        self.login_as(user)
        response = self.client.get(reverse("battle:state", args=[battle.pk]))
        self.assertEqual(response.status_code, 200)
        return json.loads(response.content)["pending"]

    def test_the_player_is_told_who_engages_their_figure(self):
        battle, seat, foe = self.awaiting(beside=True)
        pending = self.pending_seen_by(battle, self.player)
        self.assertEqual(pending["combatant_id"], seat.pk)
        self.assertEqual(
            pending["engaged"],
            words().turn_menu.engaged.format(names=listed([foe.display_name])),
        )

    def test_the_line_gives_the_reason_the_menu_was_built_from(self):
        """Down, the figure's menu is getting up: the line says so, and does
        not tell it to disengage (Opusbramble's review)."""
        battle, seat, foe = self.awaiting(beside=True)
        for entry in battle.pending_input_json[PAUSED_BOARD_KEY]["combatants"]:
            if entry["combatant_id"] == seat.pk:
                entry["prone"] = True
        battle.save(update_fields=["pending_input_json"])
        self.assertEqual(
            self.pending_seen_by(battle, self.player)["engaged"],
            words().turn_menu.engaged_down.format(names=listed([foe.display_name])),
        )

    def test_a_figure_nobody_engages_has_no_line(self):
        battle, _seat, _foe = self.awaiting(beside=False)
        self.assertEqual(self.pending_seen_by(battle, self.player)["engaged"], "")

    def test_a_viewer_who_does_not_see_the_menu_is_not_told(self):
        battle, _seat, _foe = self.awaiting(beside=True)
        # Every signed-in user may watch a battle (#250).
        onlooker = self.create_player(username="onlooker")
        pending = self.pending_seen_by(battle, onlooker)
        self.assertEqual(pending["candidates"], [])
        self.assertEqual(pending["engaged"], "")
