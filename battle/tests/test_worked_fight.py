"""The worked fight on the rules pages is the fight the engine fights (#370).

``combat/worked-fight.md`` resolves three turns by hand, every number taken
from the rules pages. This module reads the figures, the dice and the results
out of that page, gives the engine the same figures and the same dice, and
compares the two roll by roll and pool by pool. The page's sentences are held
to the same log: each one that states a number, an order or an outcome is
written here with the log's own values in it, and no other sentence may hold a
number. The page holds the numbers; only what each figure chose to do, and
where it stood, is written here.
"""

import math
import re
from typing import NamedTuple

from django.test import SimpleTestCase
from tarmar_engine.policy import Candidate, Decision, RetreatChoice
from tarmar_engine.resolution import applied_armour_stops
from tarmar_rules import combat as combat_rules

from battle import services
from battle.engine import combat_math, engine, hexes
from battle.engine.state import BattleState, CombatantState, WeaponState
from battle.profiles import tarmar_engine_profile
from characters.equipment import get_armour_tier
from characters.equipment_rules import equipment_catalog, equipment_rules
from characters.models import Character
from reference.markdown_tables import table_rows_under_heading
from reference.paths import PUBLIC_RULES_DIR

from .test_engine import ScriptedRoller

PAGE = (PUBLIC_RULES_DIR / "combat" / "worked-fight.md").read_text()
FIGURES_HEADING = "## The Figures"
ATTACKS_HEADING = "Worked out once, before anyone rolls:"
TURN_HEADINGS = ("## Turn One", "## Turn Two", "## Turn Three")
AFTER_TURN_HEADER = "| After the turn"
NOTHING = "—"

#: The engine's name for each roll the page's Roll column names.
ROLL_PURPOSES = {
    "Initiative": "initiative",
    "Attack": "attack",
    "Confirm": "confirm",
    "Damage": "damage",
    "Fumble": "fumble",
    "Casting": "casting",
    "Aim": "spell aim",
    "Spell damage": "spell damage",
}


class Standing(NamedTuple):
    """Where a figure starts, which way it faces and whose side it is on."""

    position: tuple[int, int]
    facing: int
    team: str


STANDINGS = {
    "Mara": Standing((0, 0), 0, "travellers"),
    "Ivo": Standing((-5, 0), 0, "travellers"),
    "Garrick": Standing((2, 0), 3, "robbers"),
    "Tess": Standing((-2, 5), 2, "robbers"),
}

#: Each turn's choices: the option's letter, its target and its spell.
CHOICES: tuple[dict[str, tuple[str, str, str]], ...] = (
    {
        "Mara": ("b", "Garrick", ""),
        "Ivo": ("h", "", "blur"),
        "Garrick": ("j", "Mara", ""),
        "Tess": ("f", "Ivo", ""),
    },
    {
        "Mara": ("j", "Garrick", ""),
        "Ivo": ("h", "Garrick", "fire_bolt"),
        "Garrick": ("j", "Mara", ""),
        "Tess": ("f", "Ivo", ""),
    },
    {
        "Mara": ("j", "Garrick", ""),
        "Ivo": ("h", "Tess", "fire_missile"),
        "Garrick": ("j", "Mara", ""),
        "Tess": ("f", "Mara", ""),
    },
)

IVOS_SPELLS = ("fire_missile", "fire_ball", "fire_bolt", "blur")


def number(cell: str) -> int:
    """The first whole number in a cell, whichever minus it is typed with."""
    match = re.search(r"-?\d+", cell.replace("−", "-"))
    assert match is not None, cell
    return int(match.group())


def catalog_id(items: dict, name: str) -> str:
    """The id of the one catalog item with this name."""
    (identifier,) = [key for key, item in items.items() if item.name == name]
    return identifier


def page_mana() -> int:
    """The mana the page gives Ivo."""
    match = re.search(r"a mage with (\d+) mana", " ".join(PAGE.split()))
    assert match is not None
    return int(match.group(1))


