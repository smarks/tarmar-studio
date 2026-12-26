"""Whether a day in the wilderness meets anything: the canon's encounter
checks, read (tarmar-studio #427).

Spencer, 2026-12-23: "There should be a check twice a day, once for daytime,
once in the evening. If there is an encounter, there should be another check
for follow-up encounters." The odds are the canon's, on its
``gm-tools/encounter-checks.md`` page, and vary by terrain. This module reads
that page. It decides nothing itself: every die and every face that means an
encounter is a row of the page, and the dice are rolled by the caller
(:mod:`expeditions.days`).

The page is markdown dice tables, read by the parser every other tools page
is read by (:func:`ruins.tables.parse_tables`). One ``##`` section for each
terrain, headed with the terrain's name in any case. In a section, three
tables and no others, each titled with the section's heading, then
:data:`TITLE_JOIN`, then which check it is (:data:`CHECK_KINDS`): the check by
day, the check in the evening, and the follow-up after an encounter. Every
row of each says one of two things, :data:`ENCOUNTER` or :data:`NO_ENCOUNTER`.

A follow-up that meets something calls for no further follow-up. Which
terrains a canon checks, and at what odds, are the canon's; the default
canon's page is a placeholder of the same shape.
"""

from __future__ import annotations

from dataclasses import dataclass

from encounters.generation import TERRAINS
from reference.paths import GM_TOOLS_DIR, file_inside
from ruins.tables import SECTION_HEADING, DiceTable, parse_tables

#: The page's slug among the canon's Game Master tools.
CHECKS_PAGE_SLUG = "encounter-checks"

#: Which check a table is, as its title ends.
BY_DAY = "by day"
IN_THE_EVENING = "in the evening"
FOLLOW_UP = "follow-up"
CHECK_KINDS: tuple[str, ...] = (BY_DAY, IN_THE_EVENING, FOLLOW_UP)
#: Between a table title's terrain and its check.
TITLE_JOIN = ": "

#: What a row of a check says.
ENCOUNTER = "Encounter"
NO_ENCOUNTER = "No encounter"
RESULTS: tuple[str, ...] = (ENCOUNTER, NO_ENCOUNTER)


@dataclass(frozen=True)
class Check:
    """One check: a die, and the faces of it that mean an encounter.

    Attributes:
        kind: Which check it is, one of :data:`CHECK_KINDS`.
        table: The page's table for it.
    """

    kind: str
    table: DiceTable

    @property
    def dice(self) -> str:
        """The die as the site's roller takes it, ``1d10``."""
        return f"1{self.table.die}"

    def meets(self, face: int) -> bool:
        """Whether ``face`` means an encounter.

        Raises:
            ValueError: ``face`` is not a face of the die.
        """
        return self.table.row_for_face(face) == ENCOUNTER

    @property
    def encounter_faces(self) -> tuple[int, ...]:
        """Every face that means an encounter, lowest first; none for a
        check that never meets anything."""
        return self._faces_that(meet=True)

    @property
    def no_encounter_faces(self) -> tuple[int, ...]:
        """Every face that means none, lowest first; none for a check that
        always meets something."""
        return self._faces_that(meet=False)

    def _faces_that(self, *, meet: bool) -> tuple[int, ...]:
        """The die's faces that mean an encounter, or those that do not."""
        return tuple(
            face
            for face in range(1, self.table.die_sides + 1)
            if self.meets(face) == meet
        )


@dataclass(frozen=True)
class TerrainChecks:
    """A terrain's three checks.

    Attributes:
        terrain: One of :data:`encounters.generation.TERRAINS`.
        by_day: The daytime check.
        in_the_evening: The evening check.
        follow_up: The check after an encounter.
    """

    terrain: str
    by_day: Check
    in_the_evening: Check
    follow_up: Check


