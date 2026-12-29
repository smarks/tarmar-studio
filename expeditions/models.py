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

from collections.abc import Iterable
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse

from encounters.generation import PLAINS

from .figures import BODY_POOL, FATIGUE_POOL, validate_stats
from .payload_keys import KEPT, PARTY, PLACE, TABLE_STATE_BEFORE, UNDO_KNOWS_IT

#: What an event is, by the key of its line in ``config/expeditions.toml``'s
#: ``[log]`` table (or the table :data:`KIND_SENTENCE_TABLES` names), so a
#: kind and its sentence are named once.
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
KIND_TERRAIN_SET = "terrain_set"
KIND_RENAMED = "renamed"
KIND_REOPENED = "reopened"
KIND_ENCOUNTER_ROLLED = "encounter_rolled"
KIND_BEASTS_ADDED = "beasts_added"
KIND_ENCOUNTER_CLEARED = "encounter_cleared"
KIND_FIGURE_RENAMED = "figure_renamed"
KIND_FIGURE_POOLS = "figure_pools"
KIND_FIGURE_VARIED = "figure_varied"
KIND_FIGURE_REMOVED = "figure_removed"
KIND_PEOPLE_ADDED = "people_added"
KIND_FIGURE_REFINED = "figure_refined"
KIND_PERSON_TABLES_ROLLED = "person_tables_rolled"
KIND_STANCE = "stance"
KIND_TURN = "turn"
KIND_ACTION = "action"
KIND_FIGHT_CLOSED = "fight_closed"
#: The place at the combat table of one who left on another page, with no fight
#: open to close, let go by the next change here.
KIND_LEFT_TABLE = "left_table"
KIND_COMBAT_ENDED = "combat_ended"
KIND_UNDONE = "undone"
#: A character made at random by the party panel's "Create a character" and
#: put in the party (Spencer, 2026-12-23).
KIND_CHARACTER_CREATED = "character_created"
#: A fighter made ready to shoot again by the Game Master's word: the weapon
#: in hand loaded and a spent last shot given back (#427).
KIND_READIED = "readied"
#: Initiative rolled for a turn by the engine's own rule, each fighter's 1d6
#: as the Game Master accepted it (expeditions.initiative).
KIND_INITIATIVE_ROLLED = "initiative_rolled"
#: One fighter's initiative total for a turn set by the Game Master's hand,
#: and everyone ordered again by the engine.
KIND_INITIATIVE_SET = "initiative_set"
#: Dice held for a blow on the combat workbench, set aside unused: said, so
#: that no roll is thrown away unseen. Written only for dice the release before
#: the Action Resolution panel held (expeditions.combat.let_go_of_old_dice).
KIND_DICE_SET_ASIDE = "dice_set_aside"
#: Dice typed in for a blow and let go while something set up to hold them was
#: left as it was. Written no more; older lines are still read.
KIND_DICE_LET_GO = "dice_let_go"
#: The damage of a blow set by the Game Master's hand after it was accepted.
#: Written no more, since the damage is now set before Accept; older lines are
#: still read and undone (expeditions.damage_set).
KIND_DAMAGE_SET = "damage_set"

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
    KIND_TERRAIN_SET,
    KIND_RENAMED,
    KIND_REOPENED,
    KIND_ENCOUNTER_ROLLED,
    KIND_BEASTS_ADDED,
    KIND_ENCOUNTER_CLEARED,
    KIND_FIGURE_RENAMED,
    KIND_FIGURE_POOLS,
    KIND_FIGURE_VARIED,
    KIND_FIGURE_REMOVED,
    KIND_PEOPLE_ADDED,
    KIND_FIGURE_REFINED,
    KIND_PERSON_TABLES_ROLLED,
    KIND_STANCE,
    KIND_TURN,
    KIND_ACTION,
    KIND_FIGHT_CLOSED,
    KIND_LEFT_TABLE,
    KIND_COMBAT_ENDED,
    KIND_UNDONE,
    KIND_CHARACTER_CREATED,
    KIND_READIED,
    KIND_INITIATIVE_ROLLED,
    KIND_INITIATIVE_SET,
    KIND_DICE_SET_ASIDE,
    KIND_DICE_LET_GO,
    KIND_DAMAGE_SET,
)

