"""A refused hex is named by its bearing, never its coordinates (#326).

Since tarmar-engine #97 a hex is named to a player by its bearing from the
figure ("3 hexes north-east"). The one refusal that names a hex, a placed
move to a hex the option does not offer (``destination_not_marked``), printed
it as raw ``(q, r)``. It now names it as the engine does, on the board the
menu was built on, under both rules profiles. A hex off that board is not
named at all: the engine counts a bearing out step by step, so naming a hex
sent from far off the board would cost time in its distance under the
battle's lock.
"""

import re
from unittest import mock

from hexarena.hex import Hex
from tarmar_engine import hexes

from battle import control, profiles, turn_menu
from battle.classic_adaptation import figure_by_id
from battle.models import Battle
from battle.persistence import CLASSIC_PROFILE, TARMAR_PROFILE, dump_state
from battle.refusal_words import refusal_words
from battle.services import (
    PAUSED_BOARD_KEY,
    BattleRefusal,
    advance_turn,
    create_battle,
    record_player_action,
    set_combatant_control_mode,
)
from common.test_helpers import BaseTestCase

from .test_board_at_the_pause import AI_MOVES_FIRST_SEED, standing

#: A hex written as coordinates, in any of the shapes the code has printed
#: one: ``(3, -3)``, ``[3, -3]`` or ``3,-3``.
COORDINATES = re.compile(r"[(\[]?\s*-?\d+\s*,\s*-?\d+\s*[)\]]?")

#: A hex far off any board, as a crafted request might send one.
OFF_THE_BOARD = (10**9, -1)


class RefusedHexBearingCases:
    """The cases, run under each rules profile by the classes below."""

    rules_profile = ""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        battle = create_battle(
            self.dm,
            name="Unmarked hex",
            count=2,
            seed=AI_MOVES_FIRST_SEED,
            rules_profile=self.rules_profile,
        )
        self.seated = battle.combatants.order_by("pk").first().pk
        set_combatant_control_mode(battle.pk, self.seated, control.MANUAL)
        self.battle, _events = advance_turn(battle.pk)
        self.pending = self.battle.pending_input_json
        self.here = standing(self.battle, self.pending[PAUSED_BOARD_KEY])[self.seated]
        self.far = self.unmarked_hex_on_the_board()

    def unmarked_hex_on_the_board(self) -> tuple[int, int]:
        """The farthest hex on the board, by its bearing's count, that the
        first option does not offer: a hex the refusal names."""
        marked = {
            tuple(cell)
            for cell in self.pending["candidates"][0].get(
                turn_menu.DESTINATIONS_KEY, []
            )
        }
        here_q, here_r = self.here
        on_the_board = [
            (here_q + step_q, here_r + step_r)
            for step_q in range(-20, 21)
            for step_r in range(-20, 21)
            if (here_q + step_q, here_r + step_r) not in marked
            and self.bearing((here_q + step_q, here_r + step_r)) is not None
        ]
        return max(on_the_board, key=lambda cell: hexes.distance(self.here, cell))

    def refusal(self, destination: tuple[int, int]) -> str:
        option = self.pending["candidates"][0]
        with self.assertRaises(BattleRefusal) as refused:
            record_player_action(
                self.battle.pk,
                self.dm,
                combatant_id=self.pending["combatant_id"],
                turn=self.pending["turn"],
                letter=option["letter"],
                target_id=option.get("target_id"),
                spell_key=option.get("spell_key") or "",
                destination=destination,
            )
        return str(refused.exception)

    def bearing(self, destination: tuple[int, int], state=None) -> str | None:
        """``destination``'s bearing from the seated figure, on ``state``
        (the board the menu was built on when not given)."""
        profile = profiles.for_battle(self.battle)
        return profile.hex_bearing(
            state if state is not None else profiles.shown_state(self.battle),
            self.seated,
            destination,
        )

    def seated_name(self) -> str:
        return self.battle.combatants.get(pk=self.seated).display_name

    def test_the_refusal_names_the_hex_by_its_bearing(self):
        message = self.refusal(self.far)
        option = self.pending["candidates"][0]
        self.assertEqual(
            message,
            refusal_words().services.destination_not_marked.format(
                option=option["name"],
                name=self.seated_name(),
                bearing=self.bearing(self.far),
            ),
        )
        self.assertIsNone(COORDINATES.search(message), message)

    def test_the_figures_own_hex_is_no_distance_away(self):
        self.assertEqual(self.bearing(self.here), hexes.hexes_text(0))

    def test_the_bearing_counts_from_the_board_the_menu_was_built_on(self):
        """The saved state and the paused board disagree about where the
        figure stands: the refusal counts from the paused board, where the
        page drew it, not from the saved state."""
        profile = profiles.for_battle(self.battle)
        saved = profile.load(self.battle.state_json)
        self.move_the_seated_figure(saved)
        self.battle.state_json = dump_state(saved)
        self.battle.save(update_fields=["state_json"])
        paused = profiles.shown_state(self.battle)
        self.assertNotEqual(
            self.bearing(self.far, saved), self.bearing(self.far, paused)
        )

        self.assertEqual(
            self.refusal(self.far),
            refusal_words().services.destination_not_marked.format(
                option=self.pending["candidates"][0]["name"],
                name=self.seated_name(),
                bearing=self.bearing(self.far, paused),
            ),
        )

    def test_a_hex_off_the_board_is_refused_without_a_bearing(self):
        """Not named, so not counted out: no bearing is reckoned at all."""
        with mock.patch.object(hexes, "bearing", wraps=hexes.bearing) as reckoned:
            message = self.refusal(OFF_THE_BOARD)
        reckoned.assert_not_called()
        self.assertEqual(
            message,
            refusal_words().services.destination_off_arena.format(
                option=self.pending["candidates"][0]["name"],
                name=self.seated_name(),
            ),
        )
        self.assertIsNone(COORDINATES.search(message), message)

    def test_the_choice_is_not_stored(self):
        self.refusal(self.far)
        battle = Battle.objects.get(pk=self.battle.pk)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.pending_input_json, self.pending)


