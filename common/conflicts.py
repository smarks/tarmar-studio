"""Writing a row another writer may be writing at the same moment."""

from collections.abc import Callable

from django.db import IntegrityError, transaction

#: How many times a write is tried before it gives up. A writer loses a value
#: (a slug, a sequence number) only to another writer that took it, so each
#: further try is against a table one row fuller.
CONFLICT_ATTEMPTS = 5


def insert_with_free_value[Value, Result](
    pick: Callable[[], Value],
    insert: Callable[[Value], Result],
) -> Result:
    """Pick a value no row holds and insert a row with it, until an insert is
    not refused.

    ``pick`` only reads, so another writer can take the value it chose before
    ``insert`` writes it, and a unique constraint then refuses the insert. The
    insert runs in a savepoint, so a refusal does not poison the caller's
    transaction (on Postgres a failed statement aborts the whole transaction
    otherwise), and the pair runs again, ``pick`` reading what the table holds
    now. Any ``IntegrityError`` from ``insert`` is retried, not only a
    unique-constraint one: a refusal for another reason fails again the same
    way, and is raised after the last try.

    Args:
        pick: Reads the table and returns a value that is free as it stands.
        insert: Writes the row that holds the value and returns it.

    Returns:
        What ``insert`` returned on the try that was not refused.

    Raises:
        IntegrityError: Every try was refused; the last one's.
    """
    refused: IntegrityError | None = None
    for _try in range(CONFLICT_ATTEMPTS):
        value = pick()
        try:
            with transaction.atomic():
                return insert(value)
        except IntegrityError as taken:
            refused = taken
    assert refused is not None, "CONFLICT_ATTEMPTS must be at least 1"
    raise refused
