"""Each day added rolls the canon's encounter checks: one by day, one in the
evening, and a follow-up after an encounter (issue #427).

The reader's tests and the service's run on a page written here, never on a
canon's: what a canon's odds are is the canon's, and no test may depend on
them. The dice are pinned through the site's own roller (``pinned_dice``),
and each seed is found by drawing exactly as the service draws, so a test
knows which faces each check showed and what each encounter met was. The
guards at the end read the loaded canon's page and the default canon's, and
hold each to the shape the reader needs without quoting a row.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from common.rolling import (
    MAX_DIE_SIDES,
    MIN_DIE_SIDES,
    Roller,
    RollerDraws,
    pinned_dice,
)
from common.test_helpers import CANON_EXPECTATIONS, CANON_EXPECTATIONS_FILE
from encounters.generation import (
    PLAINS,
    ROADS,
    SUBTABLES,
    TERRAINS,
    GeneratedEncounter,
    generate_encounter,
)
from expeditions import days as day_count
from expeditions import encounter_checks, encounters, groups, services, undo, views
from expeditions.encounter_checks import (
    BY_DAY,
    CHECK_KINDS,
    CHECKS_PAGE_SLUG,
    ENCOUNTER,
    FOLLOW_UP,
    IN_THE_EVENING,
    NO_ENCOUNTER,
    TITLE_JOIN,
    Check,
    TerrainChecks,
    load_checks,
    parse_checks,
)
from expeditions.figures import stats_of
from expeditions.models import (
    KIND_DAYS,
    KIND_ENCOUNTER_ROLLED,
    KIND_STARTED,
    KIND_TERRAIN_SET,
    KIND_UNDONE,
    STARTING_TERRAIN,
    Encounter,
    Expedition,
    ExpeditionEvent,
)
from expeditions.panels import PANEL_DAYS, drawn
from expeditions.services import PAYLOAD_AFTER, PAYLOAD_BEFORE, ExpeditionRefusal
from expeditions.wording import words
from reference.leak_rules import find_leaks, load_forbidden_terms
from reference.paths import DEFAULT_CANON_DIR, GM_TOOLS_DIR
from ruins.tables import parse_tables

from .helpers import (
    ExpeditionTestCase,
    bestiary_numbers,
    keeping_nothing,
    with_fixed_wording,
)

#: The terrain the tests' expedition is out in, and one the page has no
#: section for.
TERRAIN = TERRAINS[1]
UNCHECKED_TERRAIN = TERRAINS[3]

#: A page of this file's own invention. Each check has a die of its own, so
#: a roll's record says which check it was: by day a four-sided die, an
#: encounter on a one; in the evening an eight-sided, on a seven or an eight;
#: the follow-up a twelve-sided, on a twelve. A second terrain, headed in
#: another case, never meets anything in the evening. Prose, a section with
#: no table, and a table that is no die's are no terrain's.
PAGE = f"""# Encounter Checks

Prose is not a check.

## How to read this

A section with no dice table is no terrain either.

| Column | Another |
| ------ | ------- |
| not a  | die     |

## {TERRAIN.title()}

| d4  | {TERRAIN.title()}: by day | d8  | {TERRAIN.title()}: in the evening |
| --- | ------------------------- | --- | --------------------------------- |
| 1   | Encounter                 | 1−6 | No encounter                      |
| 2−4 | No encounter              | 7−8 | Encounter                         |

| d12  | {TERRAIN.title()}: follow-up |
| ---- | ---------------------------- |
| 1−11 | No encounter                 |
| 12   | Encounter                    |

## {TERRAINS[0].upper()}

| d4  | {TERRAINS[0].upper()}: by day | d4  | {TERRAINS[0].upper()}: in the evening |
| --- | ----------------------------- | --- | ------------------------------------- |
| 1   | Encounter                     | 1−4 | No encounter                          |
| 2−4 | No encounter                  |     |                                       |

| d4  | {TERRAINS[0].upper()}: follow-up |
| --- | -------------------------------- |
| 1   | Encounter                        |
| 2−4 | No encounter                     |
"""

#: The tests' own checks, as the reader reads them from the page above.
TEST_CHECKS = parse_checks(PAGE)[TERRAIN]
#: Which faces of each of them mean an encounter and which mean none, as runs:
#: the page above, read by eye.
TEST_FACES: dict[str, tuple[tuple[int, int], tuple[int, int]]] = {
    BY_DAY: ((1, 1), (2, 4)),
    IN_THE_EVENING: ((7, 8), (1, 6)),
    FOLLOW_UP: ((12, 12), (1, 11)),
}
#: How many seeds a test looks through for the dice it needs.
SEEDS_SEARCHED = 5000


@dataclass(frozen=True)
class Shown:
    """One check a day rolled under pinned dice, and what it met."""

    check: Check
    face: int
    met: GeneratedEncounter | None


def days_rolled(seed: int, days: int) -> list[Shown]:
    """What ``days`` days' checks show under ``pinned_dice(seed)``, drawn as
    the service draws them: each day the check by day, then the one in the
    evening; after either meets something, the tables on a roller of their
    own drawing from the same pinned source, then the follow-up, and the
    tables again if that meets something.

    The draws match the service's only while every encounter met rolls no
    die after the tables (:func:`a_pack`), which the predicates below hold
    to."""
    shown: list[Shown] = []

    def roll(check: Check) -> bool:
        face = Roller().roll(check.dice, purpose=day_count.CHECK_PURPOSES[check.kind])
        met = None
        if check.meets(face.total):
            met = generate_encounter(TERRAIN, roller=Roller())
        shown.append(Shown(check, face.total, met))
        return met is not None

    with pinned_dice(seed):
        for _day in range(days):
            for check in (TEST_CHECKS.by_day, TEST_CHECKS.in_the_evening):
                if roll(check):
                    roll(TEST_CHECKS.follow_up)
    return shown


def a_pack(met: GeneratedEncounter | None) -> bool:
    """An encounter the bestiary stands, two or more of: it rolls no die
    after the tables but those that vary its monsters, which
    :func:`bestiary_numbers` keeps out of the pinned sequence, so
    :func:`days_rolled` draws all the service draws."""
    return (
        met is not None and met.entry.beast_slug is not None and (met.count or 0) >= 2
    )


def exact(shown: list[Shown]) -> bool:
    """Every encounter met is one :func:`days_rolled` draws whole."""
    return all(one.met is None or a_pack(one.met) for one in shown)


def kinds_met(shown: list[Shown]) -> list[str]:
    return [one.check.kind for one in shown if one.met is not None]


def seed_showing(days: int, wanted: Callable[[list[Shown]], bool]) -> int:
    """The first seed whose ``days`` days of checks are as ``wanted`` says,
    and are drawn whole (:func:`exact`)."""
    for seed in range(1, SEEDS_SEARCHED):
        shown = days_rolled(seed, days)
        if exact(shown) and wanted(shown):
            return seed
    raise AssertionError(f"no seed under {SEEDS_SEARCHED} shows that")


def nothing_met(shown: list[Shown]) -> bool:
    return not kinds_met(shown)


def met_by_day_only(shown: list[Shown]) -> bool:
    return kinds_met(shown) == [BY_DAY]


def met_by_day_and_followed_up(shown: list[Shown]) -> bool:
    return kinds_met(shown) == [BY_DAY, FOLLOW_UP]


def met_in_the_evening_only(shown: list[Shown]) -> bool:
    return kinds_met(shown) == [IN_THE_EVENING]


class ChecksPage:
    """The page above as the loaded canon's. Mixed in before a test case."""

    page: str | None = PAGE

    def setUp(self):
        super().setUp()  # type: ignore[misc]
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)  # type: ignore[attr-defined]
        self.tools = Path(folder.name)
        if self.page is not None:
            self.write(self.page)
        patched = patch.object(encounter_checks, "GM_TOOLS_DIR", self.tools)
        patched.start()
        self.addCleanup(patched.stop)  # type: ignore[attr-defined]

    def write(self, page: str) -> None:
        (self.tools / f"{CHECKS_PAGE_SLUG}.md").write_text(page, encoding="utf-8")