#: Kinds no longer written, whose old lines are still read and undone, so
#: they need no sentence: each line keeps the words it was written in. A
#: figure varied by hand went when monsters began to arrive varied (#598); a
#: blow's damage set after it, and dice let go, with the dice box (#594).
RETIRED_KINDS = frozenset({KIND_FIGURE_VARIED, KIND_DAMAGE_SET, KIND_DICE_LET_GO})

#: The kinds whose sentence is kept with the rest of its feature's words, in
#: a table of its own under the kind's name, and not in ``[log]``: the
#: wording file's table for each, by kind.
KIND_SENTENCE_TABLES: dict[str, str] = {KIND_CHARACTER_CREATED: "create_character"}

#: The kinds a later undo may hand back, each with a payload that says what
#: to put back: a pool set (a member's or a monster's), a figure varied (on an
#: old line), a stat block refined and a person's table roll hold what was
#: there before and after; a change to the day count holds the count before and after,
#: and the terrain set on the days panel the terrain before and after;
#: figures generated, by an encounter's roll or by hand, beasts or people,
#: name the encounter they stand in; a character made at random for the party
#: names the character. A figure removed, an encounter cleared, a member
#: removed, combat ended, and the place at the table of one who had left, with the
#: fight that closed or without, keep what they
#: took off the dashboard (expeditions.kept); a member
#: added names their place in the party, and a party chosen the party; the
#: expedition renamed, or a figure, holds the name before and after. Undo stops
#: at a line of any of these written before it took its kind back
#: (HELD_FOR_UNDO).
#:
#: The rest report, and are no steps of Undo's (REPORTS).
#:
#: A stance let go and a fighter gone down take no action, and their lines hold
#: what the table knew of the fighter before and after, as one made ready to shoot
#: again does. A Defend, a Dodge or a Stand up is an action's line; one given as
#: the response to a blow is part of the blow, and goes back with it. While a
#: fighter's card had a button for each stance (until issue #597), a Defend or a
#: Dodge taken there had a stance's line, which is undone too; the card's other
#: lines hold nothing to put back, nor do lines written before a stance could be
#: undone: Undo stops at them.
#:
#: An action resolved on the dashboard (a blow, a shot, a weapon picked up)
#: holds, for each of its two figures, what it took from each pool and what
#: the table knew of the figure before and after; a fighter made ready to
#: shoot again holds what the table knew of it before and after. The damage
#: of such an action set by hand holds the same for each figure, from what
#: the blow had left to what the setting leaves.
#:
#: A turn begun holds what its own steps changed of each seat, before and after,
#: and the attacks and workbenches as the turn before left them. Undo asks
#: before it goes back into that turn.
#: Initiative rolled, and initiative set by hand, hold the turn's initiative
#: before and after.
#:
#: A fight closed has written its one line in a character's history. Where a
#: figure or a member removed, an encounter cleared, a survival save or combat
#: ended closed it, or its fighter had left on another page, the undo of that line
#: opens it again, as Reopen does what the expedition's end closed and Revive
#: what a death did, and the history says so.
#:
#: A survival save is taken back by putting what it left on the record back as it
#: was. One that was failed is a death too, and Undo stops at it and at a death
#: marked by hand: nothing brings back the dead but a revive (Spencer's ruling on
#: #854), which takes the death's line back with it (expeditions.deaths).
UNDOABLE_KINDS = frozenset(
    {
        KIND_POOLS,
        KIND_DAYS,
        KIND_TERRAIN_SET,
        KIND_ENCOUNTER_ROLLED,
        KIND_BEASTS_ADDED,
        KIND_FIGURE_POOLS,
        KIND_FIGURE_VARIED,
        KIND_PEOPLE_ADDED,
        KIND_FIGURE_REFINED,
        KIND_PERSON_TABLES_ROLLED,
        KIND_ACTION,
        KIND_SURVIVAL_SAVE,
        KIND_DEATH,
        KIND_CHARACTER_CREATED,
        KIND_READIED,
        KIND_INITIATIVE_ROLLED,
        KIND_INITIATIVE_SET,
        KIND_DAMAGE_SET,
        KIND_STANCE,
        KIND_FIGURE_REMOVED,
        KIND_ENCOUNTER_CLEARED,
        KIND_MEMBER_ADDED,
        KIND_MEMBER_REMOVED,
        KIND_PARTY_CHOSEN,
        KIND_RENAMED,
        KIND_FIGURE_RENAMED,
        KIND_COMBAT_ENDED,
        KIND_FIGHT_CLOSED,
        KIND_LEFT_TABLE,
        KIND_TURN,
    }
)

