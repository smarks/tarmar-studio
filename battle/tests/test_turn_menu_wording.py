"""The turn menu's words are configuration, and moving them changed no line (#90).

Every sentence and fragment the turn menu builds (``battle.turn_menu``, both
profiles) lives in ``config/battle-rulings.toml``'s ``[turn_menu]``,
``[tarmar_menu]`` and ``[classic_menu]`` tables. The menus below were rendered
on these boards by the code before #90, which wrote the words inline, and
captured in ``turn-menu-lines.json``; the words that code wrote are frozen in
``turn-menu-words.toml``, as the shipped tables held them when they were
moved. Rendered under those frozen words, every line must come out byte for
byte as captured: the proof that moving the words changed nothing.

Recaptured when tarmar-engine 0.9.19 was adopted alongside #90: the boards
were rendered by the adoption's own menu code, which still wrote its words
inline (the engine's every-target menu on the seated magic rules, the
forecast fields for the odds, the classic attack forecast's "about N a hit"),
and the frozen words gained that code's new fragments.

Recaptured for tarmar-engine 0.9.20 (#153), one line: the Tarmar close
strike's "about 2 a hit" reads "about 3", the engine's expected damage for a
strike in close now counting a natural 20's extra damage roll as every other
attack's did.

Recaptured for tarmar-engine 0.9.25 with #170. The engine's menus offer only
options that play: a classic MOVE or HALF MOVE that cannot get nearer is not
offered (#73), nor a READY WEAPON or CHANGE WEAPONS with nothing to take up,
and a switch with nothing else to take up re-slings the weapon in hand, read
by the frozen words' new ``sling_weapon`` (#68, #69); the "every letter"
boards' forced Tarmar m rows read "Change weapons", the engine no longer
taking up the twin of the weapon in hand. The classic CHANGE WEAPONS cost
says the weapon put away is slung, by the new ``slung`` (#170), and a classic
PICK UP's that the weapon in hand is dropped, as the engine does.

Recaptured for tarmar-engine 0.9.28 with #293: twenty Tarmar lines name the
blow's damage with the wielder's STR (or finesse) bonus folded in (the
broadsword's 2d6 reads 2d6+1, the longbow's 1d6+2 reads 1d6+3, the dagger's
1d6-1 reads 1d6), and their "about N a hit" rises with it. No other line,
option or cost changed.

Recaptured for tarmar-engine 0.9.29: sixteen Tarmar lines, each in its
"about N a hit" and nothing else. The engine's expected damage of a hit now
counts the natural 20 for its whole share of the hits, one in 20 x P(hit)
where it was one in twenty, and the severe critical that 20 confirms into
(engine #65). Thirteen are the broadsword's 2d6+1 at 10 in 20, "about 9"
where they read "about 8" (9.05 a hit, 8.35 before); the same blow at 9 in
20 less 1 armour reads "about 8" for "about 7"; the longbow's 1d6+3 less 6
armour at 3 in 20 reads "about 2" for "about 1"; and the dagger's 1d6 less 6
armour, which lands only on a natural 20, reads "about 2 a hit" where it
read "under 1": its one hit in twenty is a critical, 2d6 less 6. No other
line, option or cost changed.

Recaptured again for tarmar-engine 0.9.29, two lines, with the frozen words'
new ``weapon_on_the_ground`` and ``nothing_to_run_to``. The MOVE of a figure
with no weapon in hand no longer closes on the nearest enemy: it makes for a
weapon lying on the ground ("toward a weapon on the ground", naming none,
on no captured board), and with neither that nor an enemy it may fight
in close it goes nowhere (engine #115). The "every letter bare-handed"
board's forced MOVE and its yielded copy name no enemy and no hex, so they
read "Stand where you are, since no run gets you nearer to a weapon on the
ground or to an enemy you may fight in close" where they read "Run up to 12
hexes toward the nearest enemy", and cost their Fatigue only if the figure
moves. A figure with a weapon in hand reads as it did.

Recaptured for #307, one line, with the frozen words' new
``odds_natural_only``, ``odds_armoured_natural_only`` and
``odds_damage_armoured_special_only``. A blow whose ordinary hits the armour
stops entirely says its average comes only on a natural 20: the dagger's
"1d6 less 6 armour (about 2 a hit)" reads "(about 2 a hit, only on a natural
20)". The longbow's 1d6+3 less 6 armour, whose five or six gets through on
any hit, reads as it did, and no captured classic blow is one only a double
or a triple gets through.

Recaptured for tarmar-engine 0.9.31 (#116, Spencer's hand-to-hand rulings),
with the frozen words' new ``charge_close``, ``sheathe``, ``range_zero`` and
``cost_and_dropped``. Hand-to-hand takes free hands or a dagger, so a
grapple (o) or a strike in close (t) by a figure holding a Broadsword costs
"the Broadsword is dropped" where it cost nothing; the melee attack (j) of
a figure in hand-to-hand that keeps its Broadsword reads "at range zero, −4
to hit and without the hand-to-hand bonus"; and each engaged board's menu
gains SHEATHE WEAPON (w), which the engine now offers there. The
every-letter boards describe the new keys too: CHARGE ATTACK into
hand-to-hand (``charge_hth`` and its yielded copy) and SHEATHE WEAPON (w on
the Engaged Figures table, x on the Hand-to-Hand table). No other line,
option or cost changed.

Recaptured for #372, two lines, with the frozen words' new ``{bonus}`` in
``defend`` and ``defend_parts``. DEFEND's number is now the engine's, Weapon
Parry counted in, and a held figure's Defend counts for nothing: its forced
row reads "Defend: 0" where it read "+4". The engine offers a held figure no
DEFEND, so nobody at the board was shown either.

Recaptured for #342, the same two lines: the site's one rule for a signed
number signs zero too, so the held figure's forced row reads "Defend: +0".
Read with "+0" as "0", every captured line is as it was.

Recaptured for #369, with the frozen words' new ``{bonus}`` in
``close_strike`` and ``charge_close``, ``dropped_too_long`` and
``lost_if_closed``: every strike in close (t) and charge into hand-to-hand
names the +4 it takes. No other line, option or cost on a board already here
changed. Two boards are new, a Great Sword beside a foe and in hand-to-hand
with one: a long weapon's attack says it is lost if an enemy gets inside
first, and the strike in close that it is too long to strike with there.
The every-letter boards describe STEP INSIDE (y) too, with the frozen words'
new ``step_inside``, what each weapon does inside, ``free_attack`` and
``no_free_attack``, and the engine offers it on the two boards whose figure
holds a Dagger beside a Broadsword.
The weapon an option drops now reads after the panel's "Costs": "the
Broadsword, which you drop" where it read "the Broadsword is dropped", and a
cast that drops it joins the two with "and". The weapon thrown or put away
reads so too ("the Dagger, which leaves your hand", "the Broadsword, which you
sling"), and the frozen words have the new ``free_attack_met``, which no board
here reaches.

For #361 the frozen words gained ``armour_stops``, ``shield_stops``,
``protection_stops`` and ``parrying_weapon_stops``, and each armoured odds
sentence names what stops the blow by ``{sources}`` where it wrote "armour".
Nothing was recaptured: every captured blow is stopped by armour alone, so
each line reads "less N armour" as it did, byte for byte.

The frozen words hold the shared ``[common]`` table too (#164): the menu reads
its ``or_word``, and with only the menu's own three tables frozen, a shipped
or_word reworded leaked into "12 or 13".

The shipped file is Spencer's to reword, so this test reads the frozen copy,
never the shipped tables, and goes on passing when he does. The boards seat
invented magic rules and real catalog weapons, so the lines are the same
under either canon. If a change to the menu's behaviour changes a line on
purpose, recapture with :func:`write_capture` and say why in the commit.
"""