def run_said(first: int, last: int) -> str:
    """A run of faces as a sentence names it; a lone face is its number."""
    if first == last:
        return str(first)
    return words().day_encounters.faces_run.format(first=first, last=last)


class ReadTest(SimpleTestCase):
    """The page's tables, read as the checks they are."""

    def test_each_terrain_section_is_its_checks_in_page_order(self):
        found = parse_checks(PAGE)
        self.assertEqual(list(found), [TERRAIN, TERRAINS[0]])
        for terrain, checks in found.items():
            self.assertIsInstance(checks, TerrainChecks)
            self.assertEqual(checks.terrain, terrain)
            self.assertEqual(
                (
                    checks.by_day.kind,
                    checks.in_the_evening.kind,
                    checks.follow_up.kind,
                ),
                CHECK_KINDS,
            )

    def test_the_die_and_the_faces_of_each_check_are_the_page_s(self):
        self.assertEqual(
            [
                (check.dice, check.encounter_faces)
                for check in (
                    TEST_CHECKS.by_day,
                    TEST_CHECKS.in_the_evening,
                    TEST_CHECKS.follow_up,
                )
            ],
            [("1d4", (1,)), ("1d8", (7, 8)), ("1d12", (12,))],
        )

    def test_a_check_meets_on_its_encounter_faces_and_no_other(self):
        evening = TEST_CHECKS.in_the_evening
        self.assertEqual([face for face in range(1, 9) if evening.meets(face)], [7, 8])
        self.assertEqual(evening.no_encounter_faces, (1, 2, 3, 4, 5, 6))
        with self.assertRaises(ValueError):
            evening.meets(9)

    def test_a_check_may_never_meet_anything(self):
        self.assertEqual(
            parse_checks(PAGE)[TERRAINS[0]].in_the_evening.encounter_faces, ()
        )

    def test_a_page_with_no_terrain_s_section_checks_nowhere(self):
        self.assertEqual(parse_checks("# Encounter Checks\n\nNothing yet.\n"), {})


def broken(old: str, new: str, page: str = PAGE) -> str:
    """The page with one thing changed, checked to have changed."""
    assert page.count(old) >= 1, old
    return page.replace(old, new)


class WrongPageTest(SimpleTestCase):
    """A page that is not the shape is refused, naming where it is wrong."""

    def assert_refused(self, page: str, *where: str) -> None:
        with self.assertRaises(ValueError) as refused:
            parse_checks(page)
        for words_said in where:
            self.assertIn(words_said, str(refused.exception))

    def test_a_terrain_section_whose_die_columns_are_mistyped(self):
        """``D4`` is no die, so its tables read as none: refused, not taken
        for a section with no checks."""
        self.assert_refused(
            PAGE.replace("| d4  |", "| D4  |")
            .replace("| d8  |", "| D8  |")
            .replace("| d12  |", "| D12  |"),
            TERRAIN.title(),
        )

    def test_a_terrain_section_whose_tables_were_deleted(self):
        first, rest = PAGE.split(f"## {TERRAIN.title()}\n")
        kept = rest[rest.index(f"## {TERRAINS[0].upper()}") :]
        self.assert_refused(
            f"{first}## {TERRAIN.title()}\n\nNothing here yet.\n\n{kept}",
            TERRAIN.title(),
        )

    def test_a_section_that_is_no_terrain_may_have_no_tables(self):
        self.assertEqual(
            list(parse_checks(PAGE + "\n## Notes\n\nProse only.\n")),
            [TERRAIN, TERRAINS[0]],
        )

    def test_a_heading_that_is_no_terrain(self):
        """Its tables titled to match, so the heading alone is wrong."""
        self.assert_refused(PAGE.replace(TERRAIN.title(), "Swamp"), "Swamp")

    def test_two_sections_for_one_terrain(self):
        second = PAGE.split(f"## {TERRAINS[0].upper()}\n")[1]
        self.assert_refused(
            PAGE
            + f"\n## {TERRAINS[0].title()}\n"
            + second.replace(TERRAINS[0].upper(), TERRAINS[0].title()),
            TERRAINS[0].title(),
        )

    def test_a_check_s_table_missing(self):
        follow_up = f"{TERRAIN.title()}{TITLE_JOIN}{FOLLOW_UP}"
        page = broken(
            f"| d12  | {follow_up} |\n| ---- | ---------------------------- |\n"
            "| 1−11 | No encounter                 |\n"
            "| 12   | Encounter                    |\n",
            "",
        )
        self.assert_refused(page, TERRAIN.title(), follow_up)

    def test_a_table_that_is_none_of_the_three(self):
        self.assert_refused(
            broken(f"{TERRAIN.title()}: follow-up", f"{TERRAIN.title()}: at night"),
            "at night",
        )

    def test_a_table_titled_for_another_section(self):
        self.assert_refused(
            broken(
                f"{TERRAIN.title()}: follow-up", f"{TERRAINS[0].title()}: follow-up"
            ),
            TERRAIN.title(),
        )

    def test_a_check_with_a_column_of_its_own(self):
        page = broken(
            f"| d12  | {TERRAIN.title()}: follow-up |\n"
            "| ---- | ---------------------------- |\n"
            "| 1−11 | No encounter                 |\n"
            "| 12   | Encounter                    |\n",
            f"| d12  | {TERRAIN.title()}: follow-up | Why |\n"
            "| ---- | --- | --- |\n"
            "| 1−11 | No encounter | quiet |\n"
            "| 12   | Encounter | noise |\n",
        )
        self.assert_refused(page, f"{TERRAIN.title()}: follow-up")

    def test_a_row_that_says_something_else(self):
        self.assert_refused(
            broken(
                "| 12   | Encounter                    |", "| 12   | Two encounters |"
            ),
            f"{TERRAIN.title()}: follow-up",
            "face 12",
        )

    def test_a_table_under_no_heading(self):
        stray = "| d4  | Stray |\n| --- | ----- |\n| 1−4 | No encounter |\n\n"
        self.assert_refused(stray + PAGE, "Stray", "no ## heading")

    def test_what_the_table_parser_refuses(self):
        self.assert_refused(
            broken("| 2−4 | No encounter              |", "| 3−4 | No encounter |")
        )

    def test_the_result_words_are_the_reader_s_own(self):
        """The page's two words are the module's, so a page written with
        them is the shape the guards hold every canon to."""
        self.assertIn(f"| {ENCOUNTER} ", PAGE)
        self.assertIn(f"| {NO_ENCOUNTER} ", PAGE)


class LoadTest(ChecksPage, SimpleTestCase):
    """The loaded canon's page, read at each call."""

    def test_the_page_is_read(self):
        self.assertEqual(load_checks(), parse_checks(PAGE))

    def test_the_page_is_read_again_at_each_call(self):
        self.write("# Encounter Checks\n")
        self.assertEqual(load_checks(), {})
        self.write(PAGE)
        self.assertEqual(list(load_checks() or {}), [TERRAIN, TERRAINS[0]])

    def test_a_wrong_page_is_raised_not_taken_for_no_page(self):
        self.write(
            broken("| 12   | Encounter                    |", "| 12   | Maybe |")
        )
        with self.assertRaises(ValueError):
            load_checks()


class NoPageTest(ChecksPage, SimpleTestCase):
    page = None

    def test_a_canon_with_no_page_has_no_checks(self):
        self.assertIsNone(load_checks())


