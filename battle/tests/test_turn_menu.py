"""A seated player's turn menu: every target (#775), and choices to weigh (#788).

#775: the engine's menu aims each attack where the AI would, so a player
beside two wolves was offered one "Strike Gray Wolf" and no way to strike the
other, and an archer could not shoot anyone but the nearest enemy.

#788: the menu led with the AI's scoring sheet ("score 0.178 — Strike Gray
Wolf: bare hands at 1 hex, d20 -3 vs TN 16 — P(hit) 0.100 ..."). Each option
now carries a plain line built from the same figures, what it costs, and
whether it is the AI's pick; the score stays on the payload.

The menu's words are configuration (``config/battle-rulings.toml``, #90), so
the tests that read a line run under :data:`~.rulings_words.FIXED_WORDS`, in
which each sentence is its own key followed by what filled it
(``"tarmar_menu.run Far 10"``): they prove which sentence was chosen and what
filled it, never the shipped wording.
"""

import re
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase
from tarmar_engine import actions, combat_math, movement, policy
from tarmar_engine.resolution import DIE_FACES
from tarmar_engine.spells import DODGE_DEX_CHECK_PENALTY

from battle import control, turn_menu
from battle.engine import hexes
from battle.engine.state import (
    BattleState,
    CombatantState,
    GroundWeapon,
    WeaponState,
)
from battle.models import Battle, BattleEvent
from battle.persistence import CLASSIC_PROFILE, TARMAR_PROFILE, dump_state
from battle.policy import Candidate, Forecast, choose_option
from battle.refusal_words import refusal_words
from battle.services import (
    _catalog_weapon,
    advance_turn,
    create_battle,
    record_player_action,
    set_combatant_control_mode,
)
from battle.wording import words
from common.signed_numbers import signed
from common.test_helpers import BaseTestCase

from .magic_fixtures import CASTING_FAILURE, INVENTED_RULES, seated_rules
from .rulings_words import with_fixed_words

#: The bonus every strike in hand-to-hand takes, as the menu prints it.
IN_CLOSE = signed(hexes.HTH_TO_HIT_BONUS)
#: A close strike made bare-handed, under the fixed words.
BARE_HANDED_CLOSE_STRIKE = (
    f"tarmar_menu.close_strike Foe {IN_CLOSE} turn_menu.bare_hands"
)


def d20_forecast(damage_expression: str, armour_stops: int, faces: int) -> Forecast:
    """The engine's forecast of a blow ``faces`` of the d20's faces land: the
    figures :func:`turn_menu._odds` reads, with the expected damage of a hit
    the engine's own (``combat_math.expected_landed_damage``), at the three
    decimals a forecast holds. The Target Number is the one a bare d20 hits
    on that many faces."""
    return Forecast(
        hit_chance=faces / DIE_FACES,
        damage_expression=damage_expression,
        armour_stops=armour_stops,
        expected_damage=round(
            combat_math.expected_landed_damage(
                damage_expression, armour_stops, faces / DIE_FACES
            ),
            3,
        ),
        target_number=DIE_FACES + 1 - faces,
        bonus=0,
        winning_faces=faces,
    )


def figure(combatant_id: int, name: str, position: tuple[int, int], **fields):
    """A plain figure with a real catalog weapon, at ``position``.

    It faces the origin, where each test puts the figure choosing, so an
    enemy beside it engages it (movement.md: engagement is an enemy's front).
    """
    defaults = {
        "strength": 13,
        "dexterity": 12,
        "weapon": _catalog_weapon("broadsword"),
        "weapon_skill_level": 2,
        "facing": hexes.direction_towards(position, (0, 0))
        if position != (0, 0)
        else 0,
    }
    defaults.update(fields)
    return CombatantState(
        combatant_id=combatant_id,
        name=name,
        q=position[0],
        r=position[1],
        **defaults,
    )


#: A foe whose armour stops every blow a hand-made forecast says it loses:
#: what :func:`turn_menu._odds` names as stopping it (issue #361).
ARMOURED_FOE = figure(2, "Foe", (1, 0), stops=18, armour_tier="Heavy")


def plain_line_board() -> tuple[BattleState, CombatantState, CombatantState]:
    """Aldwin beside Foe, a dagger and a longbow spare and a mace on the
    ground: the board each letter's plain line is read on."""
    actor = figure(
        1,
        "Aldwin",
        (0, 0),
        spare_weapons=[_catalog_weapon("dagger"), _catalog_weapon("longbow")],
    )
    foe = figure(2, "Foe", (1, 0))
    state = BattleState(
        arena_radius=4,
        combatants=[actor, foe],
        ground_weapons=[GroundWeapon(q=0, r=1, weapon=_catalog_weapon("mace"))],
    )
    return state, actor, foe


def boxed_in_board() -> tuple[BattleState, CombatantState]:
    """Aldwin ringed by his own side, three hexes from an archer (#57)."""
    aldwin = figure(1, "Aldwin", (0, 0), team="Red", move_run=10, move_sprint=14)
    shields = [
        figure(10 + index, f"Shield {index}", cell, team="Red")
        for index, cell in enumerate(hexes.neighbors((0, 0)))
    ]
    bowman = figure(2, "Bowman", (3, 0), team="Blue", weapon=_catalog_weapon("longbow"))
    return (
        BattleState(arena_radius=5, combatants=[aldwin, *shields, bowman]),
        aldwin,
    )


def open_board() -> tuple[BattleState, CombatantState]:
    """Aldwin in the open, four hexes from an archer (#57)."""
    aldwin = figure(1, "Aldwin", (0, 0), team="Red", move_run=10, move_sprint=14)
    bowman = figure(2, "Bowman", (4, 0), team="Blue", weapon=_catalog_weapon("longbow"))
    return BattleState(arena_radius=5, combatants=[aldwin, bowman]), aldwin


def walled_off_board(*, with_far: bool = True) -> tuple[BattleState, CombatantState]:
    """Aldwin, Near three hexes off ringed by Aldwin's side, and Far five
    hexes the other way in the open (#56)."""
    aldwin = figure(1, "Aldwin", (0, 0), team="Red")
    near = figure(2, "Near", (3, 0), team="Blue")
    wall = [
        figure(10 + index, f"Guard {index}", cell, team="Red")
        for index, cell in enumerate(hexes.neighbors((3, 0)))
    ]
    far = figure(3, "Far", (-5, 0), team="Blue")
    combatants = [aldwin, near, *wall, *([far] if with_far else [])]
    return BattleState(arena_radius=7, combatants=combatants), aldwin


