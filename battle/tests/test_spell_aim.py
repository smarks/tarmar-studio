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
                (8, "Hild", "Blue", (2, 0), {"alive": False, "conscious": False}),
                (9, "Ivar", "Red", (0, 2), {"conscious": False}),
                (10, "Jory", "Blue", (1, 1), {"prone": True}),
            )
        )
        for cell, name in (
            ((0, 0), "spell_aim.your_own_hex"),
            ((0, -1), "1 hex north-west"),
            ((1, 0), "spell_aim.hex_where 1 hex east spell_aim.stands Bram"),
            ((0, 1), "spell_aim.hex_where 1 hex south-east spell_aim.lies Cara"),
            (
                (0, 2),
                "spell_aim.hex_where 2 hexes south-east"
                " spell_aim.lie Dorn common.and_word Ivar",
            ),
            # One who is prone can still fight, and lies there all the same.
            (
                (1, 1),
                "spell_aim.hex_where 2 hexes (1 south-east, 1 east) spell_aim.lies Jory",
            ),
            # The standing are told from the fallen.
            (
                (2, 0),
                "spell_aim.hex_where 2 hexes east"
                " spell_aim.stand Ebba common.and_word Gerd"
                " common.and_word spell_aim.lies Hild",
            ),
        ):
            with self.subTest(cell=cell):
                self.assertEqual(named[cell]["name"], name)

    def test_the_casters_own_hex_names_who_else_is_in_it(self):
        named = self.named(
            board((5, "Dorn", "Blue", (0, 0), {"alive": False, "conscious": False}))
        )
        self.assertEqual(
            named[(0, 0)]["name"],
            "spell_aim.own_hex_where spell_aim.your_own_hex spell_aim.lies Dorn",
        )

    def test_where_it_is_aimed_is_told_from_the_caster(self):
        """An empty hex by how far and which way it is from them, by two legs
        off the six lines; one with someone in it, and their own, as "at" it."""
        named = self.named(board())
        for cell, at in (
            ((0, -1), "spell_aim.hex_from 1 hex north-west spell_aim.from_you"),
            (
                (3, -2),
                "spell_aim.hex_from_off_line east 1 north-east 3 hexes 2"
                " spell_aim.from_you",
            ),
            (
                (1, 0),
                "spell_aim.at_hex spell_aim.hex_where 1 hex east spell_aim.stands Bram",
            ),
            ((0, 0), "spell_aim.at_hex spell_aim.your_own_hex"),
        ):
            with self.subTest(cell=cell):
                self.assertEqual(named[cell]["at"], at)

    def test_a_figure_is_in_every_hex_of_its_body(self):
        """The head of a figure of three hexes is the far one here, so the
        hex a burst aimed at it lands in is not its position."""
        state = board((5, "Grim", "Blue", (0, 3), {"size_hexes": 3, "facing": 5}))
        grim = state.by_id(5)
        self.assertEqual(len(grim.footprint), 3)
        landing = burst.center_on(state.by_id(1), grim)
        self.assertNotEqual(landing, grim.position)
        named = self.named(state)
        for cell in grim.footprint:
            with self.subTest(cell=cell):
                self.assertEqual(named[cell]["target_id"], 5)
                self.assertIn("spell_aim.stands Grim", named[cell]["name"])
        aim, areas = self.aim(state)
        for area in aim["areas"]:
            self.assertEqual(tuple(area["followed"]["5"]["hex"]), landing)
        # What following it strikes is the landing hex's, and no other's: a
        # burst on the far side reaches fewer.
        area = aim["areas"][areas["fire_ball"]]
        followed = dict(area["followed"]["5"])
        followed.pop("hex")
        self.assertEqual(followed, area["struck"][spell_aim.hex_key(landing)])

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
            struck = burst.burst_at(state, rules, cell).struck
            told = area["struck"].get(spell_aim.hex_key(cell), {"full": [], "edge": []})
            for part, divisor in (("full", 1), ("edge", rules.edge_divisor)):
                with self.subTest(cell=cell, part=part):
                    self.assertEqual(
                        told[part],
                        [
                            one.figure.combatant_id
                            for one in struck
                            if one.divisor == divisor
                        ],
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
        self.assertIn("spell_aim.burst_both", line)
        down = board((5, "Dorn", "Blue", (-2, 2), {"conscious": False}))
        aim, _areas = self.aim(down, "fire_ball")
        self.assertIn(
            "spell_aim.foe_down Dorn", aim["areas"][0]["struck"]["-2,2"]["line"]
        )
        self.assertNotIn("-4,4", area["struck"])
        self.assertIn("spell_aim.burst_nobody", area["nobody"])
        # One who is only prone is struck as anyone is, and not told as out.
        prone = board((5, "Dorn", "Blue", (-2, 2), {"prone": True}))
        aim, _areas = self.aim(prone, "fire_ball")
        self.assertIn("spell_aim.foe Dorn", aim["areas"][0]["struck"]["-2,2"]["line"])

    def test_the_casters_side_is_named_before_anyone_else(self):
        """Ebba comes first in the engine's list, and stands where the burst
        is full; the caster and Cara are told of before her."""
        state = BattleState(
            arena_radius=4,
            combatants=[
                tarmar_combatant(
                    combatant_id=pk, name=name, team=team, q=q, r=r, **extra
                )
                for pk, name, team, (q, r), extra in (
                    (3, "Ebba", "Blue", (1, 0), {}),
                    (5, "Cara", "Red", (1, 0), {}),
                    (4, "Finn", "Blue", (1, -1), {}),
                    (1, "Garrick", "Red", (0, 0), {"mana": 9, "max_mana": 9}),
                )
            ],
        )
        aim, areas = self.aim(state, "fire_ball")
        struck = aim["areas"][areas["fire_ball"]]["struck"]
        for cell, whom in (
            # She is in the hex, and the caster and Finn beside it.
            (
                "1,0",
                "spell_aim.burst_both spell_aim.burst_edge spell_aim.you"
                " common.and_word spell_aim.foe Finn spell_aim.half"
                " spell_aim.burst_full spell_aim.friend Cara"
                " common.and_word spell_aim.foe Ebba",
            ),
            # All three beside it.
            (
                "2,-1",
                "spell_aim.burst_edge spell_aim.friend Cara, spell_aim.foe Ebba"
                " common.and_word spell_aim.foe Finn spell_aim.half",
            ),
        ):
            with self.subTest(cell=cell):
                self.assertEqual(
                    struck[cell]["line"], f"spell_aim.burst spell_aim.span 1 3 {whom}"
                )

    def test_a_hex_that_would_hurt_the_casters_side_is_marked(self):
        aim, areas = self.aim(board((5, "Cara", "Red", (0, 1), {"conscious": False})))
        for spell, cell, own in (
            ("fire_ball", "1,0", True),  # A friend in it.
            ("fire_ball", "-1,0", True),  # The caster beside it.
            ("fire_ball", "-3,0", False),
            ("fire_missile", "0,0", True),
            ("fire_missile", "0,1", True),  # A friend who is down.
            ("fire_missile", "2,0", False),
        ):
            with self.subTest(spell=spell, cell=cell):
                area = aim["areas"][areas[spell]]
                self.assertIs(area["struck"][cell]["own"], own)

    def test_the_steps_are_the_boards_six_directions(self):
        aim, areas = self.aim(board())
        self.assertEqual(
            {entry["name"]: tuple(entry["step"]) for entry in aim["steps"]},
            dict(zip(hexes.DIRECTION_NAMES, hexes.AXIAL_DIRECTIONS, strict=True)),
        )
        self.assertEqual(
            {key: aim["areas"][index]["bursts"] for key, index in areas.items()},
            {"fire_missile": False, "fire_ball": True},
        )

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

    def test_a_spell_aimed_at_an_enemy_strikes_them_whoever_shares_their_hex(self):
        """Bram has the lower number, and is who a spell aimed at their hex
        would strike; one aimed at Cara still strikes Cara."""
        aim, areas = self.aim(board((5, "Cara", "Blue", (1, 0), {})))
        area = aim["areas"][areas["fire_missile"]]
        self.assertEqual(area["struck"]["1,0"]["full"], [2])
        self.assertEqual(
            area["followed"],
            {
                str(pk): {
                    "hex": hex_,
                    "full": [pk],
                    "edge": [],
                    "line": "",
                    "own": False,
                }
                for pk, hex_ in ((5, [1, 0]), (3, [2, 0]), (4, [-3, 0]))
            },
        )

    def test_a_spell_may_follow_each_enemy_the_menu_names(self):
        state = board((5, "Cara", "Blue", (0, 1), {"conscious": False}))
        aim, _areas = self.aim(state)
        offered = {
            str(option["target_id"])
            for option in menu_of(state)
            if option["spell_key"] == "fire_ball"
        }
        for area in aim["areas"]:
            self.assertEqual(set(area["followed"]), offered)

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
        row = {"key": "a", "name": "A", "target_id": 2}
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