@with_fixed_wording
class NoCheckTest(ChecksPage, ExpeditionTestCase):
    """Where the page gives no check, no die is rolled, and the log says why."""

    def no_roll(self):
        """Fail the test if the site's roller is asked for anything."""
        return patch.object(
            Roller, "roll", side_effect=AssertionError("a die was rolled")
        )

    def test_no_page_checks_no_day_and_the_line_says_there_is_no_table(self):
        (self.tools / f"{CHECKS_PAGE_SLUG}.md").unlink()
        Expedition.objects.filter(pk=self.expedition.pk).update(terrain=TERRAIN)
        with self.no_roll():
            event = day_count.step_days(
                self.expedition.pk, self.game_master, 1, **self.shown()
            )
            many = day_count.set_days(
                self.expedition.pk, self.game_master, 200, **self.shown()
            )
        assert many is not None
        for written in (event, many):
            self.assertEqual(written.lines, [words().day_encounters.no_table])
        self.assertEqual(event.payload, {PAYLOAD_BEFORE: 0, PAYLOAD_AFTER: 1})
        self.assertFalse(Encounter.objects.filter(expedition=self.expedition).exists())

    def test_a_terrain_the_page_has_no_section_for_checks_no_day(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(
            terrain=UNCHECKED_TERRAIN
        )
        with self.no_roll():
            event = day_count.step_days(
                self.expedition.pk, self.game_master, 1, **self.shown()
            )
        self.assertEqual(
            event.lines,
            [words().day_encounters.no_table_here.format(terrain=UNCHECKED_TERRAIN)],
        )

    def test_a_page_with_no_terrain_s_section_checks_no_day_in_any(self):
        """There is a page, so the line says it has nothing for the terrain,
        not that there is no page."""
        self.write("# Encounter Checks\n\nNothing yet.\n")
        Expedition.objects.filter(pk=self.expedition.pk).update(terrain=TERRAIN)
        with self.no_roll():
            event = day_count.step_days(
                self.expedition.pk, self.game_master, 1, **self.shown()
            )
        self.assertEqual(
            event.lines,
            [words().day_encounters.no_table_here.format(terrain=TERRAIN)],
        )

    def test_a_count_set_lower_adds_no_day_and_checks_nothing(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(
            terrain=TERRAIN, days_in_wilderness=5
        )
        with self.no_roll():
            event = day_count.set_days(
                self.expedition.pk, self.game_master, 2, **self.shown()
            )
        assert event is not None
        self.assertEqual(event.lines, [])
        self.assertEqual(event.payload, {PAYLOAD_BEFORE: 5, PAYLOAD_AFTER: 2})


@with_fixed_wording
class NoTerrainTest(ChecksPage, ExpeditionTestCase):
    """A new expedition starts on the plains, so its days are checked. One
    with no terrain all the same (written round the services) adds no day
    until a terrain is set (Spencer, 2026-12-24, #490: 36 days added in play,
    none checked)."""

    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def no_terrain(self, days: int = 0) -> None:
        """Leave the expedition with no terrain and ``days`` counted, as no
        service does."""
        Expedition.objects.filter(pk=self.expedition.pk).update(
            terrain="", days_in_wilderness=days
        )

    def test_a_new_expedition_is_on_the_plains_and_its_days_are_checked(self):
        self.assertEqual(STARTING_TERRAIN, PLAINS)
        self.assertEqual(self.expedition.terrain, STARTING_TERRAIN)
        checks, said = day_count.how_days_are_checked(self.expedition)
        assert checks is not None
        self.assertEqual(checks.terrain, STARTING_TERRAIN)
        self.assertNotEqual(said, words().day_encounters.no_terrain)
        event = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        self.assertIn(encounters.PAYLOAD_ROLLS, event.payload)

    def test_no_day_is_added_without_a_terrain_and_nothing_is_rolled(self):
        self.no_terrain(days=2)
        refused_word = words().day_encounters.no_terrain
        with patch.object(
            Roller, "roll", side_effect=AssertionError("a die was rolled")
        ):
            for call in (
                lambda: day_count.step_days(
                    self.expedition.pk, self.game_master, 1, **self.shown()
                ),
                lambda: day_count.set_days(
                    self.expedition.pk, self.game_master, 3, **self.shown()
                ),
            ):
                with self.assertRaises(ExpeditionRefusal) as refused:
                    call()
                self.assertEqual(str(refused.exception), refused_word)
        self.assertEqual(self.shown_days(), 2)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_the_count_may_still_be_set_lower_without_a_terrain(self):
        self.no_terrain(days=5)
        event = day_count.set_days(
            self.expedition.pk, self.game_master, 2, **self.shown()
        )
        assert event is not None
        self.assertEqual(event.payload, {PAYLOAD_BEFORE: 5, PAYLOAD_AFTER: 2})
        self.assertEqual(event.lines, [])
        self.assertEqual(self.shown_days(), 2)

    def test_the_days_endpoint_refuses_a_day_without_a_terrain_in_words(self):
        self.no_terrain()
        for change in ({"step": "1"}, {"days": "4"}):
            with self.subTest(change=change):
                response = self.post_days(change)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.json()["error"], words().day_encounters.no_terrain
                )
        self.assertEqual(self.shown_days(), 0)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_terrain_set_lets_the_days_be_added_again(self):
        self.no_terrain()
        self.post_days({"terrain": TERRAIN})
        response = self.post_days({"step": "1"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.shown_days(), 1)


class CheckedDays(ChecksPage, ExpeditionTestCase):
    """An expedition out in the tests' terrain, under the tests' page, whose
    monsters arrive with the bestiary's numbers (:func:`bestiary_numbers`):
    the dice that would vary them are not then among those a seed gives the
    checks, which :func:`days_rolled` reads."""

    def setUp(self):
        super().setUp()
        self.enterContext(bestiary_numbers())
        Expedition.objects.filter(pk=self.expedition.pk).update(terrain=TERRAIN)

    def check_line(self, day: int, shown: Shown) -> str:
        said = words().day_encounters
        line = said.log_encounter if shown.met is not None else said.log_none
        name = {
            BY_DAY: said.check_by_day,
            IN_THE_EVENING: said.check_in_the_evening,
            FOLLOW_UP: said.check_follow_up,
        }[shown.check.kind]
        encounter, none = TEST_FACES[shown.check.kind]
        return line.format(
            day=day,
            check=name,
            dice=shown.check.dice,
            roll=shown.face,
            needed=said.needed.format(
                encounter=run_said(*encounter), none=run_said(*none)
            ),
        )

    def days(self) -> int:
        self.expedition.refresh_from_db()
        return self.expedition.days_in_wilderness

    def stood_encounters(self, event: ExpeditionEvent) -> list[Encounter]:
        """The encounters a day's line stood, in the order they were met."""
        return [
            Encounter.objects.get(
                pk=ExpeditionEvent.objects.get(pk=pk).payload[
                    encounters.PAYLOAD_ENCOUNTER
                ]
            )
            for pk in event.payload[day_count.PAYLOAD_STOOD]
        ]


@with_fixed_wording
class DayCheckTest(CheckedDays):
    """A day added rolls its two checks, each encounter met is stood as
    "Generate encounter" stands one, and each is followed up."""

    def test_a_day_that_meets_nothing_rolls_two_checks_and_says_so(self):
        seed = seed_showing(1, nothing_met)
        shown = days_rolled(seed, 1)
        with pinned_dice(seed):
            event = day_count.step_days(
                self.expedition.pk, self.game_master, 1, **self.shown()
            )
        self.assertEqual(len(shown), 2)
        self.assertEqual(event.lines, [self.check_line(1, one) for one in shown])
        said = words().day_encounters
        self.assertEqual(
            event.lines,
            [
                said.log_none.format(
                    day=1,
                    check=said.check_by_day,
                    dice="1d4",
                    roll=shown[0].face,
                    needed=said.needed.format(encounter="1", none=run_said(2, 4)),
                ),
                said.log_none.format(
                    day=1,
                    check=said.check_in_the_evening,
                    dice="1d8",
                    roll=shown[1].face,
                    needed=said.needed.format(
                        encounter=run_said(7, 8), none=run_said(1, 6)
                    ),
                ),
            ],
        )
        self.assertEqual(
            [
                (record["purpose"], record["specification"], record["faces"])
                for record in event.payload[encounters.PAYLOAD_ROLLS]
            ],
            [
                (
                    day_count.CHECK_PURPOSES[BY_DAY],
                    TEST_CHECKS.by_day.dice,
                    [shown[0].face],
                ),
                (
                    day_count.CHECK_PURPOSES[IN_THE_EVENING],
                    TEST_CHECKS.in_the_evening.dice,
                    [shown[1].face],
                ),
            ],
        )
        self.assertEqual(event.payload[day_count.PAYLOAD_STOOD], [])
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_DAYS])
        self.assertFalse(Encounter.objects.filter(expedition=self.expedition).exists())
        self.assertFalse(day_count.stood_any(event))

    def test_a_daytime_encounter_is_stood_as_the_roll_button_does_then_followed_up(
        self,
    ):
        seed = seed_showing(1, met_by_day_only)
        shown = days_rolled(seed, 1)
        met = shown[0].met
        assert met is not None
        Expedition.objects.filter(pk=self.expedition.pk).update(days_in_wilderness=3)
        with (
            pinned_dice(seed),
            patch.object(
                day_count, "roll_encounter_on", wraps=encounters.roll_encounter_on
            ) as rolled,
        ):
            event = day_count.step_days(
                self.expedition.pk, self.game_master, 1, **self.shown()
            )

        # The Roll button's own path, for the expedition's terrain.
        [call] = rolled.call_args_list
        self.assertEqual(call.args[0].pk, self.expedition.pk)
        self.assertEqual(call.args[1:], (self.game_master, TERRAIN))
        # The day's check, its follow-up, then the evening's.
        self.assertEqual(
            [one.check.kind for one in shown], [BY_DAY, FOLLOW_UP, IN_THE_EVENING]
        )
        self.assertEqual(event.lines, [self.check_line(4, one) for one in shown])
        self.assertTrue(day_count.stood_any(event))
        # The encounter's own line comes first, then the day's that stood it.
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_ENCOUNTER_ROLLED, KIND_DAYS])
        [encounter] = self.stood_encounters(event)
        # The tables' own row and count, as the generator says of those dice,
        # dated by the day that met it.
        self.assertEqual(encounter.entry_name, met.entry.name)
        self.assertEqual(encounter.count, met.count)
        self.assertEqual(encounter.terrain, TERRAIN)
        self.assertEqual(encounter.day, 4)
        self.assertEqual(encounter.figures.count(), met.count)
        self.assertEqual(self.days(), 4)

    def test_the_monsters_a_day_meets_arrive_varied_and_go_with_its_undo(self):
        """By the path "Generate encounter" takes (#598), with the site's own
        dice for each one's numbers."""
        with (
            patch.object(encounters, "RollerDraws", new=RollerDraws),
            pinned_dice(seed_showing(1, met_by_day_only)),
        ):
            event = day_count.step_days(
                self.expedition.pk, self.game_master, 1, **self.shown()
            )
        [encounter, *_later] = self.stood_encounters(event)
        line = self.expedition.events.filter(kind=KIND_ENCOUNTER_ROLLED).first()
        assert line is not None
        self.assertEqual(
            line.message,
            words().log.numbers_varied.format(
                line=words().log.encounter_rolled.format(
                    terrain=TERRAIN,
                    entry=encounter.entry_name,
                    count=encounter.count,
                )
            ),
        )
        self.assertIn(
            encounters.VARIATION_PURPOSE,
            [die["purpose"] for die in line.payload[encounters.PAYLOAD_ROLLS]],
        )
        figures = list(encounter.figures.all())
        self.assertTrue(
            any(figure.stats != stats_of(figure.beast) for figure in figures)
        )
        undo.undo(self.expedition.pk, self.game_master, event.sequence)
        self.assertFalse(self.expedition.figures.exists())

    def test_a_follow_up_that_meets_something_stands_a_second_and_goes_no_further(
        self,
    ):
        seed = seed_showing(1, met_by_day_and_followed_up)
        shown = days_rolled(seed, 1)
        with pinned_dice(seed):
            event = day_count.step_days(
                self.expedition.pk, self.game_master, 1, **self.shown()
            )
        # One follow-up for the daytime encounter, met; then the evening.
        self.assertEqual(
            [one.check.kind for one in shown], [BY_DAY, FOLLOW_UP, IN_THE_EVENING]
        )
        self.assertEqual(event.lines, [self.check_line(1, one) for one in shown])
        first, second = self.stood_encounters(event)
        self.assertEqual(
            [(first.entry_name, first.count), (second.entry_name, second.count)],
            [(one.met.entry.name, one.met.count) for one in shown if one.met],
        )
        self.assertEqual(
            self.kinds(),
            [KIND_STARTED, KIND_ENCOUNTER_ROLLED, KIND_ENCOUNTER_ROLLED, KIND_DAYS],
        )

    def test_an_evening_encounter_is_followed_up_too(self):
        seed = seed_showing(1, met_in_the_evening_only)
        shown = days_rolled(seed, 1)
        with pinned_dice(seed):
            event = day_count.step_days(
                self.expedition.pk, self.game_master, 1, **self.shown()
            )
        self.assertEqual(
            [one.check.kind for one in shown], [BY_DAY, IN_THE_EVENING, FOLLOW_UP]
        )
        self.assertEqual(event.lines, [self.check_line(1, one) for one in shown])
        self.assertEqual(len(self.stood_encounters(event)), 1)

    def test_days_added_together_are_each_checked_and_each_logged(self):
        def one_pack_on_the_middle_day(shown: list[Shown]) -> bool:
            # Day 1 meets nothing (two checks), day 2 meets one by day, and
            # nothing else is met.
            return kinds_met(shown) == [BY_DAY] and shown[2].met is not None

        seed = seed_showing(3, one_pack_on_the_middle_day)
        shown = days_rolled(seed, 3)
        with pinned_dice(seed):
            event = day_count.set_days(
                self.expedition.pk, self.game_master, 3, **self.shown()
            )
        assert event is not None
        day_of = [1, 1, 2, 2, 2, 3, 3]
        self.assertEqual(
            event.lines,
            [self.check_line(day, one) for day, one in zip(day_of, shown, strict=True)],
        )
        self.assertEqual(
            [record["faces"] for record in event.payload[encounters.PAYLOAD_ROLLS]],
            [[one.face] for one in shown],
        )
        [encounter] = Encounter.objects.filter(expedition=self.expedition)
        self.assertEqual(encounter.day, 2)
        self.assertEqual(self.days(), 3)

    def test_more_days_than_may_be_checked_at_once_are_refused(self):
        too_many = day_count.MAX_DAYS_CHECKED_AT_ONCE + 1
        with self.assertRaises(ExpeditionRefusal) as refused:
            day_count.set_days(
                self.expedition.pk,
                self.game_master,
                too_many,
                **self.shown(),
            )
        self.assertEqual(
            str(refused.exception),
            words().day_encounters.too_many.format(
                maximum=day_count.MAX_DAYS_CHECKED_AT_ONCE
            ),
        )
        self.assertEqual(self.days(), 0)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_as_many_days_as_may_be_checked_at_once_are_each_checked(self):
        most = day_count.MAX_DAYS_CHECKED_AT_ONCE
        # The terrain's checks, made to meet nothing.
        self.write(PAGE.replace("| Encounter ", "| No encounter "))
        with patch.object(
            encounters, "generate_encounter", side_effect=AssertionError("met")
        ):
            event = day_count.set_days(
                self.expedition.pk, self.game_master, most, **self.shown()
            )
        assert event is not None
        self.assertEqual(len(event.lines), 2 * most)
        self.assertEqual(len(event.payload[encounters.PAYLOAD_ROLLS]), 2 * most)


