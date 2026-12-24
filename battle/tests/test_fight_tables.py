"""Every table the engine rolls against is on a rules page, and agrees (#370).

A Game Master with the rules pages and dice should get the engine's numbers.
Two things could break that: a page and the engine drifting apart, and the
engine gaining a roll or a number no page states. This module guards the
tables #370 added against the first and the whole engine against the second.
The tables that were on a page already are guarded where they were:
``test_rules_drift.py``, ``test_dice_fidelity.py`` and, for the weapon, armour
and skill tables, ``characters/tests/``.

``fight-tables.toml`` names the page of each roll and number.
"""

import ast
import itertools
import math
import re
import tomllib
from dataclasses import replace
from functools import cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import tarmar_engine
import tarmar_rules
from django.test import SimpleTestCase
from tarmar_engine.magic import RollUnderRule
from tarmar_engine.movement import in_hand_to_hand, legal_destinations
from tarmar_engine.profile import TarmarProfile
from tarmar_engine.reactions import TarmarReactions
from tarmar_engine.resolution import applied_armour_stops
from tarmar_rules import combat as combat_rules

from battle import services
from battle.adaptation import beast_attack, beast_movement_modifier
from battle.engine import combat_math, engine, hexes
from battle.engine.state import (
    BARE_HANDED_DAMAGE_TABLE,
    BODY_POOL,
    BattleState,
    CombatantState,
    RunawayState,
    WeaponState,
    bare_handed_damage,
)
from battle.spells import DODGE_DEX_CHECK_PENALTY, SPELLS
from characters.combat import OFF_BALANCE_PENALTY
from characters.equipment_rules import equipment_catalog
from characters.models import Character, board_can_seat_weapon
from characters.weapon_skill import (
    ARCHERY_SKILL,
    resolve_weapon_skill,
    weapon_skill_name,
)
from common.signed_numbers import signed
from reference.markdown_tables import table_rows_under_heading
from reference.paths import DEFAULT_CANON_DIR, PUBLIC_RULES_DIR
from reference.tests.test_rules_links import rendered_page, target_of

from .magic_fixtures import DEFAULT_MAGIC_RULES
from .rulings_words import SHIPPED_WORDS
from .test_engine import ScriptedRoller, duel_state
from .test_state import make_combatant

FIGHT_TABLES_FILE = Path(__file__).parent / "fight-tables.toml"
FIGHT_TABLES: dict[str, Any] = tomllib.loads(FIGHT_TABLES_FILE.read_text())

PUBLIC_RULES_PATH = "public-rules"
ACTION_OPTIONS = "combat/action-options"
ATTACK_ROLLS = f"{ACTION_OPTIONS}/attack-rolls"
MODIFIERS = f"{ACTION_OPTIONS}/dex-adjustments"
SITUATIONS = f"{ACTION_OPTIONS}/special-combat-situations"
GRAPPLING = f"{ACTION_OPTIONS}/hand-to-hand-and-grappling"
TURN_SEQUENCE = "combat/turn-sequence"
INJURY = "characters/injury-thresholds-death"
WEAPONS = "equipment/weapons"
CASTING = "magic/casting-spells"
SPELL_PAGE = "magic/spell-descriptions"


#: What a strong casting roll's Heal gives Body, and what a Shield spell takes
#: off the DEX of a spell aimed at its wearer (Spencer's rulings on D3 and D5,
#: #372). FriendSpellsTest holds the engine to both.
STRONG_HEAL_BODY = 1
SHIELD_OFF_AIM = 1


def page_text(page: str) -> str:
    """A public rules page's markdown, by its path without the suffix."""
    return (PUBLIC_RULES_DIR / f"{page}.md").read_text()


def prose(page: str) -> str:
    """A page's markdown with every run of white space made one space."""
    return " ".join(page_text(page).split())


def default_canon_runaway() -> str:
    """The default canon's own Runaway page, as :func:`prose` gives a public one."""
    page = DEFAULT_CANON_DIR / "magic-mechanics" / "runaway.md"
    return " ".join(page.read_text().replace("**", "").split())


def body_rows(page: str, heading: str) -> list[list[str]]:
    """The rows of the first table under ``heading``, its header dropped."""
    return table_rows_under_heading(page_text(page), heading)[1:]


def number(cell: str) -> int:
    """The signed whole number a cell holds, whichever minus it is typed with."""
    return int(cell.replace("−", "-"))


def spell_name(key: str) -> str:
    """A catalog spell's name as the page's table has it: the element left off."""
    spell = SPELLS[key]
    if spell.element is not None:
        return spell.name.split()[-1]
    return "Shield (Protection)" if spell.name == "Shield" else spell.name


def run_action(
    state: BattleState, action: str, actor: CombatantState, *faces: list[int]
) -> list[dict]:
    """Have ``actor`` take one of the runner's actions; the events it logs."""
    events: list[dict] = []
    runner = engine.TurnRunner(state, ScriptedRoller(list(faces)), events.append)
    getattr(runner, action)(actor)
    return events


def attacked(events: list[dict]) -> list[int]:
    """The figures the logged attacks were aimed at, one entry for each attack."""
    return [
        event["payload"]["target"]
        for event in events
        if event["event_type"] == "action" and "attack_roll" in event["payload"]
    ]