class EveryTargetTest(BaseTestCase):
    """The engine's menu, with each attack also aimed at every legal target."""

    def menu(self, state: BattleState, actor: CombatantState):
        """The AI's own menu, and the engine's every-target menu a seated
        player is offered (tarmar-engine #21)."""
        advice = choose_option(state, actor)
        return advice, choose_option(state, actor, every_target=True).candidates

    def test_an_attack_is_offered_at_each_adjacent_enemy(self):
        fighter = figure(1, "Aldwin", (0, 0))
        gray = figure(2, "Gray Wolf", (1, 0), stops=3, armour_tier="Medium")
        dire = figure(3, "Dire Wolf", (0, 1))
        far = figure(4, "Far Wolf", (4, 0))
        state = BattleState(arena_radius=6, combatants=[fighter, gray, dire, far])
        advice, menu = self.menu(state, fighter)
        engine_strikes = [c for c in advice.candidates if c.letter == "j"]
        strikes = [c for c in menu if c.letter == "j"]
        # The engine offers one; the player gets both adjacent wolves, and
        # nobody who is out of reach.
        self.assertEqual(len(engine_strikes), 1)
        self.assertEqual({c.target_id for c in strikes}, {2, 3})
        # The engine's own candidate keeps its place, first: an equal one,
        # since the every-target menu is built apart from the AI's.
        self.assertEqual(strikes[0], engine_strikes[0])
        other = strikes[1]
        self.assertEqual(other.name, "ATTACK")
        self.assertTrue(
            other.rationale.startswith(
                f"Strike {state.by_id(int(other.target_id or 0)).name}: "
            )
        )
        self.assertIn("P(hit)", other.rationale)
        # Everything the engine offered is still there, in its order.
        self.assertEqual([c for c in menu if c in advice.candidates], advice.candidates)

    def test_a_missile_is_offered_at_every_enemy(self):
        archer = figure(1, "Dorra", (0, 0), weapon=_catalog_weapon("longbow"))
        near = figure(2, "Near", (0, 3))
        middle = figure(3, "Middle", (4, 0))
        far = figure(4, "Far", (-5, 0))
        state = BattleState(arena_radius=6, combatants=[archer, near, middle, far])
        advice, menu = self.menu(state, archer)
        shots = [c for c in menu if c.letter == "f"]
        self.assertEqual({c.target_id for c in shots}, {2, 3, 4})
        engine_shot = next(c for c in advice.candidates if c.letter == "f")
        self.assertEqual(engine_shot.target_id, 2)  # the AI aims at the nearest
        far_shot = next(c for c in shots if c.target_id == 4)
        self.assertTrue(far_shot.rationale.startswith("Shoot Far: "))
        self.assertIn("(range", far_shot.rationale)

    def test_a_charge_reaches_only_as_far_as_the_jog_and_a_hex(self):
        fighter = figure(1, "Aldwin", (0, 0), move_jog=3)
        near = figure(2, "Near", (3, 0))
        just = figure(3, "Just", (0, 4))
        beyond = figure(4, "Beyond", (-5, 0))
        state = BattleState(arena_radius=6, combatants=[fighter, near, just, beyond])
        _advice, menu = self.menu(state, fighter)
        charges = [c for c in menu if c.letter == "b"]
        self.assertEqual({c.target_id for c in charges}, {2, 3})
        yielded = [c for c in menu if c.letter == "b_yield"]
        self.assertEqual({c.target_id for c in yielded}, {2, 3})
        self.assertTrue(
            all(
                c.rationale.startswith(
                    "As CHARGE ATTACK, moving in Final Movement instead: "
                )
                for c in yielded
            )
        )

    def test_a_throw_of_the_only_hand_weapon_is_the_players_alone_at_any_target(self):
        thrower = figure(1, "Harar", (0, 0), weapon=_catalog_weapon("dagger"))
        near = figure(2, "Near", (0, 3))
        far = figure(3, "Far", (4, 0))
        state = BattleState(arena_radius=6, combatants=[thrower, near, far])
        _advice, menu = self.menu(state, thrower)
        throws = [c for c in menu if c.letter == "f"]
        self.assertEqual({c.target_id for c in throws}, {2, 3})
        for throw in throws:
            # The engine's rule for its own target, kept for every other.
            self.assertEqual(throw.score, 0.0)
            self.assertIn("so the AI keeps it", throw.rationale)

    def test_one_last_shot_is_offered_at_each_adjacent_enemy(self):
        archer = figure(1, "Dorra", (0, 0), weapon=_catalog_weapon("longbow"))
        left = figure(2, "Left", (1, 0))
        right = figure(3, "Right", (-1, 0))
        state = BattleState(arena_radius=4, combatants=[archer, left, right])
        _advice, menu = self.menu(state, archer)
        shots = [c for c in menu if c.letter == "l"]
        self.assertEqual({c.target_id for c in shots}, {2, 3})
        self.assertTrue(all(c.rationale.startswith("One last shot at ") for c in shots))

    def test_a_close_strike_is_offered_at_each_enemy_an_entry_admits(self):
        brawler = figure(
            1, "Harar", (0, 0), weapon=_catalog_weapon("dagger"), movement_modifier=2
        )
        left = figure(2, "Left", (1, 0), movement_modifier=0)
        right = figure(3, "Right", (-1, 0), movement_modifier=0)
        state = BattleState(arena_radius=4, combatants=[brawler, left, right])
        _advice, menu = self.menu(state, brawler)
        for letter in ("t", "o"):
            with self.subTest(letter=letter):
                offered = [c for c in menu if c.letter == letter]
                self.assertEqual({c.target_id for c in offered}, {2, 3})

    def test_a_figure_in_a_grapple_keeps_the_grapples_menu(self):
        held = figure(1, "Held", (0, 0), grappled_by=2)
        captor = figure(2, "Captor", (1, 0), grappling=1)
        bystander = figure(3, "Bystander", (0, 1))
        state = BattleState(arena_radius=4, combatants=[held, captor, bystander])
        advice, menu = self.menu(state, held)
        self.assertEqual(menu, advice.candidates)

    @with_fixed_words
    def test_each_target_s_row_reads_its_own_forecast(self):
        """An extra row carries the engine's forecast for its own target, so
        its plain line names that target's armour, not the AI target's."""
        fighter = figure(1, "Aldwin", (0, 0))
        gray = figure(2, "Gray Wolf", (1, 0), stops=3, armour_tier="Medium")
        dire = figure(3, "Dire Wolf", (0, 1))
        state = BattleState(arena_radius=4, combatants=[fighter, gray, dire])
        strikes = {
            entry.target_id: entry
            for entry in turn_menu.player_menu(TARMAR_PROFILE, state, fighter)
            if entry.letter == "j"
        }
        self.assertEqual(set(strikes), {2, 3})
        for target_id, stops in ((2, 3), (3, 0)):
            with self.subTest(target_id=target_id):
                strike = strikes[target_id]
                assert strike.forecast is not None
                self.assertEqual(strike.forecast.armour_stops, stops)
                # Under the fixed words: the armoured odds name the stops
                # last, the unarmoured odds none.
                odds, armour = (
                    ("tarmar_menu.odds_armoured", f" turn_menu.armour_stops {stops}")
                    if stops
                    else ("tarmar_menu.odds", "")
                )
                self.assertIn(f"{odds} ", strike.plain)
                # The broadsword's 2d6 with STR 13's +1 folded in (#293).
                self.assertEqual(strike.forecast.damage_expression, "2d6+1")
                self.assertTrue(
                    strike.plain.endswith(
                        f" 2d6+1 {strike.forecast.winning_faces} 20{armour}"
                    ),
                    strike.plain,
                )

    def test_a_cast_is_offered_at_every_enemy_nearest_first(self):
        wizard = figure(
            1,
            "Morwen",
            (0, 0),
            spells=["fire_missile"],
            mana=8,
            max_mana=8,
            intelligence=14,
        )
        near = figure(2, "Near", (2, 0))
        far = figure(3, "Far", (-4, 0))
        state = BattleState(arena_radius=6, combatants=[wizard, near, far])
        advice, menu = self.menu(state, wizard)
        casts = [
            c
            for c in menu
            if c.spell_key == "fire_missile" and not c.push_mana and not c.borrow
        ]
        self.assertEqual([c.target_id for c in casts], [2, 3])
        self.assertTrue(all(c.forecast is not None for c in casts))
        # The AI's own cast stays aimed at the nearest.
        self.assertEqual(
            [c.target_id for c in advice.candidates if c.spell_key == "fire_missile"],
            [2],
        )

    def test_teammates_are_never_offered(self):
        fighter = figure(1, "Aldwin", (0, 0), team="Red")
        friend = figure(2, "Friend", (1, 0), team="Red")
        foe = figure(3, "Foe", (0, 1), team="Blue")
        state = BattleState(arena_radius=4, combatants=[fighter, friend, foe])
        _advice, menu = self.menu(state, fighter)
        self.assertEqual({c.target_id for c in menu if c.letter == "j"}, {3})


