"""A classic Melee figure's turn menu, read as choices to weigh (issue #890).

#788 gave a seated Tarmar figure's options a plain line, a cost and the AI's
scoring behind a switch; a classic figure's menu was passed through with the
classic policy's tactic label ("already in reach: stand and strike") as its
only line. Each classic option now carries the same fields, built from the
classic figures' own numbers read through the classic engine at the pause.

The lines are read under :data:`~.rulings_words.FIXED_WORDS` (#90): each
sentence is its own key followed by what filled it, so the tests prove which
sentence was chosen and what filled it, never the shipped wording.
"""

import json
from dataclasses import replace

from django.urls import reverse
from hexarena.hex import Hex
from tarmar_engine.classic import policy as classic_policy
from tarmar_engine.classic.arena import Arena
from tarmar_engine.classic.data import (
    BROADSWORD,
    CHAINMAIL,
    DAGGER,
    HALBERD,
    HALF_PLATE,
    LEATHER,
    LIGHT_CROSSBOW,
    MAIN_GAUCHE,
    PLATE,
    SABER,
    SMALL_BOW,
    SPEAR,
)
from tarmar_engine.classic.figure import Figure, Posture, create_human, create_wizard
from tarmar_engine.classic.monsters import create_monster
from tarmar_engine.classic.options import Option as ClassicOption
from tarmar_engine.classic.state import GameState

from battle import control, turn_menu
from battle.models import Battle
from battle.persistence import CLASSIC_PROFILE, dump_state
from battle.policy import Candidate
from battle.services import advance_turn
from battle.tests.choice_bodies import pause_answered
from battle.tests.played_by_hand import create_battle_played_by_hand
from battle.tests.test_persistence import classic_game
from battle.wording import words
from common.test_helpers import BaseTestCase, create_character

from .rulings_words import with_fixed_words

#: How far a classic move goes, under the fixed words.
CLASSIC_REACH = "turn_menu.reach {hexes} classic_menu.move_word"

#: A charge that strikes ``foe`` with ``weapon`` after moving its 5 hexes,
#: with its odds, under the fixed words.
CHARGE_WITH_ODDS = (
    r"^turn_menu\.with_odds classic_menu\.charge {foe} 5 turn_menu\.the_weapon "
    r"{weapon} classic_menu\."
)


def facing_toward(arena: Arena, start: Hex, end: Hex) -> int:
    """The direction from ``start`` of the first hex on the line to ``end``."""
    facing = arena.layout.direction_to(start, arena.layout.line(start, end)[1])
    assert facing is not None
    return facing


def archer_board(
    *, red_at: Hex = Hex(4, 4), boxed: bool = False
) -> tuple[GameState, Figure]:
    """Red, and Blue with a bow at (4, 9); Red ringed by its own side
    when ``boxed``."""
    arena = Arena(cols=9, rows=15)
    red = create_human("Red", 12, 12, "red")
    blue = create_human(
        "Blue", 12, 12, "blue", weapons=[SMALL_BOW], ready_weapon=SMALL_BOW
    )
    red.position, blue.position = red_at, Hex(4, 9)
    guards = []
    for index, cell in enumerate(arena.layout.neighbors(red.position)):
        guard = create_human(f"Guard {index}", 12, 12, "red")
        guard.position = cell
        guards.append(guard)
    return GameState(arena, [red, blue, *(guards if boxed else [])]), red


def armed(name: str, side: str, at: Hex, weapon=None) -> Figure:
    """A ST 13, DX 11 human at ``at``, with ``weapon`` ready if given."""
    kit = {"weapons": [weapon], "ready_weapon": weapon} if weapon else {}
    fighter = create_human(name, 13, 11, side, **kit)
    fighter.position = at
    return fighter