#: The kinds that can be undone only where their line holds a key of the
#: payload, and which: a stance that took an action, and each kind Undo has
#: taken back since #592, whose older lines lack it.
HELD_FOR_UNDO: dict[str, str] = {
    KIND_STANCE: TABLE_STATE_BEFORE,
    KIND_FIGURE_REMOVED: KEPT,
    KIND_ENCOUNTER_CLEARED: KEPT,
    KIND_MEMBER_ADDED: PLACE,
    KIND_MEMBER_REMOVED: KEPT,
    KIND_PARTY_CHOSEN: PARTY,
    KIND_RENAMED: UNDO_KNOWS_IT,
    KIND_FIGURE_RENAMED: UNDO_KNOWS_IT,
    KIND_COMBAT_ENDED: KEPT,
    KIND_FIGHT_CLOSED: KEPT,
    KIND_LEFT_TABLE: KEPT,
    KIND_TURN: KEPT,
}

#: The kinds that report something and are no steps of Undo's, which goes from
#: the line after one to the line before it. An expedition started is deleted; one
#: ended is reopened, which marks its line undone; that reopening, a revive and an
#: undo's own line each say that something was taken back; and dice set aside or
#: let go are never put back in anybody's hand.
REPORTS = frozenset(
    {
        KIND_STARTED,
        KIND_ENDED,
        KIND_REOPENED,
        KIND_REVIVE,
        KIND_UNDONE,
        KIND_DICE_SET_ASIDE,
        KIND_DICE_LET_GO,
    }
)

#: The most days the count holds. No rule reads the count (it is the Game
#: Master's own tally), so this is only what keeps a mistyped figure off the
#: page: about twenty-seven years out of doors.
MAX_DAYS_IN_WILDERNESS = 9999
#: How much the notes hold.
NOTES_MAX_LENGTH = 20000
#: Room for a terrain's name (encounters.generation.TERRAINS).
TERRAIN_MAX_LENGTH = 20
#: The terrain a new expedition is out in (Spencer, 2026-12-24, #490): with
#: none, no day could be added (``expeditions.days``).
STARTING_TERRAIN = PLAINS
#: Room for a figure's name on the page: a beast's name and its number.
FIGURE_NAME_MAX_LENGTH = 120