@with_fixed_words
class MenuEntryTest(BaseTestCase):
    """What each option says to the player who reads it (#788)."""

    def entries(self, state: BattleState, actor: CombatantState) -> list[dict]:
        menu = turn_menu.player_menu(TARMAR_PROFILE, state, actor)
        return [candidate.to_payload() for candidate in menu]

    def test_an_attack_reads_as_who_it_hits_and_the_odds(self):
        fighter = figure(1, "Aldwin", (0, 0))
        wolf = figure(2, "Gray Wolf", (1, 0), stops=1, armour_tier="Light")
        state = BattleState(arena_radius=4, combatants=[fighter, wolf])
        strike = next(
            entry for entry in self.entries(state, fighter) if entry["letter"] == "j"
        )
        self.assertEqual(strike["target_name"], "Gray Wolf")
        self.assertRegex(
            strike["plain"],
            r"^turn_menu\.with_odds turn_menu\.attack Gray Wolf turn_menu\.the_weapon "
            r"Broadsword tarmar_menu\.odds_armoured "
            # The broadsword's 2d6 with STR 13's +1 folded in (#293).
            r"(turn_menu\.about \d+|turn_menu\.under_one) 2d6\+1 \d+ 20 "
            r"turn_menu\.armour_stops 1$",
        )
        self.assertEqual(strike["cost"], "")
        # The score and its working are still there for the page to show.
        self.assertIn("score", strike)
        self.assertIn("P(hit)", strike["rationale"])

    def test_the_plain_odds_match_the_engine_working(self):
        fighter = figure(1, "Aldwin", (0, 0))
        wolf = figure(2, "Gray Wolf", (1, 0))
        state = BattleState(arena_radius=4, combatants=[fighter, wolf])
        strike = next(
            entry for entry in self.entries(state, fighter) if entry["letter"] == "j"
        )
        faces = int(strike["rationale"].split(" of 20 faces")[0].rsplit("(", 1)[1])
        self.assertTrue(
            strike["plain"].endswith(f" {faces} {turn_menu.DIE_FACES}"), strike["plain"]
        )

    def test_movement_says_what_it_costs(self):
        runner = figure(1, "Aldwin", (0, 0), move_run=10, move_sprint=14)
        far = figure(2, "Far", (5, 0))
        state = BattleState(arena_radius=6, combatants=[runner, far])
        entries = {entry["letter"]: entry for entry in self.entries(state, runner)}
        self.assertEqual(entries["a"]["plain"], "tarmar_menu.run Far 10")
        self.assertEqual(entries["a"]["cost"], "tarmar_menu.fatigue 1")
        self.assertEqual(entries["sprint"]["plain"], "tarmar_menu.sprint Far 14")
        self.assertEqual(entries["sprint"]["cost"], "tarmar_menu.fatigue 6")
        self.assertEqual(
            entries["a_yield"]["plain"], "tarmar_menu.yielded tarmar_menu.run Far 10"
        )
        self.assertEqual(entries["c"]["cost"], "")

    def test_a_cast_costs_its_mana(self):
        wizard = figure(
            1,
            "Morwen",
            (0, 0),
            spells=["fire_missile"],
            spell_skill_levels={"fire_missile": 1},
            mana=8,
            max_mana=8,
            intelligence=14,
        )
        foe = figure(2, "Foe", (3, 0))
        state = BattleState(arena_radius=6, combatants=[wizard, foe])
        # #816: a spell's mana is paid on a success, or on a failing total the
        # canon's casting_failure block names (tarmar-engine #46). On the
        # invented rules, whose Channel (twice the recorded level) lets the
        # cast through under either canon: the menu is built on the seated
        # rules, as the turn is.
        for casting_failure, paid_when in (
            (
                CASTING_FAILURE,
                "tarmar_menu.paid_on_success_or_total 12 common.or_word 13",
            ),
            (None, "tarmar_menu.paid_on_success"),
        ):
            loaded = replace(INVENTED_RULES, casting_failure=casting_failure)
            with self.subTest(paid_when=paid_when), seated_rules(loaded):
                cast = next(
                    entry for entry in self.entries(state, wizard) if entry["spell_key"]
                )
                self.assertEqual(cast["plain"], "turn_menu.cast_at Foe Fire Missile")
                self.assertRegex(
                    cast["cost"], rf"^tarmar_menu\.cast_cost \d+ {paid_when}$"
                )

    def test_a_cast_in_hand_to_hand_drops_the_weapon_in_hand(self):
        """The HTH table's CAST SPELL is "Hands free (a weapon in hand drops,
        free) or no-gesture spell" (Spencer's ruling of 2026-12-08,
        tarmar-engine #116): in close with a weapon in hand, a cast says the
        weapon is dropped first; a spell known at no-gesture mastery keeps
        it, and out of close (``test_a_cast_costs_its_mana``) nothing is
        dropped."""
        wizard = figure(
            1,
            "Morwen",
            (0, 0),
            spells=["fire_missile"],
            spell_skill_levels={"fire_missile": 1},
            mana=8,
            max_mana=8,
            intelligence=14,
        )
        foe = figure(2, "Foe", (1, 0))
        wizard.hth_with = [foe.combatant_id]
        foe.hth_with = [wizard.combatant_id]
        state = BattleState(arena_radius=6, combatants=[wizard, foe])
        with seated_rules(replace(INVENTED_RULES, casting_failure=None)):
            cast = next(
                entry for entry in self.entries(state, wizard) if entry["spell_key"]
            )
            self.assertRegex(
                cast["cost"],
                r"^tarmar_menu\.cost_and_dropped tarmar_menu\.cast_cost \d+ "
                r"tarmar_menu\.paid_on_success turn_menu\.dropped Broadsword$",
            )
            wizard.spell_mastery = {"fire_missile": policy.HTH_NO_GESTURE_MASTERY}
            cast = next(
                entry for entry in self.entries(state, wizard) if entry["spell_key"]
            )
            self.assertRegex(
                cast["cost"],
                r"^tarmar_menu\.cast_cost \d+ tarmar_menu\.paid_on_success$",
            )

    def test_throwing_the_only_hand_weapon_says_so(self):
        thrower = figure(1, "Harar", (0, 0), weapon=_catalog_weapon("dagger"))
        foe = figure(2, "Foe", (3, 0))
        state = BattleState(arena_radius=6, combatants=[thrower, foe])
        throw = next(
            entry for entry in self.entries(state, thrower) if entry["letter"] == "f"
        )
        self.assertEqual(throw["cost"], "tarmar_menu.leaves_hand Dagger")

    def test_exactly_one_option_is_the_ai_pick_and_it_is_the_engine_choice(self):
        archer = figure(1, "Dorra", (0, 0), weapon=_catalog_weapon("longbow"))
        near = figure(2, "Near", (0, 3), stops=6, armour_tier="Heavy")
        far = figure(3, "Far", (5, 0))
        state = BattleState(arena_radius=6, combatants=[archer, near, far])
        advice = choose_option(state, archer)
        entries = self.entries(state, archer)
        picked = [entry for entry in entries if entry["ai_choice"]]
        self.assertEqual(len(picked), 1)
        self.assertEqual(
            (picked[0]["letter"], picked[0]["target_id"]),
            (advice.chosen.letter, advice.chosen.target_id),
        )

    def test_a_classic_menu_is_the_engines_described_with_the_pick_marked(self):
        # Rewritten for #890: this handed a Tarmar state under the classic
        # profile's name and asserted no plain line, pinning the design in
        # which a classic menu was passed through undescribed. It now reads a
        # real classic GameState, as the pause does.
        from tarmar_engine.classic import policy as classic_policy

        from battle.tests.test_persistence import classic_game

        game = classic_game()
        fighter, _foe = game.figures
        advice = classic_policy.choose_option(game, fighter)
        menu = turn_menu.player_menu(CLASSIC_PROFILE, game, fighter)
        self.assertEqual(
            [(c.letter, c.target_id, c.score) for c in menu],
            [(c.letter, c.target_id, c.score) for c in advice.candidates],
        )
        entries = [candidate.to_payload() for candidate in menu]
        self.assertTrue(all(entry["plain"] for entry in entries))
        self.assertEqual(sum(entry["ai_choice"] for entry in entries), 1)
        # The engine's own payload is unchanged but for what is added.
        engine_payload = advice.candidates[0].to_payload()
        self.assertEqual(
            {key: entries[0][key] for key in engine_payload}, engine_payload
        )


