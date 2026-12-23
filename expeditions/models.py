"""Expeditions: a Game Master's running state for one outing (issue #427).

An :class:`Expedition` is what the adventure dashboard shows: one party's
outing, run at a real table. It is not the party and holds no roster of its
own. The roster is the party's :class:`parties.models.PartyMembership` rows,
so a member added or removed on the dashboard is a real party change and the
party page and the dashboard cannot disagree.

Beside the party it holds what belongs to the outing alone: a count of the
days in the wilderness and the Game Master's notes.

What the dashboard does is written to the expedition's log, one
:class:`ExpeditionEvent` a line, in the words the server chose when it
happened. The notes are the one thing saved without a line.
"""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse

#: What an event is, by the key of its line in ``config/expeditions.toml``'s
#: ``[log]`` table, so a kind and its sentence are named once.
KIND_STARTED = "started"
KIND_ENDED = "ended"
KIND_MEMBER_ADDED = "member_added"
KIND_MEMBER_REMOVED = "member_removed"
KIND_PARTY_CHOSEN = "party_chosen"
KIND_POOLS = "pools"
KIND_SURVIVAL_SAVE = "survival_save"
KIND_DEATH = "death"
KIND_REVIVE = "revive"
KIND_DAYS = "days"
KIND_RENAMED = "renamed"
KIND_REOPENED = "reopened"

EVENT_KINDS: tuple[str, ...] = (
    KIND_STARTED,
    KIND_ENDED,
    KIND_MEMBER_ADDED,
    KIND_MEMBER_REMOVED,
    KIND_PARTY_CHOSEN,
    KIND_POOLS,
    KIND_SURVIVAL_SAVE,
    KIND_DEATH,
    KIND_REVIVE,
    KIND_DAYS,
    KIND_RENAMED,
    KIND_REOPENED,
)

#: The kinds a later undo may hand back: a pool set, whose payload holds the
#: damage columns before and after, and a change to the day count, whose
#: payload holds the count before and after. A survival save, a death and a
#: revive are never among them: a roll stands, and only an explicit revive
#: reverses a death (Spencer's ruling on #854). The rest have a way back of
#: their own: a member added is removed and one removed is added again, an
#: expedition ended is reopened, one started is deleted, and a name is put
#: back by typing the old one. A party chosen has none and needs none: one is
#: chosen only for an expedition whose own party no longer exists, and from
#: then on the party is changed as any party is, a member at a time.
UNDOABLE_KINDS = frozenset({KIND_POOLS, KIND_DAYS})

#: The most days the count holds. No rule reads the count (it is the Game
#: Master's own tally), so this is only what keeps a mistyped figure off the
#: page: about twenty-seven years out of doors.
MAX_DAYS_IN_WILDERNESS = 9999
#: How much the notes hold.
NOTES_MAX_LENGTH = 20000

EVENT_SEQUENCE = "sequence"


class Expedition(models.Model):
    """One outing of one party, as the Game Master's dashboard holds it."""

    name = models.CharField(max_length=100)
    # Nullable, and SET_NULL: a party hard-deleted with its owner's account
    # must not take the expedition's log with it. The dashboard then asks for
    # another party.
    party = models.ForeignKey(
        "parties.Party",
        on_delete=models.SET_NULL,
        related_name="expeditions",
        null=True,
        blank=True,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="expeditions_started",
        null=True,
        blank=True,
    )
    # A plain count the Game Master keeps: no rule reads it. Held between 0
    # and MAX_DAYS_IN_WILDERNESS by expeditions.services, and by the
    # constraint below whoever writes it.
    #
    # db_default on both: during a deploy the release still serving writes
    # rows without knowing these columns, and the database must fill them
    # (as battle.models.Battle's later columns do).
    days_in_wilderness = models.PositiveIntegerField(default=0, db_default=0)
    # The Game Master's own notes, free text.
    notes = models.TextField(
        blank=True, default="", db_default="", max_length=NOTES_MAX_LENGTH
    )
    # Null while the expedition is under way.
    ended_at = models.DateTimeField(null=True, blank=True)
    # The site's soft delete, as for parties, characters and battles.
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            # The field's own check holds the count at 0 or more; this holds
            # the other end, so no writer leaves a count the page cannot show.
            models.CheckConstraint(
                condition=models.Q(days_in_wilderness__lte=MAX_DAYS_IN_WILDERNESS),
                name="expedition_days_within_the_most_counted",
            )
        ]

    def __str__(self) -> str:
        return self.name

    def get_absolute_url(self) -> str:
        """The expedition's dashboard."""
        return reverse("expeditions:dashboard", kwargs={"pk": self.pk})

    @property
    def is_under_way(self) -> bool:
        """Whether the expedition has not been ended."""
        return self.ended_at is None


class ExpeditionEvent(models.Model):
    """One line of an expedition's log.

    ``sequence`` is unique within the expedition and only ever grows, as
    ``BattleEvent.sequence`` does, so the log has one order whatever the
    clock says. ``message`` is the line as the server wrote it; ``payload``
    holds what changed, field by field, for the undo a later slice adds.
    """

    SEQUENCE = EVENT_SEQUENCE

    expedition = models.ForeignKey(
        Expedition, on_delete=models.CASCADE, related_name="events"
    )
    sequence = models.PositiveIntegerField()
    # One of EVENT_KINDS, held to it where a line is written
    # (expeditions.events.record_event) and by clean(). No ``choices``: each
    # later slice adds kinds, and a choice list would cost a migration apiece.
    kind = models.CharField(max_length=40)
    message = models.TextField()
    # The engine's own event lines for an action; empty until combat.
    lines = models.JSONField(default=list, blank=True)
    payload = models.JSONField(default=dict, blank=True)
    undoable = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="expedition_events",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    undone_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["expedition_id", EVENT_SEQUENCE]
        constraints = [
            models.UniqueConstraint(
                fields=["expedition", EVENT_SEQUENCE],
                name="unique_event_sequence_per_expedition",
            )
        ]

    def __str__(self) -> str:
        return f"[{self.expedition_id}:{self.sequence}] {self.kind}: {self.message}"

    def clean(self) -> None:
        """Refuse a kind the log has no sentence for."""
        if self.kind not in EVENT_KINDS:
            raise ValidationError({"kind": f"Unknown event kind: {self.kind}"})