@with_fixed_wording
class StaleCountTest(CheckedDays):
    """A change asked from a count the record no longer holds rolls and
    writes nothing, so no day is checked twice."""

    def test_a_change_from_a_count_gone_stale_rolls_nothing_and_writes_nothing(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(days_in_wilderness=3)
        changes = {
            "step": lambda: day_count.step_days(
                self.expedition.pk,
                self.game_master,
                1,
                seen_days=2,
                seen_terrain=self.shown_terrain(),
            ),
            "set": lambda: day_count.set_days(
                self.expedition.pk,
                self.game_master,
                6,
                seen_days=4,
                seen_terrain=self.shown_terrain(),
            ),
        }
        with patch.object(day_count, "Roller", side_effect=AssertionError("rolled")):
            for name, change in changes.items():
                with self.subTest(change=name):
                    with self.assertRaises(day_count.CountChangedSince) as refused:
                        change()
                    self.assertEqual(
                        str(refused.exception),
                        words().days_panel.changed_since.format(days=3),
                    )
        self.assertEqual(self.days(), 3)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_the_count_seen_is_the_count_so_the_day_is_checked(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(days_in_wilderness=3)
        with pinned_dice(seed_showing(1, nothing_met)):
            event = day_count.step_days(
                self.expedition.pk,
                self.game_master,
                1,
                seen_days=3,
                seen_terrain=self.shown_terrain(),
            )
        self.assertEqual(event.payload[PAYLOAD_AFTER], 4)


@with_fixed_wording
class StaleTerrainTest(CheckedDays):
    """A change asked from a terrain the record no longer holds rolls and
    writes nothing, so no day is checked in a terrain the page never
    showed."""

    def test_each_change_from_a_terrain_gone_stale_rolls_and_writes_nothing(self):
        shown = self.shown_terrain()
        Expedition.objects.filter(pk=self.expedition.pk).update(terrain=ROAD)
        changes = {
            "step": lambda: day_count.step_days(
                self.expedition.pk,
                self.game_master,
                1,
                seen_days=0,
                seen_terrain=shown,
            ),
            "set": lambda: day_count.set_days(
                self.expedition.pk,
                self.game_master,
                2,
                seen_days=0,
                seen_terrain=shown,
            ),
            "terrain": lambda: day_count.set_terrain(
                self.expedition.pk, self.game_master, TERRAIN, seen_terrain=shown
            ),
        }
        with patch.object(day_count, "Roller", side_effect=AssertionError("rolled")):
            for name, change in changes.items():
                with self.subTest(change=name):
                    with self.assertRaises(day_count.TerrainChangedSince) as refused:
                        change()
                    self.assertEqual(
                        str(refused.exception),
                        words().days_panel.terrain_changed_since,
                    )
            # A page that sent no terrain at all: refused too, in the
            # sentence every press that says nothing of its page gets, and
            # as no page gone stale.
            with self.assertRaises(ExpeditionRefusal) as refused:
                day_count.step_days(
                    self.expedition.pk,
                    self.game_master,
                    1,
                    seen_days=0,
                    seen_terrain=None,
                )
            self.assertNotIsInstance(refused.exception, day_count.ChangedSince)
            self.assertEqual(str(refused.exception), words().refusals.nothing_seen)
        self.assertEqual(self.days(), 0)
        self.assertEqual(self.shown_terrain(), ROAD)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_page_gone_stale_names_the_days_panel_to_draw_again(self):
        """The days panel's refusals are the dashboard's one kind for a
        page gone stale, and say which panel shows what is so."""
        day_count.step_days(self.expedition.pk, self.game_master, 1, **self.shown())
        for seen, kind in (
            (
                {"seen_days": 0, "seen_terrain": self.shown_terrain()},
                day_count.CountChangedSince,
            ),
            (
                {"seen_days": 1, "seen_terrain": "nowhere"},
                day_count.TerrainChangedSince,
            ),
            (
                {"seen_days": True, "seen_terrain": self.shown_terrain()},
                day_count.CountChangedSince,
            ),
            (
                {"seen_days": 1.0, "seen_terrain": self.shown_terrain()},
                day_count.CountChangedSince,
            ),
        ):
            with self.subTest(seen=seen), self.assertRaises(kind) as refused:
                day_count.step_days(self.expedition.pk, self.game_master, 1, **seen)
            self.assertIsInstance(refused.exception, services.MovedOn)
            self.assertEqual(refused.exception.panels, drawn(PANEL_DAYS))
        with self.assertRaises(ExpeditionRefusal) as refused:
            day_count.step_days(
                self.expedition.pk,
                self.game_master,
                1,
                seen_days=None,
                seen_terrain=self.shown_terrain(),
            )
        self.assertEqual(str(refused.exception), words().refusals.nothing_seen)
        self.assertEqual(self.days(), 1)

    def test_no_terrain_shown_is_a_terrain_seen_like_any_other(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(terrain="")
        event = day_count.set_terrain(
            self.expedition.pk, self.game_master, TERRAIN, seen_terrain=""
        )
        assert event is not None
        self.assertEqual(self.shown_terrain(), TERRAIN)


class UndoARollTest(CheckedDays):
    """An encounter generated for a terrain is a one-off: the expedition
    stays in the terrain its days are checked in (#490), so undoing the
    roll takes back what it stood and nothing else."""

    #: What a line kept when a roll still made its terrain the
    #: expedition's: the terrain before and the one rolled for.
    OLD_TERRAIN_KEYS = ("terrain_before", "terrain_after")

    def roll(self, terrain: str) -> ExpeditionEvent:
        with pinned_dice(1):
            return encounters.roll_encounter(
                self.expedition.pk, self.game_master, terrain
            )

    def standing(self, event: ExpeditionEvent) -> bool:
        return Encounter.objects.filter(
            pk=event.payload[encounters.PAYLOAD_ENCOUNTER]
        ).exists()

    def test_a_roll_leaves_the_terrain_and_undo_takes_back_only_it(self):
        self.assertEqual(self.shown_terrain(), TERRAIN)
        rolled = self.roll(ROAD)
        self.assertEqual(self.shown_terrain(), TERRAIN)
        for key in self.OLD_TERRAIN_KEYS:
            self.assertNotIn(key, rolled.payload)

        undo.undo(self.expedition.pk, self.game_master, self.shown_undo())

        self.assertFalse(self.standing(rolled))
        self.assertEqual(self.shown_terrain(), TERRAIN)

    def test_a_line_from_when_rolls_moved_the_terrain_puts_none_back(self):
        """A line written before #490's ruling (or by the colour still
        serving during a deploy) kept the terrains; the days panel alone
        sets the terrain now, so the undo leaves it, whatever it is."""
        rolled = self.roll(ROAD)
        payload = dict(rolled.payload)
        payload.update(zip(self.OLD_TERRAIN_KEYS, (TERRAIN, ROAD), strict=True))
        ExpeditionEvent.objects.filter(pk=rolled.pk).update(payload=payload)
        Expedition.objects.filter(pk=self.expedition.pk).update(terrain=TERRAINS[0])

        undo.undo(self.expedition.pk, self.game_master, self.shown_undo())

        self.assertFalse(self.standing(rolled))
        self.assertEqual(self.shown_terrain(), TERRAINS[0])

    def test_a_day_s_encounter_leaves_the_terrain(self):
        with pinned_dice(seed_showing(1, met_by_day_only)):
            day = day_count.step_days(
                self.expedition.pk, self.game_master, 1, **self.shown()
            )
        (stood,) = day.payload[day_count.PAYLOAD_STOOD]
        line = ExpeditionEvent.objects.get(pk=stood)
        for key in self.OLD_TERRAIN_KEYS:
            self.assertNotIn(key, line.payload)
        undo.undo(self.expedition.pk, self.game_master, self.shown_undo())
        self.assertEqual(self.shown_terrain(), TERRAIN)


class UndoADayTest(CheckedDays):
    """Undo of a day takes back all its checks stood, and asks first."""

    def a_day(self, wanted: Callable[[list[Shown]], bool]) -> ExpeditionEvent:
        with pinned_dice(seed_showing(1, wanted)):
            return day_count.step_days(
                self.expedition.pk, self.game_master, 1, **self.shown()
            )

    def test_a_day_that_stood_figures_asks_first_naming_the_day_and_its_figures(self):
        event = self.a_day(met_by_day_only)
        standing = self.expedition.figures.count()
        self.assertGreaterEqual(standing, 2)
        self.expedition.refresh_from_db()
        offered = undo.offer(self.expedition)
        self.assertEqual(offered.event, event)
        self.assertEqual(
            offered.question,
            words().log.undo_stood_confirm.format(line=event.message, count=standing),
        )

    def test_a_day_that_met_nothing_is_one_press(self):
        event = self.a_day(nothing_met)
        offered = undo.offer(self.expedition)
        self.assertEqual(offered.event, event)
        self.assertEqual(offered.question, "")

    def test_undo_takes_back_the_day_and_every_encounter_it_stood(self):
        event = self.a_day(met_by_day_and_followed_up)
        stood = list(
            ExpeditionEvent.objects.filter(
                pk__in=event.payload[day_count.PAYLOAD_STOOD]
            )
        )
        self.assertEqual(len(stood), 2)

        undone = undo.undo(self.expedition.pk, self.game_master, self.shown_undo())

        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.days_in_wilderness, 0)
        self.assertFalse(Encounter.objects.filter(expedition=self.expedition).exists())
        self.assertFalse(self.expedition.figures.exists())
        self.assertEqual(undone.kind, KIND_UNDONE)
        self.assertEqual(
            sorted(undone.lines),
            sorted(
                words().day_encounters.undone_with.format(line=line.message)
                for line in stood
            ),
        )
        for line in (event, *stood):
            line.refresh_from_db()
            self.assertIsNotNone(line.undone_at)
        # Nothing is left for the next press: the encounters went with the day.
        self.assertIsNone(undo.next_undo(self.expedition)[0])

    def test_a_day_whose_encounter_was_cleared_since_is_set_aside(self):
        event = self.a_day(met_by_day_only)
        stood = ExpeditionEvent.objects.get(
            pk=event.payload[day_count.PAYLOAD_STOOD][0]
        )
        keeping_nothing(
            encounters.clear_encounter(
                self.expedition.pk,
                self.game_master,
                stood.payload[encounters.PAYLOAD_ENCOUNTER],
            )
        )
        with self.assertRaises(undo.SetAside):
            undo.undo(self.expedition.pk, self.game_master, self.shown_undo())
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.days_in_wilderness, 1)
        event.refresh_from_db()
        self.assertFalse(event.undoable)
        self.assertIsNone(event.undone_at)


@with_fixed_wording
class DaysEndpointTest(CheckedDays):
    """The answer draws the figures again only when a day stood some, and
    the panel says how a day is checked."""

    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def panels_after_a_day(self, seed: int) -> set[str]:
        with pinned_dice(seed):
            response = self.post_days({"step": "1"})
        self.assertEqual(response.status_code, 200)
        return set(response.json()["panels"])

    def test_a_day_that_stood_figures_draws_them_and_one_that_did_not_does_not(self):
        self.assertEqual(
            self.panels_after_a_day(seed_showing(1, nothing_met)),
            set(views.DAYS_CHANGE_PANELS),
        )
        self.assertEqual(
            self.panels_after_a_day(seed_showing(1, met_by_day_only)),
            set(views.DAYS_STOOD_PANELS),
        )

    def test_the_panel_says_the_odds_the_page_gives(self):
        said = words().day_encounters
        content = self.client.get(self.url("dashboard")).content.decode()
        self.assertIn(
            said.checked.format(
                terrain=TERRAIN,
                by_day=said.odds.format(dice="1d4", faces="1"),
                in_the_evening=said.odds.format(
                    dice="1d8", faces=said.faces_run.format(first=7, last=8)
                ),
                follow_up=said.odds.format(dice="1d12", faces="12"),
            ),
            content,
        )

    def test_faces_in_a_row_are_said_as_a_run_and_a_lone_face_alone(self):
        said = words().day_encounters
        title = f"{TERRAIN.title()}: in the evening"
        rows = (
            f"\n| d8  | {title} |\n| --- | --- |\n| 1−3 | {ENCOUNTER} |\n"
            f"| 4−6 | {NO_ENCOUNTER} |\n| 7   | {ENCOUNTER} |\n| 8   | {NO_ENCOUNTER} |\n"
        )
        page = (
            f"## {TERRAIN.title()}\n"
            + "".join(
                f"| d4  | {TERRAIN.title()}: {kind} |\n| --- | --- |\n"
                f"| 1−4 | {NO_ENCOUNTER} |\n\n"
                for kind in (BY_DAY, FOLLOW_UP)
            )
            + rows
        )
        evening = parse_checks(page)[TERRAIN].in_the_evening
        self.assertEqual(evening.encounter_faces, (1, 2, 3, 7))
        self.assertEqual(
            day_count._odds(evening, said),
            said.odds.format(
                dice="1d8", faces=f"{run_said(1, 3)} {said.faces_or_word} 7"
            ),
        )

    def test_a_check_that_never_meets_anything_is_said_so(self):
        said = words().day_encounters
        Expedition.objects.filter(pk=self.expedition.pk).update(terrain=TERRAINS[0])
        self.assertIn(
            said.odds_never.format(dice="1d4"),
            day_count.check_note(Expedition.objects.get(pk=self.expedition.pk)),
        )

    def test_a_roll_for_a_terrain_leaves_the_days_panel_s_terrain(self):
        """Generating an encounter for a terrain is a one-off (#490): the
        days panel is not drawn again, and an expedition with no terrain
        still has none, so its days still wait for one."""
        Expedition.objects.filter(pk=self.expedition.pk).update(terrain="")
        response = self.post_json(self.url("encounter_roll"), {"terrain": TERRAIN})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(views.PANEL_DAYS, response.json()["panels"])
        self.assertEqual(Expedition.objects.get(pk=self.expedition.pk).terrain, "")
        content = self.client.get(self.url("dashboard")).content.decode()
        self.assertIn(words().day_encounters.no_terrain, content)

    def test_with_no_page_the_panel_says_there_is_no_table(self):
        (self.tools / f"{CHECKS_PAGE_SLUG}.md").unlink()
        content = self.client.get(self.url("dashboard")).content.decode()
        self.assertIn(words().day_encounters.no_table, content)


def one_check(die: int, encounters_on: set[int]) -> Check:
    """A check by day on a die of ``die`` faces, an encounter on these."""
    title = f"{TERRAIN.title()}{TITLE_JOIN}{BY_DAY}"
    rows = "".join(
        f"| {face} | {ENCOUNTER if face in encounters_on else NO_ENCOUNTER} |\n"
        for face in range(1, die + 1)
    )
    page = f"## {TERRAIN.title()}\n\n| d{die} | {title} |\n| --- | --- |\n{rows}"
    (table,) = parse_tables(page).values()
    return Check(kind=BY_DAY, table=table)


@with_fixed_wording
class CheckLineTest(SimpleTestCase):
    """A check's line says the die, what it showed, how that came out, and
    which faces mean each outcome (#549), whatever the page's odds."""

    def assert_said(self, check: Check, face: int, *, dice: str, needed: str) -> None:
        said = words().day_encounters
        line = said.log_encounter if check.meets(face) else said.log_none
        self.assertEqual(
            day_count.check_line(check, 5, face),
            line.format(
                day=5, check=said.check_by_day, dice=dice, roll=face, needed=needed
            ),
        )

    def test_a_run_of_faces_each_way_whichever_came_up(self):
        said = words().day_encounters
        check = one_check(10, {1, 2})
        needed = said.needed.format(encounter=run_said(1, 2), none=run_said(3, 10))
        self.assertTrue(check.meets(2))
        self.assert_said(check, 2, dice="1d10", needed=needed)
        self.assertFalse(check.meets(3))
        self.assert_said(check, 3, dice="1d10", needed=needed)

    def test_one_face_each_way_is_named_alone(self):
        said = words().day_encounters
        self.assert_said(
            one_check(2, {2}),
            2,
            dice="1d2",
            needed=said.needed.format(encounter="2", none="1"),
        )

    def test_several_runs_are_all_named(self):
        said = words().day_encounters
        self.assert_said(
            one_check(10, {1, 2, 3, 5, 9, 10}),
            4,
            dice="1d10",
            needed=said.needed.format(
                encounter=f"{run_said(1, 3)}, 5 {said.faces_or_word} {run_said(9, 10)}",
                none=f"4 {said.faces_or_word} {run_said(6, 8)}",
            ),
        )

    def test_a_check_that_never_meets_anything_says_no_roll_does(self):
        self.assert_said(
            one_check(6, set()),
            3,
            dice="1d6",
            needed=words().day_encounters.needed_never,
        )

    def test_a_check_that_always_meets_something_says_every_roll_does(self):
        self.assert_said(
            one_check(6, set(range(1, 7))),
            3,
            dice="1d6",
            needed=words().day_encounters.needed_always,
        )

    def test_a_hundred_sided_die_is_percentile_dice_on_the_line_and_the_panel(self):
        said = words().day_encounters
        check = one_check(100, set(range(41, 53)))
        percentile = words().dice.percentile
        self.assert_said(
            check,
            40,
            dice=percentile,
            needed=said.needed.format(
                encounter=run_said(41, 52),
                none=f"{run_said(1, 40)} {said.faces_or_word} {run_said(53, 100)}",
            ),
        )
        self.assertEqual(
            day_count._odds(check, said),
            said.odds.format(dice=percentile, faces=run_said(41, 52)),
        )
        self.assertEqual(
            day_count._odds(one_check(100, set()), said),
            said.odds_never.format(dice=percentile),
        )

    def test_a_face_the_die_has_not_is_refused(self):
        with self.assertRaises(ValueError):
            day_count.check_line(one_check(6, {1}), 1, 7)


#: A road, and a page on which each day on it meets something by day and
#: nothing else: the check by day is the day's first draw, and the
#: encounter's tables are the next.
ROAD = next(iter(ROADS))
ROAD_PAGE = f"""# Encounter Checks

## {ROAD.title()}

| d4  | {ROAD.title()}: by day | d4  | {ROAD.title()}: in the evening | d4  | {ROAD.title()}: follow-up |
| --- | ---------------------- | --- | ------------------------------ | --- | ------------------------- |
| 1−4 | Encounter              | 1−4 | No encounter                   | 1−4 | No encounter              |
"""


class TerrainSetTest(ChecksPage, ExpeditionTestCase):
    """The days panel sets the terrain the days are checked in: logged, and
    taken back by Undo."""

    def test_a_terrain_set_is_written_to_the_log_and_checks_the_days(self):
        self.assertEqual(self.expedition.terrain, STARTING_TERRAIN)
        event = day_count.set_terrain(
            self.expedition.pk,
            self.game_master,
            TERRAIN,
            seen_terrain=self.shown_terrain(),
        )
        assert event is not None
        self.assertEqual(event.kind, KIND_TERRAIN_SET)
        self.assertEqual(event.message, words().log.terrain_set.format(terrain=TERRAIN))
        self.assertEqual(
            event.payload, {PAYLOAD_BEFORE: STARTING_TERRAIN, PAYLOAD_AFTER: TERRAIN}
        )
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.terrain, TERRAIN)
        checks, _said = day_count.how_days_are_checked(self.expedition)
        assert checks is not None
        self.assertEqual(checks.terrain, TERRAIN)

    def test_the_terrain_it_is_in_already_writes_nothing(self):
        day_count.set_terrain(
            self.expedition.pk,
            self.game_master,
            TERRAIN,
            seen_terrain=self.shown_terrain(),
        )
        lines = self.expedition.events.count()
        self.assertIsNone(
            day_count.set_terrain(
                self.expedition.pk,
                self.game_master,
                TERRAIN,
                seen_terrain=self.shown_terrain(),
            )
        )
        self.assertEqual(self.expedition.events.count(), lines)

    def test_a_terrain_the_tables_do_not_have_is_refused(self):
        for asked in ("swamp", "", TERRAIN.upper()):
            with self.subTest(asked=asked):
                with self.assertRaises(ExpeditionRefusal) as refused:
                    day_count.set_terrain(
                        self.expedition.pk,
                        self.game_master,
                        asked,
                        seen_terrain=self.shown_terrain(),
                    )
                self.assertEqual(
                    str(refused.exception), words().refusals.unknown_terrain
                )
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.terrain, STARTING_TERRAIN)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_undo_puts_the_terrain_back_without_asking(self):
        day_count.set_terrain(
            self.expedition.pk,
            self.game_master,
            TERRAIN,
            seen_terrain=self.shown_terrain(),
        )
        event = day_count.set_terrain(
            self.expedition.pk,
            self.game_master,
            ROAD,
            seen_terrain=self.shown_terrain(),
        )
        offered = undo.offer(self.expedition)
        self.assertEqual(offered.event, event)
        self.assertEqual(offered.question, "")

        undone = undo.undo(self.expedition.pk, self.game_master, self.shown_undo())

        self.assertEqual(undone.kind, KIND_UNDONE)
        self.assertEqual(undone.lines, [])
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.terrain, TERRAIN)

    def test_undo_of_a_terrain_set_on_no_terrain_puts_back_the_plains(self):
        """A line logged before every expedition had a terrain (#490) says
        it was set from none: undone, the expedition is on the plains it
        would have started on, where a day may be added, not on none."""
        Expedition.objects.filter(pk=self.expedition.pk).update(terrain="")
        event = day_count.set_terrain(
            self.expedition.pk,
            self.game_master,
            TERRAIN,
            seen_terrain=self.shown_terrain(),
        )
        assert event is not None
        self.assertEqual(event.payload[PAYLOAD_BEFORE], "")

        undo.undo(self.expedition.pk, self.game_master, self.shown_undo())

        self.assertEqual(self.shown_terrain(), STARTING_TERRAIN)

    def test_a_terrain_changed_since_is_set_aside(self):
        event = day_count.set_terrain(
            self.expedition.pk,
            self.game_master,
            ROAD,
            seen_terrain=self.shown_terrain(),
        )
        assert event is not None
        Expedition.objects.filter(pk=self.expedition.pk).update(terrain=TERRAIN)
        with self.assertRaises(undo.SetAside):
            undo.undo(self.expedition.pk, self.game_master, self.shown_undo())
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.terrain, TERRAIN)
        event.refresh_from_db()
        self.assertFalse(event.undoable)
        self.assertIsNone(event.undone_at)