@with_fixed_words
class ClassicMenuIsDescribedTest(BaseTestCase):
    def menu_for(self, game, figure) -> list[dict]:
        menu = turn_menu.player_menu(CLASSIC_PROFILE, game, figure)
        return [candidate.to_payload() for candidate in menu]

    def entry(self, entries: list[dict], letter: str) -> dict:
        return next(entry for entry in entries if entry["letter"] == letter)

    def test_every_option_carries_a_plain_line_and_the_engine_menu_is_kept(self):
        game = classic_game()
        red, _blue = game.figures
        advice = classic_policy.choose_option(game, red)
        entries = self.menu_for(game, red)
        # The engine's own options, targets, scores and working, unchanged.
        self.assertEqual(
            [
                (
                    entry["letter"],
                    entry["target_id"],
                    entry["score"],
                    entry["rationale"],
                )
                for entry in entries
            ],
            [(c.letter, c.target_id, c.score, c.rationale) for c in advice.candidates],
        )
        for entry in entries:
            with self.subTest(letter=entry["letter"]):
                self.assertTrue(entry["plain"])
                self.assertIn("cost", entry)
                self.assertEqual(entry["target_name"], "Blue")
        self.assertEqual(sum(entry["ai_choice"] for entry in entries), 1)
        self.assertTrue(self.entry(entries, advice.chosen.letter)["ai_choice"])

    def test_an_attack_reads_its_odds_and_damage_off_the_classic_figures(self):
        game = classic_game()
        red, blue = game.figures
        attack = self.entry(self.menu_for(game, red), "attack")
        # adjDX 10 (DX 12, leather -2) on 3d6 is 50%; the Broadsword's 2d6
        # less the leather's 2; and what a hit does on average, the engine's
        # own figure (tarmar-engine #23).
        forecast = game.attack_forecast(red, blue, ClassicOption.ATTACK)
        self.assertEqual(
            attack["plain"],
            "turn_menu.with_odds turn_menu.attack Blue turn_menu.the_weapon "
            "Broadsword classic_menu.odds_damage_armoured turn_menu.about "
            f"{round(forecast.expected_damage)} 2d6 classic_menu.odds 50 3d6 10 "
            "turn_menu.armour_stops 2",
        )
        self.assertEqual(attack["cost"], "")

    def test_a_ready_main_gauche_s_parry_counts_among_the_stops(self):
        """#131: a target with a main-gauche ready in its off hand turns aside
        one hit more, as the engine's damage roll does."""
        red = armed("Red", "red", Hex(4, 4), BROADSWORD)
        blue = create_human(
            "Blue", 13, 11, "blue", weapons=[SABER, MAIN_GAUCHE], ready_weapon=SABER
        )
        blue.position = Hex(4, 5)
        game = GameState(Arena(cols=9, rows=15), [red, blue])
        forecast = game.attack_forecast(red, blue, ClassicOption.ATTACK)
        self.assertEqual(forecast.armour_stops, 1)
        attack = self.entry(self.menu_for(game, red), "attack")
        self.assertRegex(
            attack["plain"],
            r" classic_menu\.odds_damage_armoured (turn_menu\.about \d+|"
            r"turn_menu\.under_one) 2d6 classic_menu\.odds \d+ 3d6 \d+ "
            r"turn_menu\.parrying_weapon_stops Main-Gauche 1$",
        )

    def test_a_blow_only_a_double_or_triple_gets_through_says_so(self):
        """Issue #307, in the classic profile: a dagger's 1d6-1 tops out at
        the 5 hits plate stops, so its plain hit does nothing and every
        point of its average is a double's or a triple's. The line says so,
        as a Tarmar blow only a natural 20's critical gets through does."""
        red = armed("Red", "red", Hex(4, 4), DAGGER)
        blue = create_human("Blue", 13, 11, "blue", armor=PLATE)
        blue.position = Hex(4, 5)
        game = GameState(Arena(cols=9, rows=15), [red, blue])
        forecast = game.attack_forecast(red, blue, ClassicOption.ATTACK)
        self.assertEqual(forecast.armour_stops, 5)
        self.assertGreater(forecast.expected_damage, 0)
        # The engine's own average of a hit that is always plain: nothing.
        self.assertEqual(
            game.rules.expected_hit_damage(
                blue,
                DAGGER,
                zone=forecast.zone,
                hit_multipliers={turn_menu.CLASSIC_PLAIN_HIT: 1.0},
            ),
            0,
        )
        attack = self.entry(self.menu_for(game, red), "attack")
        self.assertEqual(
            attack["plain"],
            "turn_menu.with_odds turn_menu.attack Blue turn_menu.the_weapon "
            "Dagger classic_menu.odds_damage_armoured_special_only "
            "turn_menu.under_one 1d6-1 classic_menu.odds "
            f"{round(100 * forecast.hit_chance)} 3d6 {forecast.needed} "
            "turn_menu.armour_stops 5",
        )

    def test_a_blow_whose_plain_hit_gets_through_names_no_special_roll(self):
        """One hit less of armour and the dagger's six gets a point through
        on a plain hit: the line reads as it did (#307)."""
        red = armed("Red", "red", Hex(4, 4), DAGGER)
        blue = create_human("Blue", 13, 11, "blue", armor=HALF_PLATE)
        blue.position = Hex(4, 5)
        game = GameState(Arena(cols=9, rows=15), [red, blue])
        forecast = game.attack_forecast(red, blue, ClassicOption.ATTACK)
        self.assertEqual(forecast.armour_stops, 4)
        attack = self.entry(self.menu_for(game, red), "attack")
        self.assertEqual(
            attack["plain"],
            "turn_menu.with_odds turn_menu.attack Blue turn_menu.the_weapon "
            "Dagger classic_menu.odds_damage_armoured turn_menu.under_one "
            f"1d6-1 classic_menu.odds {round(100 * forecast.hit_chance)} 3d6 "
            f"{forecast.needed} turn_menu.armour_stops 4",
        )

    def test_a_blow_nothing_gets_through_names_no_special_roll(self):
        """The two cases the rule leaves alone, on the dagger's own forecast
        altered: a blow worth nothing even doubled or tripled has no average
        to account for, and with no armour nothing stops a plain hit."""
        red = armed("Red", "red", Hex(4, 4), DAGGER)
        blue = create_human("Blue", 13, 11, "blue", armor=PLATE)
        blue.position = Hex(4, 5)
        game = GameState(Arena(cols=9, rows=15), [red, blue])
        forecast = game.attack_forecast(red, blue, ClassicOption.ATTACK)
        for hopeless in (
            replace(forecast, expected_damage=0.0),
            replace(forecast, armour_stops=0),
        ):
            with self.subTest(forecast=hopeless):
                self.assertFalse(
                    turn_menu._only_a_special_roll_hurts(game, blue, hopeless)
                )
        self.assertTrue(turn_menu._only_a_special_roll_hurts(game, blue, forecast))

    def test_a_defending_target_is_read_as_four_dice(self):
        game = classic_game()
        red, blue = game.figures
        blue.defending = True
        attack = self.entry(self.menu_for(game, red), "attack")
        self.assertRegex(attack["plain"], r" classic_menu\.odds \d+ 4d6 10 ")
        defend = self.entry(self.menu_for(game, red), "shift_defend")
        self.assertEqual(defend["plain"], "classic_menu.shift_defend 4d6 3d6")

    def test_an_archer_at_range_takes_the_range_penalty_and_names_its_spare(self):
        game = classic_game()
        red, blue = game.figures
        blue.position = Hex(2, 8)
        red.weapons = [SMALL_BOW, DAGGER]
        red.ready_weapon = SMALL_BOW
        entries = self.menu_for(game, red)
        shot = self.entry(entries, "missile_attack")
        needed = game.rules.to_hit_number(
            red,
            zone=None,
            ignore_facing=True,
            range_penalty=game.rules.missile_range_penalty(1),
        )
        # The Small bow's 1d6-1 less the leather's 2.
        self.assertRegex(
            shot["plain"],
            r"^turn_menu\.with_odds turn_menu\.shoot Blue turn_menu\.the_weapon "
            r"Small bow classic_menu\.odds_damage_armoured "
            r"(turn_menu\.about \d+|turn_menu\.under_one) 1d6-1 classic_menu\.odds "
            rf"\d+ 3d6 {needed} turn_menu\.armour_stops 2$",
        )
        self.assertEqual(
            self.entry(entries, "ready_weapon")["plain"], "turn_menu.ready Dagger"
        )
        self.assertEqual(
            self.entry(entries, "move")["plain"], "classic_menu.move_toward Blue 8"
        )

    def test_a_boxed_in_figure_is_offered_no_move_and_its_dodge_stands(self):
        """A MOVE or HALF MOVE that cannot get nearer is not offered
        (tarmar-engine #73), and the DODGE, which defends where it stands,
        says it stands (#57)."""
        game, red = archer_board(boxed=True)
        entries = self.menu_for(game, red)
        letters = [entry["letter"] for entry in entries]
        self.assertNotIn("move", letters)
        self.assertNotIn("half_move", letters)
        dodge = next(
            candidate
            for candidate in classic_policy.choose_option(game, red).candidates
            if candidate.letter == "dodge"
        )
        self.assertEqual(classic_policy.plan_for(game, red, dodge).path, [])
        no_nearer = f"turn_menu.no_nearer Blue {CLASSIC_REACH.format(hexes=5)}"
        self.assertEqual(
            self.entry(entries, "dodge")["plain"],
            f"classic_menu.dodge 4d6 turn_menu.standing {no_nearer} 3d6",
        )

    def test_in_the_open_the_dodge_moves_toward_the_archer(self):
        entries = self.menu_for(*archer_board())
        self.assertEqual(
            self.entry(entries, "dodge")["plain"],
            "classic_menu.dodge 4d6 classic_menu.dodge_moving_toward Blue 5 3d6",
        )
        self.assertEqual(
            self.entry(entries, "move")["plain"], "classic_menu.move_toward Blue 10"
        )

    def charge_line(self, figures: list[Figure], chooser: Figure) -> str:
        """The CHARGE ATTACK line ``chooser`` reads on a 9 by 15 board."""
        game = GameState(Arena(cols=9, rows=15), figures)
        return self.entry(self.menu_for(game, chooser), "charge_attack")["plain"]

    def test_a_charge_that_strikes_nobody_says_so(self):
        """A charge whose move ends with no foe in reach strikes nothing (#56)."""
        no_attack = "turn_menu.no_attack_charge Blue classic_menu.no_foe_in_reach"
        move = CLASSIC_REACH.format(hexes=5)
        boards = {
            "boxed in": (
                archer_board(boxed=True),
                f"{no_attack} turn_menu.no_nearer Blue {move} turn_menu.bare_hands",
            ),
            "too far": (
                archer_board(red_at=Hex(4, 1)),
                f"{no_attack} turn_menu.ends_from Blue 3 hexes {move} "
                "turn_menu.bare_hands",
            ),
            # Beside Blue, but bare hands only grapple, and the engine admits
            # no grapple at Blue here (Melee p.17).
            "bare hands": (
                archer_board(),
                f"{no_attack} turn_menu.ends_from Blue 1 hex {move} "
                "turn_menu.bare_hands",
            ),
        }
        for label, ((game, red), wanted) in boards.items():
            with self.subTest(board=label):
                self.assertEqual(
                    self.entry(self.menu_for(game, red), "charge_attack")["plain"],
                    wanted,
                )
        sword = armed("Red", "red", Hex(4, 2), BROADSWORD)
        self.assertEqual(
            self.charge_line([sword, armed("Blue", "blue", Hex(4, 9))], sword),
            f"{no_attack} turn_menu.ends_from Blue 2 hexes {move} "
            "turn_menu.the_weapon Broadsword",
        )

    def test_a_charge_in_reach_moves_and_strikes(self):
        sword = armed("Red", "red", Hex(4, 4), BROADSWORD)
        self.assertRegex(
            self.charge_line([sword, armed("Blue", "blue", Hex(4, 9))], sword),
            CHARGE_WITH_ODDS.format(foe="Blue", weapon="Broadsword"),
        )

    def test_a_charge_that_ends_on_the_flank_takes_the_flank_bonus(self):
        """The charge line reads the blow from where the charge ends
        (tarmar-engine #23), not from where the charger stands: Red starts in
        Blue's front arc, where a blow would take no facing bonus, and its
        charge ends on Blue's flank, which gives the +2 the blow will be
        declared with."""
        red = armed("Red", "red", Hex(6, 8), BROADSWORD)
        blue = armed("Blue", "blue", Hex(4, 8))
        blue.facing = 0
        game = GameState(Arena(cols=9, rows=15), [red, blue])
        from_the_start = game.attack_forecast(red, blue, ClassicOption.ATTACK)
        self.assertEqual((from_the_start.zone, from_the_start.needed), ("front", 11))
        line = self.entry(self.menu_for(game, red), "charge_attack")["plain"]
        # The whole line, anchored at both ends: the odds at 13 and nothing
        # after them, no "before any flank or rear bonus" (the clause the
        # menu wrote before the engine forecast a charge from its end).
        self.assertRegex(
            line,
            r"^turn_menu\.with_odds classic_menu\.charge Blue 5 turn_menu\.the_weapon "
            r"Broadsword classic_menu\.odds_damage(_armoured)? "
            r"(turn_menu\.about \d+|turn_menu\.under_one) 2d6 classic_menu\.odds "
            r"\d+ 3d6 13( turn_menu\.armour_stops \d+)?$",
        )

    def test_a_pole_charge_in_a_straight_line_adds_its_die(self):
        """A pole used in a charge of three or more straight hexes does an
        extra die (p.12), the engine's ``extra_dice``."""
        spear = armed("Red", "red", Hex(4, 3), SPEAR)
        self.assertRegex(
            self.charge_line([spear, armed("Blue", "blue", Hex(4, 7))], spear),
            r"^turn_menu\.with_odds classic_menu\.charge Blue 5 turn_menu\.the_weapon "
            r"Spear classic_menu\.odds_damage turn_menu\.about \d+ "
            r"classic_menu\.charge_dice 1d6\+1 1d6 classic_menu\.odds \d+ 3d6 \d+$",
        )

    def test_armour_after_a_pole_s_charge_die_comes_off_the_whole(self):
        spear = armed("Red", "red", Hex(4, 3), SPEAR)
        blue = armed("Blue", "blue", Hex(4, 7))
        blue.armor = LEATHER
        self.assertRegex(
            self.charge_line([spear, blue], spear),
            r" classic_menu\.odds_damage_armoured turn_menu\.about \d+ "
            r"classic_menu\.charge_dice_armoured 1d6\+1 1d6 classic_menu\.odds \d+ "
            r"3d6 \d+ turn_menu\.armour_stops 2$",
        )

    def test_a_pole_weapon_s_charge_jabs_two_hexes_off(self):
        """A charge ending two hexes off still strikes with a pole (p.12, #56)."""
        halberd = armed("Red", "red", Hex(4, 2), HALBERD)
        self.assertRegex(
            self.charge_line([halberd, armed("Blue", "blue", Hex(4, 9))], halberd),
            CHARGE_WITH_ODDS.format(foe="Blue", weapon="Halberd"),
        )

    def test_a_charge_reaches_any_hex_of_a_multi_hex_foe(self):
        """The giant's forward hexes are in reach though its anchor is not."""
        sword = armed("Red", "red", Hex(4, 2), BROADSWORD)
        giant = create_monster("Giant", "Giant", "blue")
        giant.position = Hex(4, 9)
        giant.facing = Arena(cols=9, rows=15).layout.direction_to(Hex(4, 9), Hex(4, 8))
        self.assertRegex(
            self.charge_line([sword, giant], sword),
            CHARGE_WITH_ODDS.format(foe="Giant", weapon="Broadsword"),
        )

    def test_a_charge_names_the_foe_the_engine_strikes(self):
        """The engine strikes the foe in reach, not the one it closed on."""
        sword = armed("Red", "red", Hex(4, 4), BROADSWORD)
        blue = armed("Blue", "blue", Hex(4, 8))
        # Weaker, so the AI aims at it, but behind Blue and out of reach.
        green = create_human("Green", 9, 15, "blue")
        green.position = Hex(4, 9)
        self.assertRegex(
            self.charge_line([sword, blue, green], sword),
            r"^turn_menu\.with_odds classic_menu\.charge_another Green 5 Blue "
            r"turn_menu\.the_weapon Broadsword classic_menu\.",
        )

    def test_a_bare_handed_charge_into_contact_grapples_with_no_odds(self):
        """A bare-handed charge grapples a slower foe; no to-hit roll (#56).

        The engine's charge ends beside Blue and, with no weapon, begins a
        grapple (``GameState.hth_attack``): Blue's own roll settles it, so
        the line names no 3d6 chance.
        """
        red = create_human("Red", 12, 12, "red")
        red.position = Hex(4, 4)
        blue = armed("Blue", "blue", Hex(4, 8), BROADSWORD)
        blue.armor = CHAINMAIL
        self.assertLess(blue.movement_allowance, red.movement_allowance)
        line = self.charge_line([red, blue], red)
        self.assertEqual(
            line, "classic_menu.charge_grapple Blue classic_menu.grapple_words 5"
        )
        self.assertNotIn("3d6", line)

    def bare_handed_beside(self, foe_armour=None) -> tuple[GameState, Figure]:
        """Bare-handed Red beside Blue's Broadsword, Blue slowed by
        ``foe_armour`` if given, so a grapple may be begun on it (Melee p.17:
        a foe with a lower MA)."""
        red = create_human("Red", 12, 12, "red")
        red.position = Hex(4, 4)
        blue = armed("Blue", "blue", Hex(4, 5), BROADSWORD)
        if foe_armour is not None:
            blue.armor = foe_armour
        return GameState(Arena(cols=9, rows=15), [red, blue]), red

    def test_a_bare_handed_attack_says_it_grapples_with_no_odds(self):
        """#146: the ATTACK and SHIFT ATTACK rows read "attack Blue with bare
        hands", though the engine's blow is a grapple (``attack_blow``)."""
        game, red = self.bare_handed_beside(CHAINMAIL)
        entries = self.menu_for(game, red)
        grapple = "classic_menu.grapple_words"
        self.assertEqual(
            self.entry(entries, "attack")["plain"],
            f"classic_menu.hth_attack Blue {grapple}",
        )
        self.assertEqual(
            self.entry(entries, "shift_attack")["plain"],
            f"classic_menu.shift_grapple {grapple} Blue",
        )

    def test_a_bare_handed_attack_no_grapple_may_begin_strikes_nobody(self):
        """Beside a foe as quick as it, from the front, bare hands may begin no
        grapple, so the engine's ATTACK strikes nobody, and the row says so."""
        game, red = self.bare_handed_beside()
        entries = self.menu_for(game, red)
        for letter, sentence in (
            ("attack", "turn_menu.attack Blue"),
            ("shift_attack", "classic_menu.shift_attack Blue"),
        ):
            with self.subTest(letter=letter):
                self.assertEqual(
                    self.entry(entries, letter)["plain"],
                    f"classic_menu.no_attack {sentence} turn_menu.bare_hands "
                    "classic_menu.no_grapple",
                )

    def test_bare_hands_grapple_after_a_hold_or_a_move_and_the_row_says_so(self):
        """Bare hands grapple under any option but a dodge, a defence, a
        disengage or a cast (``attack_blow``, melee #275): a hold beside a
        slower foe, and a move that ends beside one, grapple it too."""
        game, red = self.bare_handed_beside(CHAINMAIL)
        hold = self.entry(self.menu_for(game, red), "do_nothing")["plain"]
        red.position = Hex(4, 2)
        entries = self.menu_for(game, red)
        grapple = "classic_menu.then_grapple classic_menu.grapple_words"
        self.assertEqual(hold, f"{grapple} classic_menu.do_nothing Blue")
        self.assertEqual(
            self.entry(entries, "move")["plain"],
            f"{grapple} classic_menu.move_toward Blue 10 Blue",
        )
        # A move it then attacks from is not one "without attacking".
        self.assertEqual(
            self.entry(entries, "half_move")["plain"],
            f"{grapple} classic_menu.move_toward Blue 5 Blue",
        )
        # A dodge does not attack, bare-handed or not.
        self.assertNotIn("grapple", self.entry(entries, "dodge")["plain"])

    def test_a_blow_names_the_foe_the_engine_strikes(self):
        """A weapon strikes the weakest foe its front hexes reach
        (``attack_blow``), which may not be the one its row is aimed at."""
        red = armed("Red", "red", Hex(4, 4), BROADSWORD)
        blue = armed("Blue", "blue", Hex(4, 5), BROADSWORD)
        green = create_human("Green", 9, 15, "blue")
        green.position = Hex(5, 4)
        game = GameState(Arena(cols=9, rows=15), [red, blue, green])
        aimed_at_blue = turn_menu.describe_classic(
            game,
            red,
            Candidate("attack", "ATTACK", 0.0, "", target_id=blue.uid),
            ai_choice=False,
        )
        self.assertRegex(
            aimed_at_blue.plain,
            r"^turn_menu\.with_odds turn_menu\.attack Green turn_menu\.the_weapon "
            r"Broadsword classic_menu\.",
        )
        self.assertEqual(aimed_at_blue.target_name, "Blue")

    def test_a_shot_into_a_pile_with_a_friend_strikes_nobody_and_says_so(self):
        """The engine looses no missile into a hand-to-hand pile holding a
        friend (``attack_blow``), so a crossbow's MISSILE ATTACK at the foe in
        it strikes nobody, though the foe is in range (review of #146, the
        reviewer's seed 341)."""
        friend = armed("F0", "red", Hex(3, 2))
        foe = armed("F1", "blue", Hex(3, 2))
        friend.hth_opponents, foe.hth_opponents = [foe.uid], [friend.uid]
        crossbow = armed("F2", "red", Hex(3, 7), LIGHT_CROSSBOW)
        game = GameState(Arena(cols=9, rows=15), [friend, foe, crossbow])
        entry = self.entry(self.menu_for(game, crossbow), "missile_attack")
        self.assertEqual(entry["target_name"], "F1")
        self.assertEqual(
            entry["plain"],
            "classic_menu.no_attack turn_menu.shoot F1 turn_menu.the_weapon "
            "Light crossbow classic_menu.no_foe_struck turn_menu.the_weapon "
            "Light crossbow",
        )

    def test_an_engaged_archer_with_nothing_else_slings_its_bow(self):
        """An engaged archer with no other weapon may not ready a missile
        weapon there, so its only switch is to sling the bow and fight
        bare-handed (tarmar-engine #68, #69): the row says so, never "Change
        to the (bare hands)", and costs nothing, the bow still carried."""
        archer = armed("Red", "red", Hex(4, 4), SMALL_BOW)
        game = GameState(
            Arena(cols=9, rows=15),
            [archer, armed("Blue", "blue", Hex(4, 5), BROADSWORD)],
        )
        before = game.to_dict()
        entry = self.entry(self.menu_for(game, archer), "change_weapons")
        self.assertEqual(entry["plain"], "classic_menu.sling_weapon Small bow")
        self.assertEqual(entry["cost"], "")
        self.assertEqual(game.to_dict(), before)

    def test_a_ready_weapon_with_nothing_else_slings_the_weapon(self):
        """READY WEAPON reads the re-sling the same way: a figure whose only
        weapon is in hand has nothing else to ready (tarmar-engine #69)."""
        game, red = self.unengaged_with(BROADSWORD)
        entry = self.entry(self.menu_for(game, red), "ready_weapon")
        self.assertEqual(entry["plain"], "classic_menu.sling_weapon Broadsword")
        self.assertEqual(entry["cost"], "")

    def test_a_change_of_weapons_says_the_old_one_is_slung(self):
        """The classic CHANGE WEAPONS keeps the weapon it puts away carried,
        so its cost says the weapon is slung, not dropped (#170)."""
        swordsman = armed("Red", "red", Hex(4, 4), BROADSWORD)
        swordsman.weapons.append(DAGGER)
        game = GameState(
            Arena(cols=9, rows=15),
            [swordsman, armed("Blue", "blue", Hex(4, 5), BROADSWORD)],
        )
        entry = self.entry(self.menu_for(game, swordsman), "change_weapons")
        self.assertEqual(entry["plain"], "turn_menu.change_to Dagger")
        self.assertEqual(entry["cost"], "classic_menu.slung Broadsword")

    def test_a_pick_up_says_the_weapon_in_hand_is_dropped(self):
        """PICK UP drops the weapon in hand to the ground
        (``GameState.pick_up_weapon``), and its row says so."""
        game, red = self.unengaged_with(BROADSWORD)
        game.dropped.append((red.position, DAGGER))
        entry = self.entry(self.menu_for(game, red), "pick_up")
        self.assertEqual(entry["plain"], "turn_menu.pick_up Dagger")
        self.assertEqual(entry["cost"], "turn_menu.dropped Broadsword")

    def unengaged_with(self, weapon) -> tuple[GameState, Figure]:
        """Red holding ``weapon`` and carrying nothing else, Blue far off."""
        red = armed("Red", "red", Hex(4, 4), weapon)
        game = GameState(
            Arena(cols=9, rows=15), [red, armed("Blue", "blue", Hex(4, 12))]
        )
        return game, red

    def test_bare_hands_grapple_after_a_hold_named_at_nobody(self):
        """A hold with no foe named is rehearsed too (review of #146)."""
        game, red = self.bare_handed_beside(CHAINMAIL)
        hold = turn_menu.describe_classic(
            game,
            red,
            Candidate("do_nothing", "DO NOTHING", 0.0, "", target_id=None),
            ai_choice=False,
        )
        self.assertEqual(
            hold.plain,
            "classic_menu.then_grapple classic_menu.grapple_words "
            "classic_menu.do_nothing Blue",
        )

    def test_the_chance_counts_the_automatic_hits_and_misses(self):
        # Melee p.10: a 3, 4 or 5 always hits and a 16, 17 or 18 always
        # misses, so no to-hit number makes a classic blow certain either way:
        # 10 of 216 rolls hit whatever the adjDX, and 10 of 216 miss.
        for dexterity, chance in ((1, 5), (24, 95)):
            with self.subTest(dexterity=dexterity):
                game = classic_game()
                red, _blue = game.figures
                red.dexterity = dexterity
                attack = self.entry(self.menu_for(game, red), "attack")
                self.assertRegex(
                    attack["plain"], rf" classic_menu\.odds {chance} 3d6 -?\d+"
                )

    def test_a_wizard_s_cast_says_what_it_invests(self):
        wizard = create_wizard(
            "Ilse",
            strength=10,
            dexterity=12,
            intelligence=10,
            side="red",
            spells_known=["magic_fist"],
        )
        foe = create_human("Blue", 12, 12, "blue", armor=LEATHER)
        arena = Arena(cols=9, rows=15)
        wizard.position, foe.position = Hex(2, 2), Hex(2, 6)
        # Each faces the first hex on the line to the other: direction_to
        # names only an adjacent hex, and gave these two None, a facing no
        # classic figure has (``Figure.facing`` is 0-5).
        wizard.facing = facing_toward(arena, wizard.position, foe.position)
        foe.facing = facing_toward(arena, foe.position, wizard.position)
        game = GameState(arena, [wizard, foe])
        casts = [entry for entry in self.menu_for(game, wizard) if entry["spell_key"]]
        self.assertTrue(casts, "the wizard is offered no cast")
        cast = casts[0]
        self.assertEqual(cast["plain"], "turn_menu.cast_at Blue Magic Fist")
        self.assertRegex(cast["cost"], r"^classic_menu\.cast_cost \d+$")


