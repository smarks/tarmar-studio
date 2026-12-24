"""What a band of people is made of: the canon's group tables, read and rolled.

The wilderness encounter tables say "a band, eight of them". The canon's
``gm-tools/encounter-groups.md`` page says which eight (tarmar-studio #427,
Spencer: "it would tell you, okay, there's 3 archers, 2 thugs … and that's got
to be pretty random. Per encounter. Because a party can run into anything weak,
strong, disastrous"). This module reads that page and rolls it. It decides
nothing itself: every strength, leader, role and stand-in is a row of the
page, and every die is rolled on the roller it is handed.

The page is markdown dice tables, read by the parser every other tools page
is read by (:func:`ruins.tables.parse_tables`). One ``##`` section for each
group, headed with the encounter row's own name. In a section, two kinds of
table, told apart by their column labels and by nothing else:

* **the strength table**, one a section, rolled once for the encounter. After
  its own title (the band's strength, in words) come :data:`LED_BY` (what the
  band's one leader is called), :data:`LEADER_FIGHTS_AS` (the leader's
  stand-in) and :data:`EACH_OTHER_HEAD` (the title of the mix table the rest
  are rolled on);
* **the mix tables**, rolled once for each head after the leader. After the
  title (the role, as the Game Master reads it) comes :data:`FIGHTS_AS` (the
  role's stand-in).

A stand-in is one cell (:func:`resolve_pointer`): the name or slug of a
bestiary beast, or failing that a calling the site builds as a person
(:func:`gm.foe_people.person_foe`).

Which groups a canon has, and every word of their rows, are the canon's. This
module knows the page's file name and its shape and nothing else, and the
default canon's page is a placeholder of the same shape.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from bestiary.generation import catalog_queryset
from common.rolling import Roller, RollRecord
from gm.foe_people import person_foe
from reference.paths import GM_TOOLS_DIR, file_inside
from ruins.tables import DiceTable, parse_tables

#: The page's slug among the canon's Game Master tools.
GROUPS_PAGE_SLUG = "encounter-groups"

#: The strength table's columns after its title, in order.
LED_BY = "Led by"
LEADER_FIGHTS_AS = "Leader fights as"
EACH_OTHER_HEAD = "Each other head rolls on"
STRENGTH_COLUMNS: tuple[str, ...] = (LED_BY, LEADER_FIGHTS_AS, EACH_OTHER_HEAD)
#: A mix table's one column after its title.
FIGHTS_AS = "Fights as"
MIX_COLUMNS: tuple[str, ...] = (FIGHTS_AS,)

#: What each roll is for, as its record says.
STRENGTH_ROLL_PURPOSE = "group strength"
MEMBER_ROLL_PURPOSE = "group member"


@dataclass(frozen=True)
class GroupTables:
    """One group's tables, as the page publishes them.

    Attributes:
        entry_name: The section's heading: the encounter row's name.
        strength: Its one strength table.
        mixes: Its mix tables, by title.
    """

    entry_name: str
    strength: DiceTable
    mixes: Mapping[str, DiceTable]


@dataclass(frozen=True)
class StatBlockPointer:
    """What stands in for a role in a fight. Exactly one of the two is set.

    Attributes:
        written: The cell as the page writes it.
        beast_slug: A catalog beast's slug.
        archetype: One of :data:`battle.generation.ARCHETYPES`.
    """

    written: str
    beast_slug: str | None = None
    archetype: str | None = None


@dataclass(frozen=True)
class GroupMember:
    """One head of a band.

    Attributes:
        role: What the Game Master calls it: a mix row's text, or for the
            leader the strength row's :data:`LED_BY` cell.
        fights_as: What stands in for it.
        is_leader: Whether it is the band's one leader.
    """

    role: str
    fights_as: StatBlockPointer
    is_leader: bool


@dataclass(frozen=True)
class GroupComposition:
    """A band as the dice made it.

    Attributes:
        entry_name: The encounter row it is.
        strength: The strength row's text.
        members: Every head, the leader first.
        rolls: The strength roll, then one for each other head, in order.
    """

    entry_name: str
    strength: str
    members: tuple[GroupMember, ...]
    rolls: tuple[RollRecord, ...]


def catalog_pointers() -> dict[str, str]:
    """Every catalog beast's slug, by its slug and by its name in lower case.

    Read once for a page, so resolving its cells is one query and not one a
    cell.
    """
    named: dict[str, str] = {}
    for name, slug in catalog_queryset().values_list("name", "slug"):
        named[name.lower()] = slug
        named[slug] = slug
    return named


def resolve_pointer(written: str, catalog: Mapping[str, str]) -> StatBlockPointer:
    """What a stand-in cell names.

    A bestiary beast first, by its exact name (whatever its case) or its
    slug; failing that, a calling the site builds as a person.

    Args:
        written: The cell.
        catalog: :func:`catalog_pointers`.

    Raises:
        ValueError: The cell names neither.
    """
    cell = written.strip()
    beast_slug = catalog.get(cell.lower())
    if beast_slug is not None:
        return StatBlockPointer(written=written, beast_slug=beast_slug)
    person = person_foe(cell)
    if person is not None:
        return StatBlockPointer(written=written, archetype=person.archetype)
    raise ValueError(
        f"“{written}” is neither a bestiary beast nor a calling the site can build"
    )


def _cells(table: DiceTable, face: int) -> dict[str, str]:
    """Every column a face of a table reads, by its label."""
    return dict(table.cells_for_face(face))


def _faces(table: DiceTable) -> range:
    return range(1, table.die_sides + 1)


def _check_pointers(
    table: DiceTable, column: str, section: str, catalog: Mapping[str, str]
) -> None:
    """Hold every stand-in cell of one column to something the site can stand.

    Raises:
        ValueError: A cell resolves to nothing, naming the section and table.
    """
    for face in _faces(table):
        try:
            resolve_pointer(_cells(table, face)[column], catalog)
        except ValueError as unresolved:
            raise ValueError(
                f"{section}, table “{table.title}”, face {face}, {column}: {unresolved}"
            ) from unresolved


def _group_tables(
    section: str, tables: list[DiceTable], catalog: Mapping[str, str]
) -> GroupTables:
    """One section's tables, held to the page's shape.

    Raises:
        ValueError: A table is neither a strength table nor a mix table, the
            section has no strength table or more than one, a strength row
            names a mix table the section does not have, or a stand-in cell
            resolves to nothing.
    """
    strengths = [table for table in tables if table.extra_columns == STRENGTH_COLUMNS]
    mixes = {
        table.title: table for table in tables if table.extra_columns == MIX_COLUMNS
    }
    for table in tables:
        if table.extra_columns not in (STRENGTH_COLUMNS, MIX_COLUMNS):
            raise ValueError(
                f"{section}, table “{table.title}”: its columns are neither a "
                f"strength table's ({', '.join(STRENGTH_COLUMNS)}) nor a mix "
                f"table's ({', '.join(MIX_COLUMNS)})"
            )
    if len(strengths) != 1:
        raise ValueError(
            f"{section} has {len(strengths)} strength tables; a group has exactly one"
        )
    (strength,) = strengths
    for face in _faces(strength):
        wanted = _cells(strength, face)[EACH_OTHER_HEAD]
        if wanted not in mixes:
            raise ValueError(
                f"{section}, table “{strength.title}”, face {face}: no mix table "
                f"here is titled “{wanted}”"
            )
    _check_pointers(strength, LEADER_FIGHTS_AS, section, catalog)
    for mix in mixes.values():
        _check_pointers(mix, FIGHTS_AS, section, catalog)
    return GroupTables(entry_name=section, strength=strength, mixes=mixes)


def parse_groups(
    markdown_text: str, catalog: Mapping[str, str]
) -> dict[str, GroupTables]:
    """Every group a page publishes, by its section's heading.

    Args:
        markdown_text: The page.
        catalog: :func:`catalog_pointers`, for the page's beast stand-ins.

    Returns:
        The groups, in page order. Prose, and any section with no dice
        table, is not a group.

    Raises:
        ValueError: A dice table sits under no ``##`` heading, a section is
            not the page's shape (:func:`_group_tables`), or
            :func:`ruins.tables.parse_tables` refuses the page.
    """
    by_section: dict[str, list[DiceTable]] = {}
    for table in parse_tables(markdown_text).values():
        if not table.section:
            raise ValueError(
                f"table “{table.title}” is under no ## heading, so it is no group's"
            )
        by_section.setdefault(table.section, []).append(table)
    return {
        section: _group_tables(section, tables, catalog)
        for section, tables in by_section.items()
    }


def _loaded() -> tuple[dict[str, GroupTables], dict[str, str]]:
    """The loaded canon's groups, and the catalog its stand-ins were read by.

    Read on every call rather than cached, as the other tools pages are, so
    a canon edit shows at the next roll without a restart.
    """
    page = file_inside(GM_TOOLS_DIR, GM_TOOLS_DIR / f"{GROUPS_PAGE_SLUG}.md")
    if not page.is_file():
        return {}, {}
    catalog = catalog_pointers()
    return parse_groups(page.read_text(encoding="utf-8"), catalog), catalog


def load_groups() -> dict[str, GroupTables]:
    """The groups the loaded canon's page publishes, by encounter row name.

    Returns:
        The groups; none when the loaded canon has no such page.

    Raises:
        ValueError: The page is there and is wrong (:func:`parse_groups`). A
            wrong page is a fault in the canon, never "a group the tables
            lack": it is raised, naming the section and the cell, and the
            drift guard that runs under the loaded canon keeps it from being
            merged.
        PathOutsideRoot: The page's file resolves outside the tools folder.
    """
    groups, _catalog = _loaded()
    return groups


def compose_group(
    entry_name: str, count: int, roller: Roller
) -> GroupComposition | None:
    """Roll what a band of ``count`` heads is made of.

    One roll of the group's strength table names the band's strength, its
    leader and the mix table; then one roll of that mix table for each other
    head. Every die is rolled on ``roller`` and nowhere else.

    Args:
        entry_name: The encounter row's name.
        count: How many heads, the leader among them; 1 or more.
        roller: What rolls.

    Returns:
        The band, or ``None`` when the loaded canon has no page or the page
        has no section for the row: the caller records the encounter with
        its count alone, as it does any row with no stat block.

    Raises:
        ValueError: ``count`` is below 1, or the page is wrong
            (:func:`load_groups`).
    """
    if count < 1:
        raise ValueError(f"A band has at least one head, not {count}")
    groups, catalog = _loaded()
    group = groups.get(entry_name)
    if group is None:
        return None
    strength_roll = roller.roll(
        f"1d{group.strength.die_sides}", purpose=STRENGTH_ROLL_PURPOSE
    )
    strength = _cells(group.strength, strength_roll.total)
    members = [
        GroupMember(
            role=strength[LED_BY],
            fights_as=resolve_pointer(strength[LEADER_FIGHTS_AS], catalog),
            is_leader=True,
        )
    ]
    rolls = [strength_roll]
    mix = group.mixes[strength[EACH_OTHER_HEAD]]
    for _head in range(count - 1):
        member_roll = roller.roll(f"1d{mix.die_sides}", purpose=MEMBER_ROLL_PURPOSE)
        rolled = _cells(mix, member_roll.total)
        members.append(
            GroupMember(
                role=rolled[mix.title],
                fights_as=resolve_pointer(rolled[FIGHTS_AS], catalog),
                is_leader=False,
            )
        )
        rolls.append(member_roll)
    return GroupComposition(
        entry_name=entry_name,
        strength=strength[group.strength.title],
        members=tuple(members),
        rolls=tuple(rolls),
    )