def _terrain_checks(section: str, tables: list[DiceTable]) -> TerrainChecks:
    """One section's checks, held to the page's shape.

    Raises:
        ValueError: The heading is no terrain, a check's table is missing,
            a table is none of the three, or a row says something other
            than :data:`RESULTS`, each naming where it is.
    """
    terrain = section.casefold()
    if terrain not in TERRAINS:
        raise ValueError(
            f"“{section}” is no terrain; a section is one of {', '.join(TERRAINS)}"
        )
    wanted = {f"{section}{TITLE_JOIN}{kind}": kind for kind in CHECK_KINDS}
    by_kind: dict[str, Check] = {}
    for table in tables:
        kind = wanted.get(table.title)
        if kind is None:
            raise ValueError(
                f"{section}, table “{table.title}”: a table here is titled "
                f"{' or '.join(f'“{title}”' for title in wanted)}"
            )
        if table.extra_columns:
            raise ValueError(
                f"{section}, table “{table.title}”: a check has no column but its title"
            )
        for face in range(1, table.die_sides + 1):
            if table.row_for_face(face) not in RESULTS:
                raise ValueError(
                    f"{section}, table “{table.title}”, face {face}: a row says "
                    f"{' or '.join(f'“{result}”' for result in RESULTS)}"
                )
        by_kind[kind] = Check(kind=kind, table=table)
    for title, kind in wanted.items():
        if kind not in by_kind:
            raise ValueError(f"{section} has no table titled “{title}”")
    return TerrainChecks(
        terrain=terrain,
        by_day=by_kind[BY_DAY],
        in_the_evening=by_kind[IN_THE_EVENING],
        follow_up=by_kind[FOLLOW_UP],
    )


def parse_checks(markdown_text: str) -> dict[str, TerrainChecks]:
    """Every terrain's checks a page publishes, by the terrain.

    Args:
        markdown_text: The page.

    Returns:
        The checks, in page order. Prose, and any section with no dice
        table that is not headed with a terrain's name, is no terrain's.

    Raises:
        ValueError: A dice table sits under no ``##`` heading, two sections
            are the same terrain, a section is not the page's shape
            (:func:`_terrain_checks`), a section headed with a terrain's
            name has no dice table at all (its tables deleted, or a die
            column mistyped, ``D10`` for ``d10``, so none reads as one), or
            :func:`ruins.tables.parse_tables` refuses the page.
    """
    by_section: dict[str, list[DiceTable]] = {}
    for table in parse_tables(markdown_text).values():
        if not table.section:
            raise ValueError(
                f"table “{table.title}” is under no ## heading, so it is no terrain's"
            )
        by_section.setdefault(table.section, []).append(table)
    for line in markdown_text.splitlines():
        heading = line.strip()
        if not heading.startswith(SECTION_HEADING):
            continue
        section = heading.removeprefix(SECTION_HEADING).strip()
        if section.casefold() in TERRAINS and section not in by_section:
            raise ValueError(
                f"“{section}” is a terrain's section with no check tables: "
                f"each of its three is a table whose first column is headed "
                f"with a die, as d10"
            )
    found: dict[str, TerrainChecks] = {}
    for section, tables in by_section.items():
        checks = _terrain_checks(section, tables)
        if checks.terrain in found:
            raise ValueError(f"“{section}” is a terrain with a section already")
        found[checks.terrain] = checks
    return found


def load_checks() -> dict[str, TerrainChecks] | None:
    """The checks the loaded canon's page publishes, by terrain.

    Read on every call rather than cached, as the other tools pages are, so
    a canon edit shows at the next day added without a restart.

    Returns:
        The checks, or ``None`` when the loaded canon has no such page. A
        page with no terrain's section is an empty dict: there is a page,
        and it checks nowhere.

    Raises:
        ValueError: The page is there and is wrong (:func:`parse_checks`).
            That is a fault in the canon, never "no check here": it is
            raised, naming the section and the face, and the drift guard
            that runs under the loaded canon keeps it from being merged.
        PathOutsideRoot: The page's file resolves outside the tools folder.
    """
    page = file_inside(GM_TOOLS_DIR, GM_TOOLS_DIR / f"{CHECKS_PAGE_SLUG}.md")
    if not page.is_file():
        return None
    return parse_checks(page.read_text(encoding="utf-8"))