#: The arcs of a figure an attacker may come at, by the engine's own names
#: (``tarmar_engine.hexes.arc_of``), front first.
ARC_FRONT = "front"
ARC_SIDE = "side"
ARC_REAR = "rear"
ARCS: tuple[str, ...] = (ARC_FRONT, ARC_SIDE, ARC_REAR)
#: The farthest a shot or a throw may be set: past the missile table's last
#: band nothing changes but the time the engine takes to lay the table out.
MAX_RANGE_HEXES = 30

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
    # The terrain the party is in: set on the days panel only, and the one
    # the days added are checked in and the encounters panel's "Generate
    # for" starts from (generating for another terrain leaves it, #490).
    # One of encounters.generation.TERRAINS; a new expedition starts on
    # STARTING_TERRAIN. Blank only on a row written some other way, and then
    # no day may be added until one is set: a row the release before #490
    # writes during a blue/green deploy, since that release names the column
    # and writes its own default of blank (migration 0014 puts the rows
    # already written on the plains, and a later one runs the fill again),
    # or a row written straight to the table.
    # db_default fills it on an insert that does not name the column.
    terrain = models.CharField(
        max_length=TERRAIN_MAX_LENGTH,
        blank=True,
        default=STARTING_TERRAIN,
        db_default=STARTING_TERRAIN,
    )
    # The combat turn the table is in: 0 until the first "Next turn". Held
    # by expeditions.combat. db_default for the reason above.
    turn = models.PositiveIntegerField(default=0, db_default=0)
    # Unused since the combat workbench (#427) resolves one pair at a time:
    # it held the party members whose dice "Resolve every attack" rolled.
    # Kept, since migrations here are additive and the release still serving
    # during a deploy names it; a later migration may drop it.
    rolled_here = models.JSONField(default=list, blank=True, db_default=[])
    # The initiative rolled for one turn of combat, by the engine's own rule
    # (expeditions.initiative): the turn it was rolled for and each fighter's
    # die and total, in the engine's order. Empty until the first roll and
    # after End combat; for any turn but the one it names it is no roll.
    # db_default for the reason above.
    initiative = models.JSONField(default=dict, blank=True, db_default={})
    # Null while the expedition is under way.
    ended_at = models.DateTimeField(null=True, blank=True)
    # The site's soft delete, as for parties, characters and battles.
    is_deleted = models.BooleanField(default=False, db_index=True)
    # While deleted: each generated character the delete took with it
    # (expeditions.services.retire_generated) and the moment its record says
    # it was deleted, so a restore brings back those still deleted by it and
    # no other. Null otherwise.
    characters_deleted_with_it = models.JSONField(null=True, blank=True)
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
    # What the log shows under the message, each line as the server wrote
    # it: the rolls that led to an encounter, a refined figure's new numbers,
    # and later the engine's own event lines for an action.
    lines = models.JSONField(default=list, blank=True)
    payload = models.JSONField(default=dict, blank=True)
    # Whether the release before #592 may undo the line. Written still for a
    # rollback to it, and read only for an old survival save's line that does not
    # say how it came out (expeditions.deaths): Undo goes by the payload.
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


class Encounter(models.Model):
    """What the party met: a row of the encounter tables, or beasts added by hand.

    The figures that stand in it are :class:`ExpeditionFigure` rows. A rolled
    encounter keeps the chain of rolls that led to it, each line as the
    server wrote it, so the page shows what the dice did however the tables
    read later. An encounter cleared from the dashboard stays as a record.
    """

    expedition = models.ForeignKey(
        Expedition, on_delete=models.CASCADE, related_name="encounters"
    )
    # Blank for beasts added by hand.
    terrain = models.CharField(max_length=TERRAIN_MAX_LENGTH, blank=True, default="")
    # The table row's name, or the beast's for a group added by hand.
    entry_name = models.CharField(max_length=FIGURE_NAME_MAX_LENGTH)
    # How many appeared: the row's dice as rolled, or the number asked for.
    # Null for a row with no dice of its own, which is one.
    count = models.PositiveIntegerField(null=True, blank=True)
    # The table's own aside to the Game Master about the row.
    note = models.TextField(blank=True, default="")
    # The rolls, in order, as lines; empty for a group added by name.
    chain = models.JSONField(default=list, blank=True)
    # Whether figures were stood for it: false for a table row that has
    # neither a bestiary beast nor a section in the canon's group tables,
    # which is recorded with its count and its note alone.
    stood_figures = models.BooleanField(default=False)
    # For a band of people split by the canon's group tables
    # (expeditions.groups): how strong the dice made it, in the table's own
    # words. Blank for anything else. db_default: the release still serving
    # during a deploy writes encounters without knowing the column.
    strength = models.TextField(blank=True, default="", db_default="")
    # The day count when it was met.
    day = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="+",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    # Set when the Game Master clears it from the dashboard.
    cleared_at = models.DateTimeField(null=True, blank=True)
    # Nothing sets or reads this yet. An encounter met and waiting for the Game
    # Master to accept it (#590) will set it. The column comes a release early,
    # since the older release cannot be gone back to past a migration it lacks.
    # db_default: that release writes encounters without knowing the column.
    waiting = models.BooleanField(default=False, db_default=False)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self) -> str:
        return self.entry_name

    @property
    def by_hand(self) -> bool:
        """Whether the Game Master added it, with no table rolled."""
        return not self.terrain


