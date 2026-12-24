"""The group tables' reader, and the guards on the page the loaded canon has
(tarmar-studio #427).

The reader's own tests run on tables written here, never on a canon's page:
what a canon's rows say is the canon's, and no test may depend on it. The
guards at the end read the loaded canon's page and the default canon's, and
hold each to the shape the reader needs without quoting a row.
"""

import tempfile
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from battle.generation import ARCHETYPES
from bestiary.generation import catalog_queryset
from common.rolling import Roller, RollRecord
from common.test_helpers import (
    CANON_EXPECTATIONS,
    CANON_EXPECTATIONS_FILE,
    BaseTestCase,
    make_beast,
)
from encounters.generation import MAIN_TABLES, ROADS, SUBTABLES
from expeditions import groups
from expeditions.groups import (
    EACH_OTHER_HEAD,
    FIGHTS_AS,
    GROUPS_PAGE_SLUG,
    LEADER_FIGHTS_AS,
    LED_BY,
    MEMBER_ROLL_PURPOSE,
    MIX_COLUMNS,
    STRENGTH_COLUMNS,
    STRENGTH_ROLL_PURPOSE,
    GroupComposition,
    GroupTables,
    StatBlockPointer,
    catalog_pointers,
    compose_group,
    load_groups,
    parse_groups,
    resolve_pointer,
)
from reference.leak_rules import find_leaks, load_forbidden_terms
from reference.paths import DEFAULT_CANON_DIR, GM_TOOLS_DIR

#: A page of this file's own invention: two groups, one with a beast among
#: its roles (the test factory's wolf), and prose and a plain table that are
#: no group's.
PAGE = """# Encounter Groups

Prose is not a group.

## How to read this

A section with no dice table is not a group either.

| Not a die | Table |
| --------- | ----- |
| a         | b     |

## Border patrol

| d4  | Patrol: strength | Led by         | Leader fights as | Each other head rolls on |
| --- | ---------------- | -------------- | ---------------- | ------------------------ |
| 1   | Thin             | Tired corporal | soldier          | Patrol: thin             |
| 2−3 | Usual            | Drillmaster    | sergeant         | Patrol: usual            |
| 4   | Reinforced       | Officer        | captain          | Patrol: usual            |

| d6  | Patrol: thin | Fights as |
| --- | ------------ | --------- |
| 1−4 | Recruit      | peasant   |
| 5−6 | Tracking dog | Test Wolf |

| d6  | Patrol: usual | Fights as  |
| --- | ------------- | ---------- |
| 1−3 | Trooper       | soldier    |
| 4−5 | Bowman        | archer     |
| 6   | Almoner       | priest     |

## Mummers

| d2  | Mummers: strength | Led by | Leader fights as | Each other head rolls on |
| --- | ----------------- | ------ | ---------------- | ------------------------ |
| 1−2 | Harmless          | Player | person           | Mummers: troupe          |

| d2  | Mummers: troupe | Fights as |
| --- | --------------- | --------- |
| 1   | Tumbler         | brawler   |
| 2   | Fencer          | duelist   |
"""


def roles_of(groups: Mapping[str, GroupTables]) -> set[str]:
    """Every strength, leader and role a page's groups name, in lower case.

    These are the words that are a page's own. Its stand-in cells are not:
    they are the site's public callings and the bestiary's names.
    """
    roles: set[str] = set()
    for group in groups.values():
        for face in range(1, group.strength.die_sides + 1):
            cells = dict(group.strength.cells_for_face(face))
            roles.add(cells[group.strength.title])
            roles.add(cells[LED_BY])
        for mix in group.mixes.values():
            roles.update(mix.rows)
    return {role.lower() for role in roles}


class ScriptedRoller(Roller):
    """A roller that lands on the faces it was given, in order, and keeps
    what it was asked to roll."""

    def __init__(self, *faces: int) -> None:
        super().__init__(seed=0)
        self.faces = list(faces)
        self.asked: list[tuple[str, str]] = []

    def roll(self, specification: str, *, purpose: str, **how) -> RollRecord:
        record = super().roll(specification, purpose=purpose, **how)
        self.asked.append((record.specification, purpose))
        face = self.faces.pop(0)
        return replace(record, faces=(face,), total=face)