class TerrainEndpointTest(ChecksPage, ExpeditionTestCase):
    """The days endpoint sets the terrain for a Game Master, and for no player."""

    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def test_a_terrain_set_draws_the_days_and_encounters_panels_again(self):
        response = self.post_days({"terrain": TERRAIN})
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(set(answer["panels"]), set(views.TERRAIN_CHANGE_PANELS))
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.terrain, TERRAIN)
        self.assertIn(
            day_count.check_note(self.expedition), answer["panels"][views.PANEL_DAYS]
        )
        # The next encounter rolled starts at the terrain set.
        self.assertIn(
            f'value="{TERRAIN}" selected', answer["panels"][views.PANEL_ENCOUNTERS]
        )
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_TERRAIN_SET])

    def test_the_terrain_it_is_in_already_is_said_and_writes_nothing(self):
        self.post_days({"terrain": TERRAIN})
        response = self.post_days({"terrain": TERRAIN})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["said"],
            words().days_panel.terrain_already.format(terrain=TERRAIN),
        )
        self.assertEqual(set(response.json()["panels"]), set(drawn(PANEL_DAYS)))
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_TERRAIN_SET])

    def test_an_unknown_terrain_is_refused_in_words(self):
        response = self.post_days({"terrain": "swamp"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], words().refusals.unknown_terrain)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_player_may_not_set_it(self):
        # Signed out first, which keeps the passphrase gate passed.
        self.logout()
        self.login_as(self.player)
        response = self.post_days({"terrain": TERRAIN})
        self.assertEqual(response.status_code, 403)
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.terrain, STARTING_TERRAIN)

    def test_the_days_panel_offers_every_terrain_and_marks_the_one_set(self):
        Expedition.objects.filter(pk=self.expedition.pk).update(terrain=ROAD)
        content = self.client.get(self.url("dashboard")).content.decode()
        panel = content.split('id="expedition-days-terrain"')[1].split("</select>")[0]
        for terrain in TERRAINS:
            self.assertIn(f'value="{terrain}"', panel)
        self.assertIn(f'value="{ROAD}" selected', panel)


