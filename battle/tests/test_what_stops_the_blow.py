"""The odds name what stops a blow: the armour, the shield, or both (#361).

Doris Coldwater, an unarmoured duelist, wears no armour and stops 1 with her
main-gauche, a shield in the catalog. The menu read "less 1 armour" for her:
the number was right and the words named the wrong source. Each armoured odds
sentence now names every source that stops some of the blow, by configured
words (``turn_menu.armour_stops``, ``shield_stops``, ``protection_stops`` and
``parrying_weapon_stops``), in either profile.

Under the fixed words a sentence renders as its key and its fills, so a line
ends "... turn_menu.shield_stops 1" where the shipped words read "less 1
shield".
"""

from dataclasses import replace
from unittest import mock

from hexarena.hex import Hex
from tarmar_engine import combat_math, hexes
from tarmar_engine.classic.arena import Arena
from tarmar_engine.classic.data import (
    BROADSWORD,
    LEATHER,
    MAIN_GAUCHE,
    SABER,
    SMALL_SHIELD,
)
from tarmar_engine.classic.facing import FRONT, REAR, SIDE
from tarmar_engine.classic.figure import Figure, create_human
from tarmar_engine.classic.options import Option as ClassicOption
from tarmar_engine.classic.state import GameState
from tarmar_engine.policy import Forecast
from tarmar_engine.state import BattleState, CombatantState, WeaponState

from battle import profiles, turn_menu
from battle.models import Battle
from battle.persistence import CLASSIC_PROFILE, TARMAR_PROFILE
from battle.services import advance_turn, create_battle, snapshot_character
from battle.wording import words
from common.test_helpers import BaseTestCase, create_character

from .rulings_words import with_fixed_words
from .test_turn_menu import figure

#: The catalog's main-gauche, which the catalog files under shields.
MAIN_GAUCHE_ITEM = {"item_id": "main_gauche", "quantity": 1}
#: What the fixed words write for each source.
ARMOUR = "turn_menu.armour_stops"
SHIELD = "turn_menu.shield_stops"
#: A weapon that takes both hands, beside which a shield gives nothing.
GREAT_AXE = WeaponState(name="Great Axe", damage="3d6", two_handed=True)


def attack_line(state: BattleState, actor: CombatantState, target_id: int) -> str:
    """The plain line of ``actor``'s first blow at ``target_id`` with d20 odds:
    the melee attack (j) where the engine offers it, else the charge (b)."""
    return next(
        entry.plain
        for entry in turn_menu.player_menu(TARMAR_PROFILE, state, actor)
        if entry.target_id == target_id
        and entry.forecast is not None
        and entry.forecast.winning_faces is not None
    )


@with_fixed_words
class TarmarOddsNameWhatStopsTheBlowTest(BaseTestCase):
    """A Tarmar blow's odds name the armour, the shield or both."""

    def line_at(self, foe: CombatantState) -> str:
        fighter = figure(1, "Aldwin", (0, 0))
        state = BattleState(arena_radius=4, combatants=[fighter, foe])
        return attack_line(state, fighter, foe.combatant_id)

    def test_an_unarmoured_duelist_s_main_gauche_is_named_not_armour(self):
        """The figure the issue was found on, seated from a real record: no
        armour, and the main-gauche's stops."""
        duelist = snapshot_character(
            create_character(
                self.create_user("doris"), equipment=[dict(MAIN_GAUCHE_ITEM)]
            ),
            2,
            display_name="Doris Coldwater",
            archetype="unarmoured duelist",
            spells=(),
            mana=0,
            position=(1, 0),
            facing=hexes.direction_towards((1, 0), (0, 0)),
        )
        self.assertEqual(duelist.armour_tier, "None")
        self.assertGreater(duelist.shield_stops, 0)
        self.assertEqual(duelist.stops, duelist.shield_stops)
        line = self.line_at(duelist)
        self.assertTrue(line.endswith(f" {SHIELD} {duelist.shield_stops}"), line)
        self.assertNotIn(ARMOUR, line)

    def test_armour_and_a_shield_are_both_named(self):
        line = self.line_at(
            figure(2, "Foe", (1, 0), stops=4, shield_stops=1, armour_tier="Medium")
        )
        and_word = words().common.and_word
        self.assertTrue(line.endswith(f" {ARMOUR} {and_word} {SHIELD} 4"), line)

    def test_armour_alone_reads_as_it_did(self):
        line = self.line_at(figure(2, "Foe", (1, 0), stops=3, armour_tier="Medium"))
        self.assertTrue(line.endswith(f" {ARMOUR} 3"), line)

    def test_a_shield_beside_two_hands_is_not_named(self):
        """Beside a weapon that takes both hands the shield stops nothing
        (#373): the armour alone is named, with what it stops."""
        line = self.line_at(
            figure(
                2,
                "Foe",
                (1, 0),
                stops=4,
                shield_stops=1,
                armour_tier="Medium",
                weapon=GREAT_AXE,
            )
        )
        self.assertTrue(line.endswith(f" {ARMOUR} 3"), line)
        self.assertNotIn(SHIELD, line)

    def test_a_held_figure_s_shield_is_not_named(self):
        """A held figure's shield stops nothing (#372)."""
        fighter = figure(1, "Aldwin", (0, 0))
        captor = figure(3, "Captor", (0, 1))
        held = figure(
            2,
            "Foe",
            (1, 0),
            stops=4,
            shield_stops=1,
            armour_tier="Medium",
            grappled_by=3,
        )
        state = BattleState(arena_radius=4, combatants=[fighter, held, captor])
        line = attack_line(state, fighter, 2)
        self.assertTrue(line.endswith(f" {ARMOUR} 3"), line)
        self.assertNotIn(SHIELD, line)