class PlayerAimsThroughTheBattleTest(BaseTestCase):
    """The widened menu, end to end through a paused battle (#775).

    A manual swordsman stands between two enemies. The pause offers a strike
    at each; the player strikes the one the AI would not, the replay accepts
    it, and the engine swings at that one.
    """

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.battle = create_battle(
            self.dm,
            name="Two foes",
            count=3,
            seed=4242,
            archetypes=("unarmoured duelist",),
        )
        state = BattleState.from_dict(self.battle.state_json)
        chooser, left, right = state.combatants
        chooser.position = (0, 0)
        left.position = (1, 0)
        right.position = (-1, 0)
        # The two foes cannot walk away before the swing lands.
        for foe in (left, right):
            foe.move_walk = foe.move_jog = foe.move_run = foe.move_sprint = 0
        self.chooser, self.left, self.right = chooser, left, right
        self.battle.state_json = dump_state(state)
        self.battle.save(update_fields=["state_json"])
        set_combatant_control_mode(self.battle.pk, chooser.combatant_id, control.MANUAL)

    def pause(self) -> Battle:
        battle, _events = advance_turn(self.battle.pk)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(
            battle.pending_input_json["combatant_id"], self.chooser.combatant_id
        )
        return battle

    def test_the_pause_offers_a_strike_at_each_foe_and_marks_the_ai_pick(self):
        battle = self.pause()
        candidates = battle.pending_input_json["candidates"]
        strikes = [entry for entry in candidates if entry["letter"] == "j"]
        self.assertEqual(
            {entry["target_id"] for entry in strikes},
            {self.left.combatant_id, self.right.combatant_id},
        )
        self.assertEqual(sum(entry["ai_choice"] for entry in candidates), 1)
        self.assertTrue(all(entry["plain"] for entry in candidates))
        self.assertEqual(
            {entry["target_name"] for entry in strikes},
            {self.left.name, self.right.name},
        )

    def test_the_player_strikes_the_foe_the_ai_would_not(self):
        battle = self.pause()
        candidates = battle.pending_input_json["candidates"]
        ai_strike = next(
            (
                entry
                for entry in candidates
                if entry["letter"] == "j" and entry["ai_choice"]
            ),
            None,
        )
        engine_strike = ai_strike or next(
            entry for entry in candidates if entry["letter"] == "j"
        )
        other = next(
            entry
            for entry in candidates
            if entry["letter"] == "j"
            and entry["target_id"] != engine_strike["target_id"]
        )
        battle, _events = record_player_action(
            battle.pk,
            self.dm,
            combatant_id=self.chooser.combatant_id,
            turn=battle.pending_input_json["turn"],
            letter="j",
            target_id=other["target_id"],
        )
        self.assertNotEqual(battle.status, Battle.STATUS_AWAITING)
        decision = BattleEvent.objects.get(
            battle=battle, event_type="decision", actor=self.chooser.name
        )
        self.assertEqual(decision.payload["chosen"]["target_id"], other["target_id"])
        self.assertIn(f"Strike {other['target_name']}", decision.message)
        # The engine swings at the chosen foe.
        swing = BattleEvent.objects.get(
            battle=battle, event_type="action", actor=self.chooser.name
        )
        self.assertEqual(swing.payload["target"], other["target_id"])
        self.assertIn(other["target_name"], swing.message)

    def test_a_target_off_the_menu_is_refused(self):
        battle = self.pause()
        with self.assertRaisesMessage(
            ValueError, refusal_words().services.option_not_on_menu
        ):
            record_player_action(
                battle.pk,
                self.dm,
                combatant_id=self.chooser.combatant_id,
                turn=battle.pending_input_json["turn"],
                letter="j",
                target_id=self.chooser.combatant_id,
            )


class AiStandInTakesTheAiPickTest(BaseTestCase):
    """Handing the choice to the AI takes the AI's pick, not the best score.

    With every target on the menu, an archer's shot at a far, unarmoured foe
    can outscore the AI's own shot at the nearest (heavily armoured) one.
    "Have the AI choose" used to take the highest score on the stored menu.
    """

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.battle = create_battle(
            self.dm, name="Stand in", count=3, seed=4242, archetypes=("archer",)
        )
        state = BattleState.from_dict(self.battle.state_json)
        archer, near, far = state.combatants
        # The seed rolls the archer STR 3, which since #293 takes -3 off every
        # arrow (1d6-4) and leaves the far shot scoring under the AI's own
        # pick, so the situation below no longer arose. STR 10 adds nothing,
        # and the shot reads the small bow's own 1d6-1.
        archer.strength = 10
        archer.position = (0, 0)
        near.position = (0, 3)
        far.position = (5, 0)
        near.stops, near.armour_tier = 8, "Heavy"
        far.stops, far.armour_tier = 0, "None"
        for foe in (near, far):
            foe.move_walk = foe.move_jog = foe.move_run = foe.move_sprint = 0
        self.archer, self.near, self.far = archer, near, far
        self.battle.state_json = dump_state(state)
        self.battle.save(update_fields=["state_json"])
        set_combatant_control_mode(self.battle.pk, archer.combatant_id, control.MANUAL)

    def test_the_marked_pick_is_recorded(self):
        battle, _events = advance_turn(self.battle.pk)
        self.assertEqual(
            battle.pending_input_json["combatant_id"], self.archer.combatant_id
        )
        candidates = battle.pending_input_json["candidates"]
        marked = next(entry for entry in candidates if entry["ai_choice"])
        best = max(candidates, key=lambda entry: entry["score"])
        # The situation this pins: a shot the AI did not choose scores higher.
        self.assertNotEqual(
            (best["letter"], best["target_id"]), (marked["letter"], marked["target_id"])
        )
        battle, _events = record_player_action(
            battle.pk,
            self.dm,
            combatant_id=self.archer.combatant_id,
            turn=battle.pending_input_json["turn"],
            letter="",
            as_ai=True,
        )
        decision = BattleEvent.objects.get(
            battle=battle, event_type="decision", actor=self.archer.name
        )
        self.assertEqual(
            (
                decision.payload["chosen"]["letter"],
                decision.payload["chosen"]["target_id"],
            ),
            (marked["letter"], marked["target_id"]),
        )