class RoadDayTest(ChecksPage, ExpeditionTestCase):
    """A day on a road that meets something meets people on the road, and
    the dashboard stands them, under the default canon's groups page."""

    page = ROAD_PAGE

    def setUp(self):
        super().setUp()
        patched = patch.object(groups, "GM_TOOLS_DIR", DEFAULT_CANON_DIR / "gm-tools")
        patched.start()
        self.addCleanup(patched.stop)

    def road_people_seed(self) -> tuple[int, GeneratedEncounter]:
        """A seed whose day on the road meets a band the groups page has,
        and the encounter its tables come to."""
        checks = parse_checks(ROAD_PAGE)[ROAD]
        bands = groups.load_groups()
        for seed in range(1, SEEDS_SEARCHED):
            with pinned_dice(seed):
                Roller().roll(
                    checks.by_day.dice, purpose=day_count.CHECK_PURPOSES[BY_DAY]
                )
                met = generate_encounter(ROAD, roller=Roller())
            if met.entry.beast_slug is None and met.entry.name in bands:
                return seed, met
        raise AssertionError(f"no seed under {SEEDS_SEARCHED} meets a band")

    def test_a_road_day_that_meets_people_stands_them(self):
        seed, met = self.road_people_seed()
        self.assertIn(met.entry, SUBTABLES["humans"][ROAD])
        day_count.set_terrain(
            self.expedition.pk,
            self.game_master,
            ROAD,
            seen_terrain=self.shown_terrain(),
        )
        with pinned_dice(seed):
            event = day_count.step_days(
                self.expedition.pk, self.game_master, 1, **self.shown()
            )

        (stood,) = event.payload[day_count.PAYLOAD_STOOD]
        encounter = Encounter.objects.get(
            pk=ExpeditionEvent.objects.get(pk=stood).payload[
                encounters.PAYLOAD_ENCOUNTER
            ]
        )
        self.assertEqual(encounter.terrain, ROAD)
        self.assertEqual(encounter.entry_name, met.entry.name)
        self.assertEqual(encounter.count, met.count)
        self.assertTrue(encounter.stood_figures)
        figures = list(encounter.figures.all())
        self.assertEqual(len(figures), met.count)
        self.assertTrue(
            any(figure.character_id is not None for figure in figures),
            "a band of people stands at least one person",
        )