@with_fixed_words
class TarmarSharesAreTheEngineStopsTest(BaseTestCase):
    """The shares the odds name add up to what the engine counts, so a change
    to how it counts a figure's stops fails here, not in front of a player."""

    def test_the_shares_sum_to_the_stops_the_engine_counts(self):
        for stops, shield_stops, extra in (
            (0, 0, {}),
            (3, 0, {}),
            (1, 1, {}),
            (4, 1, {}),
            (4, 1, {"weapon": GREAT_AXE}),
            (2, 2, {"weapon": GREAT_AXE}),
            (4, 1, {"grappled_by": 3}),
        ):
            defender = figure(
                2, "Foe", (1, 0), stops=stops, shield_stops=shield_stops, **extra
            )
            with self.subTest(stops=stops, shield_stops=shield_stops, extra=extra):
                self.assertEqual(
                    sum(
                        share
                        for _source, share in turn_menu.tarmar_stop_shares(defender)
                    ),
                    combat_math.stops_counted(defender),
                )


def jab_at_an_unarmoured_foe() -> Forecast:
    """The engine's forecast of Aldwin's melee attack (j) at a foe beside him
    who stops nothing."""
    fighter = figure(1, "Aldwin", (0, 0))
    state = BattleState(arena_radius=4, combatants=[fighter, figure(2, "Foe", (1, 0))])
    forecast = next(
        entry.forecast
        for entry in turn_menu.player_menu(TARMAR_PROFILE, state, fighter)
        if entry.letter == "j"
    )
    if forecast is None:
        raise AssertionError("the melee attack has no forecast")
    return forecast


@with_fixed_words
class StopsThatDoNotAddUpTest(BaseTestCase):
    """A blow whose stops the shares do not account for keeps its line and
    logs the error: a live board keeps serving, and the sweep below fails."""

    def assert_printed_without_sources(self, line: str) -> None:
        self.assertIn("tarmar_menu.odds_armoured", line)
        self.assertNotIn(ARMOUR, line)
        self.assertNotIn(SHIELD, line)
        self.assertNotIn("  ", line)

    def test_stops_lost_to_nothing_are_logged_not_raised(self):
        """No source, yet stops lost: the engine counted something this does
        not know of, and the line must not guess at it."""
        forecast = replace(jab_at_an_unarmoured_foe(), armour_stops=1)
        with self.assertLogs(turn_menu.logger, "ERROR"):
            line = turn_menu._odds(forecast, figure(2, "Foe", (1, 0)))
        self.assert_printed_without_sources(line)

    def test_shares_that_miss_some_stops_are_logged(self):
        forecast = replace(jab_at_an_unarmoured_foe(), armour_stops=3)
        foe = figure(2, "Foe", (1, 0), stops=3)
        with (
            mock.patch.object(
                turn_menu, "tarmar_stop_shares", return_value=[(ARMOUR, 1)]
            ),
            self.assertLogs(turn_menu.logger, "ERROR"),
        ):
            line = turn_menu._odds(forecast, foe)
        self.assert_printed_without_sources(line)

    def test_stops_with_nobody_struck_are_logged(self):
        forecast = replace(jab_at_an_unarmoured_foe(), armour_stops=1)
        with self.assertLogs(turn_menu.logger, "ERROR"):
            line = turn_menu._odds(forecast, None)
        self.assert_printed_without_sources(line)


#: Battles the sweep plays: enough seeds that the rosters it generates bring
#: armour, shields and both to blows, few enough to run in seconds.
SWEEP_SEEDS = (3, 11, 42)
#: Fighters in each.
SWEEP_FIGHTERS = 4
#: Turns played in each, unless it ends first.
SWEEP_TURNS = 4