class TarmarRefusedHexBearingTest(RefusedHexBearingCases, BaseTestCase):
    rules_profile = TARMAR_PROFILE

    def move_the_seated_figure(self, state) -> None:
        here_q, here_r = self.here
        state.by_id(self.seated).position = (here_q, here_r + 1)

    def test_it_is_the_engines_own_naming_of_the_hex(self):
        """On the Tarmar board the page's hex is the engine's: the bearing
        is :func:`tarmar_engine.hexes.bearing`'s, the picker's one source."""
        self.assertEqual(
            self.bearing(self.far), hexes.bearing(self.here, self.far).text
        )

    def test_a_hex_named_by_its_way_from_the_figure(self):
        """One pinned wording: the next hex along +q lies east."""
        here_q, here_r = self.here
        self.assertEqual(self.bearing((here_q + 1, here_r)), "1 hex east")


class ClassicRefusedHexBearingTest(RefusedHexBearingCases, BaseTestCase):
    rules_profile = CLASSIC_PROFILE

    def figure(self, state):
        figure = figure_by_id(state, self.seated)
        if figure is None:
            self.fail(f"no classic figure {self.seated} on the board")
        return figure

    def move_the_seated_figure(self, state) -> None:
        figure = self.figure(state)
        figure.position = state.arena.layout.neighbor(figure.position, 0)

    def test_every_hex_on_the_board_is_named_as_the_arena_names_it(self):
        """Pinned apart from the profile's own conversion: each engine hex
        of the map, put in the page's ``(q, r)`` the way the page draws a
        classic figure (cube x and z, ``viewmodel``), is named as the classic
        arena names that engine hex from the figure."""
        state = profiles.shown_state(self.battle)
        arena = state.arena
        position = self.figure(state).position
        for engine_hex in (
            Hex(col, row)
            for col in range(1, arena.cols + 1)
            for row in range(1, arena.rows + 1)
        ):
            cube_x, _cube_y, cube_z = arena.layout.to_cube(engine_hex)
            with self.subTest(engine_hex=engine_hex):
                self.assertEqual(
                    self.bearing((cube_x, cube_z)),
                    arena.bearing(position, engine_hex).text,
                )

    def test_a_hex_named_by_its_way_from_the_figure(self):
        """One pinned wording: the next hex along +q (cube x) lies
        south-east on the classic map."""
        here_q, here_r = self.here
        self.assertEqual(self.bearing((here_q + 1, here_r)), "1 hex south-east")
