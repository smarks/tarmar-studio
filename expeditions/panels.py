"""The dashboard's panels, by name (issue #427).

Each panel is drawn into the element its name marks on the page
(``data-expedition-panel``), and an answer to a change carries the panels
the change touched, drawn again. The names live here, apart from the views,
because a service names panels too: a press refused as coming from a page
the record has left behind says which panels to draw again, so that the
page shows what is so (:class:`expeditions.services.MovedOn`).
"""

from __future__ import annotations

PANEL_PARTY = "party"
PANEL_LOG = "log"
PANEL_DAYS = "days"
PANEL_ENCOUNTERS = "encounters"
PANEL_MONSTERS = "monsters"
PANEL_COMBAT = "combat"
#: The facts in the bar across the top of the page (issue #526): the day
#: count, the terrain and the turn of a fight that is on.
PANEL_TOP_BAR = "top-bar"

#: The panels whose records the top bar repeats: the day count and the
#: terrain are the days panel's, the turn is the combat panel's.
TOP_BAR_REPEATS = frozenset({PANEL_DAYS, PANEL_COMBAT})


def drawn(*names: str) -> tuple[str, ...]:
    """The panels a kind of change draws again: those named, and the top bar
    after them when one of them is a panel the bar repeats.

    A page learns that the day, the terrain or the turn has moved on from any
    answer that draws the days panel or the combat panel: the change's own,
    or a refusal of a press from a page gone stale. So the bar goes with
    every one of them, by this one rule, and never says what the panel under
    it no longer does.

    The rule is applied where the panels are drawn (``expeditions.views``'s
    ``_rendered``, the one place that is), so no answer can leave the bar
    out, whatever names it was handed. Each ``*_PANELS`` set is built here as
    well, so the set says what the answer carries: tests compare the two, and
    ``expeditions/tests/test_top_bar.py`` holds every set to the rule. Naming
    the bar twice changes nothing.

    Args:
        *names: The panels the change touched.

    Returns:
        The panels to draw, in the order named, the top bar last.
    """
    if PANEL_TOP_BAR in names or TOP_BAR_REPEATS.isdisjoint(names):
        return names
    return (*names, PANEL_TOP_BAR)


#: What a change to the combat table's arrangement draws again, and what
#: one that wrote a line does.
ARRANGED_PANELS = drawn(PANEL_COMBAT)
HAPPENED_PANELS = drawn(PANEL_COMBAT, PANEL_LOG)

#: What an action resolved draws again: whoever it struck has a card in the
#: party panel or the monsters panel, and both sides have one on the table.
ACTION_PANELS = drawn(PANEL_PARTY, PANEL_MONSTERS, PANEL_COMBAT, PANEL_LOG)

#: What a turn begun draws again: the same four. The party's and the
#: monsters' cards are not changed by a turn, but each survival save's button
#: on them says the turn its page shows, and a button left saying the turn
#: before would have its next press refused as coming from a stale page.
TURN_PANELS = ACTION_PANELS

#: An undo may put back anything the dashboard changed: every panel a change
#: draws.
UNDO_PANELS = drawn(
    PANEL_PARTY,
    PANEL_ENCOUNTERS,
    PANEL_MONSTERS,
    PANEL_DAYS,
    PANEL_COMBAT,
    PANEL_LOG,
)

#: What a change on the days panel asked from a stale page draws again, and
#: what one that changed nothing does.
DAYS_PANELS = drawn(PANEL_DAYS)