@with_fixed_words
class PlainLineTest(BaseTestCase):
    """Every option's plain line and cost, letter by letter (#788)."""

    def setUp(self):
        super().setUp()
        self.state, self.actor, self.foe = plain_line_board()

    def line(self, letter: str, *, target: bool = True) -> tuple[str, str]:
        described = turn_menu.describe(
            self.state,
            self.actor,
            Candidate(letter, letter.upper(), 0.0, "", target_id=2 if target else None),
            ai_choice=False,
        )
        return described.plain, described.cost

    def described_step(self) -> turn_menu.DescribedCandidate:
        """STEP INSIDE at the foe, as the panel draws it, whether or not the
        engine would offer it on this board."""
        return turn_menu.describe(
            self.state,
            self.actor,
            Candidate("y", "STEP INSIDE", 0.0, "", target_id=2),
            ai_choice=False,
        )

    def test_each_option_reads_as_what_it_does_and_costs(self):
        # Foe is already beside Aldwin, so no jog gets nearer (#57).
        dodge_standing = (
            "tarmar_menu.dodge_standing tarmar_menu.dodge tarmar_menu.dodge_guards "
            "turn_menu.standing turn_menu.no_nearer Foe tarmar_menu.clear_gait jog"
        )
        expected = {
            "c": (dodge_standing, ""),
            # A DROP may jog first to a picked hex (#866).
            "d": ("tarmar_menu.drop jog 7", ""),
            "e": ("turn_menu.ready Longbow", ""),
            "g": ("turn_menu.stand_up", ""),
            "p": ("turn_menu.stand_up", ""),
            "k": ("tarmar_menu.defend +4 tarmar_menu.defend_guards", ""),
            "m": ("turn_menu.change_to Dagger", "turn_menu.dropped Broadsword"),
            "n": ("tarmar_menu.step_away", ""),
            # Hand-to-hand takes free hands or a dagger, so the Broadsword in
            # hand is dropped to grapple (tarmar-engine #116).
            "o": ("tarmar_menu.grapple Foe", "turn_menu.dropped Broadsword"),
            "q": ("turn_menu.pick_up Mace", "turn_menu.dropped Broadsword"),
            "u": ("tarmar_menu.draw_dagger", ""),
            # SHEATHE WEAPON, w engaged and x in hand-to-hand, keeps the
            # weapon and frees the hands (tarmar-engine #116).
            "w": ("tarmar_menu.sheathe turn_menu.the_weapon Broadsword", ""),
            "x": ("tarmar_menu.sheathe turn_menu.the_weapon Broadsword", ""),
            # CHARGE ATTACK into hand-to-hand strikes with bare hands or a
            # short weapon, the Broadsword dropped first (tarmar-engine #116).
            "charge_hth": (
                f"tarmar_menu.charge_close Foe {IN_CLOSE} jog 7 turn_menu.bare_hands",
                "turn_menu.dropped Broadsword",
            ),
            # Outside a grapple, v is the HTH DISENGAGE (tarmar-engine #19).
            "v": ("tarmar_menu.break_away_steps tarmar_menu.break_away", ""),
            "hold_still": ("tarmar_menu.hold_still Foe", ""),
            "squeeze": ("tarmar_menu.squeeze Foe", ""),
            "maintain": ("tarmar_menu.maintain Foe", ""),
            "release": ("tarmar_menu.release Foe", ""),
            "c_yield": (f"tarmar_menu.yielded_blocked {dodge_standing}", ""),
        }
        for letter, wanted in expected.items():
            with self.subTest(letter=letter):
                self.assertEqual(self.line(letter), wanted)

    def test_a_defend_counts_weapon_parry_and_names_both_parts(self):
        """The number and its parts are the engine's, +1 a level to
        its most, and nothing with no melee weapon to parry with (#372)."""
        guards = "tarmar_menu.defend_guards"
        for level, weapon, wanted in (
            (2, "broadsword", (6, "+4 Defend, +2 Weapon Parry")),
            (9, "broadsword", (7, "+4 Defend, +3 Weapon Parry")),
            (2, "longbow", (4, "")),
        ):
            with self.subTest(level=level, weapon=weapon):
                self.actor.weapon_parry_level = level
                self.actor.weapon = _catalog_weapon(weapon)
                bonus, parts = wanted
                line = f"tarmar_menu.defend +{bonus} {guards}"
                if parts:
                    line = f"tarmar_menu.defend_parts {line} {parts}"
                self.assertEqual(self.line("k"), (line, ""))
                self.assertEqual(combat_math.defend_bonus(self.actor), bonus)

    def block_the_step_away(self) -> list[CombatantState]:
        """Stand Aldwin's own side in every hex the engine would step him
        to, away from Foe, found through the engine's own
        ``movement.step_away_hex``: straight back, then either flank."""
        blockers: list[CombatantState] = []
        while (
            cell := movement.step_away_hex(self.state, self.actor, self.foe)
        ) is not None:
            blocker = figure(10 + len(blockers), f"Shield {len(blockers)}", cell)
            blocker.team = self.actor.team = "Red"
            self.state.combatants.append(blocker)
            blockers.append(blocker)
        return blockers

    def test_a_step_away_with_its_three_hexes_blocked_stays_put(self):
        """The engine steps n and v straight back or to either flank only,
        and logs "nowhere to step to" when all three are blocked (#57)."""
        self.assertEqual(len(self.block_the_step_away()), 3)
        stuck = "tarmar_menu.no_step_away Foe"
        # Another hex beside Aldwin is still clear for a player to pick.
        self.assertTrue(movement.legal_destinations(self.state, self.actor, "n"))
        self.assertEqual(
            self.line("n"),
            (f"tarmar_menu.step_away_stuck tarmar_menu.step_away {stuck}", ""),
        )
        self.actor.hth_with = [self.foe.combatant_id]
        self.foe.hth_with = [self.actor.combatant_id]
        self.assertTrue(movement.legal_destinations(self.state, self.actor, "v"))
        self.assertEqual(
            self.line("v"),
            (f"tarmar_menu.break_away_stuck tarmar_menu.break_away {stuck}", ""),
        )

    def test_a_step_away_with_a_clear_hex_steps(self):
        self.actor.hth_with = [self.foe.combatant_id]
        self.foe.hth_with = [self.actor.combatant_id]
        self.assertEqual(
            self.line("v"), ("tarmar_menu.break_away_steps tarmar_menu.break_away", "")
        )

    def test_a_dodge_with_no_missile_threat_names_nobody(self):
        self.assertEqual(
            self.line("c", target=False),
            ("tarmar_menu.dodge tarmar_menu.dodge_guards", ""),
        )

    def test_an_option_the_menu_does_not_know_is_named_as_the_engine_names_it(self):
        self.assertEqual(self.line("zz", target=False), ("Zz", ""))

    def test_an_attack_with_no_forecast_in_its_working_names_no_odds(self):
        self.assertEqual(
            self.line("j"), ("turn_menu.attack Foe turn_menu.the_weapon Broadsword", "")
        )

    def test_a_held_figure_struggles_free(self):
        self.actor.grappled_by = 2
        self.assertEqual(self.line("v"), ("tarmar_menu.struggle_free Foe", ""))

    def test_a_sword_in_hand_strikes_in_close_with_bare_hands(self):
        """The HTH table's t is "Bare hands or dagger" (tarmar-engine #19),
        and a sword in hand is dropped first, free (Spencer's ruling of
        2026-12-08, tarmar-engine #116); a dagger is kept and strikes."""
        self.assertEqual(
            self.line("t"), (BARE_HANDED_CLOSE_STRIKE, "turn_menu.dropped Broadsword")
        )
        self.actor.weapon = _catalog_weapon("dagger")
        self.assertEqual(
            self.line("t"),
            (
                f"tarmar_menu.close_strike Foe {IN_CLOSE} turn_menu.the_weapon Dagger",
                "",
            ),
        )

    def test_a_weapon_kept_in_close_swings_at_range_zero(self):
        """A figure in hand-to-hand that keeps a medium weapon
        swings it at range zero, the engine's penalty to hit (Spencer's
        rulings of 2026-12-08, tarmar-engine #116); out of hand-to-hand, or
        with a dagger, the attack reads as any other."""
        attack = "turn_menu.attack Foe turn_menu.the_weapon"
        self.assertEqual(self.line("j"), (f"{attack} Broadsword", ""))
        self.actor.hth_with = [self.foe.combatant_id]
        self.foe.hth_with = [self.actor.combatant_id]
        self.assertEqual(
            self.line("j"),
            (
                f"tarmar_menu.range_zero {attack} Broadsword "
                f"{signed(hexes.RANGE_ZERO_TO_HIT)}",
                "",
            ),
        )
        self.actor.weapon = _catalog_weapon("dagger")
        self.assertEqual(self.line("j"), (f"{attack} Dagger", ""))

    def test_a_short_weapon_closes_without_being_dropped(self):
        """A short weapon serves in hand-to-hand, so nothing is dropped to
        grapple, strike in close or charge into it, and it is what strikes
        (tarmar-engine #116): a dagger, and any other the catalog calls
        short, which would read as bare hands by the dagger's own mark (#369)."""
        knuckles = WeaponState(
            item_id="cestus", name="Cestus", damage="1d6", length="short"
        )
        for weapon in (_catalog_weapon("dagger"), knuckles):
            self.actor.weapon = weapon
            for letter in ("o", "t", actions.CHARGE_HTH_OPTION):
                with self.subTest(weapon=weapon.name, letter=letter):
                    plain, cost = self.line(letter)
                    self.assertEqual(cost, "")
                    if letter != "o":
                        self.assertIn(f"turn_menu.the_weapon {weapon.name}", plain)

    def step_inside(self) -> None:
        """Put Aldwin and Foe in hand-to-hand."""
        self.actor.hth_with = [self.foe.combatant_id]
        self.foe.hth_with = [self.actor.combatant_id]

    def test_a_long_weapon_says_what_is_lost_if_an_enemy_gets_inside(self):
        """Its attack, and what it adds to a Defend; a medium weapon swings
        and parries there, so it says nothing (#369)."""
        self.actor.weapon_parry_level = 2
        lost = "tarmar_menu.lost_if_closed Great Sword"
        self.actor.weapon = _catalog_weapon("great_sword")
        self.assertEqual(self.line("j")[1], lost)
        self.assertEqual(self.line("b")[1], lost)
        self.assertTrue(
            self.line("k")[0].startswith("tarmar_menu.defend_no_parry_inside ")
        )
        # With no skill to lose, a Defend reads the same with any weapon.
        self.actor.weapon_parry_level = 0
        self.assertTrue(self.line("k")[0].startswith("tarmar_menu.defend +4 "))
        self.actor.weapon_parry_level = 2
        self.actor.weapon = _catalog_weapon("broadsword")
        self.assertEqual((self.line("j")[1], self.line("b")[1]), ("", ""))
        self.assertTrue(self.line("k")[0].startswith("tarmar_menu.defend_parts "))

    def test_a_step_inside_says_what_each_weapon_does_there(self):
        """The engine offers it only from a longer weapon, and the line names
        that weapon and what both do in hand-to-hand, by their lengths (#369)."""
        strikes = f"tarmar_menu.yours_strikes {IN_CLOSE}"
        penalty = signed(hexes.RANGE_ZERO_TO_HIT)
        for own, theirs, wanted in (
            ("dagger", "great_sword", f"tarmar_menu.theirs_too_long {strikes}"),
            ("", "great_sword", f"tarmar_menu.theirs_too_long {strikes}"),
            ("dagger", "broadsword", f"tarmar_menu.theirs_swings {penalty} {strikes}"),
            (
                "broadsword",
                "great_sword",
                "tarmar_menu.theirs_too_long "
                f"tarmar_menu.yours_swings {penalty} Broadsword",
            ),
            ("broadsword", "broadsword", None),
            ("great_sword", "dagger", None),
        ):
            with self.subTest(own=own, theirs=theirs):
                self.actor.weapon = _catalog_weapon(own) if own else WeaponState()
                self.foe.weapon = _catalog_weapon(theirs)
                menu = turn_menu.player_menu(TARMAR_PROFILE, self.state, self.actor)
                steps = [entry for entry in menu if entry.letter == "y"]
                if wanted is None:
                    self.assertEqual(steps, [])
                    continue
                (step,) = steps
                self.assertEqual(
                    step.plain,
                    f"tarmar_menu.step_inside Foe {wanted.split(' tarmar_menu.yours')[0]}"
                    f" {self.foe.weapon.name} tarmar_menu.yours"
                    f"{wanted.split(' tarmar_menu.yours')[1]}",
                )
                self.assertEqual(step.cost, "tarmar_menu.free_attack Foe")

    def test_a_step_inside_says_when_there_is_no_free_attack(self):
        """The engine's own reason, as the board stands (#369)."""
        self.actor.weapon = _catalog_weapon("dagger")
        self.foe.prone = True
        reason = movement.why_no_free_strike(self.state, self.foe, self.actor)
        self.assertTrue(reason)
        self.assertEqual(self.line("y")[1], f"tarmar_menu.no_free_attack Foe {reason}")

    def test_every_options_hexes_are_asked_for_with_its_target(self):
        """Whatever the option: the engine decides which must end beside the
        target (#369), so one it adds later needs no change here."""
        self.actor.weapon = _catalog_weapon("dagger")
        asked = []
        real = movement.legal_destinations

        def noted(state, combatant, key, target_id=None):
            asked.append((key, target_id))
            return real(state, combatant, key, target_id)

        with patch.object(movement, "legal_destinations", noted):
            menu = turn_menu.player_menu(TARMAR_PROFILE, self.state, self.actor)
        self.assertGreater(len({entry.target_id for entry in menu}), 1)
        for entry in menu:
            with self.subTest(letter=entry.letter):
                self.assertIn((entry.letter, entry.target_id), asked)

    def test_a_step_inside_offers_only_hexes_beside_the_enemy(self):
        """One facing away engages nobody, so no engagement kept the figure
        beside it (#369)."""
        self.actor.weapon = _catalog_weapon("dagger")
        self.foe.facing = (self.foe.facing + 3) % 6
        step = self.described_step()
        self.assertTrue(step.destinations)
        for cell in step.destinations:
            self.assertEqual(hexes.distance(cell, self.foe.position), 1)

    def test_a_step_inside_names_the_hexes_that_change_the_free_attack(self):
        """The line is true for whichever hex is picked: each is checked with
        the figure standing in it (#369)."""
        self.actor.weapon = _catalog_weapon("dagger")
        seen = set()
        for facing in range(6):
            self.foe.facing = facing
            step = self.described_step()
            met_here = (
                movement.why_no_free_strike(self.state, self.foe, self.actor) is None
            )
            named = []
            for cell in step.destinations:
                home, self.actor.position = self.actor.position, cell
                met_there = (
                    movement.why_no_free_strike(self.state, self.foe, self.actor)
                    is None
                )
                self.actor.position = home
                bearing = hexes.bearing(self.actor.position, cell).text
                if met_there != met_here:
                    named.append(bearing)
            with self.subTest(facing=facing, met_here=met_here, named=named):
                if met_here:
                    self.assertEqual(named, [])
                self.assertEqual(
                    "tarmar_menu.free_attack_met" in step.cost, bool(named)
                )
                for bearing in named:
                    self.assertIn(bearing, step.cost)
                seen.add((met_here, bool(named)))
        self.assertEqual(seen, {(True, False), (False, True), (False, False)})

    def test_a_long_weapon_in_hand_to_hand_is_too_long_to_strike_with(self):
        """The engine offers no swing of it there, and the strike that drops
        it says why (#369). At weapon's length it is dropped to close, with
        nothing said of here."""
        self.actor.weapon = _catalog_weapon("great_sword")
        dropped = "turn_menu.dropped Great Sword"
        self.assertEqual(self.line("t"), (BARE_HANDED_CLOSE_STRIKE, dropped))
        self.step_inside()
        menu = turn_menu.player_menu(TARMAR_PROFILE, self.state, self.actor)
        self.assertNotIn("j", [entry.letter for entry in menu])
        strike = next(entry for entry in menu if entry.letter == "t")
        self.assertEqual(strike.cost, f"tarmar_menu.dropped_too_long {dropped}")

    def test_bare_hands_and_nothing_to_ready(self):
        self.actor.weapon = WeaponState(damage="1d6-2")
        self.actor.spare_weapons = []
        self.state.ground_weapons = []
        self.assertEqual(self.line("t"), (BARE_HANDED_CLOSE_STRIKE, ""))
        self.assertEqual(self.line("e"), ("turn_menu.ready_another", ""))
        self.assertEqual(self.line("m"), ("turn_menu.change_weapons", ""))
        self.assertEqual(self.line("q"), ("tarmar_menu.pick_up_any", ""))

    def test_the_odds_read_under_one_when_a_hit_barely_hurts(self):
        # Read from the engine's forecast fields (tarmar-engine #22), not its
        # prose. A 1d6-1 less 4 armour gets a point through on a six, so an
        # ordinary hit is worth a sixth of a point, and at 19 faces in 20 the
        # natural 20's criticals lift a hit to 0.44: under one.
        forecast = d20_forecast("1d6-1", 4, 19)
        self.assertEqual(forecast.expected_damage, 0.44)
        self.assertEqual(
            turn_menu._odds(forecast, ARMOURED_FOE),
            "tarmar_menu.odds_armoured turn_menu.under_one 1d6-1 19 20 "
            "turn_menu.armour_stops 4",
        )
        # The same blow with its penalty in the dice and no armour.
        unarmoured = d20_forecast("1d6-5", 0, 19)
        self.assertEqual(unarmoured.expected_damage, forecast.expected_damage)
        self.assertEqual(
            turn_menu._odds(unarmoured, ARMOURED_FOE),
            "tarmar_menu.odds turn_menu.under_one 1d6-5 19 20",
        )

    def test_a_blow_only_a_critical_gets_through_says_so(self):
        """Issue #307: the dagger's "1d6 less 6 armour" can never pass 0, yet
        its line read "about 2 a hit". No ordinary hit gets through, so every
        point of the average is a natural 20's critical, and the line says
        so."""
        # The dagger through plate: one face in 20, and that face a critical
        # worth 1.706.
        dagger = d20_forecast("1d6", 6, 1)
        self.assertEqual(dagger.expected_damage, 1.706)
        self.assertEqual(
            turn_menu._odds(dagger, ARMOURED_FOE),
            "tarmar_menu.odds_armoured_natural_only turn_menu.about 2 1d6 1 20 "
            "turn_menu.armour_stops 6",
        )
        # Five faces land, and the armour stops all but the 20's critical:
        # 0.462 a hit, under one, and still only on the 20.
        stopped = d20_forecast("1d6-1", 5, 5)
        self.assertEqual(stopped.expected_damage, 0.462)
        self.assertEqual(
            turn_menu._odds(stopped, ARMOURED_FOE),
            "tarmar_menu.odds_armoured_natural_only turn_menu.under_one 1d6-1 5 20 "
            "turn_menu.armour_stops 5",
        )
        # The same with the penalty in the dice and no armour to name.
        self.assertEqual(
            turn_menu._odds(d20_forecast("1d6-6", 0, 5), ARMOURED_FOE),
            "tarmar_menu.odds_natural_only turn_menu.under_one 1d6-6 5 20",
        )

    def test_a_blow_only_a_natural_twenty_lands_says_so(self):
        """With one winning face every hit is a natural 20, a critical: a
        broadsword's 2d6+1 tops out at 13 and its line reads "about 15 a
        hit" (issue #307)."""
        self.assertEqual(
            turn_menu._odds(d20_forecast("2d6+1", 0, 1), ARMOURED_FOE),
            "tarmar_menu.odds_natural_only turn_menu.about 15 2d6+1 1 20",
        )
        self.assertEqual(
            turn_menu._odds(d20_forecast("2d6+1", 1, 1), ARMOURED_FOE),
            "tarmar_menu.odds_armoured_natural_only turn_menu.about 14 2d6+1 1 20 "
            "turn_menu.armour_stops 1",
        )

    def test_a_blow_whose_ordinary_hits_get_through_reads_as_it_did(self):
        """The longbow's 1d6+3 less 6 armour at 3 in 20: a third of its hits
        are natural 20s, which lift the average to 2.183, but a five or a six
        gets through on any hit, so the line names no natural 20 (#307)."""
        longbow = d20_forecast("1d6+3", 6, 3)
        self.assertEqual(longbow.expected_damage, 2.183)
        self.assertEqual(
            turn_menu._odds(longbow, ARMOURED_FOE),
            "tarmar_menu.odds_armoured turn_menu.about 2 1d6+3 3 20 "
            "turn_menu.armour_stops 6",
        )

    def test_a_blow_nothing_gets_through_names_no_natural_twenty(self):
        """Armour that stops a severe critical's three rolls too leaves no
        average to account for."""
        hopeless = d20_forecast("1d6", 18, 5)
        self.assertEqual(hopeless.expected_damage, 0)
        self.assertEqual(
            turn_menu._odds(hopeless, ARMOURED_FOE),
            "tarmar_menu.odds_armoured turn_menu.under_one 1d6 5 20 "
            "turn_menu.armour_stops 18",
        )

    def test_a_cast_forecast_carries_no_d20_odds(self):
        """A cast's chance is 3d6 roll-unders, not faces of the d20."""
        cast = Forecast(
            hit_chance=0.375,
            damage_expression="1d6",
            armour_stops=0,
            expected_damage=3.5,
        )
        self.assertEqual(turn_menu._odds(cast, ARMOURED_FOE), "")
        self.assertEqual(turn_menu._odds(None, None), "")