def garricks_fatigue() -> int:
    """The Fatigue the page starts Garrick on."""
    match = re.search(r"has (\d+) of his \d+ Fatigue left", " ".join(PAGE.split()))
    assert match is not None
    return int(match.group(1))


def page_distance(pattern: str) -> int:
    """A distance in hexes the page states, where ``pattern`` finds it."""
    match = re.search(pattern, " ".join(PAGE.split()))
    assert match is not None, pattern
    return int(match.group(1))


def carried(*items: tuple[str, str]) -> Character:
    """A character wearing and holding these catalog items, and nothing else.

    Args:
        items: Each item's category and catalog id.
    """
    catalog = equipment_catalog()
    by_category = {"weapons": catalog.weapons, "armor": catalog.armour}
    return Character(
        equipment=[
            {
                "item_id": identifier,
                "name": by_category[category][identifier].name,
                "category": category,
                "quantity": 1,
                "weight": by_category[category][identifier].weight,
                "in_pack": False,
            }
            for category, identifier in items
        ]
    )


def character_thresholds(pool: int) -> dict:
    """The sheet's injury thresholds for a pool of this size."""
    return Character()._pool_injury_thresholds(pool)


def page_figures() -> list[CombatantState]:
    """The four figures as the page's first table describes them, each moving
    as its attributes and the weight of what it carries let it."""
    catalog = equipment_catalog()
    header, *rows = table_rows_under_heading(PAGE, FIGURES_HEADING)
    figures: list[CombatantState] = []
    for combatant_id, row in enumerate(rows, start=1):
        cells = dict(zip(header, row, strict=True))
        standing = STANDINGS[cells["Figure"]]
        weapon, skill, skills = WeaponState(), 0, {}
        items: list[tuple[str, str]] = []
        if cells["Weapon"] != NOTHING:
            weapon_id = catalog_id(dict(catalog.weapons), cells["Weapon"])
            weapon = services._catalog_weapon(weapon_id)
            skill = number(cells["Skill"])
            skills = {weapon_id: skill}
            items.append(("weapons", weapon_id))
        tier, stops = "None", 0
        if cells["Armour"] != NOTHING:
            armour_id = catalog_id(dict(catalog.armour), cells["Armour"])
            tier = get_armour_tier(armour_id) or tier
            stops = catalog.armour[armour_id].stops
            items.append(("armor", armour_id))
        bearer = carried(*items)
        bearer.strength = number(cells["STR"])
        bearer.dexterity = number(cells["DEX"])
        bearer.constitution = number(cells["CON"])
        gaits = services._seated_gaits(bearer)
        fatigue, body = number(cells["Fatigue"]), number(cells["Body"])
        figures.append(
            CombatantState(
                combatant_id=combatant_id,
                name=cells["Figure"],
                strength=number(cells["STR"]),
                dexterity=number(cells["DEX"]),
                intelligence=number(cells["INT"]),
                wisdom=number(cells["WIS"]),
                constitution=number(cells["CON"]),
                max_fatigue=fatigue,
                fatigue=fatigue,
                max_body=body,
                body=body,
                q=standing.position[0],
                r=standing.position[1],
                facing=standing.facing,
                team=standing.team,
                armour_tier=tier,
                stops=stops,
                weapon=weapon,
                weapon_skill_level=skill,
                weapon_skills=skills,
                move_walk=gaits.walk,
                move_jog=gaits.jog,
                move_run=gaits.run,
                move_sprint=gaits.sprint,
            )
        )
    by_name = {figure.name: figure for figure in figures}
    by_name["Garrick"].fatigue = garricks_fatigue()
    mage = by_name["Ivo"]
    mage.mana = mage.max_mana = page_mana()
    mage.spells = list(IVOS_SPELLS)
    mage.spell_skill_levels = dict.fromkeys(IVOS_SPELLS, 1)
    return figures


