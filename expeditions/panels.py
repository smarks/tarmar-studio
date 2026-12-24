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

#: What a change to the combat table's arrangement draws again, and what
#: one that wrote a line does.
ARRANGED_PANELS = (PANEL_COMBAT,)
HAPPENED_PANELS = (PANEL_COMBAT, PANEL_LOG)

#: What an action resolved draws again: whoever it struck has a card in the
#: party panel or the monsters panel, and both sides have one on the table.
ACTION_PANELS = (PANEL_PARTY, PANEL_MONSTERS, PANEL_COMBAT, PANEL_LOG)

#: What a turn begun draws again: the same four. The party's and the
#: monsters' cards are not changed by a turn, but each survival save's button
#: on them says the turn its page shows, and a button left saying the turn
#: before would have its next press refused as coming from a stale page.
TURN_PANELS = ACTION_PANELS

#: An undo may put back anything the dashboard changed: every panel a change
#: draws.
UNDO_PANELS = (
    PANEL_PARTY,
    PANEL_ENCOUNTERS,
    PANEL_MONSTERS,
    PANEL_DAYS,
    PANEL_COMBAT,
    PANEL_LOG,
)

#: What a change on the days panel asked from a stale page draws again.
DAYS_PANELS = (PANEL_DAYS,)