@with_fixed_words
class MoversSayTheMoveTheEngineMakesTest(BaseTestCase):
    """A DODGE, MOVE or SPRINT reads as the move the engine will make (#57).

    Since tarmar-engine 0.9.16 (#37) a figure no clear path brings nearer
    stands still, and the engine's DODGE working says "standing"; the menu
    still promised a jog toward the archer. Aldwin is boxed in by his own
    side here, three hexes from an archer, and in the open on the other
    board.
    """

    def menu(self, state: BattleState, actor: CombatantState) -> dict[str, dict]:
        menu = turn_menu.player_menu(TARMAR_PROFILE, state, actor)
        return {entry.letter: entry.to_payload() for entry in menu}

    def test_a_boxed_in_dodge_reads_standing_as_the_engine_does(self):
        entries = self.menu(*boxed_in_board())
        # The engine's own working says it will dodge standing.
        self.assertIn(
            "standing, since no clear jog gets nearer to Bowman",
            entries["c"]["rationale"],
        )
        standing = (
            "tarmar_menu.dodge_standing tarmar_menu.dodge tarmar_menu.dodge_guards "
            "turn_menu.standing turn_menu.no_nearer Bowman tarmar_menu.clear_gait jog"
        )
        self.assertEqual(entries["c"]["plain"], standing)
        self.assertEqual(
            entries["c_yield"]["plain"], f"tarmar_menu.yielded_blocked {standing}"
        )

    def test_a_boxed_in_run_or_sprint_stands_and_costs_nothing_unless_it_moves(self):
        entries = self.menu(*boxed_in_board())
        # The engine's own working says a run gains nothing.
        self.assertIn("so moving gains nothing", entries["a"]["rationale"])
        stand = "turn_menu.stand turn_menu.no_nearer Bowman tarmar_menu.clear_gait"
        self.assertEqual(
            (entries["a"]["plain"], entries["a"]["cost"]),
            (f"{stand} run", "tarmar_menu.fatigue_if_moving 1"),
        )
        self.assertEqual(
            (entries["sprint"]["plain"], entries["sprint"]["cost"]),
            (f"{stand} sprint", "tarmar_menu.fatigue_if_moving 6"),
        )
        self.assertEqual(
            entries["a_yield"]["plain"], f"tarmar_menu.yielded_blocked {stand} run"
        )

    def test_in_the_open_the_dodge_jogs_toward_the_archer(self):
        entries = self.menu(*open_board())
        self.assertIn("jogging toward Bowman", entries["c"]["rationale"])
        self.assertEqual(
            entries["c"]["plain"],
            "tarmar_menu.dodge_toward Bowman tarmar_menu.dodge tarmar_menu.dodge_guards",
        )
        self.assertEqual(
            (entries["a"]["plain"], entries["a"]["cost"]),
            ("tarmar_menu.run Bowman 10", "tarmar_menu.fatigue 1"),
        )
        self.assertEqual(
            (entries["sprint"]["plain"], entries["sprint"]["cost"]),
            ("tarmar_menu.sprint Bowman 14", "tarmar_menu.fatigue 6"),
        )

    def test_a_boxed_in_charge_says_it_cannot_reach(self):
        """A charge no clear jog brings nearer stands and strikes nothing (#56)."""
        entries = self.menu(*boxed_in_board())
        # The engine's own working: out of reach, scored 0.
        self.assertIn("out of charge reach", entries["b"]["rationale"])
        self.assertEqual(entries["b"]["score"], 0.0)
        no_attack = (
            "turn_menu.no_attack_charge Bowman turn_menu.no_nearer Bowman "
            "tarmar_menu.clear_gait jog"
        )
        self.assertEqual(entries["b"]["plain"], no_attack)
        self.assertEqual(
            entries["b_yield"]["plain"], f"tarmar_menu.yielded_blocked {no_attack}"
        )


