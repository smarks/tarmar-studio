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
#: The survival saves waiting to be accepted, over the rest of the page
#: (issue #561); empty while nobody owes one.
PANEL_SAVES = "saves"
#: The facts in the bar across the top of the page (issue #526): the day
#: count, the terrain and the turn of a fight that is on.
PANEL_TOP_BAR = "top-bar"

#: That the expedition's party is gone or disbanded, with the way to another
#: (issue #592); empty while it has one. Only an undo draws it again: choosing
#: a party, or restoring one, loads the page.
PANEL_PARTY_GONE = "party-gone"

#: The panels whose records the top bar repeats: the day count and the
#: terrain are the days panel's, the turn is the combat panel's.
TOP_BAR_REPEATS = frozenset({PANEL_DAYS, PANEL_COMBAT})
#: The panels whose records decide who owes a survival save: the wounds of
#: the party and of the monsters, the day, and the turn.
SAVES_FOLLOW = frozenset({PANEL_PARTY, PANEL_MONSTERS, PANEL_DAYS, PANEL_COMBAT})
#: The panels no change names, each with those it is drawn again beside.
_DRAWN_BESIDE = (
    (PANEL_SAVES, SAVES_FOLLOW),
    (PANEL_TOP_BAR, TOP_BAR_REPEATS),
)


def drawn(*names: str) -> tuple[str, ...]:
    """The panels a kind of change draws again: those named, and after them
    the survival saves and the top bar, each when one of those named holds a
    record it is read from.

    A page learns that the day, the terrain or the turn has moved on from any
    answer that draws the days panel or the combat panel: the change's own,
    or a refusal of a press from a page gone stale. So the bar goes with
    every one of them, by this one rule, and never says what the panel under
    it no longer does. The survival saves go the same way: a wound, healing,
    a day, a turn, a member added or an undo can make one due or settle one,
    and each of those draws one of :data:`SAVES_FOLLOW`.

    The rule is applied where the panels are drawn (``expeditions.views``'s
    ``_rendered``, the one place that is), so no answer can leave either
    out, whatever names it was handed. Each ``*_PANELS`` set is built here as
    well, so the set says what the answer carries: tests compare the two, and
    ``expeditions/tests/test_top_bar.py`` holds every set to the rule. Naming
    either twice changes nothing.

    Args:
        *names: The panels the change touched.

    Returns:
        The panels to draw, in the order named, then the saves and the top
        bar.
    """
    beside = (
        panel
        for panel, holders in _DRAWN_BESIDE
        if panel not in names and not holders.isdisjoint(names)
    )
    return (*names, *beside)


#: What a change to the combat table's arrangement draws again, and what
#: one that wrote a line does.
ARRANGED_PANELS = drawn(PANEL_COMBAT)
HAPPENED_PANELS = drawn(PANEL_COMBAT, PANEL_LOG)

#: What an action resolved draws again: whoever it struck has a card in the
#: party panel or the monsters panel, and both sides have one on the table.
ACTION_PANELS = drawn(PANEL_PARTY, PANEL_MONSTERS, PANEL_COMBAT, PANEL_LOG)

#: What a turn begun draws again: the same. A page a turn behind may be as far
#: behind on the wounds that made a fighter owe a survival save, so the cards
#: that show them are drawn with the saves.
TURN_PANELS = ACTION_PANELS

#: An undo may put back anything the dashboard changed: every panel a change
#: draws, and the notice of a party gone, which a party chosen had put away.
UNDO_PANELS = drawn(
    PANEL_PARTY_GONE,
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
