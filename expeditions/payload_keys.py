"""Payload keys written by one module and read by one it cannot import.

Most keys a line's payload is written with are declared once, beside the
code that writes them, and imported by whatever reads them. A key is kept
here instead when the two sides import the other way round: an action's
line (:mod:`expeditions.resolve`) and the setup the combat workbench made
for it (:mod:`expeditions.combat`, which ``resolve`` imports) both list
seats under one key. So is what a figure's table state was before a change
and after it: the seat that holds it (:mod:`expeditions.seating`) imports the
models, and a line's model reads from it whether a stance could be undone.
"""

#: The seats a line, or the setup made for an action, names.
SEATS = "seats"
#: How a line keeps a seat's table state before and after what it did: an
#: action, for each of its two figures; a turn begun, for each seat the turn
#: changed (``expeditions.seating.TURN_TABLE_STATES``); and what a fighter did
#: that took no action (``expeditions.free_options``). An older line, of a
#: Defend or a Dodge taken on a fighter's card, keeps the first alone. Undo
#: reads both.
TABLE_STATE_BEFORE = "table_state_before"
TABLE_STATE_AFTER = "table_state_after"