@with_fixed_words
class ChargeRowsReadTheEngineReachTest(BaseTestCase):
    """A CHARGE row is offered only at a target the engine's charge reaches (#56).

    The menu used to aim a charge at every enemy within a jog and a hex as
    the crow flies, so an enemy walled off by Aldwin's own side drew a
    positive forecast the engine would never act on: its jog along a clear
    path ends short, it scores the charge 0, and since tarmar-engine 0.9.16
    (#37) it charges a farther enemy it can reach instead.
    """

    def engine_charge(self, state: BattleState, actor: CombatantState) -> Candidate:
        return next(
            candidate
            for candidate in choose_option(state, actor).candidates
            if candidate.letter == "b"
        )

    def menu(self, state: BattleState, actor: CombatantState) -> list[dict]:
        return [
            entry.to_payload()
            for entry in turn_menu.player_menu(TARMAR_PROFILE, state, actor)
        ]

    def test_only_the_reachable_enemy_is_offered_a_charge(self):
        state, aldwin = walled_off_board()
        # The engine charges Far, past Near, which is the nearer.
        engine = self.engine_charge(state, aldwin)
        self.assertEqual(engine.target_id, 3)
        self.assertIn("Near is nearer but out of charge reach", engine.rationale)
        entries = self.menu(state, aldwin)
        for letter in ("b", "b_yield"):
            with self.subTest(letter=letter):
                rows = [entry for entry in entries if entry["letter"] == letter]
                self.assertEqual([row["target_id"] for row in rows], [3])
                self.assertEqual(rows[0]["score"], engine.score)

    def test_each_row_matches_the_engine_s_scoring_of_that_target_alone(self):
        state, aldwin = walled_off_board()
        offered = {
            entry["target_id"]
            for entry in self.menu(state, aldwin)
            if entry["letter"] == "b"
        }
        for enemy in state.enemies_of(aldwin):
            with self.subTest(enemy=enemy.name):
                alone = replace(
                    state,
                    combatants=[
                        combatant
                        for combatant in state.combatants
                        if combatant.team == aldwin.team or combatant is enemy
                    ],
                )
                engine = self.engine_charge(alone, aldwin)
                # The engine reaches only what the menu offers a charge at.
                self.assertEqual(
                    "out of charge reach" not in engine.rationale,
                    enemy.combatant_id in offered,
                )

    def test_a_charge_that_ends_short_says_where_it_stops(self):
        state, aldwin = walled_off_board(with_far=False)
        engine = self.engine_charge(state, aldwin)
        self.assertEqual((engine.target_id, engine.score), (2, 0.0))
        rows = {entry["letter"]: entry for entry in self.menu(state, aldwin)}
        self.assertEqual(
            rows["b"]["plain"],
            "turn_menu.no_attack_charge Near turn_menu.ends_from Near 2 hexes "
            "turn_menu.reach 7 tarmar_menu.clear_gait jog",
        )