class SpellTablesTest(SimpleTestCase):
    """spell-descriptions.md's Spells in a Fight, casting-spells.md's aim table."""

    def setUp(self) -> None:
        self.rows = {
            row[0]: (row[1], row[2])
            for row in body_rows(SPELL_PAGE, "## Spells in a Fight")
        }

    def _documented(self, key: str) -> tuple[str, str]:
        """The effect and armour cells the catalog's numbers call for."""
        spell = SPELLS[key]
        if spell.heals:
            return (
                f"Restores {spell.damage} Fatigue, and on a strong casting roll "
                f"{STRONG_HEAL_BODY} Body too, never past the full amount",
                "—",
            )
        if spell.damage is not None:
            pool = "Body" if spell.damage_pool == BODY_POOL else "Fatigue"
            armour = "No help" if spell.ignores_armour else "Its stops come off"
            if getattr(spell, "burst", None) is not None:
                return (
                    f"{spell.damage} damage to {pool} in the hex it lands in, half "
                    "that around it: see [The Ball](#the-ball)",
                    armour,
                )
            return f"{spell.damage} damage to {pool}", armour
        if spell.tn_bonus:
            return (
                f"+{spell.tn_bonus} to the Target Number, and {SHIELD_OFF_AIM} off "
                "the DEX an aimed spell is rolled against",
                "—",
            )
        return f"−{spell.attacker_penalty} to hit the caster", "—"

    def test_every_spell_with_a_number_is_in_the_table_as_the_engine_has_it(self):
        expected = {
            spell_name(key): self._documented(key)
            for key, spell in SPELLS.items()
            if not spell.generic_counter
        }
        self.assertEqual(self.rows, expected)

    def test_armour_helps_by_how_a_spell_reaches_you(self):
        """Spencer's ruling on #403: the page's three groups, against what a
        figure in armour and with a shield stops of each damaging spell."""
        page = prose(SPELL_PAGE)
        groups = re.findall(r"- \*\*([^*]+)\*\* \(([^)]+)\): (.+?)\. ", page)
        told = {
            spell: "no help" not in answer
            for _reaches, spells, answer in groups
            for spell in spells.split(", ")
        }
        self.assertEqual(
            [reaches for reaches, _spells, _answer in groups],
            [
                "Thrown at you",
                "All round you at once",
                "On your body or mind directly",
            ],
        )
        self.assertIn("stops come off, and your shield's with them", groups[0][2])
        wearer = make_combatant(2, q=0, r=0, stops=7, shield_stops=2)
        stopped = {
            spell_name(key): combat_math.stops_against_spell(spell, wearer)
            for key, spell in SPELLS.items()
            if spell.damage is not None and not spell.heals
        }
        self.assertEqual(
            stopped, {spell: 7 if helps else 0 for spell, helps in told.items()}
        )

    def test_wound_takes_body_and_leaves_fatigue(self):
        self.assertIn(
            "straight from Body and leaves Fatigue alone",
            prose(SPELL_PAGE),
        )
        state = duel_state()
        caster, target = state.by_id(1), state.by_id(2)
        caster.mana = caster.max_mana = 3
        caster.spells, caster.spell_skill_levels = ["wound"], {"wound": 1}
        caster.chosen_spell, caster.chosen_target = "wound", 2
        engine.TurnRunner(
            state, ScriptedRoller([[3, 3, 3], [5]]), lambda _: None
        ).cast_spell(caster)
        self.assertEqual(target.body, target.max_body - 5)
        self.assertEqual(target.fatigue, target.max_fatigue)

    def test_a_dodge_spoils_the_aim_by_what_the_pages_say(self):
        """Spencer's ruling on D6, #372: Dodge works against aimed spells."""
        stated = re.search(
            r"takes DODGE\*\* is harder to aim at: take (\d+) off the DEX you roll "
            r"against\. With DEX (\d+) you need 3d6 ≤ (\d+)",
            prose(CASTING),
        )
        assert stated is not None
        less, dexterity, needed = (int(group) for group in stated.groups())
        self.assertEqual(less, DODGE_DEX_CHECK_PENALTY)
        self.assertEqual(self._aim_target(), dexterity)
        self.assertEqual(self._aim_target(dodging=True), needed)
        self.assertEqual(self._aim_target(defending=True), dexterity)
        effects = {
            row[2]: row[3] for row in body_rows(SITUATIONS, "## Defending and Dodging")
        }
        self.assertEqual(number(effects["Aimed spells"].split()[0]), -less)
        self.assertIn(
            f"{less} off a caster's roll to aim a spell at you", prose(ACTION_OPTIONS)
        )

    def test_mastery_does_not_lower_the_cost(self):
        """Spencer's ruling on D7, #372: no discount until there are numbers."""
        page = prose("magic/spell-mastery")
        self.assertIn(
            "a spell costs mana equal to its own level at every mastery", page
        )
        self.assertNotRegex(page, r"(?i)reduced")
        spell = SPELLS["fire_bolt"]
        for mastery in range(1, 6):
            state = duel_state()
            caster = state.by_id(1)
            caster.mana = caster.max_mana = 9
            caster.spells = ["fire_bolt"]
            caster.spell_skill_levels = {"fire_bolt": mastery}
            caster.chosen_spell, caster.chosen_target = "fire_bolt", 2
            run_action(state, "cast_spell", caster)
            self.assertEqual(caster.mana, 9 - spell.level, mastery)

    def test_the_anchor_roll_is_the_same_however_long_a_runaway_lasts(self):
        """Spencer's ruling on D19, #372: no round's roll is harder than the last."""
        page = prose("magic/runaway")
        stated = re.search(
            r"\*\*Anchor Roll:\*\*.*?rolling (\d+d\d+) ≤ (\w+)\. "
            r"The roll is the same every round, however long the Runaway has "
            r"lasted: the Runaway itself never makes it harder\.(.*)",
            page,
        )
        assert stated is not None, page
        self.assertNotIn("harder", stated.group(3))
        canon_page = default_canon_runaway()
        self.assertIn(
            "The Runaway itself never makes the Anchor Roll harder, however long "
            "it has lasted.",
            canon_page,
        )
        self.assertEqual(canon_page.count("harder"), 1, "nothing says otherwise")
        runaway = DEFAULT_MAGIC_RULES.runaway
        assert runaway is not None
        self.assertEqual(
            runaway.self_anchor,
            RollUnderRule(dice=stated.group(1), attribute=stated.group(2)),
        )
        targets = [self._anchor_target(turns_running=turns) for turns in (0, 1, 9)]
        self.assertEqual(targets, [12] * 3)

    @staticmethod
    def _anchor_target(
        *, turns_running: int = 1, helping: bool = False, **state_of_mage: object
    ) -> int:
        """What a mage's Anchor Roll needs, its other fields as given.

        A WIS 12 caster rolls for its own Runaway, or, ``helping``, an INT 12
        mage for another's.
        """
        state = duel_state()
        mage = state.by_id(1)
        caster = state.by_id(2) if helping else mage
        mage.wisdom, mage.intelligence = (3, 12) if helping else (12, 3)
        mage.mana = mage.max_mana = 9
        mage.chosen_anchor = caster.combatant_id
        for field, value in state_of_mage.items():
            setattr(mage, field, value)
        caster.runaway = RunawayState(
            spell_key="fire_missile", original_cost=1, turns_running=turns_running
        )
        events: list[dict] = []
        runner = engine.TurnRunner(
            state,
            ScriptedRoller([[10, 10] if helping else [6, 6, 6]]),
            events.append,
            profile=TarmarProfile(magic=DEFAULT_MAGIC_RULES),
        )
        runner.anchor_runaway(mage)
        (anchor,) = [e["payload"] for e in events if e["event_type"] == "roll"]
        return anchor["target_number"]

    def test_what_a_caster_s_own_state_takes_off_the_anchor_roll(self):
        """Spencer's ruling on the Anchor Roll, #372: being hurt or off-balance
        counts against it."""
        pools: dict[str, Any] = {
            "fatigue": 40,
            "max_fatigue": 40,
            "body": 30,
            "max_body": 30,
        }
        half = [{"fatigue": 20}, {"fatigue": 6}, {"body": 15}, {"body": 6}]
        nearly_out = [{"fatigue": 5}, {"fatigue": 1}, {"body": 5}, {"body": 1}]
        states = {
            "Hurt, with Fatigue or Body down to half": half,
            "Hurt, with Fatigue or Body between 1 and 5": nearly_out,
            "Off-balance": [{"off_balance": True}],
        }
        rows = {
            re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", row[0]): number(row[1])
            for row in body_rows("magic/runaway", "# Runaway")
        }
        self.assertEqual(set(rows), set(states))
        unhurt = self._anchor_target(**pools)
        self.assertEqual(unhurt, 12)
        for label, examples in states.items():
            for fields in examples:
                with self.subTest(label=label, **fields):
                    target = self._anchor_target(**{**pools, **fields})
                    self.assertEqual(unhurt - target, rows[label])
        odd_pools: dict[str, Any] = {
            "fatigue": 41,
            "max_fatigue": 41,
            "body": 31,
            "max_body": 31,
        }
        for starting, edges in (
            (pools, [{"fatigue": 21}, {"body": 16}]),
            (odd_pools, [{"fatigue": 21}, {"body": 16}]),
        ):
            for fields in edges:
                with self.subTest("just above half", **{**starting, **fields}):
                    self.assertEqual(
                        self._anchor_target(**{**starting, **fields}), unhurt
                    )
        for fields in ({"fatigue": 20}, {"body": 15}):
            with self.subTest("half of an odd pool rounds down", **fields):
                target = self._anchor_target(**{**odd_pools, **fields})
                self.assertEqual(
                    unhurt - target, rows["Hurt, with Fatigue or Body down to half"]
                )
        both_hurt = self._anchor_target(**{**pools, "fatigue": 20, "body": 5})
        self.assertEqual(unhurt - both_hurt, 2, "only the worse of the two counts")
        example = re.search(
            r"With WIS (\d+), Fatigue at half and off-balance, you need (\d+) or less",
            prose("magic/runaway"),
        )
        assert example is not None
        self.assertEqual(int(example.group(1)), unhurt)
        self.assertEqual(
            self._anchor_target(**{**pools, "fatigue": 20, "off_balance": True}),
            int(example.group(2)),
        )
        self.assertIn(
            "3d6 against Wisdom less the same injury and off-balance penalties a "
            "casting takes",
            default_canon_runaway(),
        )

    def test_a_helper_loses_what_the_caster_would(self):
        """The same penalties come off another mage's attempt (#372)."""
        self.assertIn(
            "Being hurt or off-balance counts against the helper just as it counts "
            "against a caster's own Anchor Roll",
            prose("magic/runaway"),
        )
        self.assertIn(
            "2d10 against Intelligence, less the same penalties",
            default_canon_runaway(),
        )
        pools: dict[str, Any] = {
            "fatigue": 40,
            "max_fatigue": 40,
            "body": 30,
            "max_body": 30,
        }
        for fields, lost in (
            ({}, 0),
            ({"fatigue": 20}, 1),
            ({"body": 5}, 2),
            ({"off_balance": True}, 2),
            ({"fatigue": 20, "off_balance": True}, 3),
        ):
            with self.subTest(**fields):
                mage = {**pools, **fields}
                self.assertEqual(self._anchor_target(helping=True, **mage), 12 - lost)
                self.assertEqual(self._anchor_target(**mage), 12 - lost)
        for turns in (0, 9):
            self.assertEqual(
                self._anchor_target(helping=True, turns_running=turns), 12, turns
            )

    def test_the_continuing_spells_are_named(self):
        self.assertIn("Shield and Blur are continuing spells", prose(SPELL_PAGE))
        self.assertEqual(
            {spell.name for spell in SPELLS.values() if spell.continuing},
            {"Shield", "Blur"},
        )

    def test_the_aim_table_names_every_damaging_spell(self):
        documented = {
            name: cells[1] == "Yes"
            for cells in body_rows(CASTING, "## Aiming a Spell")
            for name in cells[0].split(", ")
        }
        expected = {
            spell_name(key): spell.targeted
            for key, spell in SPELLS.items()
            if spell.damage is not None and not spell.heals
        }
        self.assertEqual(documented, expected)

    def _aim_target(self, **defender_fields: object) -> int:
        """The number a Fire Missile is aimed against at this defender."""
        state = duel_state()
        caster, defender = state.by_id(1), state.by_id(2)
        caster.mana = caster.max_mana = 1
        caster.spells, caster.spell_skill_levels = ["fire_missile"], {"fire_missile": 1}
        caster.chosen_spell, caster.chosen_target = "fire_missile", 2
        for field, value in defender_fields.items():
            setattr(defender, field, value)
        events = run_action(state, "cast_spell", caster)
        (aim,) = [e for e in events if e["payload"].get("purpose") == "spell aim"]
        self.assertEqual(caster.mana, 0)
        return aim["payload"]["target_number"]

    def _cast_at_hex(
        self, target_hex: tuple[int, int], *aim_faces: int, **target_fields: object
    ) -> tuple[BattleState, list[dict]]:
        """A Fire Missile cast at a hex by figure 1, with figure 2 beside it."""
        state = duel_state()
        caster, target = state.by_id(1), state.by_id(2)
        caster.mana = caster.max_mana = 1
        caster.spells, caster.spell_skill_levels = ["fire_missile"], {"fire_missile": 1}
        caster.chosen_spell, caster.chosen_target = "fire_missile", None
        caster.chosen_letter = "r"
        setattr(caster, "chosen_target_hex", target_hex)
        for field, value in target_fields.items():
            setattr(target, field, value)
        events: list[dict] = []
        engine.TurnRunner(
            state, ScriptedRoller([[3, 3, 3], list(aim_faces), [4]]), events.append
        ).cast_spell(caster)
        self.assertEqual(caster.mana, 0, "the cost is the same")
        return state, events

    @staticmethod
    def _struck(events: list[dict]) -> list[int]:
        return [e["payload"]["target"] for e in events if e["event_type"] == "damage"]

    def test_a_spell_may_be_aimed_at_any_hex_on_the_board(self):
        """Spencer's ruling on #365."""
        self.assertIn(
            "any hex on the board, however far off and however many enemies there "
            "are: an empty hex, a friend's, or your own",
            prose(CASTING),
        )
        radius = duel_state().arena_radius
        span = range(-radius, radius + 1)
        board = [(q, r) for q in span for r in span if hexes.in_arena((q, r), radius)]
        for target_hex in board:
            _state, events = self._cast_at_hex(target_hex, 3, 3, 3)
            (aim,) = [e for e in events if e["payload"].get("purpose") == "spell aim"]
            self.assertEqual(aim["payload"].get("target_hex"), list(target_hex))
            self.assertEqual(aim["payload"]["target_number"], 12, target_hex)

    def test_whom_a_spell_aimed_at_a_hex_strikes(self):
        (_, at_an_enemy), (_, at_a_hex) = body_rows(CASTING, "**Aim where you like.**")
        self.assertEqual(at_an_enemy, "That enemy")
        self.assertIn("friend, enemy or you, standing or unconscious", at_a_hex)
        self.assertIn("If nobody is there, nobody", at_a_hex)
        self.assertEqual(
            WhenYourActionComesTest()._row_says("the hex you aimed a spell at"),
            "The spell goes at that hex all the same",
        )
        for fields in ({}, {"team": "near"}, {"conscious": False}):
            _state, events = self._cast_at_hex((1, 0), 3, 3, 3, **fields)
            self.assertEqual(self._struck(events), [2], fields)
        _state, events = self._cast_at_hex((0, 0), 3, 3, 3)
        self.assertEqual(self._struck(events), [1], "the caster's own hex")
        _state, events = self._cast_at_hex((-3, 0), 3, 3, 3)
        self.assertEqual(self._struck(events), [], "the enemy beside it is not struck")
        _state, events = self._cast_at_hex((1, 0), 6, 6, 6)
        self.assertEqual(self._struck(events), [], "a miss strikes nobody")

    def test_aiming_at_a_dodgers_hex_is_as_hard(self):
        page = prose(CASTING)
        self.assertIn("as hard to aim at the hex the target stands in", page)
        self.assertIn("fallen unconscious no longer dodges", page)
        targets = []
        for fields in (
            {},
            {"dodging": True},
            {"dodging": True, "conscious": False},
        ):
            _state, events = self._cast_at_hex((1, 0), 3, 3, 3, **fields)
            (aim,) = [e for e in events if e["payload"].get("purpose") == "spell aim"]
            targets.append(aim["payload"]["target_number"])
        self.assertEqual(targets, [12, 12 - DODGE_DEX_CHECK_PENALTY, 12])

    def test_what_the_page_says_makes_no_difference_to_an_aim_makes_none(self):
        page = prose(CASTING)
        plain = self._aim_target()
        self.assertEqual(plain, 12, "3d6 ≤ the caster's own DEX")
        for phrase, fields in {
            "how far away the target is": {"q": 6},
            "striking from the side or the rear": {"facing": 0},
            "the target's DEX, and the bonus its shield gives": {
                "dexterity": 18,
                "shield_bonus": 3,
            },
            "- Blur": {"active_spells": ["blur"]},
        }.items():
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, page)
                self.assertEqual(self._aim_target(**fields), plain)

    def test_a_spell_that_misses_has_cost_its_mana(self):
        self.assertIn(
            "A spell that forms and then misses has still cost its mana", prose(CASTING)
        )
        # 18 misses any DEX under it; _aim_target asserts the mana is gone.
        state = duel_state()
        caster = state.by_id(1)
        caster.mana = caster.max_mana = 1
        caster.spells, caster.spell_skill_levels = ["fire_missile"], {"fire_missile": 1}
        caster.chosen_spell, caster.chosen_target = "fire_missile", 2
        events: list[dict] = []
        engine.TurnRunner(
            state, ScriptedRoller([[3, 3, 3], [6, 6, 6]]), events.append
        ).cast_spell(caster)
        self.assertEqual(caster.mana, 0)
        self.assertEqual(state.by_id(2).fatigue, state.by_id(2).max_fatigue)

    def test_an_unconscious_casters_spells_end_in_phase_two(self):
        self.assertIn(
            "An unconscious caster cannot renew, so their spells end in the next "
            "Phase 2",
            prose(CASTING),
        )
        state = duel_state()
        caster = state.by_id(1)
        caster.mana, caster.active_spells, caster.conscious = 9, ["blur"], False
        engine.TurnRunner(state, ScriptedRoller(), lambda _: None).phase_renew_spells()
        self.assertEqual(caster.active_spells, [])