import json
import re
import string
import tempfile
import tomllib
from dataclasses import replace
from pathlib import Path
from typing import get_type_hints

from django.conf import settings
from django.test import override_settings
from hexarena.hex import Hex
from tarmar_engine import movement
from tarmar_engine.classic.arena import Arena
from tarmar_engine.classic.data import (
    BROADSWORD,
    CHAINMAIL,
    DAGGER,
    HALBERD,
    LEATHER,
    LIGHT_CROSSBOW,
    SMALL_BOW,
    SPEAR,
)
from tarmar_engine.classic.figure import Posture, create_human, create_wizard
from tarmar_engine.classic.monsters import create_monster
from tarmar_engine.classic.options import Option as ClassicOption
from tarmar_engine.classic.state import GameState

from battle import turn_menu
from battle.engine.state import (
    BattleState,
    CombatantState,
    RunawayState,
    WeaponState,
)
from battle.magic_bounds import LIFTABLE_BOUNDS
from battle.persistence import CLASSIC_PROFILE, TARMAR_PROFILE
from battle.policy import Candidate
from battle.services import _catalog_weapon
from battle.tests.test_persistence import classic_game
from battle.wording import RulingsWording, load_rulings_wording
from common.test_helpers import BaseTestCase

from .magic_fixtures import (
    CASTING_FAILURE_RULES,
    COUNTER_RULES,
    INVENTED_RULES,
    RUNAWAY_RULES,
    seated_rules,
)
from .rulings_words import FIXED_WORDS, rulings_text, with_fixed_words
from .test_turn_menu import (
    boxed_in_board,
    figure,
    open_board,
    plain_line_board,
    walled_off_board,
)
from .test_turn_menu_classic import archer_board, armed, facing_toward