class ExpeditionFigure(models.Model):
    """One figure standing on the dashboard: a monster, or a person.

    **A monster** has a stat block of its own. ``stats`` is a copy of the
    beast's numbers taken when the figure is generated
    (:mod:`expeditions.figures`), with those the bestiary varies drawn again
    for it as it arrives (:mod:`expeditions.encounters`), and the figure is
    read from that copy alone: the ``beast`` link is provenance. So deleting
    a beast from the bestiary cannot disarm a figure, and changing a figure
    changes nothing in the bestiary. The board's ``BattleCombatant`` treats a
    beast the same way. Its wounds are stored here as the loss, for
    the reason ``Character`` stores them that way.

    **A person** is a real generated character (``character``), as the board's
    and the AI-Game Master's people are, and has no stat block here: every
    number of theirs, their wounds among them, is the character's own
    record's, changed only through :mod:`characters.services`. A figure is
    never both.

    What the canon's tables for a person met rolled for them
    (:mod:`expeditions.person_tables`) is kept here, on the figure, and not
    on the character: it is the Game Master's reading of who they are, some
    of it hidden from the players, and a character may one day be handed to
    one.
    """

    expedition = models.ForeignKey(
        Expedition, on_delete=models.CASCADE, related_name="figures"
    )
    encounter = models.ForeignKey(
        Encounter, on_delete=models.CASCADE, related_name="figures"
    )
    # Always the catalog's own beast, never a generated variant.
    beast = models.ForeignKey(
        "bestiary.Beast",
        on_delete=models.SET_NULL,
        related_name="+",
        null=True,
        blank=True,
    )
    # A person: the generated character whose record holds their numbers.
    # SET_NULL: a character hard-deleted with its owner's account leaves the
    # figure as a name on the page, to be removed.
    character = models.ForeignKey(
        "characters.Character",
        on_delete=models.SET_NULL,
        related_name="+",
        null=True,
        blank=True,
    )
    # A monster: what it is, as the catalog named it when it was generated.
    # A person: their own name, as it was generated.
    species = models.CharField(max_length=100)
    display_name = models.CharField(max_length=FIGURE_NAME_MAX_LENGTH)
    # A monster's own stat block; null for a person.
    stats = models.JSONField(null=True, blank=True)
    # A person: the last roll of the canon's tables for a person met
    # (expeditions.person_tables.rolled_page), or null for none yet.
    person_tables = models.JSONField(null=True, blank=True)
    fatigue_damage = models.PositiveIntegerField(default=0)
    body_damage = models.PositiveIntegerField(default=0)
    # A monster that has died: of a survival save failed, or marked so by
    # the Game Master. A person's death is their character's own record
    # (Character.is_alive), never this. db_default for the reason given at
    # Expedition.days_in_wilderness.
    is_dead = models.BooleanField(default=False, db_default=False)
    # A monster's last survival save: the pools it was made against ("" for
    # none) and when, as a character's record keeps its own
    # (Character.last_survival_save_pools). Written through
    # characters.services.keep_survival_save; a save lets it go once the pools
    # are no longer those. expeditions.falls.saves_owed says what it is for.
    last_survival_save_pools = models.TextField(blank=True, default="", db_default="")
    last_survival_save_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(character__isnull=False, beast__isnull=False),
                name="figure_not_both_a_person_and_a_beast",
            )
        ]

    def __str__(self) -> str:
        return self.display_name

    @property
    def is_monster(self) -> bool:
        """Whether it fights from a stat block of its own, not a character's."""
        return self.stats is not None

    def save(
        self, *args: Any, update_fields: Iterable[str] | None = None, **kwargs: Any
    ) -> None:
        """Save the figure, a monster's stat block held to the shape it has,
        and its last survival save let go once its pools are no longer those
        the save was made against, whatever moved them.

        Raises:
            StatsInvalid: A monster's block is not one
                :func:`expeditions.figures.validate_stats` accepts. A writer
                that saves many at once (``bulk_create``) passes this by and
                checks its blocks itself.
        """
        if self.is_monster:
            validate_stats(self.stats)
            if self.last_survival_save_pools != self.pools:
                self.last_survival_save_pools = ""
                self.last_survival_save_at = None
            if update_fields is not None:
                update_fields = {
                    *update_fields,
                    "last_survival_save_pools",
                    "last_survival_save_at",
                }
        super().save(*args, update_fields=update_fields, **kwargs)

    @property
    def fatigue_maximum(self) -> int:
        """A monster's Fatigue unhurt, from its own stat block."""
        assert self.stats is not None, "a person's pools are the character's"
        return self.stats[FATIGUE_POOL]

    @property
    def body_maximum(self) -> int:
        """A monster's Body unhurt, from its own stat block."""
        assert self.stats is not None, "a person's pools are the character's"
        return self.stats[BODY_POOL]

    @property
    def current_fatigue(self) -> int:
        """Its Fatigue now; below 0 for a figure hurt past its pool."""
        return self.fatigue_maximum - self.fatigue_damage

    @property
    def current_body(self) -> int:
        """Its Body now; below 0 for a figure hurt past its pool."""
        return self.body_maximum - self.body_damage

    @property
    def pools(self) -> str:
        """A monster's Fatigue and Body now, as its last survival save keeps
        them."""
        return f"{self.current_fatigue},{self.current_body}"