class GroupsTestCase(BaseTestCase):
    """The page above as the loaded canon's, with the wolf it names."""

    page = PAGE

    def setUp(self):
        super().setUp()
        self.wolf = make_beast()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tools = Path(folder.name)
        if self.page is not None:
            (self.tools / f"{GROUPS_PAGE_SLUG}.md").write_text(
                self.page, encoding="utf-8"
            )
        patched = mock.patch.object(groups, "GM_TOOLS_DIR", self.tools)
        patched.start()
        self.addCleanup(patched.stop)

    def write(self, page: str) -> None:
        (self.tools / f"{GROUPS_PAGE_SLUG}.md").write_text(page, encoding="utf-8")


class PointerTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.wolf = make_beast()
        self.catalog = catalog_pointers()

    def test_a_beast_is_named_by_its_name_in_any_case_or_by_its_slug(self):
        for written in (
            "Test Wolf",
            "test wolf",
            "TEST WOLF",
            " Test Wolf ",
            "test-wolf",
        ):
            with self.subTest(written=written):
                pointer = resolve_pointer(written, self.catalog)
                self.assertEqual(pointer.beast_slug, self.wolf.slug)
                self.assertIsNone(pointer.archetype)
                self.assertEqual(pointer.written, written)

    def test_a_calling_is_the_archetype_the_site_builds_it_as(self):
        for written in ("soldier", "archer", "priest", "person", "Sergeant"):
            with self.subTest(written=written):
                pointer = resolve_pointer(written, self.catalog)
                self.assertIn(pointer.archetype, ARCHETYPES)
                self.assertIsNone(pointer.beast_slug)

    def test_a_beast_comes_before_a_calling_of_the_same_name(self):
        make_beast(name="Guard", slug="guard-beast")
        pointer = resolve_pointer("guard", catalog_pointers())
        self.assertEqual(pointer, StatBlockPointer("guard", beast_slug="guard-beast"))

    def test_exactly_one_of_the_two_is_ever_set(self):
        for written in ("Test Wolf", "soldier"):
            pointer = resolve_pointer(written, self.catalog)
            self.assertEqual(
                [pointer.beast_slug is None, pointer.archetype is None].count(True), 1
            )

    def test_what_is_neither_is_refused_naming_the_cell(self):
        for written in ("", "wolfish", "a test wolf pack", "dragon rider of old"):
            with self.subTest(written=written), self.assertRaises(ValueError) as no:
                resolve_pointer(written, self.catalog)
            self.assertIn(written, str(no.exception))

    def test_a_generated_variant_is_no_stand_in(self):
        make_beast(name="Varied Wolf", slug="varied-wolf", is_generated=True)
        with self.assertRaises(ValueError):
            resolve_pointer("Varied Wolf", catalog_pointers())

    def test_the_catalog_is_read_in_one_query(self):
        with self.assertNumQueries(1):
            catalog = catalog_pointers()
        for name, slug in catalog_queryset().values_list("name", "slug"):
            self.assertEqual(catalog[name.lower()], slug)
            self.assertEqual(catalog[slug], slug)
        self.assertEqual(
            set(catalog.values()),
            {self.wolf.slug} | set(catalog_queryset().values_list("slug", flat=True)),
        )


class ParseTest(GroupsTestCase):
    def test_each_section_with_dice_tables_is_a_group_in_page_order(self):
        found = parse_groups(PAGE, catalog_pointers())
        self.assertEqual(list(found), ["Border patrol", "Mummers"])
        patrol = found["Border patrol"]
        self.assertEqual(patrol.entry_name, "Border patrol")
        self.assertEqual(patrol.strength.title, "Patrol: strength")
        self.assertEqual(patrol.strength.extra_columns, STRENGTH_COLUMNS)
        self.assertEqual(set(patrol.mixes), {"Patrol: thin", "Patrol: usual"})
        for mix in patrol.mixes.values():
            self.assertEqual(mix.extra_columns, MIX_COLUMNS)

    def test_the_die_of_each_table_is_the_page_s(self):
        found = parse_groups(PAGE, catalog_pointers())
        self.assertEqual(found["Border patrol"].strength.die_sides, 4)
        self.assertEqual(found["Mummers"].strength.die_sides, 2)
        self.assertEqual(found["Border patrol"].mixes["Patrol: thin"].die_sides, 6)

    def test_a_page_with_no_group_is_no_groups(self):
        self.assertEqual(parse_groups("# Title\n\nNothing yet.\n", {}), {})