#: The menu's own tables of the rulings' words: every line it writes starts
#: with a sentence of one of these.
MENU_OWN_TABLES = ("turn_menu", "tarmar_menu", "classic_menu")

#: The tables of the rulings' words the captured boards reach: the menu's own
#: and the shared ``common``, whose ``or_word`` the menu puts between a cast's
#: natural totals and the hexes a figure could step to (#164). The menu reads
#: ``true_magic`` and ``magic_bounds`` too, but no captured board reaches
#: either; one that did would show their keys under :data:`FIXED_WORDS`, not
#: the shipped words, and fail the capture.
MENU_TABLES = ("common", *MENU_OWN_TABLES)

#: A sentence's key under :data:`FIXED_WORDS`, "tarmar_menu.dodge".
FIXED_KEY = re.compile(rf"(?:{'|'.join(MENU_TABLES)})\.\w+")

#: How every menu line starts under :data:`FIXED_WORDS`: a sentence of the
#: menu's own tables, never a shared word such as ``common.or_word``, which
#: only ever joins two of them.
LINE_START = re.compile(rf"^(?:{'|'.join(MENU_OWN_TABLES)})\.\w+")

#: A distance as the engine words it (``combat_math.hexes_text``), which
#: fills ``ends_from``'s {distance}: the engine's words, not the menu's.
ENGINE_DISTANCE = re.compile(r"\b\d+ hex(?:es)?\b")

#: The punctuation the menu's join sentences put between the sentences they
#: carry; no name, number or dice filling a sentence holds any of it.
JOIN_PUNCTUATION = frozenset(",;:")

#: The capture and the frozen words, beside this module.
CAPTURE = Path(__file__).with_name("turn-menu-lines.json")
FROZEN_WORDS = Path(__file__).with_name("turn-menu-words.toml")

#: Every Tarmar option key the menu words, each described on the every-letter
#: boards whether or not the engine would offer it there.
TARMAR_LETTERS = (
    "a",
    "a_yield",
    "sprint",
    "sprint_yield",
    "b",
    "b_yield",
    "charge_hth",
    "charge_hth_yield",
    "c",
    "c_yield",
    "d",
    "e",
    "f",
    "g",
    "p",
    "j",
    "k",
    "l",
    "m",
    "n",
    "o",
    "q",
    "t",
    "u",
    "v",
    "w",
    "x",
    "y",
    "hold_still",
    "squeeze",
    "maintain",
    "release",
    "zz",
)

#: A line of a rendered menu: the option, its target, and what it reads.
Line = dict[str, object]


def _lines(menu: list) -> list[Line]:
    """The words of each option on a described menu."""
    return [
        {
            "letter": entry.letter,
            "target_id": entry.target_id,
            "plain": entry.plain,
            "cost": entry.cost,
        }
        for entry in menu
    ]


def _tarmar_menu(state: BattleState, actor: CombatantState) -> list[Line]:
    """The seated menu: the engine's every-target menu on the seated magic
    rules (``player_menu``, tarmar-engine #21)."""
    return _lines(turn_menu.player_menu(TARMAR_PROFILE, state, actor))


def _classic_menu(game: GameState, chooser) -> list[Line]:
    return _lines(turn_menu.player_menu(CLASSIC_PROFILE, game, chooser))


def _described(
    state: BattleState, actor: CombatantState, candidates: list[Candidate]
) -> list[Line]:
    return _lines(
        [
            turn_menu.describe(state, actor, candidate, ai_choice=False)
            for candidate in candidates
        ]
    )