class DefendAndDodgeDriftTest(SimpleTestCase):
    """DODGE and DEFEND say what the rules page says they guard against.

    The words are the shipped configuration's (``dodge``, ``dodge_guards``
    and ``defend_guards``, #90): a rewording that drops a word of the rules
    page's cells, or a number of its effects, fails here.

    special-combat-situations.md's "Defending and Dodging" table: Dodge
    "Missiles and thrown" and, on a second row, "Aimed spells" (Spencer's
    ruling, #372); Defend "Melee and non-missile only". The
    first plain lines said Defend guarded against thrown attacks, which it
    does not (the engine applies it only to an attack that is not ranged,
    and a throw is ranged). Review of #788.
    """

    PAGE = (
        Path(settings.BASE_DIR)
        / "reference/content/public-rules/combat/action-options"
        / "special-combat-situations.md"
    )

    def table_rows(self, action: str) -> list[tuple[str, str]]:
        """The "Defends Against" and "Effect" cells of each of ``action``'s rows."""
        rows = []
        for line in self.PAGE.read_text().splitlines():
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if cells and cells[0] == action:
                rows.append((cells[2], cells[3]))
        self.assertTrue(rows, f"no {action} row in {self.PAGE}")
        return rows

    def assertCarriesThePagesWords(self, action: str, text: str) -> None:
        """Every word of the page's cells is in ``text``, "only" included."""
        said = re.findall(r"[\w-]+", text.lower())
        for guards, _effect in self.table_rows(action):
            for word in guards.lower().split():
                self.assertIn(word, said, (guards, text))

    def test_the_page_still_says_what_the_lines_were_written_from(self):
        self.assertEqual(
            self.table_rows("Dodge"),
            [
                (
                    "Missiles and thrown",
                    f"{signed(hexes.DEFEND_DODGE_TN_BONUS)} to your Target Number",
                ),
                (
                    "Aimed spells",
                    f"{signed(-DODGE_DEX_CHECK_PENALTY)} to the caster's DEX "
                    "for the aim roll",
                ),
            ],
        )
        self.assertEqual(
            self.table_rows("Defend"),
            [
                (
                    "Melee and non-missile only",
                    f"{signed(hexes.DEFEND_DODGE_TN_BONUS)} to your Target Number",
                )
            ],
        )

    def test_the_plain_lines_carry_the_pages_words(self):
        tarmar = words().tarmar_menu
        for action, guards in (
            ("Dodge", tarmar.dodge_guards),
            ("Defend", tarmar.defend_guards),
        ):
            with self.subTest(action=action):
                self.assertCarriesThePagesWords(action, guards)

    def test_the_rendered_lines_carry_the_pages_words(self):
        """The Dodge and Defend lines as the menu draws them, not only the
        guard words: a sentence that dropped or reworded them, or stated
        another number than the page's effect, fails here."""
        bare = WeaponState(damage="1d6")
        actor = figure(1, "Aldwin", (0, 0), weapon=bare)
        state = BattleState(
            arena_radius=4, combatants=[actor, figure(2, "Foe", (1, 0), weapon=bare)]
        )
        for action, letter in (("Dodge", "c"), ("Defend", "k")):
            with self.subTest(action=action):
                line = turn_menu.describe(
                    state,
                    actor,
                    Candidate(letter, action.upper(), 0.0, ""),
                    ai_choice=False,
                ).plain
                self.assertCarriesThePagesWords(action, line)
                self.assertEqual(
                    re.findall(r"[+−]\d+", line),
                    [effect.split()[0] for _guards, effect in self.table_rows(action)],
                )


@with_fixed_words
class EveryPlainLineCarriesItsOddsTest(BaseTestCase):
    """Each kind of attack line reads its odds off the engine's own forecast.

    The odds come from the engine's ``Candidate.forecast`` fields
    (``turn_menu._odds``, tarmar-engine #22); an option that stops carrying
    one must fail here rather than silently drop the odds from the menu.
    Every kind is built from a real engine menu, not a hand-written forecast.
    """

    ODDS = (
        r" tarmar_menu\.odds(_armoured)? (turn_menu\.about \d+|turn_menu\.under_one)"
        r" \S+ \d+ 20( turn_menu\.armour_stops \d+)?"
    )
    WITH_ODDS = r"^turn_menu\.with_odds "

    def plain_of(self, state, actor, letter: str) -> str:
        menu = turn_menu.player_menu(TARMAR_PROFILE, state, actor)
        entry = next(c for c in menu if c.letter == letter).to_payload()
        return entry["plain"]

    def test_attack_charge_shot_last_shot_and_close_strike(self):
        swordsman = figure(1, "Aldwin", (0, 0))
        foe = figure(2, "Foe", (1, 0), stops=1, armour_tier="Light")
        engaged = BattleState(arena_radius=4, combatants=[swordsman, foe])
        self.assertRegex(
            self.plain_of(engaged, swordsman, "j"),
            self.WITH_ODDS
            + r"turn_menu\.attack Foe turn_menu\.the_weapon Broadsword"
            + self.ODDS
            + "$",
        )

        far = figure(2, "Foe", (3, 0))
        apart = BattleState(arena_radius=6, combatants=[swordsman, far])
        charge = r"turn_menu\.with_odds tarmar_menu\.charge Foe jog \d+ turn_menu\.the_weapon "
        charge += r"Broadsword" + self.ODDS + "$"
        self.assertRegex(self.plain_of(apart, swordsman, "b"), "^" + charge)
        self.assertRegex(
            self.plain_of(apart, swordsman, "b_yield"),
            r"^tarmar_menu\.yielded " + charge,
        )

        archer = figure(1, "Dorra", (0, 0), weapon=_catalog_weapon("longbow"))
        shooting = BattleState(
            arena_radius=6, combatants=[archer, figure(2, "Foe", (3, 0))]
        )
        self.assertRegex(
            self.plain_of(shooting, archer, "f"),
            self.WITH_ODDS
            + r"turn_menu\.shoot Foe turn_menu\.the_weapon Longbow"
            + self.ODDS
            + "$",
        )
        cornered = BattleState(
            arena_radius=4, combatants=[archer, figure(2, "Foe", (1, 0))]
        )
        self.assertRegex(
            self.plain_of(cornered, archer, "l"),
            self.WITH_ODDS
            + r"turn_menu\.last_shot Foe turn_menu\.the_weapon Longbow"
            + self.ODDS
            + "$",
        )

        brawler = figure(
            1, "Harar", (0, 0), weapon=_catalog_weapon("dagger"), movement_modifier=2
        )
        slower = figure(2, "Foe", (1, 0), movement_modifier=0)
        close = BattleState(arena_radius=4, combatants=[brawler, slower])
        self.assertRegex(
            self.plain_of(close, brawler, "t"),
            self.WITH_ODDS
            + r"tarmar_menu\.close_strike Foe "
            + re.escape(IN_CLOSE)
            + r" turn_menu\.the_weapon Dagger"
            + self.ODDS
            + "$",
        )