class AStoredMoveNoLongerOfferedIsAskedAgainTest(BaseTestCase):
    """A classic seat's choice stored before tarmar-engine #73 can name a move
    the menu no longer offers: a CRAWL that cannot get nearer, for a downed
    figure beside its foe. Resuming the battle drops that choice, asks the
    seat again from the menu as it now stands, and says why in the log, in
    the words a control change uses for the same case, rather than failing
    the turn."""

    def test_resuming_drops_the_stale_crawl_and_asks_again(self):
        game_master = self.create_dm()
        battle = create_battle_played_by_hand(
            game_master,
            name="Stale crawl",
            count=1,
            seed=3,
            rules_profile=CLASSIC_PROFILE,
            character_ids=(
                create_character(self.create_user("player"), name="Aldwin").pk,
            ),
        )
        seat = battle.combatants.get(is_saved_character=True)
        foe = battle.combatants.exclude(pk=seat.pk).get()
        # Only the seat waits on a person; the AI plays the foe.
        battle.combatants.filter(pk=foe.pk).update(control_mode=control.AUTOMATIC)
        # The #73 board: the seat down, beside its foe, and both facing.
        state = GameState.from_dict(battle.state_json)
        by_uid = {figure.uid: figure for figure in state.figures}
        downed, standing = by_uid[str(seat.pk)], by_uid[str(foe.pk)]
        foe_at = standing.position
        assert foe_at is not None
        # Any hex beside the foe: neighbors are on the board.
        seat_at = state.arena.neighbors(foe_at)[0]
        downed.position = seat_at
        downed.posture = Posture.PRONE
        downed.facing = facing_toward(state.arena, seat_at, foe_at)
        standing.facing = facing_toward(state.arena, foe_at, seat_at)
        battle.state_json = dump_state(state)
        battle.save(update_fields=["state_json"])
        # The crawl is a legal option there, but not one the menu offers.
        self.assertIn(ClassicOption.CRAWL, state.legal_options(downed))
        battle, _events = advance_turn(battle.pk)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.pending_input_json["combatant_id"], seat.pk)
        offered = [one["letter"] for one in battle.pending_input_json["candidates"]]
        self.assertNotIn(ClassicOption.CRAWL.value, offered)
        # The choice an earlier menu took: a crawl, with no hex picked.
        stale = {
            "letter": ClassicOption.CRAWL.value,
            "target_id": foe.pk,
            "spell_key": "",
            "destination": None,
        }
        Battle.objects.filter(pk=battle.pk).update(
            turn_inputs_json={str(seat.pk): stale}
        )
        turn = battle.turn_number

        battle, events = advance_turn(battle.pk)

        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.turn_number, turn)
        self.assertEqual(battle.pending_input_json["combatant_id"], seat.pk)
        self.assertEqual(battle.turn_inputs_json, {})
        said = words().services
        self.assertEqual(
            [event.message for event in events],
            [
                said.play_resumed
                + said.stale_choice_dropped.format(name=seat.display_name)
            ],
        )
        self.assertEqual(
            battle.events.order_by("-pk").first().payload, {"stale_choice": seat.pk}
        )

        # Asked again, the seat's choice from the menu as it stands plays.
        stand_up = next(
            one
            for one in battle.pending_input_json["candidates"]
            if one["letter"] == ClassicOption.STAND_UP.value
        )
        self.login_as(game_master)
        response = self.client.post(
            reverse("battle:act", args=[battle.pk]),
            json.dumps(
                pause_answered(battle.pending_input_json)
                | {
                    "letter": stand_up["letter"],
                    "target_id": stand_up.get("target_id"),
                    "spell_key": "",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Battle.objects.get(pk=battle.pk).turn_number, turn + 1)