def _every_letter(state: BattleState, actor: CombatantState) -> list[Line]:
    """Each Tarmar key described at figure 2 and at nobody."""
    return _described(
        state,
        actor,
        [
            Candidate(letter, letter.upper(), 0.0, "", target_id=target_id)
            for letter in TARMAR_LETTERS
            for target_id in (2, None)
        ],
    )


def _tarmar_letter_boards() -> dict[str, list[Line]]:
    boards: dict[str, list[Line]] = {}
    state, actor, foe = plain_line_board()
    boards["tarmar every letter beside a foe"] = _every_letter(state, actor)

    state, actor, foe = plain_line_board()
    actor.weapon = _catalog_weapon("dagger")
    boards["tarmar every letter with a dagger in hand"] = _every_letter(state, actor)

    state, actor, foe = plain_line_board()
    actor.weapon = WeaponState(damage="1d6-2")
    actor.spare_weapons = []
    state.ground_weapons = []
    boards["tarmar every letter bare-handed"] = _every_letter(state, actor)

    state, actor, foe = plain_line_board()
    actor.hth_with = [foe.combatant_id]
    foe.hth_with = [actor.combatant_id]
    boards["tarmar every letter in hand-to-hand"] = _every_letter(state, actor)

    state, actor, foe = plain_line_board()
    actor.weapon = _catalog_weapon("great_sword")
    boards["tarmar every letter with a long weapon"] = _every_letter(state, actor)
    actor.hth_with = [foe.combatant_id]
    foe.hth_with = [actor.combatant_id]
    boards["tarmar every letter with a long weapon in hand-to-hand"] = _every_letter(
        state, actor
    )

    state, actor, foe = plain_line_board()
    actor.grappled_by = 2
    boards["tarmar every letter held"] = _every_letter(state, actor)

    state, actor, foe = plain_line_board()
    while (cell := movement.step_away_hex(state, actor, foe)) is not None:
        blocker = figure(10 + len(state.combatants), "Shield", cell)
        blocker.team = actor.team = "Red"
        state.combatants.append(blocker)
    boards["tarmar every letter with the step away blocked"] = _every_letter(
        state, actor
    )
    actor.hth_with = [foe.combatant_id]
    foe.hth_with = [actor.combatant_id]
    boards["tarmar every letter blocked in hand-to-hand"] = _every_letter(state, actor)

    thrower = figure(1, "Harar", (0, 0), weapon=_catalog_weapon("dagger"))
    state = BattleState(arena_radius=6, combatants=[thrower, figure(2, "Foe", (3, 0))])
    boards["tarmar every letter with a dagger to throw"] = _every_letter(state, thrower)
    return boards


def _tarmar_menu_boards() -> dict[str, list[Line]]:
    fighter = figure(1, "Aldwin", (0, 0))
    archer = figure(1, "Dorra", (0, 0), weapon=_catalog_weapon("longbow"))
    brawler = figure(
        1, "Harar", (0, 0), weapon=_catalog_weapon("dagger"), movement_modifier=2
    )
    stabber = figure(1, "Harar", (0, 0), weapon=_catalog_weapon("dagger"))
    boards = {
        "tarmar two wolves": (
            BattleState(
                arena_radius=4,
                combatants=[
                    fighter,
                    figure(2, "Gray Wolf", (1, 0), stops=1, armour_tier="Light"),
                    figure(3, "Dire Wolf", (-1, 0)),
                ],
            ),
            fighter,
        ),
        "tarmar runner and a far foe": (
            BattleState(
                arena_radius=6,
                combatants=[
                    figure(1, "Aldwin", (0, 0), move_run=10, move_sprint=14),
                    figure(2, "Far", (5, 0)),
                ],
            ),
            None,
        ),
        "tarmar archer near and far": (
            BattleState(
                arena_radius=6,
                combatants=[
                    archer,
                    figure(2, "Near", (0, 3), stops=6, armour_tier="Heavy"),
                    figure(3, "Far", (5, 0)),
                ],
            ),
            archer,
        ),
        "tarmar archer cornered": (
            BattleState(arena_radius=4, combatants=[archer, figure(2, "Foe", (1, 0))]),
            archer,
        ),
        "tarmar swordsman apart": (
            BattleState(arena_radius=6, combatants=[fighter, figure(2, "Foe", (3, 0))]),
            fighter,
        ),
        "tarmar close strike": (
            BattleState(
                arena_radius=4,
                combatants=[brawler, figure(2, "Foe", (1, 0), movement_modifier=0)],
            ),
            brawler,
        ),
        # A hit that barely hurts: what it does on average reads under one.
        "tarmar a dagger at heavy armour": (
            BattleState(
                arena_radius=4,
                combatants=[
                    stabber,
                    figure(2, "Plate", (1, 0), stops=6, armour_tier="Heavy"),
                ],
            ),
            stabber,
        ),
        "tarmar boxed in": boxed_in_board(),
        "tarmar in the open": open_board(),
        "tarmar charge walled off with a far foe": walled_off_board(with_far=True),
        "tarmar charge walled off alone": walled_off_board(with_far=False),
    }
    rendered: dict[str, list[Line]] = {}
    for name, (state, actor) in boards.items():
        chooser = actor if actor is not None else state.combatants[0]
        rendered[name] = _tarmar_menu(state, chooser)
    return rendered