def broken(old: str, new: str) -> str:
    """The page with one thing wrong."""
    assert PAGE.count(old) == 1, old
    return PAGE.replace(old, new)


class WrongPageTest(GroupsTestCase):
    """A page that is there and wrong is a fault, never "a group the tables
    lack": it is raised, saying where."""

    CASES = {
        "a strength row naming a mix the section lacks": (
            broken("| Patrol: thin             |", "| Patrol: threadbare       |"),
            ("Border patrol", "Patrol: threadbare"),
        ),
        "a mix of another section": (
            broken("| Mummers: troupe          |", "| Patrol: usual            |"),
            ("Mummers", "Patrol: usual"),
        ),
        "a role that stands in for nothing": (
            broken("| Almoner       | priest     |", "| Almoner       | almoner    |"),
            ("Border patrol", "Patrol: usual", "almoner", "face 6"),
        ),
        "a leader that stands in for nothing": (
            broken(
                "| Officer        | captain          |",
                "| Officer        | officer          |",
            ),
            ("Border patrol", "Patrol: strength", "officer", "face 4"),
        ),
        "a section with no strength table": (
            broken(
                "| d2  | Mummers: strength | Led by | Leader fights as | Each other head rolls on |",
                "| d2  | Mummers: strength | Fights as | Second | Third |",
            ),
            ("Mummers",),
        ),
        "a table of neither shape": (
            broken(
                "| d2  | Mummers: troupe | Fights as |",
                "| d2  | Mummers: troupe | Plays as |",
            ),
            ("Mummers", "Mummers: troupe"),
        ),
        "two strength tables": (
            PAGE
            + """
| d2  | Mummers: second strength | Led by | Leader fights as | Each other head rolls on |
| --- | ------------------------ | ------ | ---------------- | ------------------------ |
| 1−2 | Harmless                 | Player | person           | Mummers: troupe          |
""",
            ("Mummers", "2"),
        ),
        "a table under no heading": (
            """| d2  | Loose | Fights as |
| --- | ----- | --------- |
| 1   | One   | soldier   |
| 2   | Two   | archer    |
"""
            + PAGE,
            ("Loose",),
        ),
        "a table with a face missing": (
            broken("| 2   | Fencer          | duelist   |\n", ""),
            ("Mummers: troupe",),
        ),
    }

    def test_each_fault_is_raised_naming_where_it_is(self):
        catalog = catalog_pointers()
        for case, (page, named) in self.CASES.items():
            with self.subTest(case=case), self.assertRaises(ValueError) as wrong:
                parse_groups(page, catalog)
            for word in named:
                self.assertIn(word, str(wrong.exception), case)

    def test_the_loaded_page_being_wrong_is_raised_by_both_functions(self):
        roller = ScriptedRoller()
        for case, (page, _named) in self.CASES.items():
            self.write(page)
            with self.subTest(case=case):
                with self.assertRaises(ValueError):
                    load_groups()
                with self.assertRaises(ValueError):
                    compose_group("Border patrol", 4, roller)
        self.assertEqual(roller.asked, [])


