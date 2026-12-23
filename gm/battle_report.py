"""Following a hex-board fight from the GM session (issue #345).

Once ``/fight`` has put a battle on the board (:mod:`gm.fight`), the board
is played through the battle app's own endpoints -- advance, act, restart
-- which know nothing about the chat. What the model needs from it is the
log: every roll and outcome, so it narrates the fight that actually
happened rather than one it imagined. This module carries that log across.

It travels the way the canon excerpts (#331) and character sheets (#341)
do: as hidden ``kind: "battle"`` history entries, filed in front of the
player's message on their next turn, stripped to ``role``/``content`` on
the wire, skipped by every reader-facing view, and only ever *added* so
the model-visible prefix stays stable and Ollama's prompt cache holds.
One entry per completed turn of the battle, and -- once the battle is over
-- one closing summary saying who fell and what every pool has left.

Each entry remembers how far along the battle's event log it reached
(``battle_sequence``, plus a mark of the last line filed), so the next turn
files only what is new. A restart clears the battle's log and numbers it
afresh; the mark catches that, and the model is told the earlier entries
are void before the replayed turns follow.

Nothing here writes to a character. The board writes each wound and death
to the character's record itself, the moment the turn that dealt it
commits (``battle.services.fight_reports``, issues #750 and #751), so the
record never waits on the player's next message: a restart or a detach in
between used to leave a character dead on the board alive on their sheet.
The model reads the pools the record holds from the session's character
list, as it reads every other figure; this module only tells it the story.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import groupby

from django.db import transaction
from django.utils.text import capfirst

from battle import profiles, viewmodel
from battle.battle_result import surrender_lines
from battle.magic_bounds import event_past_by_ruling
from battle.models import Battle, BattleEvent
from battle.services import VERDICT_KEYS, WINNING_TEAM_KEY
from battle.wording import listed

from .models import GMSession
from .refusal_words import refusal_words
from .retrieval import (
    BATTLE_KIND,
    FIGHT_VERDICT_KIND,
    ChatMessage,
    is_battle_message,
)

logger = logging.getLogger(__name__)

LOG_PREAMBLE = "Battle log"
SUMMARY_PREAMBLE = "Battle over"
RESTART_TEXT = (
    "Battle — the fight on the board was restarted from turn 0. Every "
    "earlier 'Battle log' entry for it is void; the replayed turns follow."
)

#: The statuses in which a battle has nothing more to file after its summary.
TERMINAL_STATUSES = frozenset({Battle.STATUS_FINISHED, Battle.STATUS_STALEMATE})

# A mark is a content hash, sixteen hex digits like the sheet hash.
MARK_LENGTH = 16


@dataclass(frozen=True)
class FiledPosition:
    """How far a battle's log has been filed into a session.

    Attributes:
        sequence: The battle sequence the last entry filed reached.
        mark: The mark of the log line it reached ("" for none).
        ended: Whether the last entry filed is a closing summary: the run
            of the fight the model last heard about is over. A restart's
            entries follow an ending, so an ending filed before them does
            not count (issue #897).
    """

    sequence: int
    mark: str
    ended: bool


def event_mark(event: BattleEvent) -> str:
    """A hash identifying one log line, to notice when a restart replaced it."""
    return hashlib.sha256(f"{event.turn}:{event.message}".encode()).hexdigest()[
        :MARK_LENGTH
    ]


def battle_entry(
    content: str,
    *,
    battle: Battle,
    sequence: int,
    turn: int,
    mark: str = "",
    ended: bool = False,
) -> ChatMessage:
    """Build one hidden battle entry. ``user`` role, as the other hidden kinds."""
    entry: ChatMessage = {
        "role": "user",
        "content": content,
        "kind": BATTLE_KIND,
        "battle_id": battle.pk,
        "battle_sequence": sequence,
        "battle_turn": turn,
        "battle_mark": mark,
    }
    if ended:
        entry["battle_ended"] = True
    return entry


def filed_position(
    history: Sequence[ChatMessage], battle_id: int
) -> FiledPosition | None:
    """Where the session's entries for ``battle_id`` reach, or ``None`` if none."""
    last: ChatMessage | None = None
    for message in history:
        if is_battle_message(message) and message.get("battle_id") == battle_id:
            last = message
    if last is None:
        return None
    return FiledPosition(
        sequence=int(last.get("battle_sequence", 0)),
        mark=str(last.get("battle_mark", "")),
        ended=bool(last.get("battle_ended")),
    )


def restarted_since(battle: Battle, position: FiledPosition) -> bool:
    """True when the line last filed is no longer in the battle's log.

    A restart deletes the log and numbers the replay from one again, so the
    event at the filed sequence is either gone or a different line.
    """
    if not position.mark:
        return False
    event = battle.events.filter(sequence=position.sequence).first()
    return event is None or event_mark(event) != position.mark


def event_lines(event: BattleEvent) -> list[str]:
    """One event's lines as the model reads them.

    The event's own message, and beneath a decision that withheld casts past
    the caster's Channel (issue #960) each reason, in the engine's words, as
    the battle log prints them (``battle/_event.html``). The casting success
    tier, the Control Roll and the debt roll (tarmar-engine #28) are events
    of their own, narrated by the engine with the labels the canon's rules
    give them; so are a Runaway's drain, collapse, death and anchor roll
    (tarmar-engine #30), and a Counterspell's declaration, opposed roll,
    result, lapse and contest's end (tarmar-engine #31), in the engine's own
    words. True Magic's events (tarmar-engine #77) are events of their own
    too, and their messages are this app's, worded when the turn was stored
    (:func:`battle.true_magic_narration.narrated`,
    ``config/battle-rulings.toml``'s ``[true_magic_log]``): a craft's
    beginning and each share, the spells that end when it begins, the roll
    to keep it through a hit with its target and its band, a working lost by
    each ending, the working's roll when its craft is whole, a hand-back, an
    effect left to the Game Master with its tier and its magnitude, the
    drain and a collapse from it, and a True cast. So the model reads them
    here as the engine wrote them; the battle page tells the rolls, and a
    figure that could not get in close, in fuller sentences
    (``battle.roll_lines``). A cast or counter past a
    bound a Game Master lifted (#37) carries a line beneath it saying so.

    Args:
        event: A battle log event.
    """
    withheld = (event.payload or {}).get("withheld", [])
    lines = [f"- {event.message}", *(f"  - {reason}" for reason in withheld)]
    # A cast or counter past a bound a Game Master lifted (#37), as the
    # battle log prints it beneath the line.
    past = event_past_by_ruling(event.payload)
    if past:
        lines.append(f"  - {capfirst(past)}")
    return lines


def turn_block(battle: Battle, turn: int, events: Sequence[BattleEvent]) -> str:
    """One turn's log lines as the model reads them."""
    lines = "\n".join(line for event in events for line in event_lines(event))
    return f"{LOG_PREAMBLE} — {battle.name}, turn {turn}:\n{lines}"


def _pool_text(pool: dict) -> str:
    return f"{str(pool['label']).capitalize()} {pool['current']}/{pool['maximum']}"


def combatant_line(combatant: dict) -> str:
    """``name: state; pools`` for one figure of the closing summary."""
    state = viewmodel.state_word(
        combatant["alive"], combatant["conscious"], combatant[viewmodel.POSTURE_KEY]
    )
    pools = ", ".join(_pool_text(pool) for pool in combatant["pools"])
    wounds = sum(
        max(0, int(pool["maximum"]) - int(pool["current"]))
        for pool in combatant["pools"]
        if pool["key"] == viewmodel.BODY_POOL
    )
    wounded = f" (wounds: {wounds} body)" if wounds else ""
    return f"{combatant['name']}: {state}; {pools}{wounded}"


def _session_victories() -> dict[str, str]:
    """The verdict for each side of a session fight, by team (issue #785).

    The battle's own line, ``[services] team_victorious``, reads "Foes is
    victorious" for the side a session fight calls Foes; the session names
    each side in words that agree with it, ``[battle_report]`` in
    config/gm-refusals.toml (issue #136). Imported here rather than at the
    top: :mod:`gm.fight` imports this module.
    """
    from .fight import FOE_TEAM, PARTY_TEAM

    words = refusal_words().battle_report
    return {FOE_TEAM: words.foes_victorious, PARTY_TEAM: words.party_victorious}


def _winner_names(battle: Battle, winners: object) -> str:
    """The figures a victory left on the field, in the order the line names them.

    Args:
        battle: The battle.
        winners: The victory event's ``winners``, the figures' row ids.
    """
    ids = (
        [winner for winner in winners if isinstance(winner, int)]
        if isinstance(winners, list)
        else []
    )
    names = dict(battle.combatants.filter(pk__in=ids).values_list("pk", "display_name"))
    return listed([names[winner] for winner in ids if winner in names])


def closing_line(battle: Battle) -> str:
    """The victory or stalemate line the engine wrote, or a plain fallback.

    A session fight's side is named in words that agree with it (issue
    #785): "The foes are victorious — ...", not "Foes is ...", built
    from the victory's own record -- its team and the figures it left
    standing -- not from the line's words, which are configuration (#136).
    Any other team's line is the battle's as written.
    """
    verdict = (
        battle.events.filter(event_type=BattleEvent.INFO)
        .filter(payload__has_any_keys=list(VERDICT_KEYS))
        .order_by(f"-{BattleEvent.SEQUENCE}")
        .first()
    )
    if verdict is None:
        return f"The battle ended ({battle.get_status_display().lower()})"
    payload = verdict.payload or {}
    sentence = _session_victories().get(str(payload.get(WINNING_TEAM_KEY) or ""))
    if sentence is None:
        return verdict.message
    return sentence.format(names=_winner_names(battle, payload.get("winners")))


def summary_block(battle: Battle) -> str:
    """The closing summary: the verdict, every figure by team, and those that
    surrendered, who are off the board."""
    view = profiles.view_of(battle)
    lines = [f"{SUMMARY_PREAMBLE} — {battle.name}: {closing_line(battle)}."]
    for team, group in groupby(
        sorted(view["combatants"], key=lambda item: (item["team"], item["name"])),
        key=lambda item: item["team"],
    ):
        lines.append(f"{team or 'Unaligned'}:")
        lines.extend(f"- {combatant_line(combatant)}" for combatant in group)
    lines.extend(surrender_lines(battle))
    lines.append(
        "Deaths and the Fatigue and Body each character has left are already "
        "on their records; the session's character list carries them from here."
    )
    return "\n".join(lines)


def party_pools(battle: Battle) -> str:
    """Each of the party's figures as a finished fight left them, a line each.

    Standing, kneeling or prone (tarmar-studio #390), unconscious or dead,
    and the pools they have left; then each
    that surrendered, who is off the board (tarmar-studio #411). The Battle
    tab shows this beside the battle's own result, which names the winner
    (tarmar-studio #366); the chat's notice says both.

    Returns:
        The lines; empty while the battle is still being fought, and for one
        with nobody of the party in it.
    """
    if battle.status not in TERMINAL_STATUSES:
        return ""
    from .fight import PARTY_TEAM

    party = sorted(
        (
            item
            for item in profiles.view_of(battle)["combatants"]
            if item["team"] == PARTY_TEAM
        ),
        key=lambda item: item["name"],
    )
    return "\n".join(
        [
            *(f"{combatant_line(combatant)}." for combatant in party),
            *surrender_lines(battle, team=PARTY_TEAM),
        ]
    )


def fight_verdict(battle: Battle, *, after_restart: bool = False) -> str | None:
    """How a finished session fight ended, for the player (issue #785).

    The verdict, then each of the party's figures as the board left them --
    by posture, unconscious or dead, and the pools they have left, which the
    board has already written to their records. ``None`` while the battle is
    still being fought.

    Args:
        battle: The battle, read as it stands.
        after_restart: Whether an earlier ending of this battle was already
            told; the notice then says the fight was played again.
    """
    if battle.status not in TERMINAL_STATUSES:
        return None
    # A notice for an ending after a restart says so (review of #785).
    words = refusal_words().battle_report
    opening = words.after_restart if after_restart else words.fight_over
    verdict = f"{opening}: {closing_line(battle)}."
    return "\n".join(filter(None, (verdict, party_pools(battle))))


def ending_of(battle: Battle) -> int | None:
    """Which ending of ``battle`` this is: the id of its last log line.

    A restart deletes the log, and the replay writes new rows, so each run's
    ending is a row of its own even when it reads the same as the last --
    which a content mark (``battle_mark``) cannot tell apart. ``None`` for a
    battle with no log.
    """
    return (
        battle.events.order_by(f"-{BattleEvent.SEQUENCE}", "-pk")
        .values_list("pk", flat=True)
        .first()
    )


def is_verdict_for(message: ChatMessage, battle_id: int) -> bool:
    """Whether ``message`` is a notice of how ``battle_id`` ended, any run."""
    return (
        message.get("kind") == FIGHT_VERDICT_KIND
        and message.get("battle_id") == battle_id
    )


def notice_key(message: ChatMessage) -> str:
    """One notice among a battle's: ``"<battle id>:<ending>"``, as the page marks it."""
    return f"{message.get('battle_id')}:{message.get('battle_ending')}"


def filed_verdict(session: GMSession) -> ChatMessage | None:
    """The chat's notice of how the session's fight last ended, if filed.

    Read only: nothing here writes (issue #785, review). ``None`` when the
    session has no fight, its fight goes on, or no notice was filed for this
    ending -- a fight that ended before notices were filed has none, and none
    is backfilled.
    """
    battle = session.battle
    if battle is None or battle.status not in TERMINAL_STATUSES:
        return None
    ending = ending_of(battle)
    for message in session.history:
        if (
            is_verdict_for(message, battle.pk)
            and message.get("battle_ending") == ending
        ):
            return message
    return None


def file_fight_verdict(session: GMSession) -> ChatMessage | None:
    """Put the notice of how the session's fight ended into its chat (#785).

    Called when the turn that ends the fight has committed
    (:func:`file_verdicts_for_ended_battle`), so the notice lands where the
    fight ended in the conversation, the moment the board says so. One notice
    per ending (review of #785): a fight the Game Master restarts and plays
    to an end again gets a second, saying so, and the first stays where it
    was. Under a lock on the session, so a turn saving at the same moment
    keeps both. It stays in the chat like any message.

    Returns:
        The notice for this ending, whether filed now or before; ``None``
        when the session has no battle or its battle is still being fought.
    """
    battle = session.battle
    if battle is None or battle.status not in TERMINAL_STATUSES:
        return None
    ending = ending_of(battle)
    with transaction.atomic():
        locked = GMSession.objects.select_for_update().get(pk=session.pk)
        history = locked.history
        earlier = [m for m in history if is_verdict_for(m, battle.pk)]
        for message in earlier:
            if message.get("battle_ending") == ending:
                return message
        text = fight_verdict(battle, after_restart=bool(earlier))
        assert text is not None  # the status was checked above
        notice: ChatMessage = {
            "role": "assistant",
            "kind": FIGHT_VERDICT_KIND,
            "content": text,
            "battle_id": battle.pk,
            "battle_ending": ending,
        }
        locked.history = [*history, notice]
        locked.save(update_fields=["history_json", "updated_at"])
    session.refresh_from_db()
    return notice


def file_verdicts_for_ended_battle(sender: object, battle: Battle, **kwargs) -> None:
    """File the notice into every session whose fight ``battle`` is (#785).

    The receiver of :data:`battle.signals.battle_ended`, sent by the advance
    path once the ending turn has committed. A battle nobody's session holds
    -- one set up on the battle page -- files nothing.

    A failure here is logged with its traceback and goes no further (review
    of #785): the turn has committed and its fight is over on the board and
    on the records, and an advance answering 500 for a notice would tell the
    player the turn failed when it did not. The session then has no notice
    for this ending; the Battle pane still shows how it ended, from the
    battle.
    """
    for session in GMSession.objects.filter(battle=battle):
        try:
            file_fight_verdict(session)
        except Exception:
            logger.exception(
                "Could not file the notice of how battle %s ended into GM "
                "session %s; the turn stands",
                battle.pk,
                session.pk,
            )


def pending_battle_entries(
    history: Sequence[ChatMessage], session: GMSession
) -> list[ChatMessage]:
    """Everything the session's battle has done that the model has not seen.

    One entry per completed turn since the last filed line (after a restart
    notice, when the log was replaced), then the closing summary once the
    battle is over -- filed once for each run of the fight. Empty when there
    is no battle, nothing new, or the summary is already filed and the fight
    has not been restarted since; a Game Master's restart of a finished
    fight files its notice, the replay's turns and the replay's own ending
    (issue #897). The characters' records were written by the board as each
    turn committed.
    """
    battle = session.battle
    if battle is None:
        return []
    position = filed_position(history, battle.pk)
    if (
        position is not None
        and position.ended
        and not restarted_since(battle, position)
    ):
        return []
    entries: list[ChatMessage] = []
    since = 0
    if position is not None:
        if restarted_since(battle, position):
            entries.append(
                battle_entry(RESTART_TEXT, battle=battle, sequence=0, turn=0)
            )
        else:
            since = position.sequence
    events = list(
        battle.events.filter(sequence__gt=since).order_by(BattleEvent.SEQUENCE)
    )
    last_event: BattleEvent | None = None
    for turn, turn_events in groupby(events, key=lambda event: event.turn):
        lines: list[BattleEvent] = list(turn_events)
        closing: BattleEvent = lines[-1]
        last_event = closing
        entries.append(
            battle_entry(
                turn_block(battle, turn, lines),
                battle=battle,
                sequence=closing.sequence,
                turn=turn,
                mark=event_mark(closing),
            )
        )
    if battle.status in TERMINAL_STATUSES:
        if last_event is not None:
            closing_sequence, closing_mark = last_event.sequence, event_mark(last_event)
        else:
            closing_sequence = since
            closing_mark = position.mark if position is not None else ""
        entries.append(
            battle_entry(
                summary_block(battle),
                battle=battle,
                sequence=closing_sequence,
                turn=battle.turn_number,
                mark=closing_mark,
                ended=True,
            )
        )
    return entries