#: The expectations key a canon with an expectations file lists the
#: terrains its page checks under. A canon with the file and not the key
#: checks none.
CANON_TERRAINS_KEY = "encounter_check_terrains"
#: The page as the retrieval corpus names it, which the canon's forbidden
#: terms are matched against together with its text.
PAGE_SOURCE = f"dm-rules/gm-tools/{CHECKS_PAGE_SLUG}.md"


class PageGuard:
    """What any canon's page is held to. Mixed into a test case that says
    where the page is (:meth:`page_text`); skipped where there is none."""

    def page_text(self) -> str | None:
        raise NotImplementedError

    def published(self) -> dict[str, TerrainChecks]:
        text = self.page_text()
        if text is None:
            self.skipTest("this canon has no encounter checks page")  # type: ignore[attr-defined]
        assert text is not None
        return parse_checks(text)

    def test_the_page_parses_into_checks_the_roller_can_roll(self):
        """``parse_checks`` raises for a heading that is no terrain, a check
        missing, and a row that is neither word; reading it is the check."""
        for terrain, checks in self.published().items():
            for check in (checks.by_day, checks.in_the_evening, checks.follow_up):
                with self.subTest(terrain=terrain, check=check.kind):  # type: ignore[attr-defined]
                    self.assertTrue(  # type: ignore[attr-defined]
                        MIN_DIE_SIDES <= check.table.die_sides <= MAX_DIE_SIDES
                    )
                    self.assertEqual(len(check.table.rows), check.table.die_sides)  # type: ignore[attr-defined]