class ComposeTest(GroupsTestCase):
    def compose(self, name: str, count: int, *faces: int) -> GroupComposition:
        self.roller = ScriptedRoller(*faces)
        composed = compose_group(name, count, self.roller)
        assert composed is not None
        return composed

    def test_one_strength_roll_then_one_roll_for_each_other_head(self):
        band = self.compose("Border patrol", 5, 1, 2, 5, 6, 3)

        self.assertEqual(
            self.roller.asked,
            [("1d4", STRENGTH_ROLL_PURPOSE), *[("1d6", MEMBER_ROLL_PURPOSE)] * 4],
        )
        self.assertEqual(self.roller.faces, [])
        self.assertEqual(band.entry_name, "Border patrol")
        self.assertEqual(band.strength, "Thin")
        self.assertEqual(
            [member.role for member in band.members],
            ["Tired corporal", "Recruit", "Tracking dog", "Tracking dog", "Recruit"],
        )
        self.assertEqual(
            [member.is_leader for member in band.members],
            [True, False, False, False, False],
        )
        self.assertEqual([record.total for record in band.rolls], [1, 2, 5, 6, 3])
        self.assertEqual(len(band.members), 5)

    def test_the_strength_row_names_the_leader_and_the_mix_the_rest_roll_on(self):
        usual = self.compose("Border patrol", 3, 3, 1, 4)
        self.assertEqual(usual.strength, "Usual")
        self.assertEqual(
            [member.role for member in usual.members],
            ["Drillmaster", "Trooper", "Bowman"],
        )
        # Another strength, the same mix table, another leader.
        reinforced = self.compose("Border patrol", 3, 4, 1, 4)
        self.assertEqual(reinforced.strength, "Reinforced")
        self.assertEqual(
            [member.role for member in reinforced.members],
            ["Officer", "Trooper", "Bowman"],
        )

    def test_each_member_fights_as_its_row_s_stand_in(self):
        band = self.compose("Border patrol", 3, 1, 1, 6)
        corporal, recruit, dog = band.members
        self.assertEqual(corporal.fights_as.written, "soldier")
        self.assertIn(corporal.fights_as.archetype, ARCHETYPES)
        self.assertIn(recruit.fights_as.archetype, ARCHETYPES)
        self.assertEqual(dog.fights_as.beast_slug, self.wolf.slug)
        self.assertIsNone(dog.fights_as.archetype)

    def test_a_band_of_one_is_its_leader_and_one_roll(self):
        band = self.compose("Mummers", 1, 2)
        self.assertEqual([member.role for member in band.members], ["Player"])
        self.assertTrue(band.members[0].is_leader)
        self.assertEqual(self.roller.asked, [("1d2", STRENGTH_ROLL_PURPOSE)])
        self.assertEqual(len(band.rolls), 1)

    def test_a_ranged_row_is_read_for_every_face_it_covers(self):
        for face, role in ((1, "Recruit"), (4, "Recruit"), (5, "Tracking dog")):
            with self.subTest(face=face):
                band = self.compose("Border patrol", 2, 1, face)
                self.assertEqual(band.members[1].role, role)

    def test_the_dice_are_the_roller_s_and_nothing_else_s(self):
        """The same dice give the same band, whatever else the process has
        rolled: nothing here draws from anywhere but the roller it is handed."""
        with mock.patch("random.randint", side_effect=AssertionError("not the roller")):
            first = self.compose("Border patrol", 6, 2, 1, 2, 3, 4, 5)
            again = self.compose("Border patrol", 6, 2, 1, 2, 3, 4, 5)
        self.assertEqual(first, again)

    def test_a_seeded_roller_gives_the_same_band_again_and_seeds_differ(self):
        def band(seed):
            return compose_group("Border patrol", 8, Roller(seed=seed))

        self.assertEqual(band(11), band(11))
        made = {
            tuple(member.role for member in composed.members)
            for composed in (band(seed) for seed in range(1, 21))
            if composed is not None
        }
        self.assertGreater(len(made), 5)

    def test_a_group_the_page_lacks_is_none_and_no_die_is_rolled(self):
        roller = ScriptedRoller(1, 1, 1)
        for name in ("Bandit band", "border patrol", "", "How to read this"):
            with self.subTest(name=name):
                self.assertIsNone(compose_group(name, 3, roller))
        self.assertEqual(roller.asked, [])

    def test_a_band_has_at_least_one_head(self):
        roller = ScriptedRoller(1)
        for count in (0, -3):
            with self.subTest(count=count), self.assertRaises(ValueError):
                compose_group("Border patrol", count, roller)
        self.assertEqual(roller.asked, [])

    def test_the_page_is_read_at_each_roll(self):
        """Not cached: a canon edit shows at the next roll."""
        self.assertEqual(self.compose("Mummers", 2, 1, 1).members[1].role, "Tumbler")
        self.write(PAGE.replace("Tumbler", "Juggler"))
        self.assertEqual(self.compose("Mummers", 2, 1, 1).members[1].role, "Juggler")


class NoPageTest(GroupsTestCase):
    """A canon without the page: nothing is raised and nothing is guessed."""

    page = None

    def test_there_are_no_groups(self):
        self.assertEqual(load_groups(), {})

    def test_every_group_is_lacking_and_no_die_is_rolled(self):
        roller = ScriptedRoller(1, 1)
        self.assertIsNone(compose_group("Border patrol", 4, roller))
        self.assertEqual(roller.asked, [])

    def test_the_catalog_is_not_read_for_a_page_that_is_not_there(self):
        with self.assertNumQueries(0):
            load_groups()