def turn_section(turn: int) -> str:
    """The page's text for one turn, counted from 0."""
    return PAGE.split(TURN_HEADINGS[turn], 1)[1].split("\n## ", 1)[0]


def page_rolls(turn: int) -> list[dict[str, str]]:
    """One turn's roll table, a dict for each row."""
    header, *rows = table_rows_under_heading(PAGE, TURN_HEADINGS[turn])
    return [dict(zip(header, row, strict=True)) for row in rows]


def page_faces(row: dict[str, str]) -> list[int]:
    """The dice one row of the page shows."""
    return [int(face) for face in row["Dice"].split(", ")]


def prose_of(text: str) -> str:
    """The sentences of a piece of the page: no tables, on one line."""
    lines = [line for line in text.splitlines() if not line.startswith("|")]
    return " ".join(" ".join(lines).split())


class TurnLog:
    """What one turn's log says, for the page's sentences to be held to."""

    #: How the page says each place in the turn's order.
    PLACES = ("First", "Second", "Third", "Last")

    def __init__(self, events: list[dict], state: BattleState) -> None:
        self.events = events
        self.state = state

    def payloads(self, event_type: str, key: str) -> list[dict]:
        """The payloads of one type of event that hold ``key``, in order."""
        return [
            event["payload"]
            for event in self.events
            if event["event_type"] == event_type and key in event["payload"]
        ]

    def name(self, combatant_id: int) -> str:
        return self.state.by_id(combatant_id).name

    @property
    def damage(self) -> list[dict]:
        """Each hit: ``net``, ``raw``, ``stopped`` and ``target``."""
        return self.payloads("damage", "net")

    @property
    def blows(self) -> dict[tuple[str, str], dict]:
        """Each attack, by attacker and target."""
        return {
            (event["message"].split()[0], self.name(event["payload"]["target"])): event[
                "payload"
            ]
            for event in self.events
            if event["event_type"] == "action" and "attack_roll" in event["payload"]
        }

    def mana(self, verb: str) -> int:
        """The mana Ivo paid this turn to "casts" or to "renews"."""
        (message,) = [
            event["message"]
            for event in self.events
            if event["event_type"] == "action"
            and event["message"].startswith(f"Ivo {verb} ")
        ]
        match = re.search(r"\((?:3d6 [^)]*\): success \()?(\d+) mana", message)
        assert match is not None, message
        return int(match.group(1))

    @property
    def order(self) -> list[str]:
        """The figures in initiative order."""
        (payload,) = self.payloads("info", "order")
        return [self.name(combatant_id) for combatant_id in payload["order"]]

    @property
    def acted(self) -> list[str]:
        """The figures in the order they acted."""
        names = [
            event["message"].split()[0]
            for event in self.events
            if event["event_type"] == "action" and " renews " not in event["message"]
        ]
        return list(dict.fromkeys(names))

    @property
    def places(self) -> list[str]:
        """What the page says of each initiative roll, in the rolls' order.

        Ivo ties in two of the turns, and the page says with whom and why he
        is before or after her: the higher DEX.
        """
        totals = {
            event["message"].split()[0]: event["payload"]["total"]
            for event in self.events
            if event["event_type"] == "roll"
            and event["payload"]["purpose"] == "initiative"
        }
        dexterity = {each.name: each.dexterity for each in self.state.combatants}
        cells = {name: self.PLACES[self.order.index(name)] for name in totals}
        for other, total in totals.items():
            if other != "Ivo" and total == totals["Ivo"]:
                whose = "his" if dexterity["Ivo"] > dexterity[other] else "her"
                cells["Ivo"] += f": ties with {other}, and {whose} DEX is higher"
        return list(cells.values())