def _wizard(mana: int = 8, **fields) -> CombatantState:
    """Morwen, with Fire Missile at a recorded level the invented Channel
    (twice it) lets through, so the seated menu offers the cast."""
    return figure(
        1,
        "Morwen",
        (0, 0),
        spells=["fire_missile"],
        spell_skill_levels={"fire_missile": 1},
        mana=mana,
        max_mana=8,
        intelligence=14,
        **fields,
    )


def _magic_boards() -> dict[str, list[Line]]:
    rendered: dict[str, list[Line]] = {}
    for rules_name, rules in (
        ("invented", INVENTED_RULES),
        ("casting failure", CASTING_FAILURE_RULES),
    ):
        with seated_rules(rules):
            wizard = _wizard()
            state = BattleState(
                arena_radius=6, combatants=[wizard, figure(2, "Foe", (3, 0))]
            )
            rendered[f"tarmar wizard menu, {rules_name} rules"] = _tarmar_menu(
                state, wizard
            )
            cast = Candidate(
                "h", "CAST", 0.0, "", target_id=2, spell_key="fire_missile"
            )
            poor = _wizard(mana=0)
            poor_state = BattleState(
                arena_radius=6, combatants=[poor, figure(2, "Foe", (3, 0))]
            )
            rendered[f"tarmar casts, {rules_name} rules"] = _described(
                state,
                wizard,
                [
                    cast,
                    replace(cast, target_id=None),
                    replace(cast, push_mana=2),
                    replace(cast, escalate=True),
                    replace(cast, escalate=True, push_mana=1),
                    replace(cast, letter="r"),
                ],
            ) + _described(
                poor_state,
                poor,
                [replace(cast, borrow=True), replace(cast, borrow=True, push_mana=1)],
            )
    for rules_name, rules in (
        ("no runaway rules", INVENTED_RULES),
        ("runaway rules", RUNAWAY_RULES),
    ):
        with seated_rules(rules):
            wizard = _wizard(runaway=RunawayState("fire_missile", 3))
            friend = figure(3, "Bram", (0, 1), runaway=RunawayState("fire_missile", 3))
            state = BattleState(
                arena_radius=6,
                combatants=[wizard, figure(2, "Foe", (3, 0)), friend],
            )
            anchor = Candidate(turn_menu.ANCHOR_OPTION, "ANCHOR", 0.0, "")
            rendered[f"tarmar anchors, {rules_name}"] = _described(
                state,
                wizard,
                [
                    replace(anchor, target_id=1, anchor_target=1),
                    replace(anchor, target_id=3, anchor_target=3),
                    anchor,
                ],
            )
    runaway = RUNAWAY_RULES.runaway
    assert runaway is not None
    with seated_rules(
        replace(
            RUNAWAY_RULES,
            runaway=replace(runaway, helper_failure_catches_helper=False),
        )
    ):
        wizard = _wizard()
        friend = figure(3, "Bram", (0, 1), runaway=RunawayState("fire_missile", 3))
        state = BattleState(arena_radius=6, combatants=[wizard, friend])
        rendered["tarmar helper anchor, a failure catches nobody"] = _described(
            state,
            wizard,
            [
                Candidate(
                    turn_menu.ANCHOR_OPTION,
                    "ANCHOR",
                    0.0,
                    "",
                    target_id=3,
                    anchor_target=3,
                )
            ],
        )
    with seated_rules(COUNTER_RULES):
        wizard = _wizard()
        mage = _wizard()
        mage.combatant_id, mage.name, mage.q, mage.r = 2, "Odo", 3, 0
        mage.contest = None
        state = BattleState(arena_radius=6, combatants=[wizard, mage])
        counter = Candidate("counter", "COUNTER", 0.0, "", counter_mana=2)
        rendered["tarmar counters"] = _described(
            state,
            wizard,
            [replace(counter, target_id=2), replace(counter, counter_mana=1), counter],
        )
    return rendered