class WeaponLengthTest(SimpleTestCase):
    """What long, medium and short weapons do, and STEP INSIDE (#369)."""

    LENGTH, STEPPING = "## Weapon Length", "### Stepping Inside"
    OPTION = "STEP INSIDE"

    def setUp(self) -> None:
        self.page = prose(SITUATIONS)

    @staticmethod
    def _armed(item_id: str, length: str | None) -> WeaponState:
        """One of the catalog's weapons, of this length, or of none."""
        weapon = services._catalog_weapon(item_id)
        setattr(weapon, "length", length)
        return weapon

    def _to_hit(self, weapon: WeaponState, *, inside: bool, at: int = 2) -> int | None:
        """The bonus of a blow with ``weapon``, or ``None`` for no blow."""
        state = duel_state()
        state.combatants.append(make_combatant(3, q=0, r=1))
        striker, partner = state.by_id(1), state.by_id(2)
        striker.weapon, striker.chosen_target = weapon, at
        striker.chosen_letter = "j"
        if inside:
            striker.hth_with, partner.hth_with = [2], [1]
        events = run_action(state, "_execute_option", striker, [10])
        blows = [e["payload"] for e in events if "attack_roll" in e["payload"]]
        return blows[0]["to_hit_bonus"] if blows else None

    def test_what_each_length_does_at_each_distance(self):
        rows = {row[0]: row[1:] for row in body_rows(SITUATIONS, self.LENGTH)}
        weapons = {
            "Long": self._armed("great_sword", "long"),
            "Medium": self._armed("broadsword", "medium"),
            "Short, or bare hands": self._armed("dagger", "short"),
        }
        self.assertEqual(set(rows), set(weapons))
        for length, weapon in weapons.items():
            outside, inside = rows[length]
            with self.subTest(length=length):
                self.assertEqual(outside, "Strikes as usual")
                usual = self._to_hit(weapon, inside=False)
                assert usual is not None
                found = self._to_hit(weapon, inside=True)
                if found is None:
                    self.assertEqual(inside, "Can't strike anyone")
                else:
                    self.assertEqual(inside, f"{signed(found - usual)} to hit")

    def test_a_long_weapon_inside_strikes_no_neighbour_either(self):
        self.assertIn("or anyone else beside you", self.page)
        sword = self._armed("great_sword", "long")
        self.assertIsNotNone(self._to_hit(sword, inside=False, at=3))
        self.assertIsNone(self._to_hit(sword, inside=True, at=3))
        answers = [
            answer
            for situation, answer in body_rows(
                ACTION_OPTIONS, "## When Your Action Comes"
            )
            if "before you could strike with a long weapon" in situation
        ]
        self.assertEqual(answers, ["The blow is lost"])

    def test_a_long_weapon_inside_does_not_parry(self):
        self.assertIn("nor a long weapon once you are in hand-to-hand", self.page)
        bonuses = []
        for length in ("medium", "long"):
            defender = make_combatant(2, defending=True, hth_with=[1])
            defender.weapon = self._armed("broadsword", length)
            setattr(defender, "weapon_parry_level", 3)
            bonuses.append(
                combat_math.attack_numbers(make_combatant(1), defender).target_number
            )
        self.assertEqual(bonuses[0] - bonuses[1], 3)

    def _option(self) -> str:
        """The engine's key for STEP INSIDE."""
        keys = [
            key
            for options in vars(engine.actions).values()
            if isinstance(options, dict)
            for key, name in options.items()
            if name == self.OPTION
        ]
        self.assertTrue(keys, f"the engine has no {self.OPTION} yet")
        return keys[0]

    def _step(
        self, state: BattleState, *faces: list[int], stepper_id: int = 1
    ) -> tuple[int, bool]:
        """A figure steps inside figure 2: the blows it drew, and if it is in."""
        stepper = state.by_id(stepper_id)
        stepper.chosen_letter, stepper.chosen_target = self._option(), 2
        events = run_action(state, "_execute_option", stepper, *faces)
        self.assertTrue(
            all(
                e["actor"] != stepper.name
                for e in events
                if "attack_roll" in e["payload"]
            ),
            "no attack is made with it",
        )
        return len(attacked(events)), stepper.hth_with == [2]

    def _approach(self, **enemy_fields: object) -> BattleState:
        """Figure 1 with a dagger in front of figure 2's Great Sword."""
        state = duel_state()
        state.by_id(1).weapon = self._armed("dagger", "short")
        enemy = state.by_id(2)
        enemy.weapon = self._armed("great_sword", "long")
        for field, value in enemy_fields.items():
            setattr(enemy, field, value)
        return state

    def test_stepping_inside_draws_a_blow_that_may_stop_it(self):
        self.assertIn(
            "| y | STEP INSIDE | Shift/still |",
            re.sub(" +", " ", page_text(ACTION_OPTIONS)),
        )
        self.assertIn("If it misses, or your armour stops all of it", self.page)
        self.assertIn("you are stopped and stay at weapon's length", self.page)
        miss, hit = [2], [19]
        self.assertEqual(self._step(self._approach(), miss), (1, True))
        self.assertEqual(self._step(self._approach(), hit, [4, 4, 4]), (1, False))
        armoured = self._approach()
        armoured.by_id(1).stops = 60
        self.assertEqual(self._step(armoured, hit, [4, 4, 4]), (1, True))

    def test_when_the_enemy_gets_no_free_attack(self):
        self.assertIn(
            "if the enemy is down, unconscious, held in a grapple or already in "
            "hand-to-hand with someone else, if you aren't in one of the hexes in "
            "front of it, or if it has already made one this turn",
            self.page,
        )
        for fields in (
            {"prone": True},
            {"grappled_by": 3},
            {"hth_with": [3]},
            {"facing": 0},
        ):
            with self.subTest(**fields):
                state = self._approach(**fields)
                third = make_combatant(3, q=2, r=0)
                third.hth_with = [2] if "hth_with" in fields else []
                state.combatants.append(third)
                self.assertEqual(self._step(state), (0, True))
        crowded = self._approach(facing=3)
        second = make_combatant(3, q=1, r=-1)
        second.weapon = self._armed("dagger", "short")
        crowded.combatants.append(second)
        self.assertIn(second.position, crowded.by_id(2).front_hexes)
        self.assertEqual(self._step(crowded, [2]), (1, True))
        self.assertEqual(self._step(crowded, stepper_id=3), (0, True))

    def test_nobody_steps_inside_a_weapon_that_is_not_longer(self):
        self.assertIn("If an enemy next to you has a longer weapon", self.page)
        self.assertIn("nobody can step inside a beast", self.page)
        self.assertIn(
            "Nobody steps inside a figure holding a weapon with no length", self.page
        )
        enemies = {
            "the same length": {"weapon": self._armed("dagger", "short")},
            "no length": {"weapon": self._armed("longbow", None)},
            "a beast": {"is_beast": True},
        }
        for label, fields in enemies.items():
            with self.subTest(label):
                self.assertEqual(self._step(self._approach(**fields)), (0, False))

    def test_the_free_attack_counts_for_forced_retreat(self):
        self.assertIn(
            "The free attack counts for [Forced Retreat](#forced-retreat)", self.page
        )
        state = self._approach()
        self._step(state, [19], [4, 4, 4])
        self.assertTrue(state.by_id(2).dealt_physical_hit_this_turn)


class FriendSpellsTest(SimpleTestCase):
    """Heal and Shield on a friend (Spencer's rulings on D3 and D5, #372)."""

    CASTER, FRIEND, ENEMY = 1, 2, 3

    def setUp(self) -> None:
        self.page = prose(SPELL_PAGE)

    def _state(self) -> BattleState:
        """A caster with a friend beside it, and an enemy mage beside neither."""
        state = duel_state()
        state.combatants.append(make_combatant(self.ENEMY, q=-3, r=0))
        for figure in state.combatants:
            figure.team = "far" if figure.combatant_id == self.ENEMY else "near"
            figure.mana = figure.max_mana = 20
            figure.intelligence = figure.wisdom = 12
            figure.spells = ["heal", "shield", "fire_missile", "fire_ball", "wound"]
            figure.spell_skill_levels = dict.fromkeys(figure.spells, 1)
        return state

    def _cast(
        self,
        state: BattleState,
        caster_id: int,
        spell: str,
        target_id: int | None,
        *rolls: list[int],
        target_hex: tuple[int, int] | None = None,
    ) -> list[dict]:
        caster = state.by_id(caster_id)
        caster.chosen_letter, caster.chosen_spell = "r", spell
        caster.chosen_target = target_id
        setattr(caster, "chosen_target_hex", target_hex)
        events: list[dict] = []
        engine.TurnRunner(
            state,
            ScriptedRoller(list(rolls) or [[3, 4, 4], [3, 3, 3]]),
            events.append,
            profile=TarmarProfile(magic=DEFAULT_MAGIC_RULES),
        ).cast_spell(caster)
        return events

    def _aimed_at(self, state: BattleState, **aim: Any) -> int:
        """The DEX the enemy's Missile is rolled against at the friend."""
        events = self._cast(
            state, self.ENEMY, "fire_missile", aim.pop("target_id", self.FRIEND), **aim
        )
        (roll,) = [e for e in events if e["payload"].get("purpose") == "spell aim"]
        return roll["payload"]["target_number"]

    def _renewed(self, state: BattleState) -> None:
        engine.TurnRunner(state, ScriptedRoller(), lambda _: None).phase_renew_spells()

    def test_heal_restores_the_friend_beside_the_caster(self):
        self.assertIn("a friend in a hex next to you, conscious or not", self.page)
        for conscious in (True, False):
            state = self._state()
            friend = state.by_id(self.FRIEND)
            friend.fatigue, friend.conscious = 10, conscious
            self._cast(state, self.CASTER, "heal", self.FRIEND, [3, 4, 4], [5])
            self.assertEqual(friend.fatigue, 15, conscious)
            caster = state.by_id(self.CASTER)
            caster.fatigue = 10
            self._cast(state, self.CASTER, "heal", self.CASTER, [3, 4, 4], [5])
            self.assertEqual((caster.fatigue, friend.fatigue), (15, 15))

    def test_a_strong_roll_heals_body_too(self):
        self.assertIn(
            "the Game Master settles which casting rolls are strong", self.page
        )

        def strong(total: int) -> bool:
            tier = DEFAULT_MAGIC_RULES.success_tier(total)
            return tier is not None and tier.effect_bonus > 0

        kinds = {strong(total) for total in range(3, 12)}
        self.assertEqual(kinds, {True, False})
        for total in range(3, 12):
            state = self._state()
            friend = state.by_id(self.FRIEND)
            friend.fatigue, friend.body = 10, friend.max_body - 2
            faces = [1, 1, 1]
            for die in range(3):
                faces[die] += min(5, total - sum(faces))
            self._cast(state, self.CASTER, "heal", self.FRIEND, faces, [2])
            healed = friend.body - (friend.max_body - 2)
            self.assertEqual(healed, STRONG_HEAL_BODY if strong(total) else 0)

    def test_heal_goes_past_neither_full_amount(self):
        self.assertIn("never past the full amount", self.page)
        state = self._state()
        friend = state.by_id(self.FRIEND)
        friend.fatigue = friend.max_fatigue - 1
        self._cast(state, self.CASTER, "heal", self.FRIEND, [1, 1, 1], [6])
        self.assertEqual(
            (friend.fatigue, friend.body), (friend.max_fatigue, friend.max_body)
        )
        friend.fatigue = 10
        self._cast(state, self.CASTER, "heal", self.FRIEND, [3, 4, 4], [5])
        self.assertEqual(friend.fatigue, 15, "the spell reached the friend")

    def test_a_shield_guards_the_friend_against_blows_and_aimed_spells(self):
        page = prose(CASTING)
        self.assertIn(f"take {SHIELD_OFF_AIM} off the DEX you roll against", page)
        self.assertIn("whether you aim at the target or at its hex", page)
        self.assertIn("This and a Dodge both count", page)
        state = self._state()
        friend, enemy = state.by_id(self.FRIEND), state.by_id(self.ENEMY)
        bare = combat_math.attack_numbers(enemy, friend).target_number
        unshielded = self._aimed_at(state)
        self._cast(state, self.CASTER, "shield", self.FRIEND)
        self.assertEqual(
            combat_math.attack_numbers(enemy, friend).target_number - bare,
            SPELLS["shield"].tn_bonus,
        )
        shielded = unshielded - SHIELD_OFF_AIM
        self.assertEqual(self._aimed_at(state), shielded)
        self.assertEqual(
            self._aimed_at(state, target_id=None, target_hex=friend.position), shielded
        )
        friend.dodging = True
        self.assertEqual(self._aimed_at(state), shielded - DODGE_DEX_CHECK_PENALTY)

    def test_two_shields_count_as_one(self):
        self.assertIn("Two Shields on one figure count as one", self.page)
        state = self._state()
        unshielded = self._aimed_at(state)
        self._cast(state, self.CASTER, "shield", self.FRIEND)
        self._cast(state, self.FRIEND, "shield", self.FRIEND)
        self.assertEqual(self._aimed_at(state), unshielded - SHIELD_OFF_AIM)

    def test_a_shield_takes_nothing_off_a_burst_or_an_unaimed_spell(self):
        self.assertIn("takes nothing off a Ball's burst, or off a spell", self.page)
        taken = []
        for shielded in (False, True):
            state = self._state()
            friend = state.by_id(self.FRIEND)
            if shielded:
                self._cast(state, self.CASTER, "shield", self.FRIEND)
                self.assertEqual(self._aimed_at(state), 12 - SHIELD_OFF_AIM)
            friend.fatigue, friend.body = friend.max_fatigue, friend.max_body
            hit = [[3, 4, 4], [3, 3, 3], [4, 4]]
            self._cast(state, self.ENEMY, "fire_ball", self.FRIEND, *hit)
            self._cast(state, self.ENEMY, "wound", self.FRIEND, [3, 4, 4], [4])
            taken.append((friend.fatigue, friend.body))
        self.assertEqual(taken[0], taken[1])

    def test_a_shield_outlasts_a_walk_and_ends_with_its_casters_mana(self):
        self.assertIn("stays on a friend who walks away", self.page)
        self.assertIn("You pay to renew it", self.page)
        state = self._state()
        caster, friend = state.by_id(self.CASTER), state.by_id(self.FRIEND)
        unshielded = self._aimed_at(state)
        self._cast(state, self.CASTER, "shield", self.FRIEND)
        friend.position = (4, 0)
        before = (caster.mana, friend.mana)
        self._renewed(state)
        self.assertEqual(
            (caster.mana, friend.mana), (before[0] - SPELLS["shield"].level, before[1])
        )
        self.assertEqual(self._aimed_at(state), unshielded - SHIELD_OFF_AIM)
        caster.mana = 0
        self._renewed(state)
        self.assertEqual(self._aimed_at(state), unshielded)

    def test_a_shield_on_a_friend_ends_at_once_when_its_caster_falls(self):
        self.assertIn(
            "A Shield (Protection) on a friend ends at once when its caster falls",
            prose(CASTING),
        )
        self.assertIn("when you fall, or when the two of you are no", self.page)
        state = self._state()
        unshielded = self._aimed_at(state)
        self._cast(state, self.CASTER, "shield", self.FRIEND)
        self.assertEqual(self._aimed_at(state), unshielded - SHIELD_OFF_AIM)
        caster = state.by_id(self.CASTER)
        caster.fatigue = 1
        hit_for_six = [[3, 4, 4], [3, 3, 3], [6]]
        self._cast(state, self.ENEMY, "fire_missile", self.CASTER, *hit_for_six)
        self.assertFalse(caster.conscious)
        self.assertEqual(self._aimed_at(state), unshielded)

    def _felled(self, **pools: int) -> BattleState:
        """The friend down, with these pools."""
        state = self._state()
        friend = state.by_id(self.FRIEND)
        friend.conscious, friend.prone = False, True
        for pool, value in pools.items():
            setattr(friend, pool, value)
        return state

    def test_heal_wakes_a_friend_when_nothing_else_keeps_them_down(self):
        self.assertIn("Heal wakes a friend", self.page)
        injury = prose(INJURY)
        self.assertIn("leaves nothing that keeps them down", injury)
        self.assertIn("The Game Master may keep a figure down", injury)
        self.assertIn("Fatigue above 0. - Body above 0. - Mana that no", injury)
        weak_roll = [3, 4, 4]
        for label, pools, wakes in (
            ("Fatigue passes 0", {"fatigue": 0}, True),
            ("Fatigue still below 0", {"fatigue": -8}, False),
            ("no Body left", {"fatigue": 0, "body": 0}, False),
        ):
            with self.subTest(label):
                state = self._felled(**pools)
                friend = state.by_id(self.FRIEND)
                self._cast(state, self.CASTER, "heal", self.FRIEND, weak_roll, [5])
                self.assertEqual(friend.fatigue, pools["fatigue"] + 5, "healed")
                self.assertEqual(friend.conscious, wakes)
                self.assertTrue(friend.prone, "lying where it fell")

    def test_a_woken_friend_acts_from_the_next_turn(self):
        self.assertIn(
            "You can act from the next turn, not the one you were healed in",
            prose(INJURY),
        )
        state = self._felled(fatigue=0)
        friend = state.by_id(self.FRIEND)
        friend.weapon = WeaponState()
        self._cast(state, self.CASTER, "heal", self.FRIEND, [3, 4, 4], [5])
        acted: list[str] = []

        def noted(runner: engine.TurnRunner, figure: CombatantState) -> None:
            acted.append(figure.name)

        runner = engine.TurnRunner(state, ScriptedRoller(), lambda _: None)
        with mock.patch.object(engine.TurnRunner, "_execute_option", noted):
            runner.phase_actions()
            self.assertTrue(friend.conscious)
            self.assertNotIn(friend.name, acted)
            friend.reset_for_turn()
            runner.phase_actions()
            self.assertIn(friend.name, acted)


