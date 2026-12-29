"""Payload keys written by one module and read by one it cannot import.

Most keys a line's payload is written with are declared once, beside the
code that writes them, and imported by whatever reads them. A key is kept
here instead when the two sides import the other way round: an action's
line (:mod:`expeditions.resolve`) and the setup the combat workbench made
for it (:mod:`expeditions.combat`, which ``resolve`` imports) both list
seats under one key. So is what a figure's table state was before a change
and after it: the seat that holds it (:mod:`expeditions.seating`) imports the
models, and a line's model reads from it whether a stance could be undone.
What a change took off the dashboard (:mod:`expeditions.kept`) is here for
that second reason too, and so are the other keys by which a line's model tells
one Undo can take back from one written before Undo knew its kind.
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
#: What a line keeps of whatever it took off the dashboard, for Undo to put
#: back (:mod:`expeditions.kept`).
KEPT = "kept"
#: On an undo's own line: the number of the line it took back.
PAYLOAD_UNDONE = "undone_sequence"
#: On a member added: the key of their place in the party
#: (``parties.models.PartyMembership``), so that Undo takes off that place and
#: not a later one of the same character's.
PLACE = "membership_id"
#: On a party chosen: which party.
PARTY = "party_id"
#: On a name changed. Such a line has always held the names before and after,
#: so nothing else in it says whether it was written since Undo has taken names
#: back (#592).
UNDO_KNOWS_IT = "undo_knows_it"