# ---------------------------------------------------------------------------
# The guards: the page a canon has, held to the shape, quoting no row of it.
# ---------------------------------------------------------------------------

#: The encounter rows a group may be: a row with dice for how many appear and
#: no bestiary beast. (Some such rows are not people; the page need not have
#: a section for those.)
ROWS_WITH_A_HEAD_COUNT = frozenset(
    entry.name
    for per_terrain in (MAIN_TABLES, *SUBTABLES.values())
    for entries in per_terrain.values()
    for entry in entries
    if entry.subtable is None and entry.beast_slug is None and entry.count is not None
)

#: The rows with a head count and no bestiary beast that are not bands of
#: people: creatures the bestiary lacks. Every other such row is a band of
#: people, which the groups page must split (:func:`people_rows`), so a row
#: added to the tables is one or the other and fails the guards until it is
#: named here or has its section.
NOT_PEOPLE = frozenset({"Gremlins", "Mountain goats", "Wild turkeys"})


def people_rows() -> dict[str, list[str]]:
    """Every band of people on every encounter table, the roads' included,
    by name, with where each sits ("table, terrain")."""
    found: dict[str, list[str]] = {}
    for table, per_terrain in (("main", MAIN_TABLES), *SUBTABLES.items()):
        for terrain, entries in per_terrain.items():
            for entry in entries:
                if entry.name not in ROWS_WITH_A_HEAD_COUNT - NOT_PEOPLE:
                    continue
                places = found.setdefault(entry.name, [])
                place = f"{table}, {terrain}"
                if place not in places:
                    places.append(place)
    return found


def rows_lacking_a_section(sections: Mapping[str, object]) -> dict[str, list[str]]:
    """The bands of people a groups page has no section for, each with where
    it sits: rows the dashboard would roll and could not stand."""
    return {
        name: places for name, places in people_rows().items() if name not in sections
    }


#: The groups the default canon's placeholder page publishes: every
#: encounter row that is a band of people.
DEFAULT_CANON_SECTIONS = (
    "Bandit band",
    "Trader caravan",
    "Tribal hunting party",
    "Adventuring party",
    "Dwarven expedition",
    "Eldar group",
    "Other travelers",
    "Tinker",
)

#: The expectations key a canon with an expectations file lists its page's
#: sections under. A canon that has the file and not the key publishes none.
CANON_SECTIONS_KEY = "encounter_group_sections"

#: The page as the retrieval corpus names it, which the canon's forbidden
#: terms are matched against together with its text.
PAGE_SOURCE = f"dm-rules/gm-tools/{GROUPS_PAGE_SLUG}.md"