class BallTablesTest(SimpleTestCase):
    """spell-descriptions.md's The Ball: whom it strikes and where a miss lands
    (Spencer's ruling on #368)."""

    HEADING = "### The Ball"
    DAMAGE = 9

    def _table(self, first_column: str) -> dict[str, str]:
        """The table of the section whose first column has this heading."""
        section = page_text(SPELL_PAGE).split(self.HEADING, 1)[1]
        lines = section[section.index(f"| {first_column} |") :].splitlines()
        rows: dict[str, str] = {}
        for line in itertools.takewhile(lambda each: each.startswith("|"), lines[2:]):
            situation, answer = (cell.strip() for cell in line.strip("|").split("|"))
            rows[situation] = answer
        return rows

    def _cast(
        self,
        state: BattleState,
        *,
        missed_by: int = 0,
        direction: int = 1,
        dexterity: int = 10,
        target_hex: tuple[int, int] | None = (0, 0),
    ) -> tuple[dict, dict[int, dict]]:
        """Figure 1 casts a Fire Ball; where it burst, and each figure's damage."""
        caster = state.by_id(1)
        caster.dexterity = dexterity
        caster.mana = caster.max_mana = 9
        caster.spells, caster.chosen_spell = ["fire_ball"], "fire_ball"
        caster.spell_skill_levels, caster.chosen_letter = {"fire_ball": 1}, "r"
        setattr(caster, "chosen_target_hex", target_hex)
        aim = dexterity + missed_by
        faces = [min(6, aim - 2), 1, 1]
        faces[1] += min(5, aim - sum(faces))
        faces[2] += aim - sum(faces)
        rolls = [[3, 3, 3], faces, *([[direction]] if missed_by > 0 else []), [4, 5]]
        events: list[dict] = []
        engine.TurnRunner(state, ScriptedRoller(rolls), events.append).cast_spell(
            caster
        )
        bursts = [e["payload"] for e in events if e["payload"].get("burst")]
        self.assertEqual(len(bursts), 1, "a Ball bursts, hit or miss")
        damage = {
            e["payload"]["target"]: e["payload"]
            for e in events
            if e["event_type"] == "damage"
        }
        return bursts[0], damage

    def _crowd(self) -> BattleState:
        """The caster out of the way, a figure in (0, 0), one in each hex round
        it and one two hexes off."""
        state = duel_state()
        around = hexes.neighbors((0, 0))
        places = [(-4, 0), (0, 0), *around, (2, 0)]
        state.combatants = [
            make_combatant(
                identifier, q=q, r=r, fatigue=60, max_fatigue=60, stops=2, team="near"
            )
            for identifier, (q, r) in enumerate(places, start=1)
        ]
        state.by_id(4).team = "far"
        state.by_id(5).conscious = False
        return state

    def test_whom_it_strikes_and_for_how_much(self):
        shares = self._table("Where a figure is")
        self.assertEqual(shares["The hex the Ball lands in"], "All of the damage")
        self.assertEqual(shares["The six hexes around that one"], "Half, rounded down")
        burst, damage = self._cast(self._crowd())
        self.assertEqual(burst["center"], [0, 0])
        self.assertEqual(len(burst["hexes"]), 7)
        self.assertEqual(
            {who: payload["raw"] for who, payload in damage.items()},
            {2: self.DAMAGE, **dict.fromkeys(range(3, 9), self.DAMAGE // 2)},
            "friend and enemy, standing and unconscious; not the one two hexes off",
        )

    def test_no_armour_helps(self):
        """Spencer's ruling on #403, the page's worked example with it."""
        stated = re.search(
            r"No armour helps, and no shield\. Of a roll of (\d+), a figure beside "
            r"the burst takes (\d+), whatever it wears\.",
            prose(SPELL_PAGE),
        )
        assert stated is not None
        rolled, beside = (int(each) for each in stated.groups())
        self.assertEqual(rolled, self.DAMAGE)
        for stops, shield_stops in ((0, 0), (2, 0), (7, 2)):
            with self.subTest(stops=stops, shield_stops=shield_stops):
                state = self._crowd()
                for figure in state.combatants:
                    figure.stops, figure.shield_stops = stops, shield_stops
                _burst, damage = self._cast(state)
                self.assertEqual(
                    {who: payload["net"] for who, payload in damage.items()},
                    {2: rolled, **dict.fromkeys(range(3, 9), beside)},
                )

    def test_it_strikes_its_caster(self):
        self.assertIn("enemies, friends and you", prose(SPELL_PAGE))
        _burst, damage = self._cast(duel_state())
        self.assertEqual(damage[1]["raw"], self.DAMAGE)
        self.assertEqual(damage[2]["raw"], self.DAMAGE // 2)

    def test_a_figure_of_several_hexes(self):
        page = prose(SPELL_PAGE)
        self.assertIn("that is the one nearest you", page)
        self.assertIn("is struck once, and takes all of the damage if any part", page)
        state = duel_state()
        state.by_id(1).position = (-4, 0)
        big = state.by_id(2)
        big.position, big.facing, big.size_hexes = (1, 0), 0, 2
        nearest, *rest = sorted(
            big.footprint, key=lambda cell: hexes.distance((-4, 0), cell)
        )
        self.assertTrue(rest)
        state.by_id(1).chosen_target = 2
        burst, damage = self._cast(state, target_hex=None)
        self.assertEqual(burst["center"], list(nearest))
        self.assertEqual(burst["struck"], [2])
        self.assertEqual(damage[2]["raw"], self.DAMAGE)

    def test_how_far_a_miss_goes(self):
        example = re.search(
            r"A roll of (\d+) against DEX (\d+) missed by (\d+)", prose(SPELL_PAGE)
        )
        assert example is not None
        rolled, dexterity, missed_by = (int(each) for each in example.groups())
        self.assertEqual(rolled - dexterity, missed_by)
        last = 0
        for band, lands in self._table("The aim roll missed by").items():
            low, *high = (int(each) for each in re.findall(r"\d+", band))
            self.assertEqual(low, last + 1, "the bands leave no miss out")
            last = high[0] if high else 8
            for missed in range(low, last + 1):
                burst, _damage = self._cast(self._crowd(), missed_by=missed)
                self.assertEqual(burst["scattered"], number(lands.split()[0]), missed)

    def test_which_way_a_miss_goes(self):
        directions = self._table("1d6")
        self.assertEqual([int(face) for face in directions], [1, 2, 3, 4, 5, 6])
        self.assertIn("number the rest counter-clockwise", prose(SPELL_PAGE))
        for face, words in directions.items():
            burst, damage = self._cast(self._crowd(), missed_by=4, direction=int(face))
            straight = [(0, 0)]
            for _step in range(2):
                toward = hexes.DIRECTION_NAMES.index(words.lower())
                straight.append(hexes.add(straight[-1], toward))
            self.assertEqual(tuple(burst["center"]), straight[-1])
            self.assertNotIn(2, damage, "two hexes off spares the hex aimed at")

    def test_it_may_land_off_the_map(self):
        self.assertIn("those of its seven hexes that are on the map", prose(SPELL_PAGE))
        state = duel_state()
        rim = (state.arena_radius, 0)
        state.by_id(2).position = rim
        burst, damage = self._cast(state, missed_by=1, target_hex=rim)
        self.assertFalse(hexes.in_arena(tuple(burst["center"]), state.arena_radius))
        self.assertLess(len(burst["hexes"]), 7)
        self.assertEqual(damage[2]["raw"], self.DAMAGE // 2)


class AttackTablesTest(SimpleTestCase):
    """The attack rows attack-rolls.md and dex-adjustments.md gained."""

    def test_missile_range_in_hexes(self):
        bands = body_rows(MODIFIERS, "## Range (Missile Weapons)")
        *closed, continuing = bands
        last = 0
        for _megahexes, penalty, span in closed:
            low, high = (int(end) for end in span.split("–"))
            self.assertEqual(low, last + 1, "the bands leave no hex out")
            for distance in range(low, high + 1):
                self.assertEqual(
                    hexes.missile_range_penalty(distance), number(penalty), distance
                )
            last = high
        step_match = re.fullmatch(r"−1 per (\d+) hexes", continuing[2])
        assert step_match is not None, continuing
        step = int(step_match.group(1))
        final_penalty = number(closed[-1][1])
        for distance in (last + 1, last + step):
            self.assertEqual(hexes.missile_range_penalty(distance), final_penalty - 1)
        self.assertEqual(
            hexes.missile_range_penalty(last + step + 1), final_penalty - 2
        )
        self.assertIn(
            f"A megahex of range is {hexes.HEXES_PER_MEGAHEX_STEP} hexes",
            page_text(MODIFIERS),
        )

    def test_side_and_rear_count_for_a_shot(self):
        self.assertIn(
            "side and rear bonuses count for a shot or a throw", prose(MODIFIERS)
        )
        archer = make_combatant(1, weapon=services._catalog_weapon("longbow"))
        bonuses = {}
        for facing in range(6):
            target = make_combatant(2, q=5, r=0, facing=facing)
            numbers = combat_math.attack_numbers(archer, target, ranged=True)
            bonuses[numbers.arc] = numbers.situational
        self.assertEqual(
            bonuses,
            {"front": 0, "side": hexes.SIDE_HEX_BONUS, "rear": hexes.REAR_HEX_BONUS},
        )

    def test_a_large_figure_is_measured_to_its_nearest_hex(self):
        self.assertIn("count the distance between the two nearest", prose(MODIFIERS))
        small, large = make_combatant(1), make_combatant(2, q=4, r=0, size_hexes=7)
        self.assertEqual(
            combat_math.attack_numbers(small, large).distance,
            min(hexes.distance(small.position, cell) for cell in large.footprint),
        )

    def test_a_prone_enemy_is_struck_as_from_the_rear(self):
        rows = dict(body_rows(MODIFIERS, "## Positional Advantage"))
        (prone_row,) = [name for name in rows if "prone or crawling" in name]
        state = duel_state()
        attacker, defender = state.by_id(1), state.by_id(2)
        for ranged in (False, True):
            for facing in range(6):
                defender.facing, defender.prone = 3, False
                standing = combat_math.attack_numbers(
                    attacker, defender, ranged=ranged
                ).bonus
                defender.facing, defender.prone = facing, True
                down = combat_math.attack_numbers(
                    attacker, defender, ranged=ranged
                ).bonus
                self.assertEqual(down - standing, number(rows[prone_row]), facing)

    def test_off_balance_takes_what_the_pages_say(self):
        stated = re.findall(
            r"off-balance \(−(\d+) to (?:your|their) next action\)",
            prose(ATTACK_ROLLS) + " " + prose(GRAPPLING),
        )
        self.assertEqual(len(stated), 3)
        bonuses = []
        for off_balance in (False, True):
            state = duel_state()
            attacker = state.by_id(1)
            attacker.chosen_target, attacker.off_balance = 2, off_balance
            events = run_action(state, "melee_attack", attacker)
            (blow,) = [e["payload"] for e in events if "attack_roll" in e["payload"]]
            bonuses.append(blow["to_hit_bonus"])
        self.assertEqual({int(each) for each in stated}, {bonuses[0] - bonuses[1]})
        self.assertEqual(
            combat_math.OFF_BALANCE_PENALTY, -combat_rules.OFF_BALANCE_PENALTY
        )

    def test_a_beast_in_hand_to_hand_has_neither_modifier(self):
        self.assertIn("with no +4 and no −4", prose(MODIFIERS))
        state = duel_state()
        figure, beast = state.by_id(1), state.by_id(2)
        beast.is_beast, beast.hth_with, figure.hth_with = True, [1], [2]
        beast.chosen_target = 1
        self.assertFalse(in_hand_to_hand(state, beast))
        events = run_action(state, "melee_attack", beast)
        (blow,) = [e for e in events if "attack_roll" in e["payload"]]
        self.assertEqual(
            blow["payload"]["to_hit_bonus"],
            combat_rules.attribute_bonus(beast.dexterity),
        )

    def test_plate_cracking_rounds_what_still_counts_down(self):
        match = re.search(r"of (\d+) stops, (\d+) still come off", prose(ATTACK_ROLLS))
        assert match is not None
        stops, counting = int(match.group(1)), int(match.group(2))
        self.assertEqual(stops % 2, 1, "the example is of an odd number")
        self.assertEqual(
            applied_armour_stops(stops, "Heavy Striking", "Heavy"), counting
        )

    def test_a_beast_is_off_balance_on_every_fumble(self):
        self.assertIn("off-balance, whatever the 1d6 shows", prose(ATTACK_ROLLS))
        for face in range(1, combat_rules.FUMBLE_DIE_SIDES + 1):
            state = duel_state()
            beast = state.by_id(1)
            beast.is_beast, beast.chosen_target = True, 2
            runner = engine.TurnRunner(
                state, ScriptedRoller([[1], [face]]), lambda _: None
            )
            runner.melee_attack(beast)
            self.assertTrue(beast.off_balance, face)
            self.assertEqual(beast.weapon.item_id, "broadsword", face)

    def test_bleeding_is_left_to_the_game_master(self):
        self.assertIn("**Bleeding** has no number", page_text(ATTACK_ROLLS))
        self.assertIn("Game Master", engine.BLEEDING_ADJUDICATION)

    def test_a_thrown_weapon_lands_in_the_targets_hex_hit_or_miss(self):
        self.assertIn("lands in the target's hex, hit or miss", prose(ATTACK_ROLLS))
        for face in (2, 19):
            state = duel_state()
            thrower, target = state.by_id(1), state.by_id(2)
            target.position = (3, 0)
            thrower.weapon = services._catalog_weapon("dagger")
            thrower.chosen_target = 2
            engine.TurnRunner(
                state, ScriptedRoller([[face]]), lambda _: None
            ).missile_attack(thrower)
            (lying,) = state.ground_weapons
            self.assertEqual(lying.position, target.position)

    def test_archery_counts_in_full_and_two_skills_never_add(self):
        page = prose(ATTACK_ROLLS)
        self.assertIn("**Archery** counts in full with every bow, sling", page)
        self.assertIn("only the one worth more counts", page)
        bow_skill = weapon_skill_name("longbow")
        three_levels, one_level = 6, 1
        for weapon_id in ("longbow", "sling", "light_crossbow"):
            skill = resolve_weapon_skill({ARCHERY_SKILL: three_levels}, weapon_id)
            self.assertEqual(skill.bonus, 3, weapon_id)
        both = {ARCHERY_SKILL: three_levels, bow_skill: one_level}
        self.assertEqual(resolve_weapon_skill(both, "longbow").bonus, 3)


class EngagedShiftTest(SimpleTestCase):
    """action-options.md's words on where an engaged figure may shift (#369)."""

    #: ATTACK, ATTEMPT HTH and STEP INSIDE, then DEFEND, by option letter.
    AIMED_LETTERS = ("j", "o", "y")
    UNAIMED_LETTER = "k"

    def _state(self) -> BattleState:
        """The actor (1) behind its chosen enemy (2), engaged by another (3)."""
        state = duel_state()
        state.by_id(2).facing = 0
        state.combatants.append(make_combatant(3, q=0, r=-1, facing=5))
        for figure in state.combatants:
            figure.team = "near" if figure.combatant_id == 1 else "far"
        return state

    def test_an_aimed_option_shifts_only_beside_the_enemy_chosen(self):
        page = prose(ACTION_OPTIONS)
        self.assertIn("every enemy who engages you must still engage you there", page)
        self.assertIn(
            "With ATTACK, ATTEMPT HTH or STEP INSIDE the hex must also be beside "
            "the enemy you chose",
            page,
        )
        state = self._state()
        actor, enemy = state.by_id(1), state.by_id(2)
        keeps_engagements = legal_destinations(state, actor, self.UNAIMED_LETTER, 2)
        beside = {
            cell
            for cell in keeps_engagements
            if hexes.distance(cell, enemy.position) == 1
        }
        self.assertTrue(beside, "no hex keeps the enemy")
        self.assertTrue(keeps_engagements - beside, "no hex loses the enemy")
        for letter in self.AIMED_LETTERS:
            with self.subTest(letter=letter):
                self.assertEqual(legal_destinations(state, actor, letter, 2), beside)

    def test_a_spell_for_a_friend_shifts_only_beside_the_friend(self):
        self.assertIn(
            "with a spell for a friend, beside that friend", prose(ACTION_OPTIONS)
        )
        state = self._state()
        caster, friend = state.by_id(1), state.by_id(2)
        friend.team = caster.team
        offered = legal_destinations(state, caster, "r", 2)
        self.assertLess(
            offered, legal_destinations(state, caster, self.UNAIMED_LETTER, 2)
        )
        self.assertTrue(offered)
        for cell in offered:
            self.assertEqual(hexes.distance(cell, friend.position), 1)


class WhenYourActionComesTest(SimpleTestCase):
    """action-options.md's table of what becomes of an overtaken choice."""

    HEADING = "## When Your Action Comes"

    def _trio(self) -> BattleState:
        """The actor (1), its chosen enemy (2) beside it, and another beside it."""
        state = duel_state()
        state.combatants.append(make_combatant(3, q=0, r=1))
        for combatant in state.combatants:
            combatant.team = "near" if combatant.combatant_id == 1 else "far"
        state.by_id(1).chosen_target = 2
        return state

    def _row_says(self, situation: str) -> str:
        """What the one row whose situation holds these words says to do."""
        (answer,) = [
            row[1]
            for row in body_rows(ACTION_OPTIONS, self.HEADING)
            if situation in row[0]
        ]
        return answer

    def test_the_table_has_the_rows_tested_here(self):
        self.assertEqual(len(body_rows(ACTION_OPTIONS, self.HEADING)), 12)

    def test_a_free_attack_that_loses_the_weapon_loses_the_blow_on_both_pages(self):
        """Ruled with STEP INSIDE (#369). The engine's own line for it is
        marked lost in ``test_roll_outcomes``."""
        self.assertEqual(
            self._row_says("You made a free attack"), "A blow you chose is lost"
        )
        self.assertIn(
            "fumbles it and drops or breaks its weapon, a blow it chose for this "
            "turn is lost too.",
            prose(SITUATIONS),
        )

    def test_a_spell_for_a_friend_who_died_or_left_goes_to_nobody_else(self):
        self.assertEqual(
            self._row_says("chose for a Heal or a Shield"),
            "The action is lost. The spell costs no mana and goes to nobody else",
        )
        for change in ({"alive": False, "conscious": False}, {"position": (4, 0)}):
            for spell in ("heal", "shield"):
                with self.subTest(spell=spell, **change):
                    state = self._trio()
                    for figure in state.combatants:
                        figure.team = "near"
                        figure.fatigue = 10
                    caster, friend = state.by_id(1), state.by_id(2)
                    caster.mana = caster.max_mana = 9
                    caster.spells, caster.chosen_spell = [spell], spell
                    caster.spell_skill_levels = {spell: 1}
                    for field, value in change.items():
                        setattr(friend, field, value)
                    events = run_action(state, "cast_spell", caster)
                    self.assertFalse([e for e in events if e["event_type"] == "roll"])
                    self.assertEqual(caster.mana, 9)
                    self.assertEqual([f.fatigue for f in state.combatants], [10] * 3)
                    self.assertFalse(caster.active_spells)

    def test_a_spell_at_a_fallen_enemy_goes_at_the_nearest(self):
        self.assertIn(
            "at the nearest enemy", self._row_says("chose for a spell is dead")
        )
        for spell in ("fire_missile", "wound"):
            state = self._trio()
            caster = state.by_id(1)
            caster.mana = caster.max_mana = 9
            caster.spells, caster.chosen_spell = [spell], spell
            caster.spell_skill_levels = {spell: 1}
            state.by_id(2).conscious = False
            state.by_id(3).position = (-4, 0)
            events: list[dict] = []
            engine.TurnRunner(
                state, ScriptedRoller([[3, 3, 3], [3, 3, 3]]), events.append
            ).cast_spell(caster)
            hurt = [
                event["payload"]["target"]
                for event in events
                if event["event_type"] == "damage"
            ]
            self.assertEqual(hurt, [3], spell)

    def test_the_menu_says_where_a_spell_goes_as_the_table_does(self):
        """The aim's line said "still standing" and "down", and a figure who is
        prone is neither out of the fight nor passed over: a spell stays on
        one, and turns to one."""
        fallback = "at the nearest enemy still conscious"
        self.assertIn(fallback, self._row_says("chose for a spell is dead"))
        panel = SHIPPED_WORDS.turn_panel
        for line in (panel.aimed_figure, panel.aimed_figure_burst):
            with self.subTest(line=line):
                self.assertIn(
                    f"{fallback} if they are dead or unconscious by then", line
                )
        for named_is_conscious, struck in ((True, 2), (False, 3)):
            with self.subTest(named_is_conscious=named_is_conscious):
                state = self._trio()
                caster = state.by_id(1)
                caster.mana = caster.max_mana = 9
                caster.spells = ["fire_missile"]
                caster.chosen_spell = "fire_missile"
                caster.spell_skill_levels = {"fire_missile": 1}
                for enemy_id in (2, 3):
                    state.by_id(enemy_id).prone = True
                state.by_id(2).conscious = named_is_conscious
                events: list[dict] = []
                engine.TurnRunner(
                    state, ScriptedRoller([[3, 3, 3], [3, 3, 3]]), events.append
                ).cast_spell(caster)
                self.assertEqual(
                    [
                        event["payload"]["target"]
                        for event in events
                        if event["event_type"] == "damage"
                    ],
                    [struck],
                )

    def test_a_shot_chosen_before_hand_to_hand_is_lost(self):
        self.assertEqual(
            self._row_says("before you could shoot or throw"), "Your turn is lost"
        )
        state = duel_state()
        archer, enemy = state.by_id(1), state.by_id(2)
        archer.weapon = services._catalog_weapon("longbow")
        archer.chosen_letter, archer.chosen_target = "f", 2
        archer.hth_with, enemy.hth_with = [2], [1]
        self.assertEqual(attacked(run_action(state, "_execute_option", archer)), [])
        self.assertFalse(archer.defending)

    def test_a_blow_at_an_enemy_that_disengages_is_struck_at_a_minus(self):
        self.assertIn(
            "unless the enemy took DISENGAGE (`n`): then you still strike at it",
            self._row_says("strike is no longer next to you"),
        )
        self.assertIn(
            "Slower enemies attack at penalty = difference in adjDEX", prose(SITUATIONS)
        )
        bonuses = []
        for gap in (0, 3):
            state = duel_state()
            striker, leaver = state.by_id(1), state.by_id(2)
            striker.chosen_target = 2
            leaver.dexterity = striker.dexterity + gap
            leaver.position = (2, 0)
            leaver.disengaged_from = [1]
            events = run_action(state, "melee_attack", striker)
            (blow,) = [e["payload"] for e in events if "attack_roll" in e["payload"]]
            bonuses.append(blow["to_hit_bonus"])
        self.assertEqual(bonuses[0] - bonuses[1], 3)

    def test_a_shot_at_a_fallen_enemy_goes_at_the_nearest(self):
        self.assertIn(
            "shoot at the nearest enemy", self._row_says("chose to shoot is dead")
        )
        state = self._trio()
        archer = state.by_id(1)
        archer.weapon = services._catalog_weapon("longbow")
        state.by_id(2).conscious = False
        state.by_id(3).position = (-4, 0)
        self.assertEqual(attacked(run_action(state, "missile_attack", archer)), [3])

    def test_a_blow_at_a_fallen_enemy_lands_on_the_next_or_is_lost(self):
        self.assertIn(
            "if one is next to you; if not", self._row_says("chose to strike is dead")
        )
        for position, struck in (((0, 1), [3]), ((-4, 0), [])):
            state = self._trio()
            state.by_id(2).conscious = False
            state.by_id(3).position = position
            events = run_action(state, "melee_attack", state.by_id(1))
            self.assertEqual(attacked(events), struck, position)

    def test_a_blow_at_an_enemy_who_moved_off_is_lost(self):
        self.assertIn(
            "lost, even with another enemy beside you",
            self._row_says("strike is no longer next to you"),
        )
        state = self._trio()
        state.by_id(2).position = (4, 0)
        events = run_action(state, "melee_attack", state.by_id(1))
        self.assertEqual(attacked(events), [])

    def test_a_hand_to_hand_strike_at_a_fallen_enemy_is_lost(self):
        self.assertEqual(
            self._row_says("hand-to-hand strike is dead"), "The strike is lost"
        )
        state = self._trio()
        state.by_id(1).weapon = WeaponState()
        state.by_id(2).conscious = False
        events = run_action(state, "hth_strike", state.by_id(1))
        self.assertEqual(attacked(events), [])

    def test_an_archer_engaged_first_has_one_shot_then_defends(self):
        self.assertIn(
            "ONE LAST SHOT if you still have it", self._row_says("shoot a loaded bow")
        )
        state = duel_state()
        archer = state.by_id(1)
        archer.weapon = services._catalog_weapon("longbow")
        archer.dexterity = archer.weapon.double_shot_dex
        archer.chosen_target = 2
        self.assertEqual(attacked(run_action(state, "missile_attack", archer)), [2])
        self.assertFalse(archer.defending)
        self.assertEqual(attacked(run_action(state, "missile_attack", archer)), [])
        self.assertTrue(archer.defending)

    def test_a_thrower_or_an_unloaded_crossbow_defends(self):
        self.assertEqual(self._row_says("before you could throw"), "You DEFEND")
        crossbow = services._catalog_weapon("light_crossbow")
        for weapon in (
            services._catalog_weapon("dagger"),
            replace(crossbow, reload_turns_left=1),
        ):
            state = duel_state()
            shooter = state.by_id(1)
            shooter.weapon, shooter.chosen_target = weapon, 2
            events = run_action(state, "missile_attack", shooter)
            self.assertEqual(attacked(events), [], weapon.name)
            self.assertTrue(shooter.defending, weapon.name)

    def test_turning_to_face_a_target_is_free(self):
        """Spencer's ruling on D15, #372."""
        page = prose(f"{ACTION_OPTIONS}/movement")
        self.assertIn("turning to face your target is free", page)
        self.assertIn("An attack leaves you facing your target", page)
        state = duel_state()
        actor, enemy = state.by_id(1), state.by_id(2)
        actor.chosen_target = 2
        towards = hexes.direction_towards(actor.position, enemy.position)
        actor.facing = (towards + 3) % 6
        self.assertEqual(attacked(run_action(state, "melee_attack", actor)), [2])
        self.assertEqual(actor.facing, towards)

    def test_a_figure_that_is_down_can_only_stand_up(self):
        self.assertIn(
            "the battle board gives you STAND UP and nothing", prose(ACTION_OPTIONS)
        )
        for engaged in (False, True):
            letters = engine.actions.legal_actions(
                engaged=engaged,
                prone=True,
                has_missile=True,
                has_spells=True,
                has_melee_target=True,
            )
            self.assertEqual(
                {engine.actions.ALL_OPTIONS[letter] for letter in letters}, {"STAND UP"}
            )


#: Wording that puts two hand-to-hand fighters in one hex. Spencer ruled they
#: stand side by side (D16, #372).
ONE_HEX_WORDING = re.compile(
    r"(?i)enemy(['’]s)? hex|sharing a hex|shared hex|attacker['’]s hex"
)


class CloseQuartersTablesTest(SimpleTestCase):
    """special-combat-situations.md's additions, and the grappling page's."""

    def test_hand_to_hand_is_side_by_side_on_every_page(self):
        for path in PUBLIC_RULES_DIR.rglob("*.md"):
            with self.subTest(page=str(path.relative_to(PUBLIC_RULES_DIR))):
                self.assertNotRegex(" ".join(path.read_text().split()), ONE_HEX_WORDING)
        for page in (SITUATIONS, GRAPPLING):
            self.assertIn("side by side, each in", prose(page))
        state = duel_state()
        seizer, enemy = state.by_id(1), state.by_id(2)
        seizer.weapon = enemy.weapon = WeaponState()
        seizer.chosen_target = 2
        before = (seizer.position, enemy.position)
        engine.TurnRunner(
            state, ScriptedRoller([[20]]), lambda _: None
        ).attempt_grapple(seizer)
        self.assertEqual(seizer.grappling, 2)
        self.assertEqual((seizer.position, enemy.position), before)
        self.assertEqual(hexes.distance(*before), 1)

    def test_a_squeeze_ignores_every_defence(self):
        """Spencer's ruling on D17, #372."""
        self.assertIn(
            "ignores every defence the held figure has against being hit: its "
            "DEX-dodge, its shield, the Shield spell, Blur, Dodge and Defend",
            prose(GRAPPLING),
        )
        numbers = []
        for defences in (
            {},
            {
                "dexterity": 18,
                "shield_bonus": 3,
                "active_spells": ["shield", "blur"],
                "dodging": True,
                "defending": True,
            },
        ):
            state = duel_state()
            holder, held = state.by_id(1), state.by_id(2)
            holder.grappling, held.grappled_by = 2, 1
            for field, value in defences.items():
                setattr(held, field, value)
            events = run_action(state, "grapple_squeeze", holder)
            (blow,) = [e["payload"] for e in events if "attack_roll" in e["payload"]]
            numbers.append((blow["to_hit_bonus"], blow["target_number"]))
        self.assertEqual(numbers[0], numbers[1])

    def _held(self, **fields: object) -> tuple[BattleState, CombatantState]:
        """Figure 1 holding figure 2, with a third figure beside them."""
        state = duel_state()
        state.combatants.append(make_combatant(3, q=0, r=1))
        holder, held = state.by_id(1), state.by_id(2)
        holder.grappling, held.grappled_by = 2, 1
        for field, value in fields.items():
            setattr(held, field, value)
        return state, held

    def test_what_still_guards_a_held_figure(self):
        """Spencer's rulings on D10 (#372) and tarmar-engine #127."""
        rows = {row[0]: row[1:] for row in body_rows(GRAPPLING, "## Being Grappled")}
        guards: dict[str, dict[str, object]] = {
            "The armour it wears": {"stops": 3},
            "A shield": {"stops": 2, "shield_stops": 2, "shield_bonus": 2},
            "Dodge or Defend, even one taken before the hold": {
                "defending": True,
                "dodging": True,
            },
            "Its DEX-dodge": {"dexterity": 16},
            "The Shield spell, or Blur": {"active_spells": ["shield", "blur"]},
        }
        self.assertEqual(set(rows), set(guards))

        def blow(striker: int, action: str, fields: dict[str, object]) -> list[int]:
            state, held = self._held(dexterity=10)
            for field, value in fields.items():
                setattr(held, field, value)
            actor = state.by_id(striker)
            actor.chosen_target = 2
            events: list[dict] = []
            runner = engine.TurnRunner(
                state, ScriptedRoller([[19], [6, 6]]), events.append
            )
            getattr(runner, action)(actor)
            (attack,) = [e["payload"] for e in events if "attack_roll" in e["payload"]]
            (hurt,) = [e["payload"] for e in events if e["event_type"] == "damage"]
            return [
                attack["target_number"] - attack["to_hit_bonus"],
                hurt["stopped"],
            ]

        for guard, fields in guards.items():
            for answer, striker, action in zip(
                rows[guard], (1, 3), ("grapple_squeeze", "melee_attack"), strict=True
            ):
                with self.subTest(guard=guard, action=action):
                    helps = blow(striker, action, fields) != blow(striker, action, {})
                    self.assertEqual(helps, not answer.startswith("No help"))

    def test_a_held_figures_dodge_spoils_no_aim(self):
        """Spencer's ruling on tarmar-engine #127."""
        self.assertIn("nor does one held in a grapple", prose(CASTING))
        targets = []
        for dodging in (False, True):
            state, _held = self._held(dodging=dodging)
            caster = state.by_id(3)
            caster.mana = caster.max_mana = 1
            caster.spells, caster.chosen_spell = ["fire_missile"], "fire_missile"
            caster.spell_skill_levels = {"fire_missile": 1}
            caster.chosen_letter, caster.chosen_target = "r", 2
            events = run_action(state, "cast_spell", caster)
            (aim,) = [e for e in events if e["payload"].get("purpose") == "spell aim"]
            targets.append(aim["payload"]["target_number"])
        self.assertEqual(targets[0], targets[1])

    def test_weapon_parry_adds_to_a_defend(self):
        """Spencer's ruling on D14, #372."""
        rows = dict(body_rows(SITUATIONS, "### Weapon Parry"))
        self.assertEqual(list(rows), ["None", "1", "2", "3 or more"])
        self.assertIn(
            "each level adds +1 to your Target Number, up to +3",
            prose("characters/prior-experience/skills-glossary"),
        )
        sword = make_combatant(2).weapon

        def added(level: int, **fields: object) -> int:
            defender = make_combatant(2, **fields)
            setattr(defender, "weapon_parry_level", level)
            numbers = []
            for defending in (False, True):
                defender.defending = defending
                numbers.append(
                    combat_math.attack_numbers(
                        make_combatant(1), defender
                    ).target_number
                )
            return numbers[1] - numbers[0]

        for level in range(6):
            row = rows[
                "None" if level == 0 else str(level) if level < 3 else "3 or more"
            ]
            self.assertEqual(added(level, weapon=sword), number(row), level)
        page = prose(SITUATIONS)
        self.assertIn("One you could throw, such as a dagger or a spear, will do", page)
        self.assertIn("Bare hands won't, nor will a bow", page)
        for weapon, words in {
            "dagger": "3 or more",
            "spear_1h": "3 or more",
            "longbow": "None",
        }.items():
            catalog_weapon = services._catalog_weapon(weapon)
            self.assertEqual(added(3, weapon=catalog_weapon), number(rows[words]))
        self.assertEqual(added(3, weapon=WeaponState()), number(rows["None"]))
        self.assertIn("or while you are held in a grapple", page)
        self.assertEqual(added(3, weapon=sword, grappled_by=1), 0)

    def test_no_retreat_in_the_turn_a_hold_ends(self):
        """Spencer's ruling on D13, #372."""
        self.assertIn("forces no retreat and is forced into none", prose(SITUATIONS))
        self.assertIn("the turn after the grapple ends", prose(GRAPPLING))
        for pusher_id, victim_id in ((1, 2), (2, 1), (1, 3), (3, 1), (2, 3), (3, 2)):
            state, held = self._held()
            where = held.position
            run_action(state, "grapple_struggle_free", held, [1, 1, 1, 1])
            self.assertIsNone(held.grappled_by)
            held.position = where
            pusher, victim = state.by_id(pusher_id), state.by_id(victim_id)
            pusher.team, victim.team = "near", "far"
            before = victim.position
            for same_turn in (True, False):
                pusher.chosen_target = victim_id
                pusher.dealt_physical_hit_this_turn = True
                run_action_phase_six(state)
                with self.subTest(pair=(pusher_id, victim_id), same_turn=same_turn):
                    self.assertEqual(victim.position == before, same_turn)
                for figure in state.combatants:
                    figure.reset_for_turn()

    def test_every_bare_handed_fumble_is_off_balance(self):
        """Spencer's ruling on D12, #372."""
        self.assertIn(
            f"**1–{combat_rules.FUMBLE_DIE_SIDES}**, you are off-balance "
            f"({signed(-OFF_BALANCE_PENALTY)} to your next action)",
            prose(GRAPPLING),
        )
        for face in range(1, combat_rules.FUMBLE_DIE_SIDES + 1):
            state = duel_state()
            striker = state.by_id(1)
            striker.weapon, striker.chosen_target = WeaponState(), 2
            engine.TurnRunner(
                state, ScriptedRoller([[1], [face]]), lambda _: None
            ).melee_attack(striker)
            self.assertTrue(striker.off_balance, face)
            self.assertFalse(striker.prone, face)

    def test_str_past_the_last_row_uses_the_last_row(self):
        last_top, last_damage = BARE_HANDED_DAMAGE_TABLE[-1]
        self.assertIn(f"STR above {last_top} uses the last row", page_text(SITUATIONS))
        self.assertEqual(bare_handed_damage(last_top + 30), last_damage)

    def test_what_counts_as_a_wall_and_as_agreeing(self):
        rows = dict(body_rows(SITUATIONS, "Two of those need a word more:"))
        self.assertIn("edge of the battle board", rows["Back to a wall"])
        agreeing = rows["Enemy agrees"]
        state = duel_state()
        actor, enemy = state.by_id(1), state.by_id(2)
        self.assertIsNone(combat_math.hth_entry_reason(state, actor, enemy))

        self.assertIn("neither of you has anything in hand", agreeing)
        sword = actor.weapon
        actor.weapon = enemy.weapon = WeaponState()
        self.assertIsNotNone(combat_math.hth_entry_reason(state, actor, enemy))
        actor.weapon = enemy.weapon = sword

        self.assertIn("close with each other this turn", agreeing)
        enemy.chosen_letter, enemy.chosen_target = "t", actor.combatant_id
        self.assertIsNotNone(combat_math.hth_entry_reason(state, actor, enemy))
        enemy.chosen_letter = ""

        self.assertIn("the Game Master says so", agreeing)
        actor.hth_agreed_with = [enemy.combatant_id]
        self.assertIsNotNone(combat_math.hth_entry_reason(state, actor, enemy))
        actor.hth_agreed_with = []

        enemy.position, enemy.facing = (state.arena_radius, 0), 3
        actor.position = (state.arena_radius - 1, 0)
        self.assertIsNotNone(combat_math.hth_entry_reason(state, actor, enemy))

    def test_who_engages(self):
        page = prose(f"{ACTION_OPTIONS}/movement")
        self.assertIn("An enemy that is down engages nobody", page)
        self.assertIn("A beast counts as armed", page)
        enemy = make_combatant(2, weapon=WeaponState())
        self.assertFalse(combat_math.engages(enemy))
        enemy.is_beast = True
        self.assertTrue(combat_math.engages(enemy))
        enemy.prone = True
        self.assertFalse(combat_math.engages(enemy))

    def test_a_disengage_leaves_every_partner(self):
        self.assertIn(
            "Success leaves every enemy you were in HTH with", prose(SITUATIONS)
        )
        state = duel_state()
        state.combatants.append(make_combatant(3, q=0, r=1))
        leaver = state.by_id(1)
        leaver.hth_with = [2, 3]
        state.by_id(2).hth_with, state.by_id(3).hth_with = [1], [1]
        leaver.chosen_letter = engine.actions.HTH_DISENGAGE_OPTION
        engine.TurnRunner(
            state, ScriptedRoller([[1, 1, 1, 1]]), lambda _: None
        ).hth_disengage(leaver)
        self.assertEqual([figure.hth_with for figure in state.combatants], [[], [], []])

    def test_the_chosen_enemy_is_pushed_whoever_took_the_blow(self):
        self.assertIn("whether or not it was they who took the hit", prose(SITUATIONS))
        state = duel_state()
        pusher, chosen = state.by_id(1), state.by_id(2)
        pusher.chosen_target, pusher.dealt_physical_hit_this_turn = 2, True
        before = chosen.position
        self.assertFalse(chosen.took_physical_hit_this_turn)
        engine.TurnRunner(
            state, ScriptedRoller(), lambda _: None
        ).phase_forced_retreat()
        self.assertNotEqual(chosen.position, before)

    def test_a_hold_costs_the_grappler_no_defence(self):
        self.assertIn(
            "takes nothing from the grappler's own defences", prose(GRAPPLING)
        )
        third = make_combatant(3, q=0, r=1)
        grappler = make_combatant(
            1, dexterity=16, shield_bonus=2, active_spells=["shield"]
        )
        held = make_combatant(2, dexterity=16, active_spells=["shield"])
        free_numbers = [
            combat_math.attack_numbers(third, figure).target_number
            for figure in (grappler, held)
        ]
        grappler.grappling, held.grappled_by = 2, 1
        self.assertEqual(
            [
                combat_math.attack_numbers(third, figure).target_number
                for figure in (grappler, held)
            ],
            free_numbers,
        )

    def _beast(self, *attacks: dict) -> Any:
        """As much of a bestiary entry as ``beast_attack`` reads."""
        return SimpleNamespace(attacks=list(attacks), strength=16)

    def test_the_beasts_table(self):
        which, without_dice, slower = (
            row[1] for row in body_rows(SITUATIONS, "## Beasts")
        )
        breath = {"name": "Breath", "damage": "3d6", "weapon_class": "Missile — Bows"}
        hug = {"name": "Hug", "damage": "crushing", "weapon_class": "Flexible / Snare"}
        bite = {"name": "Bite", "damage": "2d6", "weapon_class": "Piercing"}

        self.assertIn("made in melee and whose damage starts with dice", which)
        weapon = beast_attack(self._beast(breath, hug, bite)).weapon
        self.assertEqual((weapon.name, weapon.damage), ("Bite", "2d6"))
        web = {"name": "Web", "damage": "holds, then 1d6", "weapon_class": "Piercing"}
        weapon = beast_attack(self._beast(web, bite)).weapon
        self.assertEqual((weapon.name, weapon.damage), ("Bite", "2d6"))

        self.assertIn("if it names one set of them", without_dice)
        weapon = beast_attack(self._beast(web)).weapon
        self.assertEqual((weapon.name, weapon.damage), ("Web", "1d6"))
        web["damage"] = "holds, then 1d6 or 2d6"
        weapon = beast_attack(self._beast(web)).weapon
        self.assertEqual(weapon.damage, bare_handed_damage(16))

        self.assertIn("row of its own attack", without_dice)
        weapon = beast_attack(self._beast(breath, hug)).weapon
        self.assertEqual(weapon.damage, bare_handed_damage(16))
        self.assertEqual(weapon.weapon_class, hug["weapon_class"])
        self.assertIn("the Striking row if it has no melee attack", without_dice)
        for attacks in ([], [breath]):
            weapon = beast_attack(self._beast(*attacks)).weapon
            self.assertEqual(weapon.damage, bare_handed_damage(16))
            self.assertIn("Striking", weapon.weapon_class)

        less = re.search(r"full move less (\d+)", slower)
        assert less is not None
        self.assertEqual(beast_movement_modifier(20), 20 - int(less.group(1)))


class TurnAndInjuryTablesTest(SimpleTestCase):
    """turn-sequence.md's ties and injury-thresholds-death.md's halves."""

    def test_ties_and_retreats_go_by_the_list(self):
        page = prose(TURN_SEQUENCE)
        self.assertIn("the one higher on the list goes first", page)
        self.assertIn("the order for Forced Retreat and survival saves", page)
        state = duel_state()
        runner = engine.TurnRunner(state, ScriptedRoller(), lambda _: None)
        for order in (
            runner._in_action_order(),
            runner._in_renewal_order(lambda _: True),
            runner.phase_initiative(),
        ):
            self.assertEqual([figure.combatant_id for figure in order], [1, 2])

    def test_the_stalemate(self):
        match = re.search(r"after (\d+) turns in a row", prose(TURN_SEQUENCE))
        assert match is not None
        self.assertEqual(int(match.group(1)), services.STALEMATE_TURNS)

    def test_half_of_an_odd_pool(self):
        reactions = TarmarReactions()
        rows = body_rows(INJURY, "**Half of an odd number:**")
        self.assertEqual({int(row[0]) % 2 for row in rows}, {0, 1})
        for row in rows:
            full, hurt_at, save_at = (number(cell) for cell in row)
            figure = make_combatant(max_fatigue=full, max_body=999, body=999)
            for fatigue, penalty in ((hurt_at + 1, 0), (hurt_at, 1)):
                figure.fatigue = fatigue
                self.assertEqual(reactions.injury_penalty(figure), penalty, row)
            for fatigue, save in ((save_at + 1, None), (save_at, 0)):
                figure.fatigue = fatigue
                self.assertEqual(reactions.survival_save_penalty(figure), save, row)

    def test_a_minus_makes_a_roll_under_harder(self):
        match = re.search(
            r"at −(\d+), a 3d6 ≤ INT roll with INT (\d+) needs (\d+) or less",
            prose(INJURY),
        )
        assert match is not None
        penalty, intelligence, needed = (int(group) for group in match.groups())
        state = duel_state()
        caster = state.by_id(1)
        caster.intelligence, caster.mana, caster.max_mana = intelligence, 2, 2
        caster.spells, caster.chosen_spell = ["blur"], "blur"
        caster.spell_skill_levels = {"blur": 1}
        caster.fatigue = math.floor(caster.max_fatigue / 2)
        self.assertEqual(TarmarReactions().injury_penalty(caster), penalty)
        events = run_action(state, "cast_spell", caster)
        (casting,) = [e for e in events if e["payload"].get("purpose") == "casting"]
        self.assertEqual(casting["payload"]["target_number"], needed)

    def test_the_save_comes_last_in_the_turn_the_figure_falls(self):
        self.assertIn("very end of the turn, after Forced Retreat", prose(INJURY))
        state = duel_state()
        dying = state.by_id(2)
        dying.fatigue, dying.conscious = -dying.max_fatigue, False
        pusher = state.by_id(1)
        pusher.chosen_target, pusher.dealt_physical_hit_this_turn = 2, True
        events = run_action_phase_six(state)
        kinds = [
            event["payload"].get("purpose") or event["event_type"] for event in events
        ]
        self.assertLess(kinds.index("movement"), kinds.index("survival"))


def run_action_phase_six(state: BattleState) -> list[dict]:
    """Phase 6 on its own; the events it logs."""
    events: list[dict] = []
    engine.TurnRunner(state, ScriptedRoller(), events.append).phase_forced_retreat()
    return events


#: Each row of injury-thresholds-death.md's list of rolls, to the engine's
#: purposes it covers. A skill or attribute check is made off the board:
#: ``characters/tests/test_injury_penalty_off_board.py`` holds it.
HURT_ROWS: dict[str, frozenset[str]] = {
    "Initiative": frozenset({"initiative"}),
    "An attack, and the roll to confirm a critical": frozenset({"attack", "confirm"}),
    "A grapple attempt": frozenset({"grapple attempt"}),
    "Breaking free of a hold, or disengaging from hand-to-hand": frozenset({"escape"}),
    "Drawing a dagger in hand-to-hand": frozenset({"draw dagger"}),
    "Casting a spell, and aiming it": frozenset({"casting", "spell aim"}),
    "The Anchor Roll, to regain control of a Runaway": frozenset({"anchor"}),
    "Keeping your feet when you are pushed with nowhere to go": frozenset(
        {"retreat save"}
    ),
    "A skill or attribute check": frozenset(),
    "Damage, from a weapon or a spell": frozenset({"damage", "spell damage"}),
    "Healing": frozenset({"healing"}),
    "The 1d6 on a fumble": frozenset({"fumble"}),
    "The 1d6 for which way a missed Ball goes": frozenset({"spell scatter"}),
    "A survival save": frozenset({"survival"}),
}


class RollsBeingHurtCountsAgainstTest(SimpleTestCase):
    """Spencer's ruling on D11, #372: the page lists the rolls, and is right."""

    HEADING = "**Which rolls being hurt counts against:**"

    def _rolls(self, *, hurt: bool) -> dict[str, tuple[int, int | None]]:
        """Every roll a player's figure makes: its modifier and its target.

        Figure 1 makes each of them, at full Fatigue or at half of it.
        """
        rolls: dict[str, tuple[int, int | None]] = {}

        def fought(action: str, *faces: list[int], **fields: object) -> None:
            state = duel_state()
            actor, other = state.by_id(1), state.by_id(2)
            actor.fatigue = actor.max_fatigue // 2 if hurt else actor.max_fatigue
            actor.chosen_target = 2
            actor.mana = actor.max_mana = 9
            actor.spells = ["fire_missile", "fire_ball", "heal"]
            actor.spell_skill_levels = dict.fromkeys(actor.spells, 1)
            for field, value in fields.items():
                setattr(actor, field, value)
            if action == "attempt_grapple":
                # Two figures with nothing in hand may always close.
                other.weapon = WeaponState()
            if actor.hth_with:
                other.hth_with = [1]
            events: list[dict] = []
            runner = engine.TurnRunner(
                state,
                ScriptedRoller(list(faces)),
                events.append,
                profile=TarmarProfile(magic=DEFAULT_MAGIC_RULES),
            )
            if action == "push_back":
                with mock.patch.object(
                    type(runner.profile.retreat), "retreat_hexes", return_value=[]
                ):
                    runner.push_back(other, actor)
            elif action in ("phase_initiative", "survival_saves"):
                getattr(runner, action)()
            else:
                getattr(runner, action)(actor)
            for event in events:
                payload = event["payload"]
                if event["event_type"] == "roll" and event["actor"] == actor.name:
                    rolls[payload["purpose"]] = (
                        payload["modifier"],
                        payload["target_number"],
                    )

        fought("phase_initiative")
        fought("melee_attack", [20], [19])
        fought("melee_attack", [1], [2])
        fought("attempt_grapple", [10], weapon=WeaponState())
        fought("hth_disengage", hth_with=[2])
        fought(
            "draw_dagger",
            hth_with=[2],
            weapon=WeaponState(),
            spare_weapons=[services._catalog_weapon("dagger")],
        )
        fought("cast_spell", [3, 3, 3], [3, 3, 3], chosen_spell="fire_missile")
        fought("cast_spell", [3, 3, 3], [6, 6, 6], [3], chosen_spell="fire_ball")
        fought("cast_spell", [3, 3, 3], chosen_spell="heal", chosen_target=None)
        fought(
            "anchor_runaway",
            [6, 6, 6],
            chosen_anchor=1,
            runaway=RunawayState(spell_key="fire_missile", original_cost=1),
        )
        fought("push_back")
        return rolls

    def test_the_list_covers_every_roll_a_player_makes(self):
        labels = [row[0] for row in body_rows(INJURY, self.HEADING)]
        self.assertEqual(labels, list(HURT_ROWS))
        covered = [purpose for purposes in HURT_ROWS.values() for purpose in purposes]
        self.assertCountEqual(covered, FIGHT_TABLES["rolls"])

    def test_the_engine_counts_it_where_the_list_says(self):
        fresh, hurt = self._rolls(hurt=False), self._rolls(hurt=True)
        for label, answer in body_rows(INJURY, self.HEADING):
            for purpose in HURT_ROWS[label] - {"survival"}:
                with self.subTest(purpose=purpose):
                    self.assertEqual(fresh[purpose] != hurt[purpose], answer == "Yes")

    def test_a_survival_save_takes_nothing_for_being_hurt(self):
        answers = dict(body_rows(INJURY, self.HEADING))
        self.assertEqual(answers["A survival save"], "No")
        state = duel_state()
        dying = state.by_id(1)
        dying.fatigue, dying.conscious = -(dying.max_fatigue // 2), False
        events: list[dict] = []
        engine.TurnRunner(state, ScriptedRoller(), events.append).survival_saves()
        (save,) = [e["payload"] for e in events if e["event_type"] == "roll"]
        self.assertEqual(save["target_number"], dying.constitution)


class ThrownAndShieldTest(SimpleTestCase):
    """Spencer's rulings on D8, D9 and D18, #372."""

    def test_the_lance_is_for_a_mounted_fighter(self):
        page = prose(WEAPONS)
        self.assertIn("The Cavalry Lance** is for a mounted fighter only", page)
        self.assertIn("only a Game Master can put one in a fighter's hand there", page)
        mounted = {
            weapon_id
            for weapon_id, weapon in equipment_catalog().weapons.items()
            if weapon.notes == "Mounted only"
        }
        self.assertEqual(mounted, {"cavalry_lance"})
        for weapon_id in mounted:
            self.assertFalse(board_can_seat_weapon({"item_id": weapon_id}), weapon_id)

    def test_a_thrown_weapon_keeps_its_class(self):
        page = prose(ATTACK_ROLLS)
        stated = re.search(
            r"thrown (\w+) is (\w+), a thrown (\w+) (\w+), a thrown (\w+) (\w+)\.", page
        )
        assert stated is not None
        words = stated.groups()
        catalog = equipment_catalog().weapons
        for name, weapon_class in zip(words[::2], words[1::2], strict=True):
            with self.subTest(weapon=name):
                weapon = services._catalog_weapon(name)
                self.assertTrue(catalog[name].throwable)
                self.assertEqual(weapon.weapon_class, weapon_class)
                target = make_combatant(2, q=2, r=0, dexterity=10, armour_tier="Heavy")
                thrower = make_combatant(1, weapon=weapon)
                self.assertEqual(
                    combat_math.attack_numbers(
                        thrower, target, ranged=True
                    ).target_number,
                    combat_rules.target_number(weapon_class, "Heavy"),
                )

    def test_the_bows_row_lists_the_weapons_the_catalog_gives_it(self):
        self.assertIn(
            "bows, slings, the thrown rock, the boomerang: fade hard",
            prose(ATTACK_ROLLS),
        )
        names = {
            weapon.name
            for weapon in equipment_catalog().weapons.values()
            if weapon.weapon_class == "Missile — Bows"
        }
        others = {name for name in names if not re.search(r"(?i)bow|sling", name)}
        self.assertEqual(others, {"Thrown Rock", "Boomerang"})

    def test_a_shields_stops_are_added_to_the_armours(self):
        self.assertIn(
            "are added to the armour's and subtracted with them", prose(ATTACK_ROLLS)
        )
        catalog = equipment_catalog()
        armour, shield = catalog.armour["plate_armor"], catalog.shields["small_shield"]
        figure = Character(
            dexterity=12,
            equipment=[
                {
                    "item_id": item.identifier,
                    "category": item.category,
                    "equipped": True,
                }
                for item in (armour, shield)
            ],
        )
        self.assertGreater(shield.stops, 0)
        seated = figure.board_protection
        self.assertEqual(seated.stops, armour.stops + shield.stops)
        self.assertEqual(seated.shield_bonus, shield.shield_bonus)


class ShieldInUseTest(SimpleTestCase):
    """armor-and-shields.md: one shield, and none beside a two-handed weapon."""

    def test_the_page_states_the_rule_and_every_shooting_weapon_is_two_handed(self):
        page = prose("equipment/armor-and-shields")
        self.assertIn("**One shield counts at a time**", page)
        self.assertIn(
            "the shield's bonus to your Target Number, its stops and its DEX "
            "penalty. All three come back as soon as you have a one-handed weapon "
            "in hand, or nothing",
            page,
        )
        self.assertIn("includes every bow, sling and crossbow", page)
        for identifier, weapon in equipment_catalog().weapons.items():
            if weapon.subcategory == "missile" and not weapon.throwable:
                with self.subTest(weapon=identifier):
                    self.assertTrue(weapon.two_handed)


# --- every roll and number the engine has ----------------------------------


def engine_modules() -> dict[str, Path]:
    """The source of each module a Tarmar fight runs on, by module name.

    ``tarmar_engine/classic/`` is the other game and not read.
    """
    engine_dir = Path(tarmar_engine.__file__).parent
    modules = {path.stem: path for path in engine_dir.glob("*.py")}
    modules["combat"] = Path(tarmar_rules.__file__).parent / "combat.py"
    modules.pop("__init__", None)
    return modules


@cache
def parsed(path: Path) -> ast.Module:
    """A module's syntax tree."""
    return ast.parse(path.read_text())


def holds_a_number(node: ast.AST) -> bool:
    """Whether an expression has a number written in it."""
    return any(
        isinstance(inner, ast.Constant)
        and isinstance(inner.value, int | float)
        and not isinstance(inner.value, bool)
        for inner in ast.walk(node)
    )


def module_numbers(module: str, path: Path) -> set[str]:
    """``module.NAME`` for each top-level name assigned something with a number."""
    names: set[str] = set()
    for statement in parsed(path).body:
        if isinstance(statement, ast.Assign):
            targets: list[ast.expr] = statement.targets
        elif isinstance(statement, ast.AnnAssign) and statement.value is not None:
            targets = [statement.target]
        else:
            continue
        assert statement.value is not None
        if holds_a_number(statement.value):
            names |= {
                f"{module}.{target.id}"
                for target in targets
                if isinstance(target, ast.Name)
            }
    return names


def named_strings(path: Path) -> dict[str, str]:
    """Each top-level name this module gives a string, and the string."""
    return {
        target.id: statement.value.value
        for statement in parsed(path).body
        if isinstance(statement, ast.Assign)
        and isinstance(statement.value, ast.Constant)
        and isinstance(statement.value.value, str)
        for target in statement.targets
        if isinstance(target, ast.Name)
    }


def roll_purposes(path: Path) -> set[str]:
    """Every purpose a call in this module gives, written out or by the name
    of one of the module's own constants."""
    names = named_strings(path)
    given = [
        keyword.value
        for node in ast.walk(parsed(path))
        if isinstance(node, ast.Call)
        for keyword in node.keywords
        if keyword.arg == "purpose"
    ]
    return {
        value.value
        for value in given
        if isinstance(value, ast.Constant) and isinstance(value.value, str)
    } | {
        names[value.id]
        for value in given
        if isinstance(value, ast.Name) and value.id in names
    }


class EveryEngineTableHasAPageTest(SimpleTestCase):
    """The engine's rolls and numbers against ``fight-tables.toml``."""

    def test_every_roll_is_listed(self):
        found: set[str] = set()
        for path in engine_modules().values():
            found |= roll_purposes(path)
        listed = (
            set(FIGHT_TABLES["rolls"])
            | set(FIGHT_TABLES["game_master_rolls"])
            | set(FIGHT_TABLES["not_rolls"]["purposes"])
        )
        self.assertEqual(found, listed, "give each roll a page in fight-tables.toml")

    def test_every_number_is_listed(self):
        unscanned = set(FIGHT_TABLES["unscanned_modules"])
        modules = engine_modules()
        self.assertLessEqual(unscanned, set(modules), "a module that is gone")
        found: set[str] = set()
        for module, path in modules.items():
            if module not in unscanned:
                found |= module_numbers(module, path)
        listed = set(FIGHT_TABLES["numbers"]) | set(FIGHT_TABLES["not_rules"])
        by_hand = {name for name in listed if name.split(".")[0] in unscanned}
        for name in by_hand:
            module = name.split(".")[0]
            self.assertIn(name, module_numbers(module, modules[module]))
        self.assertEqual(
            found, listed - by_hand, "give each number a page in fight-tables.toml"
        )

    def test_every_listed_page_and_heading_exists_and_the_index_links_it(self):
        index = FIGHT_TABLES["index_page"]
        index_path = f"{PUBLIC_RULES_PATH}/{index}"
        linked: set[str] = set()
        for href in rendered_page(index_path).hrefs:
            target = target_of(index_path, href)
            assert target is not None and target.page_path is not None, href
            page = target.page_path.removeprefix(f"{PUBLIC_RULES_PATH}/")
            linked.add(f"{page}#{target.fragment}" if target.fragment else page)
        for section in ("rolls", "game_master_rolls", "numbers"):
            for name, target in FIGHT_TABLES[section].items():
                with self.subTest(name=name):
                    page, _, fragment = target.partition("#")
                    anchors = rendered_page(f"{PUBLIC_RULES_PATH}/{page}")
                    if fragment:
                        self.assertIn(fragment, anchors.heading_ids)
                    self.assertIn(target, linked)

    def test_the_index_holds_no_numbers_of_its_own(self):
        # Links, not copies. "Phase 1" and "Phases 3 and 4" name the turn's
        # phases; a digit in a table cell would be a copied rule.
        text = page_text(FIGHT_TABLES["index_page"])
        for line in text.splitlines():
            if line.startswith("|"):
                self.assertNotRegex(line, r"\d", line)
