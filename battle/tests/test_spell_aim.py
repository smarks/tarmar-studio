"""What the page is told so a player may aim a spell at any hex (#365, #368).

The areas are read against the engine's own (``tarmar_engine.burst``,
``policy.legal_aim_hexes``), so a change to a burst changes both.
"""

from dataclasses import replace

from django.test import SimpleTestCase
from tarmar_engine import burst, hexes, policy
from tarmar_engine.spells import BurstRules, MissBand
from tarmar_engine.state import ContestState

from battle import spell_aim, turn_menu
from battle.classic_adaptation import spell_groups
from battle.engine.state import BattleState
from battle.magic_rules import loaded_spell
from battle.persistence import TARMAR_PROFILE
from battle.services import caster_magic
from battle.tests.test_viewmodel import tarmar_combatant

from .magic_fixtures import seated_rules
from .rulings_words import with_fixed_words

SPELLS = {"fire_missile": 3, "fire_ball": 3, "heal": 3, "shield": 3}


def board(*others: tuple, **caster) -> BattleState:
    """Garrick casting from the centre, with Bram beside, on his side, and
    Ebba and Finn two and three hexes off, against him; ``others`` besides."""
    figures = (
        (2, "Bram", "Red", (1, 0), {}),
        (3, "Ebba", "Blue", (2, 0), {}),
        (4, "Finn", "Blue", (-3, 0), {}),
        *others,
    )
    fields = {
        "mana": 9,
        "max_mana": 9,
        "spells": list(SPELLS),
        "spell_skill_levels": SPELLS,
    }
    return BattleState(
        arena_radius=4,
        combatants=[
            tarmar_combatant(
                combatant_id=1, name="Garrick", team="Red", q=0, r=0, **fields | caster
            ),
            *(
                tarmar_combatant(
                    combatant_id=pk, name=name, team=team, q=q, r=r, **extra
                )
                for pk, name, team, (q, r), extra in figures
            ),
        ],
    )


def menu_of(state: BattleState) -> list[dict]:
    """The caster's menu, as a pause stores it."""
    return [
        option.to_payload()
        for option in turn_menu.player_menu(TARMAR_PROFILE, state, state.by_id(1))
    ]