@with_fixed_words
class EveryMenuOfAWholeBattleAddsUpTest(BaseTestCase):
    """Whole battles under both profiles, every figure's menu built at the
    moment it decides: every blow's sources add up to the stops the engine
    counts.

    The seeded battles bring armour and shields to blows, alone and together
    between the two profiles, and no spell protection or parrying weapon;
    the tests above hold those shares. A stop term the engine adds is logged
    by the menu builder, and fails here when these battles bring it."""

    def sweep(self, user, profile_name: str) -> list[str]:
        """Play the sweep's battles under ``profile_name``; every menu's plain
        lines, in the order they were built."""
        lines: list[str] = []
        ai = profiles.decider_for(profile_name)

        def deciding(_battle: Battle, **_how: object):
            def decide(state, actor):
                lines.extend(
                    entry.plain
                    for entry in turn_menu.player_menu(profile_name, state, actor)
                )
                return ai(state, actor)

            return decide

        for seed in SWEEP_SEEDS:
            battle = create_battle(
                user,
                name=f"Sweep {profile_name} {seed}",
                count=SWEEP_FIGHTERS,
                seed=seed,
                rules_profile=profile_name,
            )
            with mock.patch.object(profiles, "decider", deciding):
                for _turn in range(SWEEP_TURNS):
                    battle, _events = advance_turn(battle.pk)
                    if battle.status == Battle.STATUS_FINISHED:
                        break
        return lines

    def test_both_profiles(self):
        user = self.create_dm()
        # What each profile's battles must bring to a blow, so the shares
        # this sweep holds are the ones the docstring names: under Tarmar a
        # shield on its own, under classic armour and shield together.
        brought = {
            TARMAR_PROFILE: (
                "shield without armour",
                lambda line: SHIELD in line and ARMOUR not in line,
            ),
            CLASSIC_PROFILE: (
                "armour beside a shield",
                lambda line: ARMOUR in line and SHIELD in line,
            ),
        }
        for profile_name, (what, brings) in brought.items():
            with self.subTest(profile=profile_name):
                with self.assertNoLogs(turn_menu.logger, "ERROR"):
                    lines = self.sweep(user, profile_name)
                for source in (ARMOUR, SHIELD):
                    self.assertTrue(
                        any(source in line for line in lines),
                        f"the sweep's battles bring no {source} to a blow",
                    )
                self.assertTrue(
                    any(brings(line) for line in lines),
                    f"the sweep's battles bring no {what} to a blow",
                )


def classic_duel(blue_gear: dict) -> tuple[GameState, Figure, Figure]:
    """Red with a broadsword beside Blue, kitted with ``blue_gear``."""
    red = create_human("Red", 13, 11, "red", weapons=[BROADSWORD])
    red.ready_weapon = BROADSWORD
    red.position = Hex(4, 4)
    blue = create_human("Blue", 13, 11, "blue", **blue_gear)
    blue.position = Hex(4, 5)
    return GameState(Arena(cols=9, rows=15), [red, blue]), red, blue


@with_fixed_words
class ClassicOddsNameWhatStopsTheBlowTest(BaseTestCase):
    """A classic blow's odds name its armour, shield, protection and parry."""

    def attack_line(self, game: GameState, red) -> str:
        return next(
            entry.plain
            for entry in turn_menu.player_menu(CLASSIC_PROFILE, game, red)
            if entry.letter == ClassicOption.ATTACK
        )

    def test_armour_and_a_ready_shield_are_both_named(self):
        game, red, blue = classic_duel({"armor": LEATHER, "shield": SMALL_SHIELD})
        forecast = game.attack_forecast(red, blue, ClassicOption.ATTACK)
        self.assertEqual(forecast.zone, FRONT)
        and_word = words().common.and_word
        line = self.attack_line(game, red)
        self.assertTrue(
            line.endswith(f" {ARMOUR} {and_word} {SHIELD} {forecast.armour_stops}"),
            line,
        )

    def test_a_main_gauche_s_parry_is_named_by_the_weapon(self):
        game, red, _blue = classic_duel(
            {"weapons": [SABER, MAIN_GAUCHE], "ready_weapon": SABER}
        )
        line = self.attack_line(game, red)
        self.assertTrue(
            line.endswith(f" turn_menu.parrying_weapon_stops {MAIN_GAUCHE.name} 1"),
            line,
        )

    def test_the_shares_sum_to_the_engine_s_stops_from_every_side(self):
        for gear, protection in (
            ({"armor": LEATHER}, 0),
            ({"armor": LEATHER, "shield": SMALL_SHIELD}, 0),
            ({"shield": SMALL_SHIELD}, 2),
            ({"weapons": [SABER, MAIN_GAUCHE], "ready_weapon": SABER}, 0),
            (
                {
                    "armor": LEATHER,
                    "weapons": [SABER, MAIN_GAUCHE],
                    "ready_weapon": SABER,
                },
                1,
            ),
        ):
            for ready in (True, False):
                game, red, blue = classic_duel(gear)
                blue.shield_ready = ready
                blue.spell_protection = protection
                forecast = game.attack_forecast(red, blue, ClassicOption.ATTACK)
                for zone in (FRONT, SIDE, REAR):
                    at_zone = replace(forecast, zone=zone)
                    with self.subTest(gear=gear, ready=ready, zone=zone):
                        self.assertEqual(
                            sum(
                                share
                                for _source, share in turn_menu.classic_stop_shares(
                                    blue, at_zone
                                )
                            ),
                            game.rules.blow_stops(blue, BROADSWORD, zone=zone),
                        )