#: The classic options whose line rehearses the engine's own plan for them,
#: which the engine refuses for an option not legal on the board: every one
#: but a pass since #146, as the attack after any option is the engine's.
_REHEARSED = frozenset(ClassicOption) - {ClassicOption.PASS}


def _every_classic_option(game: GameState, chooser) -> list[Line]:
    """Each classic option but a cast, described at each foe and at nobody:
    every one legal for ``chooser``, and every one that rehearses nothing."""
    legal = set(game.legal_options(chooser))
    foes = [figure.uid for figure in game.figures if figure.side != chooser.side]
    return _lines(
        [
            turn_menu.describe_classic(
                game,
                chooser,
                Candidate(option.value, option.value.upper(), 0.0, "", target_id=uid),
                ai_choice=False,
            )
            for option in ClassicOption
            if option != ClassicOption.CAST
            and (option in legal or option not in _REHEARSED)
            for uid in (*foes, None)
        ]
    )


def _classic_boards() -> dict[str, list[Line]]:
    rendered: dict[str, list[Line]] = {}
    game = classic_game()
    red, blue = game.figures
    rendered["classic two fighters"] = _classic_menu(game, red)
    rendered["classic every legal option engaged"] = _every_classic_option(game, red)
    game, red = archer_board()
    rendered["classic every legal option apart"] = _every_classic_option(game, red)
    game = classic_game()
    red, blue = game.figures
    red.posture = Posture.PRONE
    rendered["classic every legal option prone"] = _every_classic_option(game, red)
    game = classic_game()
    red, blue = game.figures
    red.weapons = [BROADSWORD, DAGGER]
    game.dropped.append((Hex(1, 2), DAGGER))
    rendered["classic every legal option with a spare"] = _every_classic_option(
        game, red
    )

    game = classic_game()
    red, blue = game.figures
    blue.defending = True
    rendered["classic a defending foe"] = _classic_menu(game, red)

    game = classic_game()
    red, blue = game.figures
    blue.position = Hex(2, 8)
    red.weapons = [SMALL_BOW, DAGGER]
    red.ready_weapon = SMALL_BOW
    rendered["classic an archer at range"] = _classic_menu(game, red)

    rendered["classic archer boxed in"] = _classic_menu(*archer_board(boxed=True))
    rendered["classic archer in the open"] = _classic_menu(*archer_board())
    rendered["classic archer too far"] = _classic_menu(*archer_board(red_at=Hex(4, 1)))

    def charge_board(figures, chooser) -> list[Line]:
        return _classic_menu(GameState(Arena(cols=9, rows=15), figures), chooser)

    sword = armed("Red", "red", Hex(4, 2), BROADSWORD)
    rendered["classic sword charge short"] = charge_board(
        [sword, armed("Blue", "blue", Hex(4, 9))], sword
    )
    sword = armed("Red", "red", Hex(4, 4), BROADSWORD)
    rendered["classic sword charge in reach"] = charge_board(
        [sword, armed("Blue", "blue", Hex(4, 9))], sword
    )
    halberd = armed("Red", "red", Hex(4, 2), HALBERD)
    rendered["classic halberd charge"] = charge_board(
        [halberd, armed("Blue", "blue", Hex(4, 9))], halberd
    )
    sword = armed("Red", "red", Hex(4, 2), BROADSWORD)
    giant = create_monster("Giant", "Giant", "blue")
    giant.position = Hex(4, 9)
    giant.facing = Arena(cols=9, rows=15).layout.direction_to(Hex(4, 9), Hex(4, 8))
    rendered["classic charge at a giant"] = charge_board([sword, giant], sword)
    # A pole charged in a straight line adds its die (p.12), before armour and
    # with none.
    spear = armed("Red", "red", Hex(4, 3), SPEAR)
    rendered["classic spear charge"] = charge_board(
        [spear, armed("Blue", "blue", Hex(4, 7))], spear
    )
    spear = armed("Red", "red", Hex(4, 3), SPEAR)
    leathered = armed("Blue", "blue", Hex(4, 7))
    leathered.armor = LEATHER
    rendered["classic spear charge at leather"] = charge_board(
        [spear, leathered], spear
    )
    sword = armed("Red", "red", Hex(4, 4), BROADSWORD)
    green = create_human("Green", 9, 15, "blue")
    green.position = Hex(4, 9)
    rendered["classic charge strikes another foe"] = charge_board(
        [sword, armed("Blue", "blue", Hex(4, 8)), green], sword
    )
    bare = create_human("Red", 12, 12, "red")
    bare.position = Hex(4, 4)
    armoured = armed("Blue", "blue", Hex(4, 8), BROADSWORD)
    armoured.armor = CHAINMAIL
    rendered["classic bare-handed charge grapples"] = charge_board(
        [bare, armoured], bare
    )
    bare = create_human("Red", 12, 12, "red")
    bare.position = Hex(4, 4)
    armoured = armed("Blue", "blue", Hex(4, 8), BROADSWORD)
    armoured.armor = CHAINMAIL
    green = create_human("Green", 9, 15, "blue")
    green.position = Hex(4, 9)
    rendered["classic bare-handed charge grapples another"] = charge_board(
        [bare, armoured, green], bare
    )
    # Bare hands grapple a slower foe under any option but a dodge, a defence,
    # a disengage or a cast, and strike nobody a grapple may not begin on (#146).
    for board, armour in (("slower", CHAINMAIL), ("as quick", None)):
        bare = create_human("Red", 12, 12, "red")
        bare.position = Hex(4, 4)
        foe = armed("Blue", "blue", Hex(4, 5), BROADSWORD)
        if armour is not None:
            foe.armor = armour
        rendered[f"classic bare-handed beside a foe {board}"] = charge_board(
            [bare, foe], bare
        )
    # An option the engine offers and its verbs refuse: a bow readied while
    # engaged; and a shot the engine will not loose into a pile with a friend
    # (review of #146).
    archer = armed("Red", "red", Hex(4, 4), SMALL_BOW)
    rendered["classic bow engaged"] = charge_board(
        [archer, armed("Blue", "blue", Hex(4, 5), BROADSWORD)], archer
    )
    friend, foe = armed("F0", "red", Hex(3, 2)), armed("F1", "blue", Hex(3, 2))
    friend.hth_opponents, foe.hth_opponents = [foe.uid], [friend.uid]
    shooter = armed("F2", "red", Hex(3, 7), LIGHT_CROSSBOW)
    rendered["classic crossbow beside a pile"] = charge_board(
        [friend, foe, shooter], shooter
    )
    # The one weapon that may fire prone (``option_availability``).
    crossbow = armed("Red", "red", Hex(4, 4), LIGHT_CROSSBOW)
    rendered["classic crossbow"] = charge_board(
        [crossbow, armed("Blue", "blue", Hex(4, 10), BROADSWORD)], crossbow
    )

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
    wizard.facing = facing_toward(arena, wizard.position, foe.position)
    foe.facing = facing_toward(arena, foe.position, wizard.position)
    rendered["classic wizard"] = _classic_menu(GameState(arena, [wizard, foe]), wizard)
    return rendered