class Seat(models.Model):
    """One figure's place at the dashboard's combat table.

    Whoever can be paired has a seat: a party member (``member``) or a
    figure standing in an encounter (``figure``, a monster or a person),
    never both and never neither. A seat is made the first time its figure
    is paired or takes a stance, and holds what belongs to the table alone
    and to no record: ``table_state``.

    A party member has no :class:`ExpeditionFigure` row (every row of that
    table stands in an encounter, and the monsters panel, the retire rule
    and the figure endpoints all read it that way), so the seat is what the
    two kinds of fighter have in common.

    A seat outlives nothing it stands for: it goes with its figure, with its
    character, and with the expedition.
    """

    expedition = models.ForeignKey(
        Expedition, on_delete=models.CASCADE, related_name="seats"
    )
    member = models.ForeignKey(
        "characters.Character",
        on_delete=models.CASCADE,
        related_name="+",
        null=True,
        blank=True,
    )
    figure = models.OneToOneField(
        ExpeditionFigure,
        on_delete=models.CASCADE,
        related_name="seat",
        null=True,
        blank=True,
    )
    # What the engine carries for a figure between actions and no record
    # holds, by the engine's own field names: a stance, being down, a weapon
    # a fumble took out of the hand. expeditions.seating says which fields
    # may be kept, and keeps only what differs from the figure seated fresh.
    table_state = models.JSONField(default=dict, blank=True)
    # The weapons lying at this figure's feet, each as the engine holds a
    # weapon: dropped by a fumble, there to be picked up again.
    ground_weapons = models.JSONField(default=list, blank=True, db_default=[])
    # A character's Fatigue and Body when this fight first hurt them, for
    # the one line the fight writes in their history when it closes; null
    # while no fight of this table's has touched them.
    started_pools = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(member__isnull=False, figure__isnull=True)
                | models.Q(member__isnull=True, figure__isnull=False),
                name="seat_is_a_member_s_or_a_figure_s",
            ),
            models.UniqueConstraint(
                fields=["expedition", "member"],
                condition=models.Q(member__isnull=False),
                name="one_seat_for_a_member_on_an_expedition",
            ),
        ]

    def __str__(self) -> str:
        return f"seat {self.pk}"


#: What a pairing's old held dice take with them when they are let go
#: (Pairing.save).
LET_GO_WITH_THE_DICE = (
    "sheet_changed_while_held",
    "stated_against",
    "held_letter",
    "held_response",
    "held_setup",
    "held_faces",
    "held_rolled_again",
)


