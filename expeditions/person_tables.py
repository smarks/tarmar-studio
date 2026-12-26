"""The canon's tables for a person met, rolled for a person on the dashboard
(issue #427).

A person the dashboard stands has numbers of their own: a generated
character. Who they are is the loaded canon's to say: its page of tables for
a person the characters have just met (:data:`ruins.table_rolls
.NPC_TABLES_SLUG`), the page the GM Tools table roller rolls. Here each of
its tables is rolled once for one person, with the site's roller, and the
rows the dice came to are kept on that person's figure and printed on their
card. Nothing is made up, and nothing of the page is written in code: its
title and every table's name are read from the page as loaded.

A canon without the page, or with a page that holds no table, offers no
roll.
"""

from __future__ import annotations

from typing import Any

from common.rolling import roll_payload
from reference.paths import PathOutsideRoot
from ruins.table_rolls import (
    NPC_TABLES_SLUG,
    TablePage,
    TablePageNotInCanon,
    TablePageRoll,
    load_table_page,
    roll_table_page,
)

from .dice import dice_in_words
from .encounters import PAYLOAD_FIGURE, PAYLOAD_ROLLS, standing_figure
from .events import record_event
from .models import KIND_PERSON_TABLES_ROLLED, ExpeditionEvent
from .services import PAYLOAD_AFTER, PAYLOAD_BEFORE, ExpeditionRefusal, locked
from .wording import words

#: What a figure keeps of a roll (``ExpeditionFigure.person_tables``).
PAGE_TITLE = "title"
ROLLS = "rolls"
#: And of each table on the page.
TABLE = "table"
DIE = "die"
FACE = "face"
CELLS = "cells"


def person_tables_page() -> TablePage | None:
    """The loaded canon's page of tables for a person met, if it has one
    with a table to roll.

    A page that is a link out of the canon's GM-tools folder is not
    followed, as the table roller does not follow one.
    """
    try:
        page = load_table_page(NPC_TABLES_SLUG)
    except (TablePageNotInCanon, PathOutsideRoot):
        return None
    return page if page.tables else None


def page_title() -> str:
    """What the loaded canon calls the page, or ``""`` when there is no roll
    to offer."""
    page = person_tables_page()
    return page.title if page is not None else ""


def rolled_page(rolled: TablePageRoll) -> dict[str, Any]:
    """A roll of the page as a figure keeps it.

    Returns:
        The page's title and, for each table in page order, its name, the
        die, the face that came up and every column that face reads, each as
        the column's label and the row's text.
    """
    return {
        PAGE_TITLE: rolled.page.title,
        ROLLS: [
            {
                TABLE: one.table.title,
                DIE: one.table.die,
                FACE: one.roll.face,
                CELLS: [[label, text] for label, text in one.cells],
            }
            for one in rolled.rolls
        ],
    }


def _roll_lines(rolled: TablePageRoll) -> list[str]:
    """What the log says under the roll: each table's die and row, then each
    further column that roll reads."""
    said = words().log
    lines: list[str] = []
    for one in rolled.rolls:
        (_title, first), *further = one.cells
        lines.append(
            said.table_roll.format(
                table=one.table.title,
                dice=dice_in_words(one.roll.record.specification),
                roll=one.roll.face,
                entry=first,
            )
        )
        lines += [
            said.table_also.format(column=label, entry=text) for label, text in further
        ]
    return lines


def roll_person_tables(
    expedition_id: int, actor: Any, figure_id: int
) -> ExpeditionEvent:
    """Roll the canon's tables for a person met, once each, for one person.

    A second roll replaces the first; the event keeps both, and every die.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        figure_id: The person's figure.

    Returns:
        The log line; under it, each table's roll.

    Raises:
        ExpeditionFigure.DoesNotExist: No such figure stands here.
        ExpeditionRefusal: The figure is a monster, or the loaded canon has
            no such tables.
    """
    with locked(expedition_id, actor) as expedition:
        figure = standing_figure(expedition, figure_id)
        if figure.is_monster:
            raise ExpeditionRefusal(
                words().refusals.tables_monster.format(name=figure.display_name)
            )
        page = person_tables_page()
        if page is None:
            raise ExpeditionRefusal(words().refusals.no_person_tables)
        rolled = roll_table_page(page)
        before = figure.person_tables
        after = rolled_page(rolled)
        figure.person_tables = after
        figure.save(update_fields=["person_tables"])
        return record_event(
            expedition,
            KIND_PERSON_TABLES_ROLLED,
            actor=actor,
            payload={
                PAYLOAD_FIGURE: figure.pk,
                PAYLOAD_BEFORE: before,
                PAYLOAD_AFTER: after,
                PAYLOAD_ROLLS: roll_payload(one.roll.record for one in rolled.rolls),
            },
            lines=_roll_lines(rolled),
            name=figure.display_name,
            page=page.title,
        )
