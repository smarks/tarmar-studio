"""Payload keys written by one module and read by one it cannot import.

Most keys a line's payload is written with are declared once, beside the
code that writes them, and imported by whatever reads them. A key is kept
here instead when the two sides import the other way round: an action's
line (:mod:`expeditions.resolve`) and the setup the combat workbench holds
for it (:mod:`expeditions.combat`, which ``resolve`` imports) both list
seats under one key.
"""

#: The seats a line, or the setup held for an action, names.
SEATS = "seats"