class PageGuard:
    """What any canon's page is held to. Mixed into a test case that says
    where the page is (:meth:`page_text`); skipped where there is none."""

    def page_text(self) -> str | None:
        raise NotImplementedError

    def published(self):
        text = self.page_text()
        if text is None:
            self.skipTest("this canon has no encounter groups page")
        assert text is not None
        return parse_groups(text, catalog_pointers())

    def test_the_page_parses_and_every_stand_in_resolves(self):
        """``parse_groups`` raises for a pointer that is neither a beast nor
        a calling, a strength row whose mix is missing, and a section that
        is not the shape; reading the page is the check."""
        found = self.published()
        catalog = catalog_pointers()
        for name, group in found.items():
            for face in range(1, group.strength.die_sides + 1):
                cells = dict(group.strength.cells_for_face(face))
                with self.subTest(group=name, face=face):
                    self.assertIn(cells[EACH_OTHER_HEAD], group.mixes)
                    self.assertTrue(cells[LED_BY])
                    self.assertTrue(cells[group.strength.title])
                    resolve_pointer(cells[LEADER_FIGHTS_AS], catalog)
            for mix in group.mixes.values():
                for face in range(1, mix.die_sides + 1):
                    cells = dict(mix.cells_for_face(face))
                    with self.subTest(group=name, mix_die=mix.die, face=face):
                        self.assertTrue(cells[mix.title])
                        resolve_pointer(cells[FIGHTS_AS], catalog)

    def test_every_band_of_people_on_every_table_has_a_section(self):
        """A band the tables roll and the page lacks stands no figure, so
        the page is held to every one, on every road and terrain."""
        lacking = rows_lacking_a_section(self.published())
        self.assertEqual(
            lacking,
            {},
            "bands of people with no section on the groups page: "
            + "; ".join(
                f"{name} ({'; '.join(places)})" for name, places in lacking.items()
            ),
        )

    def test_every_section_is_an_encounter_row_with_a_head_count(self):
        for name in self.published():
            with self.subTest(group=name):
                self.assertIn(name, ROWS_WITH_A_HEAD_COUNT)

    def test_every_mix_table_is_rolled_on_by_some_strength_row(self):
        for name, group in self.published().items():
            used = {
                dict(group.strength.cells_for_face(face))[EACH_OTHER_HEAD]
                for face in range(1, group.strength.die_sides + 1)
            }
            with self.subTest(group=name):
                self.assertEqual(used, set(group.mixes))

    def test_every_group_has_a_mix_and_every_die_can_be_rolled(self):
        for name, group in self.published().items():
            with self.subTest(group=name):
                self.assertTrue(group.mixes)
                for table in (group.strength, *group.mixes.values()):
                    self.assertGreaterEqual(table.die_sides, 2)
                    self.assertEqual(len(table.rows), table.die_sides)

    def test_every_band_rolled_is_whole_whatever_the_dice(self):
        """Each group, at a few sizes and seeds, straight from the tables:
        as many heads as asked, one leader, and it is first."""
        catalog = catalog_pointers()
        for name, group in self.published().items():
            for count in (1, 2, 12):
                for seed in (1, 2, 3):
                    roller = Roller(seed=seed)
                    face = roller.roll(
                        f"1d{group.strength.die_sides}", purpose="x"
                    ).total
                    strength = dict(group.strength.cells_for_face(face))
                    mix = group.mixes[strength[EACH_OTHER_HEAD]]
                    heads = [resolve_pointer(strength[LEADER_FIGHTS_AS], catalog)]
                    for _head in range(count - 1):
                        rolled = roller.roll(f"1d{mix.die_sides}", purpose="x").total
                        heads.append(
                            resolve_pointer(
                                dict(mix.cells_for_face(rolled))[FIGHTS_AS], catalog
                            )
                        )
                    with self.subTest(group=name, count=count, seed=seed):
                        self.assertEqual(len(heads), count)


class DefaultCanonPageGuardTests(PageGuard, BaseTestCase):
    """The placeholder the public repository ships, in whichever mode the
    suite runs."""

    def page_text(self) -> str:
        return (DEFAULT_CANON_DIR / "gm-tools" / f"{GROUPS_PAGE_SLUG}.md").read_text(
            encoding="utf-8"
        )

    def test_it_publishes_a_section_for_each_band_of_people(self):
        self.assertEqual(tuple(self.published()), DEFAULT_CANON_SECTIONS)
        self.assertEqual(set(DEFAULT_CANON_SECTIONS), set(people_rows()))

    def test_it_stands_a_beast_somewhere_so_both_kinds_of_stand_in_are_held(self):
        catalog = catalog_pointers()
        kinds = set()
        for group in self.published().values():
            for mix in group.mixes.values():
                for face in range(1, mix.die_sides + 1):
                    pointer = resolve_pointer(
                        dict(mix.cells_for_face(face))[FIGHTS_AS], catalog
                    )
                    kinds.add("beast" if pointer.beast_slug else "person")
        self.assertEqual(kinds, {"beast", "person"})