@with_fixed_words
class AimPayloadTest(SimpleTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(seated_rules())

    def aim(self, state: BattleState, *spells: str) -> tuple[dict, dict[str, int]]:
        aim, areas = spell_aim.aim_payload(
            state, state.by_id(1), [loaded_spell(key) for key in spells or SPELLS]
        )
        assert aim is not None
        return aim, areas

    def named(self, state: BattleState) -> dict[tuple[int, int], dict]:
        aim, _areas = self.aim(state)
        return {tuple(entry["hex"]): entry for entry in aim["hexes"]}

    def test_it_lists_every_hex_the_engine_allows(self):
        state = board()
        self.assertEqual(
            set(self.named(state)),
            set(policy.legal_aim_hexes(state, state.by_id(1), "fire_missile")),
        )

    def test_spells_for_a_friend_take_no_hex(self):
        state = board()
        self.assertEqual(
            spell_aim.aim_payload(
                state, state.by_id(1), [loaded_spell("heal"), loaded_spell("shield")]
            ),
            (None, {}),
        )

    def test_spells_that_strike_alike_share_an_area(self):
        aim, areas = self.aim(board(), "fire_missile", "fire_ball", "lightning_bolt")
        self.assertEqual(areas["fire_missile"], areas["lightning_bolt"])
        self.assertNotEqual(areas["fire_missile"], areas["fire_ball"])
        self.assertEqual(len(aim["areas"]), 2)

    def test_a_hex_is_named_by_who_is_in_it(self):
        named = self.named(
            board(
                (5, "Cara", "Red", (0, 1), {"conscious": False}),
                (6, "Dorn", "Blue", (0, 2), {"alive": False, "conscious": False}),
                (7, "Gerd", "Blue", (2, 0), {}),
            )
        )
        for cell, name in (
            ((0, 0), "tarmar_menu.your_own_hex"),
            ((0, -1), hexes.aimed_hex_text((0, 0), (0, -1))),
            ((1, 0), "spell_aim.hex_stands Bram 1 hex east"),
            ((0, 1), "spell_aim.hex_lies Cara 1 hex south-east"),
            ((0, 2), "spell_aim.hex_lies Dorn 2 hexes south-east"),
            ((2, 0), "spell_aim.hex_several Ebba common.and_word Gerd 2 hexes east"),
        ):
            with self.subTest(cell=cell):
                self.assertEqual(named[cell]["name"], name)

    def test_only_an_enemy_the_menu_names_is_followed(self):
        """A friend's hex, and that of an enemy who is down, is aimed at as a
        hex: the menu offers neither of them."""
        state = board((5, "Cara", "Blue", (0, 1), {"conscious": False}))
        self.assertEqual(
            {
                cell: entry["target_id"]
                for cell, entry in self.named(state).items()
                if entry["target_id"] is not None
            },
            {(2, 0): 3, (-3, 0): 4},
        )
        offered = {
            option["target_id"]
            for option in menu_of(state)
            if option["spell_key"] == "fire_missile"
        }
        self.assertEqual(offered, {3, 4})

    def test_an_enemy_in_a_friends_hex_is_the_one_named(self):
        named = self.named(board((5, "Cara", "Blue", (1, 0), {})))
        self.assertEqual(named[(1, 0)]["target_id"], 5)

    def test_a_burst_strikes_whom_the_engine_says(self):
        state = board()
        aim, areas = self.aim(state)
        area = aim["areas"][areas["fire_ball"]]
        rules = loaded_spell("fire_ball").burst
        assert rules is not None
        for entry in aim["hexes"]:
            cell = tuple(entry["hex"])
            struck = {
                one.figure.combatant_id: one.divisor
                for one in burst.burst_at(state, rules, cell).struck
            }
            told = area["struck"].get(spell_aim.hex_key(cell), {"full": [], "edge": []})
            with self.subTest(cell=cell):
                self.assertEqual(
                    dict.fromkeys(told["full"], 1)
                    | dict.fromkeys(told["edge"], rules.edge_divisor),
                    struck,
                )
        self.assertEqual(
            {tuple(step) for step in area["edge"]}, set(hexes.ring(rules.edge_radius))
        )

    def test_the_burst_line_names_the_caster_and_their_side(self):
        aim, areas = self.aim(board((5, "Cara", "Red", (0, 1), {"conscious": False})))
        area = aim["areas"][areas["fire_ball"]]
        line = area["struck"]["1,0"]["line"]
        for said in (
            "spell_aim.burst_full spell_aim.friend Bram",
            "spell_aim.burst_edge",
            "spell_aim.you",
            "spell_aim.friend_down Cara",
            "spell_aim.foe Ebba",
        ):
            with self.subTest(said=said):
                self.assertIn(said, line)
        self.assertNotIn("-4,4", area["struck"])
        self.assertIn("spell_aim.burst_nobody", area["nobody"])

    def test_the_line_says_the_rules_own_share_and_reach(self):
        bands = (MissBand(1, 2),)
        for rules, share, distance in (
            (BurstRules(2, 1, "1d6", bands), "spell_aim.half", "2"),
            (BurstRules(3, 1, "1d6", bands), "1/3", "2"),
            (
                BurstRules(2, 1, "1d6", (MissBand(1, 1), MissBand(4, 3))),
                "spell_aim.half",
                "spell_aim.span 1 3",
            ),
        ):
            with self.subTest(rules=rules):
                state = board()
                ball = replace(loaded_spell("fire_ball"), burst=rules)
                aim, _areas = spell_aim.aim_payload(state, state.by_id(1), [ball])
                assert aim is not None
                line = aim["areas"][0]["struck"]["2,0"]["line"]
                self.assertIn("spell_aim.burst_edge ", line)
                self.assertIn(share, line)
                self.assertIn(distance, line)

    def test_a_single_target_spell_strikes_the_first_in_the_hex(self):
        """As the engine reads a hex two figures share."""
        state = board((5, "Cara", "Blue", (1, 0), {}))
        aim, areas = self.aim(state)
        area = aim["areas"][areas["fire_missile"]]
        self.assertEqual(area["edge"], [])
        first = state.figures_in([(1, 0)])[0]
        self.assertEqual(area["struck"]["1,0"]["full"], [first.combatant_id])
        self.assertEqual(
            area["struck"]["1,0"]["line"],
            f"spell_aim.strikes spell_aim.friend {first.name}",
        )
        self.assertEqual(area["nobody"], "spell_aim.strikes_nobody")

    def test_an_enemy_is_centered_as_the_engine_centers_them(self):
        state = board()
        aim, _areas = self.aim(state)
        self.assertEqual(aim["centers"], {"3": [2, 0], "4": [-3, 0]})

    def test_a_spell_countered_at_a_hex_is_marked(self):
        aim, _areas = self.aim(board())
        self.assertIsNone(aim["pressed"])
        at_a_figure, _areas = self.aim(
            board(contest=ContestState("fire_ball", 3, [3], 1))
        )
        self.assertIsNone(at_a_figure["pressed"])
        at_a_hex, _areas = self.aim(
            board(contest=ContestState("fire_ball", None, [3], 1, target_hex=(1, 1)))
        )
        self.assertEqual(at_a_hex["pressed"], {"key": "fire_ball", "hex": [1, 1]})


@with_fixed_words
class SpellGroupsTest(SimpleTestCase):
    """The stage a spell at a time, its targets under it, as the menu has them."""

    def setUp(self):
        super().setUp()
        self.enterContext(seated_rules())

    def stage(self, state: BattleState) -> dict:
        magic = caster_magic(state, 1, menu_of(state))
        assert magic is not None
        return magic

    def test_a_spell_has_one_entry_and_a_target_for_each_it_may_name(self):
        casts = self.stage(board())["casts"]
        self.assertEqual(
            [
                (cast["key"], [target["target_name"] for target in cast["targets"]])
                for cast in casts
            ],
            [
                ("fire_missile", ["Ebba", "Finn"]),
                ("fire_ball", ["Ebba", "Finn"]),
                ("heal", ["tarmar_menu.yourself", "Bram"]),
                ("shield", ["tarmar_menu.yourself", "Bram"]),
            ],
        )
        self.assertEqual(
            [cast["name"] for cast in casts][:2], ["Fire Missile", "Fire Ball"]
        )
        self.assertEqual([cast["area"] for cast in casts], [0, 1, None, None])

    def test_the_castable_targets_are_the_menus(self):
        for label, state in (
            ("mana", board()),
            ("no mana", board(mana=0)),
            ("shielded", board(active_spells=["shield"])),
        ):
            offered = {
                (option["spell_key"], option["target_id"])
                for option in menu_of(state)
                if option["spell_key"] and not option.get("borrow")
            }
            with self.subTest(label):
                self.assertEqual(
                    {
                        (cast["key"], target["target_id"])
                        for cast in self.stage(state)["casts"]
                        for target in cast["targets"]
                        if target["castable"]
                    },
                    offered,
                )

    def test_a_target_keeps_its_own_reason(self):
        casts = self.stage(board(active_spells=["shield"]))["casts"]
        [shield] = [cast for cast in casts if cast["key"] == "shield"]
        self.assertEqual(
            [(one["target_name"], one["reason"]) for one in shield["targets"]],
            [("tarmar_menu.yourself", "cast_stage.renews"), ("Bram", "")],
        )

    def test_a_true_cast_is_apart_from_the_recipe_cast(self):
        row = {"key": "a", "spell_name": "A", "name": "A → B", "target_id": 2}
        groups = spell_groups(
            [row, {**row, "true_cast": True}, {**row, "target_id": 3}], {"a": 0}
        )
        self.assertEqual(
            [
                (group["true_cast"], [one["target_id"] for one in group["targets"]])
                for group in groups
            ],
            [(False, [2, 3]), (True, [2])],
        )
        self.assertEqual(groups[0]["targets"][0], {"target_id": 2})