def _lifted_lines() -> list[Line]:
    """A cast and a counter past the first bound a Game Master may lift."""
    with seated_rules(COUNTER_RULES):
        wizard = _wizard()
        state = BattleState(
            arena_radius=6, combatants=[wizard, figure(2, "Foe", (3, 0))]
        )
        past = LIFTABLE_BOUNDS[:1]
        return _described(
            state,
            wizard,
            [
                Candidate(
                    "h",
                    "CAST",
                    0.0,
                    "",
                    target_id=2,
                    spell_key="fire_missile",
                    lifted_bounds=past,
                ),
                Candidate(
                    "counter",
                    "COUNTER",
                    0.0,
                    "",
                    target_id=2,
                    counter_mana=1,
                    lifted_bounds=past,
                ),
            ],
        )


def rendered_menus() -> dict[str, list[Line]]:
    """Every board's menu, as the loaded words render it."""
    return {
        **_tarmar_letter_boards(),
        **_tarmar_menu_boards(),
        **_magic_boards(),
        **_classic_boards(),
    }


def write_capture() -> None:
    """Capture :func:`rendered_menus` under the loaded words, for a deliberate
    change to what the menu says (see the module docstring)."""
    CAPTURE.write_text(
        json.dumps(rendered_menus(), indent=1, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def frozen_menu_words() -> dict[str, object]:
    """The menu's tables as :data:`FROZEN_WORDS` holds them, as dataclasses."""
    raw = tomllib.loads(FROZEN_WORDS.read_text(encoding="utf-8"))
    tables = get_type_hints(RulingsWording)
    return {name: tables[name](**raw[name]) for name in MENU_TABLES}


class MovingTheWordsChangedNoLineTest(BaseTestCase):
    """Every board's menu reads, under the frozen words, as captured (#90)."""

    def test_every_line_is_the_line_the_inline_words_wrote(self):
        # Every table the frozen copy does not hold is the fixed words', never
        # the loaded file's: a table the menu reads but the copy leaves out
        # shows as its key ("12 common.or_word 13") instead of passing for as
        # long as the shipped sentence happens to match the capture (#164).
        with override_settings(
            BATTLE_RULINGS_WORDING=replace(FIXED_WORDS, **frozen_menu_words())
        ):
            rendered = json.loads(json.dumps(rendered_menus()))
        captured = json.loads(CAPTURE.read_text(encoding="utf-8"))
        self.assertEqual(list(rendered), list(captured))
        for board, lines in captured.items():
            with self.subTest(board=board):
                self.assertEqual(rendered[board], lines)

    def test_the_frozen_words_are_the_menu_tables_and_load(self):
        """The frozen copy holds exactly the menu's tables, each checked as
        the shipped file is."""
        raw = tomllib.loads(FROZEN_WORDS.read_text(encoding="utf-8"))
        self.assertEqual(set(raw), set(MENU_TABLES))
        with tempfile.TemporaryDirectory() as scratch:
            shipped = tomllib.loads(
                Path(settings.BATTLE_RULINGS_WORDING_FILE).read_text(encoding="utf-8")
            )
            merged = Path(scratch) / "rulings.toml"
            merged.write_text(rulings_text({**shipped, **raw}), encoding="utf-8")
            load_rulings_wording(merged)


@with_fixed_words
class MenuWordsAreReadFromTheConfigurationTest(BaseTestCase):
    """The menu reads its words from the loaded configuration, never its own
    copy: under :data:`FIXED_WORDS` no shipped sentence survives (#90)."""

    def test_no_line_on_any_board_is_written_in_code(self):
        # A cast and a counter past a lifted bound join the bound's words to
        # their cost; they are not in the capture, whose words would then
        # carry the shipped magic_bounds table's too.
        menus = {**rendered_menus(), "tarmar past a lifted bound": _lifted_lines()}
        shipped = load_rulings_wording(settings.BATTLE_RULINGS_WORDING_FILE)
        # Every literal piece of every shipped sentence, around its {names}.
        fragments = {
            literal.strip()
            for name in MENU_TABLES
            for text in vars(getattr(shipped, name)).values()
            for literal, _field, _spec, _conversion in string.Formatter().parse(text)
        }
        for board, lines in menus.items():
            for line in lines:
                for field in ("plain", "cost"):
                    with self.subTest(board=board, letter=line["letter"], field=field):
                        words = str(line[field])
                        # The engine's own name for an option it does not
                        # word, and an empty cost, are not the menu's words.
                        if not words or words == str(line["letter"]).capitalize():
                            continue
                        self.assertRegex(words, LINE_START)
                        # What fills the sentences: names, numbers, dice.
                        # The engine's own distance ("2 hexes") fills {distance}.
                        filling = ENGINE_DISTANCE.sub("", FIXED_KEY.sub("", words))
                        self.assertFalse(
                            [
                                fragment
                                for fragment in fragments
                                if len(fragment) > 3 and fragment in filling
                            ],
                            words,
                        )
                        # A join written in code ("{line}, {standing}") leaves
                        # its punctuation, which no filling carries.
                        self.assertFalse(JOIN_PUNCTUATION & set(filling), words)