class WorkedFightTest(SimpleTestCase):
    """The page's fight, fought again by the engine with the page's dice."""

    maxDiff = None

    def setUp(self) -> None:
        self.state = BattleState(arena_radius=8, combatants=page_figures())
        self.ids = {figure.name: figure.combatant_id for figure in page_figures()}
        self.roller = ScriptedRoller(
            [
                page_faces(row)
                for turn in range(len(TURN_HEADINGS))
                for row in page_rolls(turn)
            ]
        )

    def _fight(self, turn: int) -> list[dict]:
        """Run one turn; the events the engine logs."""
        events: list[dict] = []

        def choose(_state: BattleState, actor: CombatantState) -> Decision:
            letter, target, spell = CHOICES[turn][actor.name]
            return Decision(
                Candidate(
                    letter,
                    engine.actions.ALL_OPTIONS[letter],
                    0,
                    "",
                    target_id=self.ids.get(target),
                    spell_key=spell,
                )
            )

        def choose_retreat(
            _state: BattleState,
            _pusher: CombatantState,
            _victim: CombatantState,
            destinations: list[tuple[int, int]],
            _may_follow: list[tuple[int, int]],
        ) -> RetreatChoice:
            follows = "steps after him" in " ".join(turn_section(turn).split())
            return RetreatChoice(destinations[0], follows)

        engine.run_turn(
            self.state,
            self.roller,
            events.append,
            choose,
            profile=tarmar_engine_profile(),
            choose_retreat=choose_retreat,
        )
        return events

    def _compare_rolls(self, turn: int, events: list[dict]) -> None:
        """Each roll the engine made against the page's row for it."""
        rolled = [
            (event["message"].split()[0], event["payload"])
            for event in events
            if event["event_type"] == "roll"
        ]
        rows = page_rolls(turn)
        self.assertEqual(
            [(name, payload["purpose"]) for name, payload in rolled],
            [(row["Who"], ROLL_PURPOSES[row["Roll"].split(",")[0]]) for row in rows],
        )
        for row, (_name, payload) in zip(rows, rolled, strict=True):
            with self.subTest(turn=turn + 1, who=row["Who"], roll=row["Roll"]):
                self.assertEqual(payload["faces"], page_faces(row))
                self.assertEqual(payload["modifier"], number(row["Add"]))
                self.assertEqual(payload["total"], number(row["Total"]))
                needs = None if row["Needs"] == NOTHING else number(row["Needs"])
                self.assertEqual(payload["target_number"], needs)
                if needs is not None:
                    self.assertEqual(
                        payload["roll_under"], row["Needs"].endswith("or less")
                    )

    def _compare_losses(self, turn: int, events: list[dict]) -> None:
        """What each hit took, against the sentence the page ends it with."""
        stated = re.findall(
            r"(\w+) (?:has no armour and )?loses (\d+) Fatigue", turn_section(turn)
        )
        dealt = [
            (self.state.by_id(event["payload"]["target"]).name, event["payload"]["net"])
            for event in events
            if event["event_type"] == "damage"
        ]
        self.assertEqual(dealt, [(name, int(loss)) for name, loss in stated])

    def _compare_pools(self, turn: int) -> None:
        """Every figure's pools after the turn, against the page's table."""
        section = turn_section(turn)
        lines = section[section.index(AFTER_TURN_HEADER) :]
        rows = table_rows_under_heading("\n" + lines, "\n")[1:]
        self.assertEqual([row[0] for row in rows], list(self.ids))
        for name, fatigue, body, mana in rows:
            with self.subTest(turn=turn + 1, figure=name):
                figure = self.state.by_id(self.ids[name])
                self.assertEqual(figure.fatigue, number(fatigue))
                self.assertEqual(figure.body, number(body))
                if mana != NOTHING:
                    self.assertEqual(figure.mana, number(mana))

    def _assert_prose(self, text: str, sentences: list[str]) -> None:
        """Each sentence is in the page's prose, and no other holds a number."""
        rest = prose_of(text)
        for sentence in sentences:
            self.assertIn(sentence, rest)
            rest = rest.replace(sentence, "", 1)
        self.assertNotRegex(rest, r"\d", "a number no sentence here accounts for")

    def _compare_cells(self, turn: int, cells: list[str]) -> None:
        """The "What happens" column, from the top."""
        self.assertEqual([row["What happens"] for row in page_rolls(turn)], cells)

    def test_the_sentences_before_the_fight(self):
        figures = {figure.name: figure for figure in page_figures()}
        mara, ivo, garrick, tess = figures.values()
        catalog = equipment_catalog()
        rows = table_rows_under_heading(PAGE, FIGURES_HEADING)[1:]
        loads = {
            name: sum(
                item.weight
                for item in [*catalog.weapons.values(), *catalog.armour.values()]
                if item.name in cells
            )
            for name, *cells in rows
        }
        rules = equipment_rules().encumbrance
        for heavy in (mara, garrick):
            level = rules.level_for(loads[heavy.name], heavy.strength)
            self.assertEqual(level, "overloaded")
            self.assertEqual((heavy.move_jog, heavy.move_run), (heavy.move_walk, 0))
        self.assertEqual(mara.move_walk, garrick.move_walk)

        def apart(one: CombatantState, other: CombatantState) -> int:
            return hexes.distance(one.position, other.position)

        self._assert_prose(
            PAGE.split(FIGURES_HEADING, 1)[1].split(TURN_HEADINGS[0], 1)[0],
            [
                f"Ivo is a mage with {ivo.max_mana} mana",
                f"has {garrick.fatigue} of his {garrick.max_fatigue} Fatigue left",
                f"Mara starts {apart(mara, garrick)} hexes from Garrick, and Tess "
                f"{apart(tess, ivo)} hexes from Ivo.",
                f"Mara has {loads['Mara']:g} lbs on STR {mara.strength}, and "
                f"Garrick {loads['Garrick']:g} lbs on STR {garrick.strength}. Both "
                "are Overloaded, so neither can do more than walk "
                f"{mara.move_walk} hex a turn.",
            ],
        )

    def test_the_pools_are_ones_the_attributes_can_give(self):
        """derived-pools.md: the attributes and 2d6, and two thirds of that."""
        for name, *cells in table_rows_under_heading(PAGE, FIGURES_HEADING)[1:]:
            strength, dexterity, *others = (int(cell) for cell in cells[:5])
            fatigue, body = (int(cell) for cell in cells[5:7])
            rolled = fatigue - max(strength, dexterity) - sum(others)
            self.assertIn(rolled, range(2, 13), name)
            self.assertEqual(body, math.ceil(fatigue * 2 / 3), name)

    def test_the_sentences_of_turn_one(self):
        log = TurnLog(self._fight(0), self.state)
        shot, blow = log.damage
        fresh = combat_math.attack_numbers(
            self._unhurt("Garrick"), self.state.by_id(self.ids["Mara"]), ranged=False
        ).bonus
        hurt = fresh - log.blows["Garrick", "Mara"]["to_hit_bonus"]
        self._compare_cells(
            0,
            [
                *log.places,
                "Hits",
                f"Ivo has no armour and loses {shot['net']} Fatigue",
                f"Blur is up, for {log.mana('casts')} mana",
                "Hits",
                f"Armour stops {blow['stopped']}: Garrick loses {blow['net']} Fatigue",
                f"Misses. Being hurt takes {hurt} off his +{fresh}",
            ],
        )
        (charge,) = log.payloads("movement", "gait")
        (push,) = log.payloads("movement", "victim")
        self.assertEqual(
            [log.name(hit["target"]) for hit in log.damage], ["Ivo", "Garrick"]
        )
        mara = self.state.by_id(self.ids["Mara"])
        self.assertEqual(push["pusher_to"], list(mara.position))
        self.assertNotEqual(push["pusher_to"], charge["to"], "she steps after him")
        garrick = self.state.by_id(self.ids["Garrick"])
        half = character_thresholds(garrick.max_fatigue)["minus_one_at"]
        self.assertLessEqual(garrick.fatigue, half)
        self._assert_prose(
            turn_section(0),
            [
                "Tess and Ivo stay where they are. Mara takes CHARGE ATTACK and "
                f"walks {charge['hexes']} hex, which puts her beside Garrick and "
                "engages them both.",
                f"**Actions** go by DEX: {', '.join(log.acted)}.",
                "Mara hurt Garrick and nobody hurt her. She pushes him back a hex "
                "and steps after him.",
                f"Garrick is below half of {garrick.max_fatigue}, which is {half}, "
                f"so he is at −{hurt}.",
            ],
        )

    def test_the_sentences_of_turn_two(self):
        self._fight(0)
        log = TurnLog(self._fight(1), self.state)
        (bolt,) = log.damage
        tess, ivo = (self._unhurt(name) for name in ("Tess", "Ivo"))
        fresh = combat_math.attack_numbers(tess, ivo, ranged=True).bonus
        blurred = fresh - log.blows["Tess", "Ivo"]["to_hit_bonus"]
        swing = log.blows["Garrick", "Mara"]
        (short_by,) = [
            payload["target_number"] - payload["total"]
            for payload in log.payloads("roll", "purpose")[-1:]
        ]
        hurt = (
            combat_math.attack_numbers(
                self._unhurt("Garrick"), self._unhurt("Mara"), ranged=False
            ).bonus
            - swing["to_hit_bonus"]
        )
        self.assertEqual(short_by, hurt)
        self._compare_cells(
            1,
            [
                *log.places,
                f"Misses. Blur takes {blurred} off her +{fresh}",
                f"The bolt forms, for {log.mana('casts')} mana",
                "Hits",
                f"Armour stops {bolt['stopped']}: Garrick loses {bolt['net']} Fatigue",
                "Misses",
                f"Misses, by the {hurt} that being hurt costs him",
            ],
        )
        self.assertEqual(log.payloads("movement", "gait"), [], "nobody moves")
        self.assertEqual(log.payloads("movement", "victim"), [], "nobody is pushed")
        self._assert_prose(
            turn_section(1),
            [
                f"Ivo pays {log.mana('renews')} mana and keeps Blur up.",
                "nobody moves.",
                f"it stops all {bolt['stopped']} against the bolt. Only a heavy "
                "weapon halves it.",
                "nobody landed a blow. A spell does not count.",
            ],
        )

    def test_the_sentences_of_turn_three(self):
        self._fight(0)
        self._fight(1)
        log = TurnLog(self._fight(2), self.state)
        missile, critical = log.damage
        shot = log.blows["Tess", "Mara"]
        self.assertEqual(shot["arc"], "side")
        self.assertEqual(hexes.missile_range_penalty(shot["distance"]), 0)
        side = hexes.arc_to_hit_bonus(shot["arc"])
        damage_rolls = [
            payload["modifier"]
            for payload in log.payloads("roll", "purpose")
            if payload["purpose"] == "damage"
        ]
        self.assertEqual(damage_rolls[1:], [0, 0])
        garrick = self.state.by_id(self.ids["Garrick"])
        lost_body = garrick.max_body - garrick.body
        self._compare_cells(
            2,
            [
                *log.places,
                "A natural 1: a fumble",
                "She drops the bow",
                f"The missile forms, for {log.mana('casts')} mana",
                "Hits",
                f"Armour stops {missile['stopped']}: Tess loses {missile['net']} "
                "Fatigue",
                "A natural 20: a critical",
                "Confirmed: triple damage, and Body as well",
                f"The +{damage_rolls[0]} counts once",
                "Dice alone",
                f"{critical['raw']} in all. Armour stops {critical['stopped']}: "
                f"Garrick loses {critical['net']} Fatigue and {lost_body} Body",
            ],
        )
        self.assertFalse(
            self.state.by_id(self.ids["Tess"]).weapon.item_id, "the bow is dropped"
        )
        self.assertEqual(self.state.by_id(self.ids["Ivo"]).mana, 0)
        self.assertNotIn("Garrick", log.acted)
        self.assertTrue(log.payloads("status", "bleeding"))
        (push,) = log.payloads("movement", "victim")
        mara = self.state.by_id(self.ids["Mara"])
        self.assertEqual(push["pusher_to"], list(mara.position))
        self.assertFalse(
            any("advances" in event["message"] for event in log.events),
            "Mara stays where she is",
        )
        half = -character_thresholds(garrick.max_fatigue)["survival_save_at"]
        self._assert_prose(
            turn_section(2),
            [
                f"Mara, who is {shot['distance']} hexes away and has her side to the "
                f"bow. That is no penalty for range, and +{side} for the side.",
                f"Ivo pays {log.mana('renews')} mana for Blur again, and the missile "
                "takes his last.",
                "Garrick is unconscious before his turn to act comes, and loses it.",
                "Mara pushes the fallen man back a hex and stays where she is.",
                f"Garrick's Fatigue is −{-garrick.fatigue}, and half of "
                f"{garrick.max_fatigue} rounded up is {half}: at −{half} he would "
                "have had to save, this turn and every turn after.",
            ],
        )
        self.assertGreater(garrick.fatigue, -half)

    def _unhurt(self, name: str) -> CombatantState:
        """One of the page's figures at full Fatigue, where it stands now."""
        (figure,) = [each for each in page_figures() if each.name == name]
        now = self.state.by_id(self.ids[name])
        figure.fatigue = figure.max_fatigue
        figure.position, figure.facing = now.position, now.facing
        return figure

    def test_the_engine_fights_the_same_fight(self):
        for turn in range(len(TURN_HEADINGS)):
            events = self._fight(turn)
            self._compare_rolls(turn, events)
            self._compare_losses(turn, events)
            self._compare_pools(turn)
            pushed = any("forces Garrick back" in event["message"] for event in events)
            self.assertEqual(
                pushed, "back a hex" in " ".join(turn_section(turn).split())
            )
        self.assertEqual(self.roller.faces_queue, [], "dice the engine never threw")
        self.assertFalse(self.state.by_id(self.ids["Garrick"]).conscious)

    def test_the_attacks_worked_out_beforehand(self):
        figures = {figure.name: figure for figure in page_figures()}
        distances = {
            "Tess at Ivo": page_distance(r"Tess (\d+) hexes from Ivo"),
            "Tess at Mara": page_distance(r"Mara, who is (\d+) hexes away"),
        }
        rows = table_rows_under_heading(PAGE, ATTACKS_HEADING)[1:]
        for attack, bonus, target_number, damage, stops in rows:
            with self.subTest(attack=attack):
                attacker, defender = (figures[name] for name in attack.split(" at "))
                attacker.fatigue = attacker.max_fatigue
                attacker.position, attacker.facing = (0, 0), 0
                defender.position = (distances.get(attack, 1), 0)
                defender.facing = 3
                numbers = combat_math.attack_numbers(
                    attacker, defender, ranged=attack in distances
                )
                parts = re.findall(r"[+−]\d+", bonus)
                self.assertEqual(numbers.bonus, sum(number(part) for part in parts))
                self.assertEqual(numbers.target_number, number(target_number))
                worked = re.search(r"is (\d+), and \w+'s DEX adds (\d+)", target_number)
                adds = combat_rules.attribute_bonus(defender.dexterity)
                if worked is not None:
                    base, stated = (int(each) for each in worked.groups())
                    self.assertEqual(stated, adds)
                    self.assertEqual(base + stated, numbers.target_number)
                self.assertEqual(number(stops), defender.stops)
                dice, strength = damage.split(", STR ")
                self.assertEqual(attacker.weapon.damage, dice)
                self.assertEqual(
                    combat_rules.attribute_bonus(attacker.strength), number(strength)
                )
                self.assertEqual(
                    applied_armour_stops(
                        defender.stops,
                        attacker.weapon.weapon_class,
                        defender.armour_tier,
                    ),
                    number(stops.split()[-1]),
                )