class LoadedCanonPageGuardTests(PageGuard, BaseTestCase):
    """The canon the app is running, which is the Tarmar canon in
    production. Nothing here names a row of it."""

    def page_path(self) -> Path:
        return GM_TOOLS_DIR / f"{GROUPS_PAGE_SLUG}.md"

    def page_text(self) -> str | None:
        path = self.page_path()
        return path.read_text(encoding="utf-8") if path.is_file() else None

    def test_the_reader_loads_it_as_the_app_will(self):
        found = load_groups()
        self.assertEqual(found == {}, self.page_text() is None)

    def test_it_publishes_exactly_the_sections_the_canon_says_it_does(self):
        """A section lost to a mistyped heading is a group the dashboard
        silently stops splitting, so the sections are pinned: by the canon's
        own expectations file where it has one (a canon with the file and no
        entry publishes none), and for the default canon here."""
        if CANON_EXPECTATIONS_FILE.is_file():
            expected = CANON_EXPECTATIONS.get(CANON_SECTIONS_KEY, [])
        else:
            expected = list(DEFAULT_CANON_SECTIONS)
        self.assertEqual(sorted(load_groups()), sorted(expected))

    def test_no_test_page_borrows_a_role_of_its(self):
        """The pages the tests invent are in a public repository, and the
        loaded canon's page may not be: a role in both would publish a word
        of it. The failure says how many are shared and never which, since
        a test run's output is public too. The default canon's own page is
        public, and is not held."""
        if GM_TOOLS_DIR.is_relative_to(DEFAULT_CANON_DIR):
            self.skipTest("the default canon's page is public")
        from .test_people import PAGE as PEOPLE_PAGE

        canon_roles = roles_of(self.published())
        # Both test pages name the test factory's wolf among their roles.
        if not catalog_queryset().filter(slug=make_beast(save=False).slug).exists():
            make_beast()
        catalog = catalog_pointers()
        for where, text in (("test_groups", PAGE), ("test_people", PEOPLE_PAGE)):
            with self.subTest(page=where):
                invented = roles_of(parse_groups(text, catalog))
                self.assertEqual(
                    len(invented & canon_roles),
                    0,
                    "a role of this test page is also a role of the loaded canon's",
                )

    def test_no_word_of_it_is_one_the_canon_seals(self):
        """A role that is one of the canon's forbidden terms would make the
        whole page a sealed source for a player's AI-Game Master
        (``gm.retrieval.secret_sources``), and put a sealed word on a
        figure's card. Read as the retrieval corpus reads a page: its
        source, then its text. The terms are the loaded canon's own list;
        none is written here."""
        text = self.page_text()
        if text is None:
            self.skipTest("this canon has no encounter groups page")
        assert text is not None
        rules = load_forbidden_terms()
        self.assertEqual(find_leaks(f"{PAGE_SOURCE}\n{text}", rules), [])
        # And cell by cell, so a failure says which table holds the word.
        for name, group in self.published().items():
            for table in (group.strength, *group.mixes.values()):
                for face in range(1, table.die_sides + 1):
                    for label, cell in table.cells_for_face(face):
                        with self.subTest(group=name, table_die=table.die, face=face):
                            self.assertEqual(find_leaks(f"{label}\n{cell}", rules), [])


class TheBandGuardIsNotVacuousTest(BaseTestCase):
    """The guard on bands of people finds one a page lacks."""

    def test_a_page_missing_a_band_is_found_naming_the_row_and_where(self):
        page = (DEFAULT_CANON_DIR / "gm-tools" / f"{GROUPS_PAGE_SLUG}.md").read_text(
            encoding="utf-8"
        )
        sections = page.split("\n## ")
        cut = "\n## ".join(
            section for section in sections if not section.startswith("Tinker\n")
        )
        self.assertLess(len(cut), len(page))
        lacking = rows_lacking_a_section(parse_groups(cut, catalog_pointers()))
        self.assertEqual(list(lacking), ["Tinker"])
        self.assertIn("humans, plains road", lacking["Tinker"])
        self.assertEqual(
            rows_lacking_a_section(parse_groups(page, catalog_pointers())), {}
        )


class TheGuardIsNotVacuousTest(SimpleTestCase):
    """The guards find what they look for when it is there."""

    def test_every_row_set_aside_as_not_people_is_a_row_the_tables_have(self):
        """A name left on the list after its row is gone would hide nothing
        now and a band of people later, should a row take the name."""
        self.assertLessEqual(NOT_PEOPLE, ROWS_WITH_A_HEAD_COUNT)

    def test_every_road_s_people_are_among_the_bands_held(self):
        held = people_rows()
        for road in ROADS:
            for entry in SUBTABLES["humans"][road]:
                with self.subTest(road=road, row=entry.name):
                    self.assertIn(f"humans, {road}", held[entry.name])

    def test_a_sealed_role_is_found_by_the_same_reading(self):
        from reference.leak_rules import parse_forbidden_terms

        rules = parse_forbidden_terms("Borrowed Name\n")
        page = PAGE.replace("Tumbler", "Borrowed name")
        self.assertEqual(find_leaks(f"{PAGE_SOURCE}\n{page}", rules), ["Borrowed Name"])
        self.assertEqual(find_leaks(f"{PAGE_SOURCE}\n{PAGE}", rules), [])