class DefaultCanonPageGuardTests(PageGuard, SimpleTestCase):
    """The placeholder the public repository ships, in whichever mode the
    suite runs."""

    def page_text(self) -> str:
        return (DEFAULT_CANON_DIR / "gm-tools" / f"{CHECKS_PAGE_SLUG}.md").read_text(
            encoding="utf-8"
        )

    def test_it_checks_every_terrain(self):
        self.assertEqual(sorted(self.published()), sorted(TERRAINS))

    def test_each_check_can_meet_something_so_the_browser_test_can_meet_it(self):
        for terrain, checks in self.published().items():
            for check in (checks.by_day, checks.in_the_evening, checks.follow_up):
                with self.subTest(terrain=terrain, check=check.kind):
                    self.assertTrue(check.encounter_faces)


class LoadedCanonPageGuardTests(PageGuard, SimpleTestCase):
    """The canon the app is running, which is the Tarmar canon in
    production. Nothing here names a row of it."""

    def page_text(self) -> str | None:
        path = GM_TOOLS_DIR / f"{CHECKS_PAGE_SLUG}.md"
        return path.read_text(encoding="utf-8") if path.is_file() else None

    def test_the_reader_loads_it_as_the_app_will(self):
        found = load_checks()
        self.assertEqual(found is None, self.page_text() is None)

    def test_it_checks_exactly_the_terrains_the_canon_says_it_does(self):
        """A section lost to a deleted or mistyped heading is a terrain the
        dashboard silently stops checking, so the terrains are pinned: by
        the canon's own expectations file where it has one (a canon with the
        file and no entry checks none), and for the default canon here."""
        if CANON_EXPECTATIONS_FILE.is_file():
            expected = CANON_EXPECTATIONS.get(CANON_TERRAINS_KEY, [])
        else:
            expected = list(TERRAINS)
        self.assertEqual(sorted(load_checks() or {}), sorted(expected))

    def test_no_word_of_it_is_one_the_canon_seals(self):
        """A sealed word on the page would make it a sealed source for a
        player's AI-Game Master (``gm.retrieval.secret_sources``). Read as
        the retrieval corpus reads a page: its source, then its text. The
        terms are the loaded canon's own list; none is written here."""
        text = self.page_text()
        if text is None:
            self.skipTest("this canon has no encounter checks page")
        assert text is not None
        self.assertEqual(
            find_leaks(f"{PAGE_SOURCE}\n{text}", load_forbidden_terms()), []
        )
