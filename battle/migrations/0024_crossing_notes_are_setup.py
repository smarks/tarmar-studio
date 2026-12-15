"""File a classic battle's crossing notes as its setup, not turn 1 (#351).

A classic battle's notes on what crossing into its rules cost ("Re-armed from
the classic weapon table: ...") were filed under turn 1. While the first turn
waited on a player, the log showed a "Turn 1" group holding only those notes
above the "Turn 1 so far" section (#330), as though turn 1 had been played.
They are the battle's setup, and are now filed under turn 0, the turn every
line filed before the first turn carries (``BattleEvent.SETUP_TURN``); this
moves the notes already filed.

A Game Master session that filed a battle's log keeps the mark of the last
line it filed, a hash of that line's turn and words
(``gm.battle_report.event_mark``), to notice a restart that replaced it. A
session whose last filed line is a crossing note would read the moved note
as replaced and tell the model the fight was restarted, so each such mark is
moved with its note, and the entry's turn with it. Each session is read,
changed and saved under its row lock: production deploys blue/green against
one database, so the release still serving may append to a session's
history meanwhile, and an unlocked rewrite would drop what it appended.

The values below are this migration's own, as they stood on its day.
"""

import hashlib
import json

from django.db import migrations

#: The payload key that marks a crossing note (``battle.services``).
CROSSING_KEY = "crossing"
#: The turn the notes were filed under, and the one they move to.
OPENING_TURN = 1
SETUP_TURN = 0
#: A session history entry's keys for a filed battle line (``gm.battle_report``).
KIND_KEY = "kind"
BATTLE_KIND = "battle"
BATTLE_ID_KEY = "battle_id"
SEQUENCE_KEY = "battle_sequence"
MARK_KEY = "battle_mark"
TURN_KEY = "battle_turn"
#: A mark's length in hex digits (``gm.battle_report.MARK_LENGTH``).
MARK_LENGTH = 16


def line_mark(turn: int, message: str) -> str:
    """``gm.battle_report.event_mark`` of a line with this turn and message."""
    return hashlib.sha256(f"{turn}:{message}".encode()).hexdigest()[:MARK_LENGTH]


def move_crossing_notes(apps, from_turn: int, to_turn: int) -> None:
    """Move every crossing note from ``from_turn`` to ``to_turn``, and every
    session mark that names one of them."""
    battle_event = apps.get_model("battle", "BattleEvent")
    gm_session = apps.get_model("gm", "GMSession")
    notes = battle_event.objects.filter(
        **{f"payload__{CROSSING_KEY}": True}, turn=from_turn
    )
    moved_marks = {
        (battle_id, sequence): (
            line_mark(from_turn, message),
            line_mark(to_turn, message),
        )
        for battle_id, sequence, message in notes.values_list(
            "battle_id", "sequence", "message"
        )
    }
    notes.update(turn=to_turn)
    if not moved_marks:
        return
    session_ids = list(
        gm_session.objects.filter(history_json__contains=MARK_KEY).values_list(
            "pk", flat=True
        )
    )
    for session_id in session_ids:
        # Read under the row lock, held to the migration's commit, so nothing
        # appended to the history meanwhile is written over.
        session = gm_session.objects.select_for_update().get(pk=session_id)
        history = json.loads(session.history_json)
        changed = False
        for entry in history:
            if not isinstance(entry, dict) or entry.get(KIND_KEY) != BATTLE_KIND:
                continue
            key = (entry.get(BATTLE_ID_KEY), entry.get(SEQUENCE_KEY))
            marks = moved_marks.get(key)
            if marks is not None and entry.get(MARK_KEY) == marks[0]:
                entry[MARK_KEY] = marks[1]
                if entry.get(TURN_KEY) == from_turn:
                    entry[TURN_KEY] = to_turn
                changed = True
        if changed:
            session.history_json = json.dumps(history)
            session.save(update_fields=["history_json"])


def forwards(apps, schema_editor) -> None:
    move_crossing_notes(apps, OPENING_TURN, SETUP_TURN)


def backwards(apps, schema_editor) -> None:
    move_crossing_notes(apps, SETUP_TURN, OPENING_TURN)


class Migration(migrations.Migration):
    dependencies = [
        ("battle", "0023_one_player_per_combatant"),
        ("gm", "0025_mode_choices_from_role_names"),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