class Pairing(models.Model):
    """An attacker set against a target: one arrow of the combat panel.

    The facts the Game Master states of it are what the table has that no
    record holds: which arc of the target the attacker is in, how far a shot
    or a throw is, and his own modifier. The numbers the panel shows are
    never stored: they are read from the two figures' records and these
    facts each time (:mod:`expeditions.combat`).
    """

    expedition = models.ForeignKey(
        Expedition, on_delete=models.CASCADE, related_name="pairings"
    )
    attacker = models.ForeignKey(Seat, on_delete=models.CASCADE, related_name="attacks")
    target = models.ForeignKey(
        Seat, on_delete=models.CASCADE, related_name="attacked_by"
    )
    arc = models.CharField(max_length=5, default=ARC_FRONT)
    # Null for a blow in melee; else how many hexes a shot or throw flies.
    range_hexes = models.PositiveSmallIntegerField(null=True, blank=True)
    # The Game Master's own modifier to the attacker's roll.
    modifier = models.SmallIntegerField(default=0)
    # Every field from here to held_rolled_again held dice one at a time, on
    # the pairing, for the release before the Action Resolution panel (#594).
    # Nothing reads them now but expeditions.combat.let_go_of_old_dice, which
    # clears them. They stay for one release because that one still runs beside
    # this one while a deploy goes out. The release after this may drop them,
    # with LET_GO_WITH_THE_DICE, save() below, let_go_of_old_dice and the old
    # routes in expeditions.urls, once no pairing in production has any
    # ``stated``.
    stated = models.JSONField(default=list, blank=True, db_default=[])
    sheet_changed_while_held = models.BooleanField(default=False, db_default=False)
    stated_against = models.CharField(
        max_length=64, blank=True, default="", db_default=""
    )
    held_letter = models.CharField(max_length=8, blank=True, default="", db_default="")
    held_response = models.CharField(
        max_length=16, blank=True, default="", db_default=""
    )
    held_setup = models.JSONField(default=dict, blank=True, db_default={})
    held_faces = models.JSONField(default=list, blank=True, db_default=[])
    held_rolled_again = models.JSONField(default=list, blank=True, db_default=[])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["attacker", "target"], name="one_pairing_for_a_pair"
            ),
            models.CheckConstraint(
                condition=~models.Q(attacker=models.F("target")),
                name="nobody_is_paired_with_themself",
            ),
            models.CheckConstraint(
                condition=models.Q(arc__in=ARCS), name="pairing_arc_is_an_arc"
            ),
        ]

    def __str__(self) -> str:
        return f"pairing {self.pk}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Save the pairing; old held dice, let go, take with them everything
        that was kept beside them.

        It is written whenever no dice are left, whatever this copy of the row
        held: the release before this one marks rows by an update of its own,
        which a copy read before it has not seen.

        Args:
            *args: Passed to :meth:`models.Model.save`.
            **kwargs: Passed to it; a narrowed ``update_fields`` that saves
                ``stated`` saves the rest too.
        """
        if not self.stated:
            self.sheet_changed_while_held = False
            self.stated_against = ""
            self.held_letter = self.held_response = ""
            self.held_setup = {}
            self.held_faces = []
            self.held_rolled_again = []
            update_fields = kwargs.get("update_fields")
            if update_fields is not None and "stated" in update_fields:
                kwargs["update_fields"] = {*update_fields, *LET_GO_WITH_THE_DICE}
        super().save(*args, **kwargs)


class Workbench(models.Model):
    """One Game Master's draft of the next action at an expedition's combat
    table: the combat workbench's choices (tarmar-studio #427).

    What is chosen here is not yet anything at the table: choosing writes no
    log line, and makes no pairing, since a pairing marks two fighters
    engaged and moves other figures' numbers. The choices are kept so that
    they survive a redraw, a reload and a second device
    (:mod:`expeditions.workbench`).

    Attributes:
        first_mover_open: This Game Master has chosen nothing since they
            began the turn. The actor is then whoever moves first as the
            table stands, read each time and never kept in ``actor``
            (:func:`expeditions.workbench.draft_of`, which reads a Game
            Master with no row yet the same way).
        actor: The fighter chosen to act, as the page names them; ``""``
            while none is.
        target: The fighter they act on, ``"nobody"`` for an option aimed
            at nobody, or ``""``.
        letter: The engine's letter for the actor's option chosen, or the code
            of one that takes no action (:mod:`expeditions.free_options`), or
            ``""``.
        response: The target's response chosen: ``"none"``, or a stance by
            the engine's field name; ``""`` while none is, and again once
            the target's stance changes by any later act
            (:func:`expeditions.seating.keep_table_state`): the stance they
            hold is then their response.
        arc: The arc of the target the actor is in.
        range_hexes: Null for a blow in melee; else how many hexes.
        modifier: The Game Master's own modifier to the actor's roll.
    """

    expedition = models.ForeignKey(
        Expedition, on_delete=models.CASCADE, related_name="workbenches"
    )
    game_master = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+"
    )
    first_mover_open = models.BooleanField(default=False, db_default=False)
    actor = models.CharField(max_length=32, blank=True, default="")
    target = models.CharField(max_length=32, blank=True, default="")
    letter = models.CharField(max_length=8, blank=True, default="")
    response = models.CharField(max_length=16, blank=True, default="")
    arc = models.CharField(max_length=5, default=ARC_FRONT)
    range_hexes = models.PositiveSmallIntegerField(null=True, blank=True)
    modifier = models.SmallIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["expedition", "game_master"],
                name="one_workbench_for_a_game_master_on_an_expedition",
            ),
            models.CheckConstraint(
                condition=models.Q(arc__in=ARCS), name="workbench_arc_is_an_arc"
            ),
        ]

    def __str__(self) -> str:
        return f"workbench {self.pk}"


class ActionDue(models.Model):
    """The dice of one choice of action, thrown and not yet accepted.

    A proposal, like :class:`RollDue`, for every roll of the action at once.
    It is the expedition's and not one Game Master's, so a second window or
    a second Game Master with the same choices is shown the same dice, and
    a choice changed and changed back finds the dice it had.
    :mod:`expeditions.action_due` is the one writer of its numbers.

    It goes when its actor acts, when the turn or the fight ends, and when
    its actor or its target leaves the table. The undo of that turn, that end or
    that leaving brings it back (:mod:`expeditions.kept`). The undo of the
    action itself does not: the same choice made again is thrown for anew, and
    the undone line in the log keeps the dice it was made with. Both are named
    as the page names them, as :class:`Workbench` does, since a fighter chosen
    may have no seat until the action is taken.

    Attributes:
        key: Which choice it is: a hash of the turn, the actor, the target
            and what the option is, which is not the engine's letter for it.
        actor: The fighter acting, as the page names them.
        target: Whom they act on, the same way, or ``"nobody"``.
        rolls: Each slot's die (:class:`expeditions.dice.SlotDie`).
        set_fatigue: The Fatigue the Game Master set the target to lose, in
            place of what the dice give; ``None`` while the dice decide.
        set_body: And the Body.
        revision: How many times its numbers have changed, which a page
            sends back so that one drawn before is refused.
    """

    expedition = models.ForeignKey(
        Expedition, on_delete=models.CASCADE, related_name="actions_due"
    )
    key = models.CharField(max_length=64)
    actor = models.CharField(max_length=32)
    target = models.CharField(max_length=32)
    rolls = models.JSONField(default=dict)
    set_fatigue = models.PositiveIntegerField(null=True, blank=True)
    set_body = models.PositiveIntegerField(null=True, blank=True)
    revision = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["expedition", "key"], name="one_action_due_for_a_key"
            ),
        ]

    def __str__(self) -> str:
        return f"action due {self.pk}"


class RollDue(models.Model):
    """A roll the dashboard asks for, thrown and not yet accepted
    (tarmar-studio #561).

    It is a proposal, not a die held: it locks no choice and writes no log
    line. It is kept so that a refresh or a second tab shows the same faces.
    :mod:`expeditions.due` is the one writer: it makes the row when the roll
    falls due and deletes it when the roll no longer is.

    Attributes:
        key: Which roll it is, as the page names it: a hash of everything
            that makes it another roll (:class:`expeditions.due.DieDue`).
        dice: The dice thrown, by themselves (``"1d20"``).
        faces: The faces showing, in the order thrown.
        times_rolled: How many times it has been thrown, the first included.
    """

    expedition = models.ForeignKey(
        Expedition, on_delete=models.CASCADE, related_name="rolls_due"
    )
    key = models.CharField(max_length=64)
    dice = models.CharField(max_length=16)
    faces = models.JSONField()
    times_rolled = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["expedition", "key"], name="one_roll_due_for_a_key"
            ),
        ]

    def __str__(self) -> str:
        return f"roll due {self.pk}"
