import datetime
import math
import re
from dataclasses import dataclass
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.text import capfirst
from tarmar_engine.engine import SURVIVAL_SAVE_DICE

from battle.magic_rules import magic_schools
from common.helpers import column_length, whole_number
from common.roles import GAME_MASTER
from common.signed_numbers import signed, signed_term

from .constants import (
    ATTRIBUTE_BONUS_FIELDS,
    CHARACTER_ATTRIBUTE_FIELDS,
    CHARACTER_NAME_PATTERN,
    CORE_ATTRIBUTE_FIELDS,
    LOCK_OWN_ROWS_ONLY,
    MAX_CHARACTER_NAME_LENGTH,
    MAX_DEATH_CAUSE_LENGTH,
    MAX_MAGIC_SCHOOL_LENGTH,
    MAX_SKILL_NAME_LENGTH,
    MINOR_INJURY_ROLL_PENALTY,
    ROLLED_ONCE_FIELDS,
    SEVERE_INJURY_BAND_TOP,
    SEVERE_INJURY_ROLL_PENALTY,
    too_long,
)
from .dice import (
    calculate_final_weight_lbs,
    demon_die_to_height_inches,
    format_height,
    location_literacy_modifier,
    wealth_gives_coin,
)
from .equipment import (
    STOPS_FIELD,
    barred_on_foot,
    board_can_fight_with,
    combine_movement_restrictions,
    describe_movement_restrictions,
    entry_category,
    format_pounds,
    get_armor_movement_restrictions,
    get_item,
    get_restrictive_armor_names,
    get_shield_bonus,
    is_two_handed,
    is_worn_armour,
    own_number,
)
from .equipment_rules import Weapon, equipment_rules
from .movement import compute_gaits
from .movement import movement_modifier as _movement_modifier
from .refusal_words import refusal_words, starting_coin_summary
from .rules import (
    PERCENTILE_TOP,
    character_rules,
    scores_by_short_name,
    social_class_display,
)
from .skill_rules import skill_rules
from .skills import skill_name_refusal, specialised_skill_for_granted
from .weapon_skill import weapon_skill_for_granted


@dataclass(frozen=True)
class HistoryEntry:
    """One row of the sheet's Recent Changes table, ready to render.

    The stored history is JSON, so its ``ts`` is an ISO-8601 string. The
    editor printed that string straight into the table --
    ``2026-09-25T15:36:31.856045+00:00``, UTC and microseconds and all --
    while every other date on the same page was local and readable (issue
    #700). Parsing it here gives the template a real instant, which is what
    ``{% local_time %}`` needs to hand the reader their own timezone.

    Attributes:
        when: The instant of the change, or None when the stored value is not
            a timestamp this can read. The template falls back to the raw
            string in that case rather than dropping the row.
        raw_timestamp: Exactly what was stored, for that fallback.
        field: The character field that changed.
        old_value: Its value before.
        new_value: Its value after.
        changed_by: The username recorded with the change.
    """

    when: datetime.datetime | None
    raw_timestamp: str
    field: str
    old_value: str
    new_value: str
    changed_by: str

    @classmethod
    def from_stored(cls, entry: dict) -> "HistoryEntry":
        """Read one stored history dict.

        Args:
            entry: A dict as ``Character.record_change`` writes it.

        Returns:
            The entry with its timestamp parsed where that is possible.
        """
        raw_timestamp = str(entry.get("ts", ""))
        try:
            when = datetime.datetime.fromisoformat(raw_timestamp)
        except ValueError:
            # A row written before this shape existed, or by hand. Keeping the
            # raw string is strictly better than losing the row; the template
            # prints it unchanged.
            when = None
        return cls(
            when=when,
            raw_timestamp=raw_timestamp,
            field=str(entry.get("field", "")),
            old_value=str(entry.get("old", "")),
            new_value=str(entry.get("new", "")),
            changed_by=str(entry.get("by", "")),
        )


# The canon's numbers on a column (issue #59). Each is a named function that
# reads ``character_rules()`` when it runs, so a migration records the
# function's import path and never a number: the migrations are the same
# whichever canon generated them. A MinValueValidator(2) written into a
# migration would be a second copy of the Fatigue dice, and one that differed
# under the Tarmar canon. Keep these importable as long as a migration names
# them.


def validate_attribute_maximum(value: int) -> None:
    """A core attribute no higher than the canon's attribute ceiling.

    The ceiling is what experience can raise STR, DEX or CON to, so it holds
    a Game Master's numbers as well as a player's.

    Raises:
        ValidationError: ``value`` is above the ceiling.
    """
    maximum = character_rules().attributes.maximum
    if value > maximum:
        raise ValidationError(f"Attribute max is {maximum}")


def validate_fatigue_roll(value: int) -> None:
    """A Fatigue roll the canon's dice can produce (issue #653).

    The bounds are on the column because they are what the dice can produce,
    not a presentation choice: without them the field took anything up to the
    smallint ceiling and a stated 30000 reached Fatigue, Body, the injury
    thresholds and battle seating. Unlike a stated attribute, this is a die
    roll rather than a build choice, so there is no Game Master override:
    code owns the dice.

    Raises:
        ValidationError: The dice cannot produce ``value``.
    """
    refusal = character_rules().fatigue_roll.refusal(
        refusal_words().services.fatigue_roll_name, value
    )
    if refusal is not None:
        raise ValidationError(refusal)


def validate_literacy_roll(value: int) -> None:
    """A literacy roll the canon's dice can produce (issue #741).

    Like the Fatigue roll, a die roll rather than a build choice, so the
    column holds what the dice can produce and nothing wider.

    Raises:
        ValidationError: The dice cannot produce ``value``.
    """
    refusal = character_rules().literacy_roll.refusal("The literacy roll", value)
    if refusal is not None:
        raise ValidationError(refusal)


def validate_magic_school_roll(value: int) -> None:
    """A school roll percentile dice can produce (issue #18).

    Raises:
        ValidationError: ``value`` is not 1 to 100.
    """
    if not 1 <= value <= PERCENTILE_TOP:
        raise ValidationError(
            refusal_words().magic.school_roll_range.format(
                top=PERCENTILE_TOP, value=value
            )
        )


def magic_school_refusal(school: str) -> str | None:
    """Why ``school`` is no school a character may hold, or ``None`` (#18).

    The one statement of the check: the record's validator and
    ``characters.magic.choose_school`` both ask it.

    Args:
        school: A school's name.

    Returns:
        The refusal when the loaded canon names no schools, or not this one.
    """
    table = magic_schools()
    words = refusal_words().magic
    if table is None:
        return words.no_schools_named
    if school not in table.schools:
        return words.not_a_named_school.format(
            school=school, schools=", ".join(table.schools)
        )
    return None


def validate_magic_school(value: str) -> None:
    """A school the loaded canon's school table names (issue #18).

    Raises:
        ValidationError: :func:`magic_school_refusal` refuses it.
    """
    refusal = magic_school_refusal(value)
    if refusal is not None:
        raise ValidationError(refusal)


def starting_age() -> int:
    """The age every character starts at: the age column's default."""
    return character_rules().age.starting


def validate_starting_age(value: int) -> None:
    """An age no younger than the starting age (issue #958).

    Every character starts at the canon's starting age and ages only
    forward, so none is younger.

    Raises:
        ValidationError: ``value`` is below the starting age.
    """
    starting = starting_age()
    if value < starting:
        raise ValidationError(
            f"Every character starts at {starting}, so the age must be at least "
            f"{starting}; {value} was given"
        )


def default_social_class() -> str:
    """The social class a character holds until provenance is rolled or set:
    the canon's ``defaults.social_class`` (issue #66)."""
    return character_rules().defaults.social_class


def default_provenance_detail() -> str:
    """The provenance detail a character holds until it is rolled or set: the
    canon's ``defaults.provenance_detail`` (issue #66)."""
    return character_rules().defaults.provenance_detail


def default_location() -> str:
    """The Origin a character holds until it is rolled or chosen: the canon's
    ``defaults.location`` (issue #66)."""
    return character_rules().defaults.location


def default_wealth_level() -> str:
    """The wealth level a character holds until it is rolled or set: the
    canon's ``defaults.wealth`` (issue #66)."""
    return character_rules().defaults.wealth


def default_starting_coin() -> int | None:
    """The coin a character starts with until wealth is rolled or set: the
    default wealth row's fixed coin, or ``None`` where that row's coin is
    rolled or the Game Master's (issues #68, #66)."""
    return character_rules().default_starting_coin


# Validators for character attributes: at least 1, at most the canon's
# ceiling (experience can raise STR, DEX and CON past creation's range).
ATTRIBUTE_VALIDATORS = [MinValueValidator(1), validate_attribute_maximum]

# Per-character JSON growth bounds. Prevents runaway writes from bloating rows.
MAX_SKILL_ENTRIES = 200
MAX_EQUIPMENT_ITEMS = 500
MAX_EXPERIENCE_LOG_ENTRIES = 200
MAX_HISTORY_ENTRIES = 50
MAX_COMBAT_LOG_ENTRIES = 20
#: The newest lines a character's dice log keeps (issue #157). The log's
#: writers come in bursts: creation writes about sixteen lines, a sheet attack
#: two to four (the to-hit die, a confirm or fumble, the damage dice) under
#: the attack endpoint's 60 a minute, and each check the Games Master runs on
#: an AI turn one, at most ``gm.turn_engine.plan.MAX_ACTIONS`` (16) a turn.
#: Two hundred keeps the last fifty or so attacks, or a dozen full AI turns:
#: an evening's play. At about sixty characters a line, the log every sheet
#: change sends back stays near 12 KB. Nothing reads a rule out of what is
#: kept: the point-buy hold and the one-roll record are fields of their own
#: (``Character.scores_bought`` and ``Character.rolled_fields``).
MAX_DICE_LOG_LINES = 200

#: The fields a write to the dice log changes (``services.append_dice_log``),
#: for a save that names its fields.
DICE_LOG_FIELDS: tuple[str, ...] = ("dice_log", "dice_log_lines_dropped")


def validate_skills_size(value):
    # Type-check first: every reader of this field (total_allocated_skill_points,
    # highest_skill_level, the templates, the exporters) assumes a dict and has no
    # fallback. A wrong type here must never reach save() silently — see issue #122,
    # where a conditional (isinstance-guarded) check let a wrong-typed value skip
    # validation entirely, save, and permanently 500 the character page.
    if not isinstance(value, dict):
        raise ValidationError("Skills must be an object mapping skill name to points.")
    if len(value) > MAX_SKILL_ENTRIES:
        raise ValidationError(
            f"Too many skills ({len(value)}); max is {MAX_SKILL_ENTRIES}."
        )
    # The sheet and the chat refuse a longer name (issue #928), so a record
    # holding one could not be one this site wrote.
    for skill_name in value:
        refusal = skill_name_refusal(str(skill_name))
        if refusal:
            raise ValidationError(refusal)


def validate_spells(value):
    """A spell record is ``{catalog spell key: skill points}`` (issue #774).

    The keys are the combat spell catalog's (``tarmar_engine.spells``), the
    points whole and within the skill ceiling, so an import cannot seat a
    spell the battle cannot cast.
    """
    from tarmar_engine.spells import SPELLS

    from .skills import MAX_SKILL_POINTS

    words = refusal_words().magic
    if not isinstance(value, dict):
        raise ValidationError(words.spells_not_a_table)
    for key, points in value.items():
        if key not in SPELLS:
            raise ValidationError(words.unknown_spell.format(spell_key=key))
        if isinstance(points, bool) or not isinstance(points, int):
            raise ValidationError(words.spell_points_not_whole.format(spell_key=key))
        if not 0 <= points <= MAX_SKILL_POINTS:
            raise ValidationError(
                words.spell_points_out_of_range.format(
                    spell_key=key, max_points=MAX_SKILL_POINTS
                )
            )


def validate_equipment_size(value):
    if not isinstance(value, list):
        raise ValidationError("Equipment must be a list of item objects.")
    if len(value) > MAX_EQUIPMENT_ITEMS:
        raise ValidationError(
            f"Too many equipment items ({len(value)}); max is {MAX_EQUIPMENT_ITEMS}."
        )


def validate_experience_log_size(value):
    if not isinstance(value, list):
        raise ValidationError("Experience log must be a list of term entries.")
    if len(value) > MAX_EXPERIENCE_LOG_ENTRIES:
        raise ValidationError(
            f"Too many experience entries ({len(value)}); "
            f"max is {MAX_EXPERIENCE_LOG_ENTRIES}."
        )


def validate_rolled_fields(value: object) -> None:
    """Check a one-roll record: a list of :data:`ROLLED_ONCE_FIELDS` (#157).

    Nobody sets the record by hand, but a Game Master's import keeps the one
    its file states, so the reasons are configured words
    (``config/characters-refusals.toml``, ``[models]``).

    Args:
        value: The record to check.

    Raises:
        ValidationError: The record is not a list, names a field without a
            one roll, or names a field twice.
    """
    words = refusal_words().models
    if not isinstance(value, list):
        raise ValidationError(words.rolled_fields_not_list)
    unknown = [str(name) for name in value if name not in ROLLED_ONCE_FIELDS]
    if unknown:
        raise ValidationError(
            words.rolled_fields_unknown.format(
                allowed=", ".join(ROLLED_ONCE_FIELDS), given=", ".join(unknown)
            )
        )
    if len(set(map(str, value))) != len(value):
        raise ValidationError(words.rolled_fields_repeated)


def validate_history_size(value):
    if not isinstance(value, list):
        raise ValidationError("History must be a list of change entries.")
    if len(value) > MAX_HISTORY_ENTRIES:
        raise ValidationError(
            f"Too many history entries ({len(value)}); max is {MAX_HISTORY_ENTRIES}."
        )


def validate_combat_log_size(value):
    if not isinstance(value, list):
        raise ValidationError("Combat log must be a list of resolved-attack entries.")
    if len(value) > MAX_COMBAT_LOG_ENTRIES:
        raise ValidationError(
            f"Too many combat log entries ({len(value)}); "
            f"max is {MAX_COMBAT_LOG_ENTRIES}."
        )


@dataclass(frozen=True)
class BoardProtection:
    """What a character wears and carries, as the battle board seats it (#373).

    The shield is the one carried ready, whatever weapon is in hand: the
    engine decides at each moment whether it counts beside that weapon, its
    Target Number bonus, its stops and its DEX penalty together. The items'
    own numbers and no modifier at all (issue #752): the engine has no place
    for a weapon's to-hit or damage modifier, so reading the armour's and not
    the weapon's made one character fight half-modified. A custom item's own
    are the ones its owner typed (#845).

    Attributes:
        dexterity: Combat DEX with the armour's and the shield's penalty
            taken off, or None while the character has no DEX.
        stops: The armour's stops and the shield's.
        shield_bonus: What the shield adds to the Target Number.
        shield_stops: The shield's share of ``stops``.
        shield_dex_penalty: The shield's share of what ``dexterity`` lost, 0
            or less.
    """

    dexterity: int | None
    stops: int
    shield_bonus: int
    shield_stops: int
    shield_dex_penalty: int


@dataclass(frozen=True)
class EquipmentRow:
    """One line of a character's equipment, resolved against the catalog.

    A catalog entry stores only its ``item_id`` and how it is carried, so its
    name, weight and category have to be looked up before anything can print
    them; a custom item carries its own. ``Character.equipment_rows`` builds
    these so no reader has to know which kind it is holding (issue #633).
    """

    name: str
    quantity: int
    unit_weight: float
    total_weight: float
    in_pack: bool
    equipped: bool
    #: The catalog category, or "" when the item names none.
    category: str
    notes: str


def survival_save_penalty(pool_maximum: int, current_value: int) -> int:
    """The penalty on a survival save at ``current_value`` (issue #685).

    injury-thresholds-death.md: "**Survival Save Penalty:** Once past
    negative full starting value, the penalty equals how far past the
    threshold you've gone", worked as "A character with Body 30 ... At -30,
    saves continue but are now penalized. At -35, the penalty is -5 (3d6 <=
    CON - 5)". So the penalty is how far below ``-pool_maximum`` the pool has
    fallen, and it is 0 at the threshold itself, where nothing is yet past
    it. The thresholds themselves are a property of the character
    (``injury_thresholds``); the penalty needs the current damage, which the
    sheet does not track, so it is a function rather than a field.

    Args:
        pool_maximum: The pool's starting (undamaged) value.
        current_value: Where the pool stands now, negative when past 0.

    Returns:
        The penalty as a negative number, or 0 while the save is unpenalized.
    """
    past_the_threshold = -pool_maximum - current_value
    return -past_the_threshold if past_the_threshold > 0 else 0


@dataclass(frozen=True)
class PoolReading:
    """One pool's current value beside its injury thresholds (issue #751).

    Attributes:
        current: Where the pool stands now; negative once past 0.
        thresholds: The pool's breakpoints, as
            ``Character._pool_injury_thresholds`` builds them.
    """

    current: int
    thresholds: dict

    @property
    def maximum(self) -> int:
        """The pool's starting (undamaged) value."""
        return int(self.thresholds["pool"])

    @property
    def roll_penalty(self) -> int:
        """The table's -1 or -2, or 0; 0 again once at or below 0."""
        if self.current <= 0:
            return 0
        if self.current <= self.thresholds["minus_two_at"]:
            return SEVERE_INJURY_ROLL_PENALTY
        minus_one_at = self.thresholds["minus_one_at"]
        if minus_one_at is not None and self.current <= minus_one_at:
            return MINOR_INJURY_ROLL_PENALTY
        return 0

    @property
    def save_penalty(self) -> int | None:
        """The survival save's penalty (0 while unpenalized), or ``None``.

        ``None`` means no save is due from this pool: it is above minus half
        its starting value.
        """
        if self.current > self.thresholds["survival_save_at"]:
            return None
        return survival_save_penalty(self.maximum, self.current)


@dataclass(frozen=True)
class CurrentCondition:
    """A character's pools now, and where the injury table puts them (#751).

    injury-thresholds-death.md: the bands "apply to both Fatigue and Body
    (whichever is worse)", so every figure here is the worse pool's.

    Attributes:
        fatigue: Current Fatigue.
        fatigue_maximum: Fatigue's starting value.
        body: Current Body.
        body_maximum: Body's starting value.
        conscious: Both pools above 0.
        roll_penalty: -1 or -2 on the rolls injury-thresholds-death.md lists
            as counting being hurt, or 0 (0 as well while unconscious, when
            the character takes no rolls for it to touch).
        survival_save_penalty: ``None`` when no survival save is due, else
            its penalty (0 while unpenalized).
        survival_save_target: The CON the save rolls
            :data:`~tarmar_engine.engine.SURVIVAL_SAVE_DICE` against.
        alive: The character is not dead. The dead have pools on the record
            (what killed them) but no band: they read "dead", not
            "unconscious; survival save each turn".
    """

    fatigue: int
    fatigue_maximum: int
    body: int
    body_maximum: int
    conscious: bool
    roll_penalty: int
    survival_save_penalty: int | None
    survival_save_target: int | None
    alive: bool = True

    @classmethod
    def from_pools(
        cls, readings: tuple["PoolReading", "PoolReading"], *, alive: bool = True
    ) -> "CurrentCondition":
        """Read the table for ``(fatigue, body)``, the worse pool governing."""
        fatigue, body = readings
        save_penalties = [
            reading.save_penalty
            for reading in readings
            if reading.save_penalty is not None
        ]
        conscious = alive and fatigue.current > 0 and body.current > 0
        return cls(
            fatigue=fatigue.current,
            fatigue_maximum=fatigue.maximum,
            body=body.current,
            body_maximum=body.maximum,
            conscious=conscious,
            # An unconscious character takes no rolls for the band to touch.
            roll_penalty=(
                min(reading.roll_penalty for reading in readings) if conscious else 0
            ),
            survival_save_penalty=(
                min(save_penalties) if save_penalties and alive else None
            ),
            survival_save_target=fatigue.thresholds["survival_save_target"],
            alive=alive,
        )

    @property
    def survival_save_dice(self) -> str:
        """The dice a survival save throws, the engine's (issue #168)."""
        return SURVIVAL_SAVE_DICE

    @property
    def unhurt(self) -> bool:
        """Both pools at their starting values."""
        return self.fatigue >= self.fatigue_maximum and self.body >= self.body_maximum

    @staticmethod
    def pools_text(
        fatigue: int, fatigue_maximum: int, body: int, body_maximum: int
    ) -> str:
        """``Fatigue 27/44, Body 30/30``, for any pair of pools."""
        return f"Fatigue {fatigue}/{fatigue_maximum}, Body {body}/{body_maximum}"

    @property
    def pools(self) -> str:
        """``Fatigue 27/44, Body 30/30``."""
        return self.pools_text(
            self.fatigue, self.fatigue_maximum, self.body, self.body_maximum
        )

    @property
    def state(self) -> str:
        """The injury table's row for these pools, in words: "−1 to most rolls".

        Being hurt does not count against every roll (Spencer's ruling of
        2026-12-15, #372).
        """
        if not self.alive:
            return "dead"
        if self.survival_save_penalty is not None:
            penalty = (
                f" {signed_term(self.survival_save_penalty)}"
                if self.survival_save_penalty
                else ""
            )
            return (
                "unconscious; survival save each turn "
                f"({self.survival_save_dice} ≤ CON {self.survival_save_target}"
                f"{penalty})"
            )
        if not self.conscious:
            return "unconscious"
        if self.roll_penalty:
            return refusal_words().injury_table.roll_penalty.format(
                penalty=signed(self.roll_penalty)
            )
        return "unhurt" if self.unhurt else "hurt, no penalty yet"

    @property
    def summary(self) -> str:
        """``Fatigue 27/44, Body 30/30 (−1 to most rolls)``."""
        return f"{self.pools} ({self.state})"


#: The marks an incomplete character carries wherever it is listed (#571).
NEEDS_ATTRIBUTES = "needs attributes"
NEEDS_FATIGUE_ROLL = "needs Fatigue roll"


class CharacterQuerySet(models.QuerySet):
    """Character queries, with completeness as a filter (issue #571)."""

    def locked(self):
        """The characters, their own rows locked until the transaction ends.

        What anything that seats or links a character reads them through, so a
        character soft-deleted on its sheet meanwhile makes the delete wait
        for the seating, or the seating find the character gone
        (tarmar-studio #467): ``parties.models.seat_character``, battle setup
        and a lobby claim. Call it inside ``transaction.atomic()``. ``of=
        ("self",)`` is the characters' rows whatever a visibility rule joins,
        and ordering by key gives every caller the same order to take locks in.
        SQLite does nothing for ``SELECT ... FOR UPDATE``.
        """
        return self.select_for_update(of=LOCK_OWN_ROWS_ONLY).order_by("pk")

    def playable(self):
        """Characters the rules can use: all six attributes and the Fatigue roll.

        Battle seating, party muster and the Games Master's attach picker
        offer only these. Completeness is derived, never declared, so there is
        no flag for anyone to forget to set.
        """
        return self.filter(
            fatigue_roll__isnull=False,
            **{f"{name}__isnull": False for name in CHARACTER_ATTRIBUTE_FIELDS},
        )


def board_can_seat_weapon(item: dict) -> bool:
    """Whether the battle board can seat this equipment entry as a weapon.

    A weapon the board can fight with (:func:`board_can_fight_with`) that its
    character may hold: one used mounted only is passed over until a Game
    Master readies it (:func:`~characters.equipment.barred_on_foot`, #372).
    The one answer ``battle.services._seated_arms`` and the sheet's default
    weapon in hand share (review of #846).

    What a figure takes up once the fight is on is :mod:`battle.mounted_only`'s.
    """
    return board_can_fight_with(item.get("item_id", "")) and not barred_on_foot(item)


def carries_a_weapon(equipment: list | None) -> bool:
    """Whether any of this equipment is a weapon the board can seat (#844).

    Without one a character is seated bare-handed
    (``battle.services._seated_arms``); the sheet, the Games Master's
    Characters tab and a session fight's Battle tab all say so from this.
    """
    return any(
        isinstance(item, dict) and board_can_seat_weapon(item)
        for item in equipment or []
    )


#: The die-roll text fields and what the sheet calls them (issue #805).
DIE_ROLL_FIELDS: dict[str, str] = {"height_roll": "Height", "weight_roll": "Weight"}

#: A die roll as the sheet stores it: one face, or a demon die's chain -- a
#: run of exploding 1s and 6s, each followed by the next roll ("6.6.2").
_DEMON_DIE_CHAIN = re.compile(r"^(?:[16]\.)*[1-6]$")


def is_demon_die_chain(text: str) -> bool:
    """Whether ``text`` is a die roll the height and weight tables can read.

    attributes.md: height is "Choose or roll 1d6", rolled again on a 1 or a
    6; weight is a 1d6 face (older records keep a chain, whose last face is
    read). A face outside 1 to 6, a 2 to 5 anywhere but last, or anything
    else is not a roll (issue #805).
    """
    return bool(_DEMON_DIE_CHAIN.match(text.strip()))


def mana_owed_text(owed: int) -> str:
    """``", owes 2"`` after a Mana Pool, or ``""`` when nothing is owed.

    The one wording of a debt (tarmar-engine #28) wherever a pool is printed
    as text: the record's lines (:func:`mana_pool_text`) and the Games
    Master's panel sheet.
    """
    return f", owes {owed}" if owed else ""


def mana_pool_text(current: int, pool: int, owed: int) -> str:
    """The Mana Pool as the record's lines print it, or ``""`` with no pool.

    One wording for the record's own line (:attr:`Character.mana_text`) and
    for a fight's history line, which prints the pool as the fight found it.

    Args:
        current: The mana in hand.
        pool: The Mana Pool's maximum; 0 for a character with none.
        owed: Mana borrowed and not yet paid back (tarmar-engine #28).
    """
    if not pool:
        return ""
    return f"Mana {current}/{pool}{mana_owed_text(owed)}"


class Character(models.Model):
    """A player character with rolled attributes."""

    objects = CharacterQuerySet.as_manager()

    user = models.ForeignKey(
        "accounts.User",
        on_delete=models.CASCADE,
        related_name="characters",
        db_index=True,
    )
    name = models.CharField(max_length=MAX_CHARACTER_NAME_LENGTH)

    # Core attributes (3-18 from 3d6, validated 1-30 for aging). Null until
    # recorded: a character built in a Games Master session is a row from its
    # first change, before its attributes are known (issue #571).
    strength = models.PositiveSmallIntegerField(
        null=True, validators=ATTRIBUTE_VALIDATORS
    )
    dexterity = models.PositiveSmallIntegerField(
        null=True, validators=ATTRIBUTE_VALIDATORS
    )
    intelligence = models.PositiveSmallIntegerField(
        null=True, validators=ATTRIBUTE_VALIDATORS
    )
    wisdom = models.PositiveSmallIntegerField(
        null=True, validators=ATTRIBUTE_VALIDATORS
    )
    constitution = models.PositiveSmallIntegerField(
        null=True, validators=ATTRIBUTE_VALIDATORS
    )
    charisma = models.PositiveSmallIntegerField(
        null=True, validators=ATTRIBUTE_VALIDATORS
    )

    # Demon die results stored as strings (e.g., "3", "1.1.4", "6.6.2").
    # blank=True because "" is the field's own default and its readers all
    # handle it (height_inches and weight_lbs return None), and because the
    # sheet renders these as free-text boxes a player may clear. Without it
    # the write path and import disagreed: clearing the box saved, and the
    # character's own export would not import (issue #637).
    appearance_roll = models.CharField(
        max_length=50, blank=True, default="", db_default=""
    )
    height_roll = models.CharField(max_length=50, blank=True, default="", db_default="")
    weight_roll = models.CharField(max_length=50, blank=True, default="", db_default="")

    # Fatigue roll (the canon's dice, 2d6 on the public pages); null until
    # rolled (issue #571). Bounded to what the dice can produce
    # (validate_fatigue_roll, issue #653).
    fatigue_roll = models.PositiveSmallIntegerField(
        null=True, validators=[validate_fatigue_roll]
    )

    # Provenance (social class): a label of the canon's social_class table,
    # held to it by clean_field_value (character_field_options); the default
    # is the canon's defaults.social_class (issue #66). No field here carries
    # choices: a choices list would write the canon's labels into the schema.
    provenance_class = models.CharField(max_length=20, default=default_social_class)
    # Free text on the sheet, so a player may clear it: blank=True for the
    # same reason as the roll fields above (issue #637).
    provenance_detail = models.CharField(
        max_length=50, blank=True, default=default_provenance_detail
    )
    # Whether the provenance is on the record: rolled on the table, or set by a
    # Game Master (issue #749). A player rolls it once and may not choose it
    # (Spencer's ruling, 2026-09-28); the roll control and the field-update
    # refusal both hang on this. True by default so that no path which forgets
    # to say otherwise hands a player a roll; a character nobody rolled (one
    # started in a Games Master session) is created with it False.
    provenance_recorded = models.BooleanField(default=True, db_default=True)

    # Location: a label of the canon's location table (issue #66), as above.
    location = models.CharField(max_length=20, default=default_location)
    # Whether the Origin is on the record: rolled on the table, or chosen
    # (location.md: "Roll percentile dice or choose") (issue #754). A character
    # nobody rolled or chose an Origin for holds the canon's default origin,
    # with no skill granted for it; the chat's roll_background rolls it. Same
    # default as provenance_recorded, for the same reason.
    location_recorded = models.BooleanField(default=True, db_default=True)
    # The skill holding the one point the Origin grants (location.md: "City:
    # Street smarts ... Village: Street smarts OR survival ... Rural:
    # Survival"), normalized; empty when no grant is on the record (issue
    # #754). An Origin change moves exactly this point
    # (services.apply_origin_skill), so a point the player bought in the same
    # skill is never taken as the grant, and none is made twice.
    origin_skill = models.CharField(
        max_length=MAX_SKILL_NAME_LENGTH, blank=True, default="", db_default=""
    )
    # The 3d6 rolled for the literacy check, null until rolled (issue #741).
    # Only the dice are stored: whether they pass is read against the check the
    # current origin and INT give, so a corrected INT re-reads the same roll.
    # Once it is rolled a player may not change the origin, and a Game Master
    # who does rolls it again (services.apply_origin_to_literacy). Bounded to
    # what the canon's dice can produce, like the Fatigue roll (issue #653).
    literacy_roll = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[validate_literacy_roll]
    )
    # Whether literacy has ever been rolled for this character (#741). The
    # player's Origin lock and their one roll hang on this, not on a roll being
    # stored now: a Game Master who moves a rolled character to "Consult DM"
    # clears the stored roll, and that must not hand the player a fresh origin
    # and a second roll. Set by the roll, never cleared.
    literacy_rolled = models.BooleanField(default=False, db_default=False)
    # The Game Master's ruling on whether the character can read, for an
    # origin of "Consult DM", which publishes no check to roll (issue #743):
    # True literate, False illiterate, None not ruled. Kept apart from the
    # roll so the sheet can say which it was. Set only through
    # services.rule_literacy, which a Game Master alone may call, and only at
    # "Consult DM"; withdrawn when a Game Master moves the Origin to one with
    # a check (services.apply_origin_to_literacy). A ruling fixes a player's
    # Origin as a roll does (services.can_change_origin).
    literacy_ruling = models.BooleanField(null=True, blank=True, default=None)
    # What the Game Master rules an origin of "Consult DM" is (issue #801):
    # location.md's 100 row defers to him, and the Origin field holds only the
    # table's four rows. Free text, the Game Master's alone, and only while
    # the Origin is "Consult DM" (services.change_field); withdrawn, with a
    # history line, when a Game Master moves the Origin to a row of the table.
    origin_ruling = models.CharField(
        max_length=200, blank=True, default="", db_default=""
    )
    # The character's people (issue #810): the two the canon opens to players,
    # humankind and the Kanu. A player chooses one of these; nobody rolls it.
    PEOPLES = [
        ("Human", "Human"),
        ("Kanu", "Kanu"),
    ]
    people = models.CharField(
        max_length=20, choices=PEOPLES, default="Human", db_default="Human"
    )
    # Whether the character is Dragonborn: the Game Master's secret (#810).
    # Set only by a Game Master, never shown on a player's sheet, and never
    # exported (a player's export would tell them). The player sees
    # ``people``.
    is_dragonborn = models.BooleanField(
        default=False, db_default=False, choices=[(False, "No"), (True, "Yes")]
    )
    # When the character entered play (issue #803): its first battle seat, or
    # the first completed Games Master turn it was attached to while complete
    # (services.record_entry_into_play). Written once and never cleared, so
    # detaching it from a session does not take it out of play. A player adds
    # prior-experience years only before it.
    entered_play_at = models.DateTimeField(null=True, blank=True, default=None)
    # Skill points a lowered XP could not take back because they were spent
    # (issue #769): the next XP the character earns pays this off before any
    # new point is granted, so lowering and raising XP never makes points.
    skill_points_owed = models.PositiveIntegerField(default=0, db_default=0)
    # What a player's import dropped and why (issue #744): a player's import
    # arrives as a new character, its rolled, earned and ruled values at a
    # fresh character's, and the sheet says so until somebody dismisses it. Empty when there is nothing to say. Not
    # exported: it is about this copy's arrival, not about the character.
    import_notice = models.TextField(blank=True, default="", db_default="")

    # Wealth: a label of the canon's wealth table (issue #66), as above.
    wealth_level = models.CharField(max_length=20, default=default_wealth_level)
    # Null when the wealth table gives no number: Rich is "Consult DM"
    # (wealth.md), so its coin waits for a Game Master to set it rather than
    # reading as 0 (issue #749). The default is the default wealth row's coin.
    starting_coin = models.PositiveIntegerField(
        null=True, blank=True, default=default_starting_coin
    )
    # Whether the wealth level is on the record, rolled or set by a Game
    # Master (issue #749). The coin is rolled once, when the level is first
    # recorded; re-selecting a level never rolls it again. Same default as
    # provenance_recorded, for the same reason.
    wealth_recorded = models.BooleanField(default=True, db_default=True)

    # Every die the server rolls for the character off the battle board
    # (services.append_dice_log says which, issue #147), the newest
    # MAX_DICE_LOG_LINES of them (issue #157). A record of rolls, not of
    # state: no rule reads its answer out of it.
    dice_log = models.TextField(blank=True, default="")
    # How many of the oldest dice-log lines the cap has dropped, so the sheet
    # says the log is not the whole record (issue #157).
    dice_log_lines_dropped = models.PositiveIntegerField(default=0, db_default=0)
    # Whether a typed score committed the character to the point buy, which
    # attributes.md gives a player "OR" the roll, not a mix (issue #748): the
    # creation page's point buy and a player's typed score on the sheet set
    # it, and nothing clears it. Written by code alone (issue #157).
    scores_bought = models.BooleanField(default=False, db_default=False)
    # The "choose or roll" fields (constants.ROLLED_ONCE_FIELDS) whose one
    # roll has been made, which a player may then no longer change (issues
    # #948, #970). Written by the rolls alone (issue #157): at creation, on
    # the Games Master's roster, on the sheet, and by a player's import that
    # keeps a roll from the importer's own character. Clearing or choosing
    # over the cell does not take a field off it.
    rolled_fields = models.JSONField(
        default=list, db_default=[], blank=True, validators=[validate_rolled_fields]
    )
    # The pools (CurrentCondition.pools) the last survival save off the board
    # was rolled against, or "": what holds a player to one save for each
    # state of the pools (issue #839 review). Written by the save
    # (services.apply_survival_save, issue #228) and cleared once the pools
    # move off those (services.release_survival_save); carried over only by
    # a Game Master's import. Before #228 this was read out of the history,
    # whose cap dropped it after 50 other changes.
    last_survival_save_pools = models.TextField(blank=True, default="", db_default="")
    # When that save was rolled, or None: written and cleared with the pools
    # above, and carried over by nobody. The Game Master's adventure dashboard
    # reads it to say who owes a save (expeditions.falls.saves_owed holds the
    # rule, tarmar-studio #561). Never None beside pools: a save of no known
    # time (one kept before this was, or brought in by an import) is taken to
    # have been made when its time could first be written.
    last_survival_save_at = models.DateTimeField(null=True, blank=True)

    # Skills data
    skills = models.JSONField(
        default=dict, validators=[validate_skills_size]
    )  # {"sword": 3, "navigation": 1, ...}
    free_skill_points = models.PositiveSmallIntegerField(default=0)
    # The Mana Pool (issue #774): the Magic track's "Spell Point" grants,
    # tracked as their own pool rather than folded into skill points, plus
    # whatever a Game Master grants (``characters.magic.grant_mana``). The
    # battle seats it as the caster's mana.
    free_spell_points = models.PositiveSmallIntegerField(default=0)
    # The spells the character knows (issue #774): ``{spell key: skill
    # points}``, keyed by the combat spell catalog (``tarmar_engine.spells``).
    # spell-mastery.md: "Multiple skill points in a spell grant additional
    # abilities", level 1 being "Can cast the spell"; the level comes from the
    # same ladder as every skill. Written only by ``characters.magic``.
    # db_default as well as default, on both new columns: the colour still
    # serving during a deploy inserts rows without them (issue #575).
    spells = models.JSONField(
        default=dict, db_default={}, blank=True, validators=[validate_spells]
    )
    # The caster's school of magic (issue #18): the d100 roll on the canon's
    # school table (``battle.magic_rules.magic_schools``) and the school held,
    # one of the schools the rolled row names. Written only by
    # ``characters.magic``; a player learns a new spell only from it.
    magic_school_roll = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[validate_magic_school_roll]
    )
    magic_school = models.CharField(
        max_length=MAX_MAGIC_SCHOOL_LENGTH,
        blank=True,
        default="",
        db_default="",
        validators=[validate_magic_school],
    )
    # Coin gained (+) or spent (-) since creation (issue #757): purchases from
    # the catalog (never refunded) and Game Master grants. The purse
    # is starting coin plus prior-experience earnings plus this; see
    # ``characters.purse.move_coin``, the one writer.
    coin_adjustment = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, db_default=0
    )

    # Equipment inventory
    equipment = models.JSONField(
        default=list, blank=True, validators=[validate_equipment_size]
    )
    pack_dropped = models.BooleanField(default=False)  # True if pack is dropped

    # Experience tracking
    total_xp = models.PositiveIntegerField(default=0)
    # Every character starts at the canon's starting age and ages only
    # forward, so none is younger (issue #958). The floor is on the column so
    # the import, the chat's extraction and the admin share it with
    # character_int_field_minimum.
    age = models.PositiveSmallIntegerField(
        default=starting_age, validators=[validate_starting_age]
    )
    # One per prior-experience run recorded in the log. Runs used to be fixed
    # 4-year terms, which is why the field is named this way; since issue #221
    # a run is however many years the player asked for, so the sheet counts
    # years (see :attr:`experience_years`) and this stays the log-entry count.
    experience_terms = models.PositiveSmallIntegerField(default=0)
    experience_log = models.JSONField(
        default=list, validators=[validate_experience_log_size]
    )  # Audit trail of experience runs
    money_earned = models.PositiveIntegerField(default=0)  # From prior experience

    # Aging penalties (cumulative totals)
    aging_str_penalty = models.SmallIntegerField(default=0)
    aging_dex_penalty = models.SmallIntegerField(default=0)
    aging_int_penalty = models.SmallIntegerField(default=0)
    aging_wis_penalty = models.SmallIntegerField(default=0)
    aging_con_penalty = models.SmallIntegerField(default=0)

    # Character status
    is_alive = models.BooleanField(default=True)
    death_cause = models.CharField(
        max_length=MAX_DEATH_CAUSE_LENGTH, blank=True, default=""
    )

    # Wounds carried between fights (issue #751): how far each pool sits
    # below its maximum. Stored as the loss rather than as a current value so
    # that 0 means unhurt with no special case, and a maximum that moves
    # (aging, a CON gain) moves the current value with it rather than
    # leaving a stored number above the new ceiling. The rules keep damage
    # until it is healed ("Survival saves continue each turn until the
    # character is healed above the threshold", injury-thresholds-death.md)
    # and publish no rate of recovery, so nothing lowers these on a timer:
    # a fight writes them (``services.record_fight``) and a Game Master sets
    # them (``services.set_current_pools``).
    fatigue_damage = models.PositiveSmallIntegerField(default=0, db_default=0)
    body_damage = models.PositiveSmallIntegerField(default=0, db_default=0)
    # Mana spent and not yet restored, beside the wounds (coordinator's
    # ruling under the standing rule; Spencer may overrule): the rules
    # publish no mana recovery either, so what a fight spends stays spent
    # until a Game Master restores it. Stored as the amount spent for the
    # same reasons as the damage columns.
    mana_spent = models.PositiveSmallIntegerField(default=0, db_default=0)
    # Mana borrowed in a fight and not yet paid back (tarmar-engine #28,
    # Borrowing): the debt a fight's result writes, as it writes mana spent,
    # and a Game Master settles on the sheet. The caster's next fight starts
    # owing it (the canon's ruling; Spencer may overrule).
    mana_owed = models.PositiveSmallIntegerField(default=0, db_default=0)
    is_played = models.BooleanField(default=False)  # True if user has manually edited

    # Visibility (issue #273, the parties chain's foundation). Private -- the
    # default, and what every pre-existing character migrated as -- means only
    # the owner and DM/admin users can see it at all. Public means every
    # registered user may READ it (sheet, list, exports); editing stays
    # owner/DM-only regardless (`_can_edit_object` never consults this flag).
    is_public = models.BooleanField(default=False)

    # Per-field change history (lightweight; issue #27 Option A). Each entry:
    # {ts: ISO-8601 string, field: str, old: str, new: str, by: username}.
    history = models.JSONField(
        default=list, blank=True, validators=[validate_history_size]
    )

    # Resolved attacks from the sheet's Attack Resolution panel, oldest first
    # and capped at MAX_COMBAT_LOG_ENTRIES (issue #101). Each entry is the
    # server's own summary of one roll — see characters/attack.py's
    # `log_entry`. It exists because a result that vanished on reload would be
    # transient UI, which this project's rules forbid.
    #
    # Deliberately NOT in character_export's EXPORTABLE_FIELDS, for the same
    # reason `history` is not: it is per-session audit noise about one table's
    # play, not part of the character an import should reconstitute.
    combat_log = models.JSONField(
        default=list, blank=True, validators=[validate_combat_log_size]
    )

    # Soft delete
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        # Intentionally retained (issue #108): Character used to live in the
        # accounts app and the table kept that name when the model moved to
        # characters/. An AlterModelTable rename looks tempting but is unsafe
        # under this repo's blue-green deploy (deploy.sh): migrate runs against
        # the shared Postgres DB *before* the still-serving old-color process is
        # cut over, so a table rename would 404/500 every character query on the
        # old color for the whole verify+switch window. Leave the historical
        # name in place rather than risk a production outage for a cosmetic fix.
        db_table = "accounts_character"
        ordering = ["-created_at"]
        # No unique name per user (issue #571): a character's identity is its
        # id, and two characters may share a name.
        indexes = [
            # Serves the character-list query: ORDER BY is_deleted, -created_at.
            models.Index(
                fields=["is_deleted", "-created_at"],
                name="char_deleted_created_idx",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.user.username})"

    # Computed properties that scan the skills/equipment JSON are memoized with
    # @cached_property (they are read several times per request). The JSON fields
    # are mutable, so drop the caches on save() — after persisting a change the
    # next read recomputes from the new data.
    _CACHED_DERIVED = (
        "total_allocated_skill_points",
        "total_equipment_weight",
        "pack_weight",
        "carried_weight",
    )

    #: The five denormalised aging columns, in the order the schedule names
    #: them, paired with the key ``get_aging_penalties_for_age`` returns.
    _AGING_PENALTY_FIELDS: tuple[tuple[str, str], ...] = (
        ("aging_str_penalty", "strength"),
        ("aging_dex_penalty", "dexterity"),
        ("aging_int_penalty", "intelligence"),
        ("aging_wis_penalty", "wisdom"),
        ("aging_con_penalty", "constitution"),
    )

    def reconcile_aging_penalties(self) -> list[str]:
        """Set the five aging columns from this character's age (issue #680).

        Aging is a pure function of age -- aging.md: "Aging is keyed to
        **age**, not to how experience was bought ... Every number in the
        table below is a **cumulative lifetime total**" -- so the columns are
        a cache of ``get_aging_penalties_for_age``, not a second source of
        truth. They used to be written only by ``apply_experience_run``, and
        only when a run crossed a four-year boundary, so an import could
        produce a character of 71 carrying no penalties at all and a run that
        ended in death advanced the age while skipping the aging those years
        earned (issue #654). ``save()`` calls this, which is what makes the
        invariant hold however the age was set.

        Returns:
            The names of the columns this changed, so ``save()`` can add them
            to an ``update_fields`` it was given.
        """
        from .skills import get_aging_penalties_for_age

        if self.age is None:  # pragma: no cover - age is non-null with a default
            return []
        totals = get_aging_penalties_for_age(self.age) or {}
        changed = []
        for column, attribute in self._AGING_PENALTY_FIELDS:
            reconciled = abs(totals.get(attribute, 0))
            if getattr(self, column) != reconciled:
                setattr(self, column, reconciled)
                changed.append(column)
        return changed

    #: The JSON collections whose growth bounds must hold on every write.
    #: Django does not run field validators on ``save()`` (only ``full_clean``
    #: does), so before issue #655 these caps only ever ran on the import
    #: path: a character could be grown past them through the editing
    #: endpoints and was then refused by its own export/import round trip.
    _SIZE_VALIDATED_COLLECTIONS = (
        "skills",
        "equipment",
        "experience_log",
        "history",
        "combat_log",
    )

    def validate_collection_sizes(self) -> None:
        """Run the JSON growth-bound validators (issue #655).

        Raises:
            ValidationError: A collection is past its cap, or is not the type
                its readers assume.
        """
        for field_name in self._SIZE_VALIDATED_COLLECTIONS:
            for validator in self._meta.get_field(field_name).validators:
                validator(getattr(self, field_name))

    def save(self, *args, **kwargs):
        self.validate_collection_sizes()
        reconciled_fields = self.reconcile_aging_penalties()
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and reconciled_fields:
            kwargs["update_fields"] = [*update_fields, *reconciled_fields]
        super().save(*args, **kwargs)
        for attribute in self._CACHED_DERIVED:
            self.__dict__.pop(attribute, None)

    @property
    def missing_parts(self) -> list[str]:
        """What this character still needs before the rules can use it (#571).

        Empty for a complete character; otherwise the marks lists show, such
        as "needs attributes" and "needs Fatigue roll".
        """
        missing = []
        if any(getattr(self, name) is None for name in CHARACTER_ATTRIBUTE_FIELDS):
            missing.append(NEEDS_ATTRIBUTES)
        if self.fatigue_roll is None:
            missing.append(NEEDS_FATIGUE_ROLL)
        return missing

    @property
    def not_complete_refusal(self) -> str:
        """Why the rules cannot use this character yet, naming
        :attr:`missing_parts`: what fighting with it is refused with
        (tarmar-studio #246)."""
        return refusal_words().common.not_complete.format(
            name=self.name, missing=", ".join(self.missing_parts)
        )

    def core_attribute_scores(self) -> list[tuple[str, int | None]]:
        """The six core attributes as a card lists them (issue #312).

        Returns:
            ``(sheet label, recorded score)`` for each, in sheet order; the
            score is ``None`` for an attribute not rolled yet.
        """
        return [
            (sheet_label, getattr(self, field_name))
            for field_name, sheet_label in CORE_ATTRIBUTE_FIELDS
        ]

    def pools(self) -> tuple[int, int]:
        """``(fatigue, body)`` for a character the rules can use.

        Raises:
            ValueError: The character is not complete, so its pools are
                unknown (issue #571). Battle seating and the Games Master's
                sheets only ever take complete characters.
        """
        fatigue, body = self.fatigue, self.body
        if fatigue is None or body is None:
            raise ValueError(self.not_complete_refusal)
        return fatigue, body

    def _any_missing(self, *names: str) -> bool:
        """Whether any of the named attributes is not recorded yet."""
        return any(getattr(self, name) is None for name in names)

    @property
    def is_complete(self) -> bool:
        """All six attributes and the Fatigue roll are recorded (issue #571)."""
        return not self.missing_parts

    def mark_played_by(self, user) -> None:
        """Flag this character as played, but only when `user` is its owner.

        An admin/DM editing someone else's character does not mean the owner
        played it. ``character_update_field`` has always drawn this line;
        the equipment, skill, and experience-term endpoints didn't -- each
        set ``is_played`` unconditionally, so a DM fixing up someone else's
        sheet silently flipped their status from "Ready" to "Played" (issue
        #91). This is the one place that decides it now, called uniformly
        from every mutating endpoint.
        """
        if self.user_id == user.id and not self.is_played:
            self.is_played = True

    def record_roll(self, field_name: str) -> None:
        """Record that this "choose or roll" field's one roll was made (#157).

        Called by the code that makes the roll, beside the dice-log line it
        writes; the record is what holds a player to the roll (issues #948,
        #970), so the log can be trimmed without changing the rule.

        Args:
            field_name: A field of :data:`ROLLED_ONCE_FIELDS`.
        """
        rolled = list(self.rolled_fields or [])
        if field_name not in rolled:
            self.rolled_fields = [*rolled, field_name]

    @property
    def dice_log_dropped_note(self) -> str:
        """What the sheet says above a trimmed dice log, or ``""`` (#157).

        The configured sentence (``config/characters-refusals.toml``,
        ``[sheet] dice_log_dropped``), so a player reading the log knows it is
        not every roll the character made.
        """
        if not self.dice_log_lines_dropped:
            return ""
        return refusal_words().sheet.dice_log_dropped.format(
            kept=MAX_DICE_LOG_LINES, dropped=self.dice_log_lines_dropped
        )

    def record_field_change(
        self, field: str, old_value, new_value, username: str
    ) -> None:
        """Append a per-field change entry to ``history``, capped at the last N.

        Values are stringified so the JSON stays serializable for any field
        type (ints, strings, dicts) without invoking custom encoders. A no-op
        change (old == new) records nothing.
        """
        if old_value == new_value:
            return
        entries = list(self.history or [])
        entries.append(
            {
                "ts": timezone.now().isoformat(),
                "field": field,
                "old": str(old_value),
                "new": str(new_value),
                "by": username,
            }
        )
        # Keep only the most recent N entries.
        self.history = entries[-MAX_HISTORY_ENTRIES:]

    def apply_field_change(self, field: str, value):
        """Set `field` to `value`, applying the derived recompute it needs.

        Returns the field's prior value, for the caller to pass to
        :meth:`record_field_change`. Does not validate (see
        :meth:`clean_field_value`), save, or mark played -- the caller owns
        those, same as every other mutating endpoint.
        """
        old_value = getattr(self, field)
        setattr(self, field, value)
        # wealth_level used to reroll starting_coin on every write, so
        # re-selecting Merchant was a free reroll of the coin (issue #749).
        # The coin now follows the wealth level only when the level is first
        # recorded, in services.change_field.
        return old_value

    @classmethod
    def clean_field_value(cls, field, value):
        """Validate and coerce `value` for `field`.

        Returns the coerced value on success, or raises ``ValidationError``
        (the same exception ``full_clean()`` raises, so a caller already
        translating that -- ``character_import`` -- handles this identically)
        on failure. Handles the name rules, string max-lengths, choice
        membership, and integer conversion/bounds.

        A classmethod, not an instance method: ``character_import`` validates
        raw field values before a ``Character`` exists to hold them, which is
        exactly the reuse issue #89 named this logic as needing. It shares
        the whitelist and per-field bounds below with
        ``character_update_field``, so import can't grant a value the
        single-field edit endpoint would refuse (issue #136).
        """
        if field == "name":
            value = str(value).strip()
            if not value:
                raise ValidationError("Name cannot be empty")
            refusal = too_long("Name", value, MAX_CHARACTER_NAME_LENGTH)
            if refusal:
                raise ValidationError(refusal)
            if not CHARACTER_NAME_PATTERN.match(value):
                raise ValidationError(
                    "Name may contain letters, numbers, spaces, "
                    "hyphens, underscores, periods, and apostrophes only"
                )

        if field in CHARACTER_BOOLEAN_FIELDS:
            if isinstance(value, bool):
                return value
            if str(value).strip().lower() in ("true", "1", "yes", "on"):
                return True
            if str(value).strip().lower() in ("false", "0", "no", "off", ""):
                return False
            raise ValidationError(f"{field} must be yes or no")

        if field in CHARACTER_STRING_MAX_LENGTHS:
            # Named as a person reads it ("Appearance roll"), in the words
            # every other limit uses (issue #928).
            label = capfirst(str(cls._meta.get_field(field).verbose_name))
            refusal = too_long(label, str(value), CHARACTER_STRING_MAX_LENGTHS[field])
            if refusal:
                raise ValidationError(refusal)

        valid_values = character_field_options(field)
        if valid_values is not None:
            # A list is unhashable, so ``in`` a dict raised TypeError (#767).
            if not isinstance(value, str) or value not in valid_values:
                options = ", ".join(valid_values)
                raise ValidationError(f"{field} must be one of: {options}")

        if field in DIE_ROLL_FIELDS and value is None:
            # No roll is a blank cell; None reached the column and failed
            # there (review of #805). A player is refused it earlier, by the
            # one-face rule (services.check_player_choice).
            value = ""
        if field in DIE_ROLL_FIELDS and value != "":
            # A height or weight that does not parse used to read as a real
            # one: "tall" showed 5'4" (issue #805). Refused here, the one
            # check the sheet, the import and every edit path share.
            if not is_demon_die_chain(str(value)):
                raise ValidationError(
                    f"{DIE_ROLL_FIELDS[field]} must be die faces 1 to 6, joined "
                    "by dots for a chain of 1s and 6s: 4, or 6.6.2"
                )

        if field in CHARACTER_INT_FIELDS:
            if value is None and field in CHARACTER_NULLABLE_INT_FIELDS:
                return None
            if value is None:
                raise ValidationError("Value is required")
            try:
                value = whole_number(value)
            except ValueError:
                raise ValidationError("Invalid number") from None
            min_value = character_int_field_minimum(field)
            if value < min_value:
                # Every field here but fatigue_roll and age has a floor of 0
                # or 1, and "positive" says that plainly; the Fatigue roll's
                # floor is the lowest its dice can produce (issue #653) and
                # the age's is the starting age (issue #958), which need
                # naming.
                raise ValidationError(
                    "Value must be positive"
                    if min_value <= 1
                    else f"Value must be {min_value} or more"
                )
            if field in CHARACTER_ATTRIBUTE_FIELDS:
                validate_attribute_maximum(value)
            field_max = character_int_field_maximum(field)
            if value > field_max:
                raise ValidationError(f"Value must be {field_max} or fewer")

        return value

    def _apply_attribute_bonus(self, attribute: str, points: int = 1) -> None:
        """Apply "+1 STR/DEX/CON" experience results, capped at the attribute max.

        Args:
            attribute: The short name the result carries -- "str", "dex" or
                "con".
            points: How many times the run rolled that result. A run's
                results reach here aggregated, so three "+1 STR" years arrive
                as one ``("+1 str", 3)`` pair and must raise Strength by
                three; raising it once was issue #629, and it made four
                one-year runs disagree with one four-year run, which
                survivability.md states they must not.
        """
        attribute_field = ATTRIBUTE_BONUS_FIELDS.get(attribute)
        if attribute_field is None:
            return
        current_score = getattr(self, attribute_field)
        maximum = character_rules().attributes.maximum
        setattr(self, attribute_field, min(maximum, current_score + points))

    def apply_experience_run(self, run_result, track: str, skill_points_from_xp: int):
        """Apply a simulated run's results to this character (caller saves).

        Updates age/XP/money, distributes the run's skills (handling the "+1
        STR", "skill point", and "spell point" specials), records how many
        free skill points the run granted, applies aging penalties and
        death, and appends the run to the experience log. Does not mark
        played or save -- the caller does, uniformly with every other
        mutating endpoint (issue #91).

        The core game rules this used to hide (aging tables, survival
        checks, skill-point thresholds) already live in ``skills.py`` as of
        issues #221/#235; this method is what's left that genuinely mutates
        a character in place, per issue #89.
        """
        free_skill_points_before = self.free_skill_points
        # A run that ends in death stops early (see simulate_experience_years), so
        # `years` may hold fewer entries than were asked for -- its last entry's
        # age is the character's age when the run ended, whether that's the full
        # advance or the year they died (issue #147).
        self.age = run_result["years"][-1]["age"]
        self.total_xp += run_result["xp_awarded"]
        self.free_skill_points += skill_points_from_xp
        self.money_earned += run_result["money_earned"]
        self.experience_terms += 1

        current_skills = self.skills or {}
        for skill, points in run_result["skills_gained"].items():
            if skill.startswith("+1 "):
                self._apply_attribute_bonus(skill[3:].lower(), points)
            elif skill == "skill point":
                self.free_skill_points += points
            elif skill == "spell point":
                self.free_spell_points += points
            else:
                skill = specialised_skill_for_granted(
                    current_skills, weapon_skill_for_granted(current_skills, skill)
                )
                current_skills[skill] = current_skills.get(skill, 0) + points
        self.skills = current_skills

        # Free skill points this run granted (XP-threshold points plus any "skill
        # point" results), for display in the history entry.
        run_result["free_points_awarded"] = (
            self.free_skill_points - free_skill_points_before
        )

        # The aging columns are not written here any more: save() reconciles
        # them from the age this run reached, so a run that ended in death --
        # which returns before the simulator works out its aging totals -- no
        # longer advances the age while skipping the penalties those years
        # earned (issues #654, #680). run_result["aging"] stays as the log
        # line's "aging penalties applied" note.

        if not run_result["alive"]:
            self.is_alive = False
            self.death_cause = (
                f"Failed survival check as a {track.replace('_', ' ')} "
                f"at age {self.age}"
            )

        # Capped like combat_log and history are, rather than growing without
        # bound until the row is too big for its own importer (issue #655).
        # The oldest runs fall off the front; the log is a history, and the
        # numbers a run produced are already on the sheet.
        log_entries = (self.experience_log or []) + [run_result]
        self.experience_log = log_entries[-MAX_EXPERIENCE_LOG_ENTRIES:]

    @property
    def fatigue(self):
        """Calculate fatigue: the canon's Fatigue sum over the attributes.

        On the public pages, CON + WIS + INT + max(DEX, STR) + 2d6 roll; the
        attributes and the dice are the canon's (``fatigue_roll`` in
        ``character-rules.json``), the sum's shape is
        :meth:`characters.rules.FatigueRollRules.total`.

        Reads effective (aged) scores, per the ruling on #773: aging lowers an
        attribute everywhere except the creation-time checks. The Fatigue
        roll itself is made once, at creation, and aging never touches it.
        """
        scores = scores_by_short_name(
            {
                field_name: getattr(self, f"effective_{field_name}")
                for field_name, _short_name in CORE_ATTRIBUTE_FIELDS
            }
        )
        recorded = {name: score for name, score in scores.items() if score is not None}
        fatigue_roll = character_rules().fatigue_roll
        read = {*fatigue_roll.attributes, *fatigue_roll.best_of}
        if self.fatigue_roll is None or not read.issubset(recorded):
            return None
        return fatigue_roll.total(recorded, self.fatigue_roll)

    @property
    def body(self):
        """Calculate body points: 2/3 of fatigue, rounded up; None if incomplete."""
        fatigue = self.fatigue
        return None if fatigue is None else math.ceil(fatigue * 2 / 3)

    def _pool_injury_thresholds(self, pool_maximum: int) -> dict:
        """Injury and death thresholds for one pool, per the injury rules.

        Source: ``reference/content/public-rules/characters/injury-thresholds-death.md``.
        A pool (Fatigue or Body) at or below half its starting value costs −1 on
        the rolls the page lists while it is still above 5; from 5 down to 1 the
        penalty is −2; 0 is unconscious; at minus half the starting value the
        character makes a survival save (3d6 ≤ CON) every turn; past minus the full starting value
        those saves are penalized by how far past the threshold they are.

        Rounding (the md gives only the even example Body 30): each threshold is
        the first whole number reached as the pool falls past the exact
        fractional value. For an odd pool of 31 the −1 penalty starts at 15
        (15.5 rounds down, since 16 is still above half) and the survival saves
        start at −16 (−15 has not yet passed −15.5). Both collapse to the
        obvious value for even pools, which is the only case the rules show.

        Args:
            pool_maximum: The pool's starting (undamaged) value.

        Returns:
            A dict of threshold values. ``minus_one_at`` is ``None`` when the
            pool is small enough that half of it already sits inside the 1–5
            band, where the −2 penalty applies instead and there is no −1 range.
        """
        half_rounded_down = pool_maximum // 2
        return {
            "pool": pool_maximum,
            "minus_one_at": (
                half_rounded_down
                if half_rounded_down > SEVERE_INJURY_BAND_TOP
                else None
            ),
            "minus_two_at": SEVERE_INJURY_BAND_TOP,
            "unconscious_at": 0,
            "survival_save_at": -math.ceil(pool_maximum / 2),
            "penalized_save_at": -pool_maximum,
            # Effective (aged) CON: a check made in play (ruling on #773).
            "survival_save_target": self.effective_constitution,
        }

    @property
    def current_fatigue(self) -> int | None:
        """Fatigue now: the maximum less the damage carried (issue #751)."""
        fatigue = self.fatigue
        return None if fatigue is None else fatigue - self.fatigue_damage

    @property
    def current_body(self) -> int | None:
        """Body now: the maximum less the damage carried (issue #751)."""
        body = self.body
        return None if body is None else body - self.body_damage

    @property
    def carries_weapon(self) -> bool:
        """Whether the board would seat a weapon for this character (#844)."""
        return carries_a_weapon(self.equipment)

    @property
    def current_mana(self) -> int:
        """The Mana Pool now: the pool less the mana spent, never below 0.

        The pool is ``free_spell_points`` (the Spell Points earned through the
        Magic track, as the battle seats it); the floor covers a pool that
        shrank after the mana was spent.
        """
        return max(0, self.free_spell_points - self.mana_spent)

    @property
    def mana_text(self) -> str:
        """``Mana 3/5``, ``Mana 0/5, owes 2``, or ``""`` with no Mana Pool."""
        return mana_pool_text(self.current_mana, self.free_spell_points, self.mana_owed)

    @property
    def condition(self) -> "CurrentCondition | None":
        """Where the injury table puts this character now (issue #751).

        ``None`` for a character whose pools are not known yet.
        """
        thresholds = self.injury_thresholds
        current_fatigue, current_body = self.current_fatigue, self.current_body
        if thresholds is None or current_fatigue is None or current_body is None:
            return None
        return CurrentCondition.from_pools(
            (
                PoolReading(current_fatigue, thresholds["fatigue"]),
                PoolReading(current_body, thresholds["body"]),
            ),
            alive=self.is_alive,
        )

    @property
    def injury_thresholds(self):
        """Injury/death thresholds for both pools, keyed ``fatigue``/``body``.

        The breakpoints to compare a pool against; where the character's own
        pools sit against them now is :attr:`condition`.
        """
        fatigue, body = self.fatigue, self.body
        if fatigue is None or body is None:
            return None
        return {
            "fatigue": self._pool_injury_thresholds(fatigue),
            "body": self._pool_injury_thresholds(body),
        }

    @property
    def height_inches(self):
        """Calculate height in inches from demon die roll.

        None for a stored value that does not parse (issue #805): it used to
        read as a 3, a height nobody rolled.
        """
        if not self.height_roll or not is_demon_die_chain(self.height_roll):
            return None
        return demon_die_to_height_inches(self.height_roll)

    @property
    def height_display(self):
        """Format height as feet'inches" string."""
        inches = self.height_inches
        return "" if inches is None else format_height(inches)

    @property
    def weight_lbs(self):
        """Weight in pounds from the demon die roll and Strength.

        Reads base STR. attributes.md: "Final weight = Base weight + (STR / 2)
        stones", among the secondary attributes a character is made with. The
        ruling on #773 (2026-09-28) lowers an attribute everywhere in play
        except what is decided when the character is made, which reads the
        base score; weight is decided then, as height is, so it stays with the
        score the character was made with (#691: it used to pass
        effective_strength, and a character lost seven pounds on their
        thirty-sixth birthday). That weight falls on the creation side of the
        ruling is the driver's reading, for Spencer to confirm.
        """
        if self.strength is None or not self.weight_roll:
            return None
        if not is_demon_die_chain(self.weight_roll):
            return None  # nonsense is not a weight (issue #805)
        return calculate_final_weight_lbs(self.weight_roll, self.strength)

    # Effective attributes (after aging penalties)

    #
    # An attribute nobody has recorded yet (issue #571) is unknown, not zero:
    # every one of these answers None for it, the way `fatigue`, `body`,
    # `physical`, `mental`, `injury_thresholds` and `weight_lbs` already do.
    # They used to read `max(0, (self.strength or 0) - penalty)`, which priced
    # an unrecorded DEX at 0 and let the rules quote a DEX Combat Mod of -5 for
    # a character whose attributes nobody has entered (issue #630).
    def _effective_attribute(self, base: int | None, aging_penalty: int) -> int | None:
        """One attribute after its aging penalty, floored at 0, or None.

        Args:
            base: The recorded attribute, or None when it is not recorded.
            aging_penalty: The accumulated aging penalty for that attribute.

        Returns:
            The post-aging attribute, never below 0; None when ``base`` is None.
        """
        return None if base is None else max(0, base - aging_penalty)

    @property
    def effective_strength(self) -> int | None:
        """Strength after aging penalties (floor 0), or None if unrecorded."""
        return self._effective_attribute(self.strength, self.aging_str_penalty)

    @property
    def effective_dexterity(self) -> int | None:
        """Dexterity after aging penalties (floor 0), or None if unrecorded.

        Does NOT include armour's DEX penalty — this is the "raw" effective
        attribute used for fatigue, the physical stat, and experience-term
        simulation. For aim/dodge (which the rules say DO fold in armour),
        use :attr:`combat_dexterity` instead.
        """
        return self._effective_attribute(self.dexterity, self.aging_dex_penalty)

    @property
    def combat_dexterity(self) -> int | None:
        """Effective DEX with the equipped armour's DEX penalty folded in (floor 0).

        ``attack-rolls.md``: "Effective DEX already has your armour's DEX
        penalty baked in, so heavy armour drags down your aim as well as
        protecting you." ``armor_dex_penalty`` is stored as a
        negative-or-zero number, so adding it here reduces DEX.

        None when DEX is not recorded: armour cannot reduce a DEX that is
        unknown into a number the rules would price.
        """
        effective = self.effective_dexterity
        return None if effective is None else max(0, effective + self.armor_dex_penalty)

    @property
    def dex_modifier(self) -> int | None:
        """d20 to-hit bonus from combat DEX, or None if DEX is unrecorded."""
        from .combat import dex_modifier

        combat_dex = self.combat_dexterity
        return None if combat_dex is None else dex_modifier(combat_dex)

    @property
    def dodge_modifier(self) -> int | None:
        """What this character adds to an attacker's TN, or None if DEX is unrecorded."""
        from .combat import dodge_modifier

        combat_dex = self.combat_dexterity
        return None if combat_dex is None else dodge_modifier(combat_dex)

    @property
    def effective_intelligence(self) -> int | None:
        """Intelligence after aging penalties (floor 0), or None if unrecorded."""
        return self._effective_attribute(self.intelligence, self.aging_int_penalty)

    @property
    def effective_wisdom(self) -> int | None:
        """Wisdom after aging penalties (floor 0), or None if unrecorded."""
        return self._effective_attribute(self.wisdom, self.aging_wis_penalty)

    @property
    def starting_coin_known(self) -> bool:
        """False while a Rich character's starting coin is "Consult DM".

        wealth.md's Rich row reads "Consult DM"; the sheet batch (#749)
        stores that as a null ``starting_coin`` until a Game Master records
        one.
        """
        return self.starting_coin is not None

    @property
    def purse(self) -> Decimal:
        """The coin the character holds (issue #757).

        Starting coin (wealth.md) plus what prior experience paid ("Earn
        money based on skill level", prior-experience.md) plus every coin
        movement since: purchases and Game Master grants. A starting coin
        that is still "Consult DM" counts as none (coordinator's ruling on the
        #757 review): the character has only what prior experience paid and
        what a Game Master gives until one is recorded.
        """
        return (
            Decimal(self.starting_coin or 0)
            + Decimal(self.money_earned)
            + Decimal(self.coin_adjustment)
        )

    @property
    def effective_constitution(self) -> int | None:
        """Constitution after aging penalties (floor 0), or None if unrecorded."""
        return self._effective_attribute(self.constitution, self.aging_con_penalty)

    @property
    def effective_charisma(self) -> int | None:
        """Charisma as play reads it, or None if unrecorded.

        Aging never reaches Charisma (aging.md), so it is the recorded score;
        the property exists so every core attribute has an effective score
        and a reader can walk ``CORE_ATTRIBUTE_FIELDS`` for them.
        """
        return self.charisma

    @property
    def physical(self):
        """Physical: half the sum of effective STR, DEX, and CON, rounded up.

        Reads effective (aged) scores: derived-pools.md says "Effective", and
        the ruling on #773 makes that the rule everywhere but creation-time
        checks. Armour's DEX penalty is not in it (derived-pools.md).
        """
        if self._any_missing("strength", "dexterity", "constitution"):
            return None
        return math.ceil(
            (
                self.effective_strength
                + self.effective_dexterity
                + self.effective_constitution
            )
            / 2
        )

    @property
    def mental(self):
        """Mental: half the sum of effective WIS, INT, and CHA, rounded up.

        Reads effective (aged) scores (ruling on #773). Charisma has no aging
        penalty, so its base value is its effective one.
        """
        if self._any_missing("wisdom", "intelligence", "charisma"):
            return None
        return math.ceil(
            (self.effective_wisdom + self.effective_intelligence + (self.charisma or 0))
            / 2
        )

    @property
    def location_literacy_modifier(self):
        """Penalty on the INT check to be literate, from this character's origin.

        City 0, Village 2, Rural 4 (see
        reference/content/public-rules/characters/location.md). The number is a
        penalty: added to the 3d6 roll, equivalently subtracted from INT.
        Returns None for "Consult DM", for which the rules publish no effects.

        Derived from the current location rather than stored, so a GM who edits
        the origin on the sheet gets the matching check without a second edit.
        """
        return location_literacy_modifier(self.location)

    @property
    def origin_defers_to_game_master(self) -> bool:
        """Whether the rules leave this origin to the Game Master: the row with
        no literacy check (``literacy_modifier`` null; "Consult DM" on the
        public pages), where he rules on literacy (#743) and may say what the
        origin is (#801). The one reading of that row, so no code names it by
        its label (issue #66); an origin the table does not have reads the
        same way, since the rules publish nothing for it either.
        """
        return self.location_literacy_modifier is None

    @property
    def location_literacy_check(self):
        """The literacy check as the sheet prints it, e.g. "3d6 ≤ INT − 2".

        Written in the rulebook's form for a penalized check — the survival save
        prints as "3d6 ≤ CON − 5" — so the penalty reads in the direction it
        cuts rather than looking like a bonus.
        """
        modifier = self.location_literacy_modifier
        if modifier is None:
            # The origin the rules leave to the Game Master, by its own label
            # ("Consult DM" on the public pages), never a typed one (#128).
            return self.location
        return character_rules().literacy_roll.check_text(modifier)

    @property
    def literacy_threshold(self) -> int | None:
        """The highest 3d6 that passes this character's literacy check (#741).

        INT less the origin's penalty. Reads base INT: Spencer's ruling on
        #773 (2026-09-28) makes the creation-time checks, the literacy check
        among them, the one place aging does not reach. The check is "to be
        literate at all", made when the character is made; reading it against
        aged INT would let a character forget how to read.

        Returns:
            The threshold, or None when the origin is "Consult DM" (the rules
            publish no check for it) or INT is not recorded yet.
        """
        modifier = self.location_literacy_modifier
        if modifier is None or self.intelligence is None:
            return None
        return self.intelligence - modifier

    @property
    def is_literate(self) -> bool | None:
        """Whether the character can read: the roll against the check (#741),
        or at "Consult DM" the Game Master's ruling (#743).

        The ruling on #772 (coordinator's, under the standing rule; Spencer
        may overrule). location.md: "This is the check to be literate at all,
        and is separate from the Literacy skill." The glossary used to say of
        the Literacy skill "Without it, you cannot read at all", which the
        check contradicts. The check is the rule for *whether* a character
        reads; the skill is how well: a literate character with no Literacy
        skill reads untrained (the glossary's "Untrained, you roll with the
        attribute modifier alone"), and the skill adds its level to
        deciphering and composing. The glossary now says so, and a drift test
        holds the two pages to this reading.

        Read, never stored: the roll is the record, and this is that roll
        against today's threshold, so a corrected INT re-reads the same dice.
        The origin is different: a player may not change it once the roll is
        made, and a Game Master who changes it -- on the sheet or through the
        Games Master's plan, both of which go through
        ``services.change_field`` -- has the check rolled again against the
        new origin, or cleared for "Consult DM". So no roll is read against an
        origin it was not rolled for.

        "Consult DM" has no check, so there the answer is the Game Master's
        ruling, which is None until he makes one.

        Returns:
            None until the roll is made, and while the threshold is unknown;
            at "Consult DM", None until the Game Master rules.
        """
        if self.origin_defers_to_game_master:
            return self.literacy_ruling
        threshold = self.literacy_threshold
        if self.literacy_roll is None or threshold is None:
            return None
        return self.literacy_roll <= threshold

    @property
    def literacy_result(self) -> str:
        """The literacy row's outcome as the sheet prints it (#741).

        Beside the check itself ("3d6 ≤ INT − 2"), with the numbers:
        "Literate (rolled 9 ≤ 12 − 2)", "Illiterate (rolled 14 > 12 − 2)", or
        against a City check with no penalty "Literate (rolled 9 ≤ 12)".
        "Not rolled" while no roll is stored, except "Roll cleared; the Game
        Master decides" at a "Consult DM" origin once literacy was rolled, and
        "Rolled 9" alone when INT is not recorded. At "Consult DM" a Game
        Master's ruling reads with where it came from, "Literate (Game
        Master's ruling)" (#743). The one rendering: the editor's repaint sets
        this text as the server sends it.
        """
        if self.origin_defers_to_game_master and self.literacy_ruling is not None:
            outcome = "Literate" if self.literacy_ruling else "Illiterate"
            return f"{outcome} ({GAME_MASTER}'s ruling)"
        if self.literacy_roll is None:
            # Rolled once, then cleared by a Game Master's move to "Consult
            # DM", which publishes no check (#741). Anywhere else a missing
            # roll reads as not rolled, though the flag still holds the lock.
            if self.literacy_rolled and self.origin_defers_to_game_master:
                return f"Roll cleared; the {GAME_MASTER} decides"
            return "Not rolled"
        modifier = self.location_literacy_modifier
        if self.is_literate is None or modifier is None:
            return f"Rolled {self.literacy_roll}"
        # The modifier is a penalty, taken off INT (rules.LiteracyRules).
        against = (
            f"{self.intelligence} {signed_term(-modifier)}"
            if modifier
            else f"{self.intelligence}"
        )
        if self.is_literate:
            return f"Literate (rolled {self.literacy_roll} ≤ {against})"
        return f"Illiterate (rolled {self.literacy_roll} > {against})"

    @property
    def literacy_summary(self) -> str:
        """The check and its outcome on one line, for the export and the Games
        Master's sheet (#741), e.g. "3d6 ≤ INT − 2, Literate (rolled 9 ≤ 12 − 2)"."""
        return f"{self.location_literacy_check}, {self.literacy_result}"

    @property
    def background_summary(self) -> str:
        """Origin, provenance and wealth on one line (issue #754).

        Each part nobody rolled or set is marked "(not rolled)", read off the
        ``*_recorded`` flags: "origin Village (not rolled); provenance Commoner
        (Laborer) (not rolled); wealth Moderate, 100 starting coin (not
        rolled)". The Games Master's Characters pane, its state block and the
        note a new session character is introduced with all read this.
        """
        coin = starting_coin_summary(self.starting_coin)
        # A level the table gives no coin (wealth.md's Rich row is "Consult
        # DM") has only a Game Master to set it (FIELD_RULES), so its figure
        # is his (#801).
        if not wealth_gives_coin(self.wealth_level) and self.starting_coin is not None:
            coin = f"{coin} ({GAME_MASTER}'s figure)"
        origin = f"origin {self.location}"
        if self.origin_ruling:
            origin = f"{origin} ({self.origin_ruling}, the {GAME_MASTER}'s ruling)"
        parts = (
            (origin, self.location_recorded),
            (
                f"provenance {social_class_display(self.provenance_class)} "
                f"({self.provenance_detail})",
                self.provenance_recorded,
            ),
            (f"wealth {self.wealth_level}, {coin}", self.wealth_recorded),
        )
        return "; ".join(
            part if recorded else f"{part} (not rolled)" for part, recorded in parts
        )

    @cached_property
    def total_allocated_skill_points(self):
        """Sum of all allocated skill points."""
        if not self.skills:
            return 0
        return sum(self.skills.values())

    @property
    def level(self):
        """Experience level (1-10) derived from total XP."""
        return skill_rules().experience.level_for(self.total_xp)

    @property
    def highest_skill_level(self):
        """Highest skill level among all skills. Uncapped (issue #146).

        The level is read per skill rather than per point total, because Arcane
        buys levels at half the rate (issue #154).
        """
        from .skills import get_skill_level

        if not self.skills:
            return 0
        return max(get_skill_level(pts, name) for name, pts in self.skills.items())

    @property
    def maker_skill_level(self):
        """The Maker Skill's level, for the Craft track's income.

        Whatever craft it was taken for: "maker skill (smith)" is the Maker
        Skill (issue #808).
        """
        from .skills import glossary_skill_level

        return glossary_skill_level(self.skills, "maker skill")

    @property
    def status(self):
        """Return character status string for display."""
        if self.is_deleted and not self.is_alive:
            return "Deleted & Deceased"
        if self.is_deleted:
            return "Deleted"
        if not self.is_alive:
            return "Deceased"
        if not self.is_complete:
            return "Incomplete"
        if self.is_played:
            return "Played"
        return "Ready"

    @property
    def experience_years(self):
        """Years of prior experience this character has actually played.

        Counted from the log rather than stored, so it is right for legacy
        4-year term entries and for the variable-length runs issue #221
        introduced alike -- including a run cut short by death. Entries with a
        malformed ``years`` value contribute nothing rather than raising.
        """
        total = 0
        for entry in self.experience_log or []:
            if not isinstance(entry, dict):
                continue
            years = entry.get("years")
            if isinstance(years, list):
                total += len(years)
        return total

    @property
    def fatal_survival_check(self):
        """The survival check that killed this character, or ``None``.

        Only an experience-term death has one: the last term of the
        ``experience_log`` ended with ``alive: False``, and its final year's
        ``survival_check`` is the fatal roll (issue #175). A DM-marked death,
        a living character, or an empty log all return ``None``.
        """
        if self.is_alive or not self.experience_log:
            return None
        last_term = self.experience_log[-1]
        if last_term.get("alive", True):
            return None
        years = last_term.get("years") or []
        if not years:
            return None
        return years[-1].get("survival_check")

    @property
    def status_css_class(self):
        """Return CSS class for status badge."""
        if self.is_deleted:
            return "status-deleted"
        if not self.is_alive:
            return "status-dead"
        if not self.is_complete:
            return "incomplete-mark"
        if self.is_played:
            return "status-played"
        return "status-ready"

    # Equipment and encumbrance properties
    @staticmethod
    def _catalog_entry(item: dict) -> dict | None:
        """The catalog record behind a stored equipment entry, if it has one.

        A catalog entry stores only ``item_id``/``quantity``/``in_pack``/
        ``notes`` (see ``equipment_service.build_catalog_equipment_item``);
        its name, weight and category live in the catalog. A custom item
        carries its own and has no record here.
        """
        item_id = item.get("item_id", "")
        if not item_id or item_id == "custom":
            return None
        return get_item(str(item_id))

    def _get_item_weight(self, item):
        """Get weight for an item (catalog or custom)."""
        catalog_item = self._catalog_entry(item)
        if catalog_item:
            catalog_weight = catalog_item.get("weight", 0)
            if catalog_weight > 0:
                return catalog_weight
        # Custom item - use stored weight
        return item.get("weight", 0)

    @property
    def equipment_rows(self) -> list[EquipmentRow]:
        """This character's equipment as display rows, resolved once (issue #633).

        The one place a stored equipment entry becomes something readable.
        The Markdown and PDF exports used to read ``name``/``weight``/
        ``category`` straight off the stored entry, where a catalog item does
        not carry them, and printed every one of them as
        ``Unknown | 0 lbs | -`` -- contradicting the Total Equipment Weight
        two sections above, which was resolved through the catalog all along.
        """
        rows = []
        for item in self.equipment or []:
            catalog_item = self._catalog_entry(item) or {}
            try:
                quantity = int(item.get("quantity", 1))
            except (TypeError, ValueError):
                quantity = 1
            unit_weight = self._get_item_weight(item)
            rows.append(
                EquipmentRow(
                    name=(
                        catalog_item.get("name")
                        or item.get("name")
                        or str(item.get("item_id", ""))
                    ),
                    quantity=quantity,
                    unit_weight=unit_weight,
                    total_weight=unit_weight * quantity,
                    in_pack=bool(item.get("in_pack", False)),
                    equipped=bool(item.get("equipped", False)),
                    category=catalog_item.get("category") or item.get("category") or "",
                    notes=str(item.get("notes", "")),
                )
            )
        return rows

    @cached_property
    def total_equipment_weight(self):
        """Total weight of all equipment."""
        if not self.equipment:
            return 0.0
        total = 0.0
        for item in self.equipment:
            item_weight = self._get_item_weight(item)
            quantity = item.get("quantity", 1)
            total += item_weight * quantity
        return round(total, 1)

    @cached_property
    def pack_weight(self):
        """Weight of items in pack only."""
        if not self.equipment:
            return 0.0
        total = 0.0
        for item in self.equipment:
            if item.get("in_pack", False):
                item_weight = self._get_item_weight(item)
                quantity = item.get("quantity", 1)
                total += item_weight * quantity
        return round(total, 1)

    @cached_property
    def carried_weight(self):
        """Weight currently carried (excludes dropped pack items)."""
        if self.pack_dropped:
            return round(self.total_equipment_weight - self.pack_weight, 1)
        return self.total_equipment_weight

    @property
    def encumbrance_level(self) -> str | None:
        """Encumbrance from carried weight and effective STR, or None (issue #630).

        Effective (aged) STR, per the ruling on #773.

        What a load weighs on a character is priced against their STR, so an
        unrecorded STR leaves the level unknown rather than "unencumbered".
        """
        strength = self.effective_strength
        if strength is None:
            return None
        return equipment_rules().encumbrance.level_for(self.carried_weight, strength)

    @property
    def encumbrance_label(self) -> str | None:
        """The level as the sheet's badge prints it, or None while unknown.

        The canon's key title-cased, the one wording the page renders and the
        repaint after a change paints (issue #75: the two used to capitalise
        differently, which a level key of two words would have shown).
        """
        level = self.encumbrance_level
        return None if level is None else level.title()

    @property
    def encumbrance_badge_classes(self) -> str:
        """The encumbrance badge's classes, by the level's place, not its name.

        ``load-<n>`` for the level's position, lightest first from 1, and
        ``load-heaviest`` beside it for the heaviest level, so the sheet's
        colours follow the loaded canon whatever it calls its levels (issue
        #75); ``unknown`` while the level is (issue #630). The level's own key
        is the badge's text.
        """
        level = self.encumbrance_level
        if level is None:
            return "unknown"
        encumbrance = equipment_rules().encumbrance
        classes = f"load-{encumbrance.keys.index(level) + 1}"
        if level == encumbrance.heaviest.key:
            classes += " load-heaviest"
        return classes

    @property
    def movement_penalty(self):
        """Movement penalty from encumbrance (the default canon's 0, -1, -2 or -4)."""
        return equipment_rules().encumbrance.penalty(self.encumbrance_level)

    @property
    def movement_restrictions(self):
        """List of restricted movement modes from encumbrance and worn armor.

        The most restrictive combination applies: a mode is restricted if
        either encumbrance or an equipped armor piece forbids it.
        """
        return combine_movement_restrictions(
            equipment_rules().encumbrance.restrictions(self.encumbrance_level),
            get_armor_movement_restrictions(self.equipment),
        )

    @property
    def movement_restriction_label(self):
        """Human-readable movement restriction, e.g. 'Cannot Run or Sprint (Chainmail)'.

        Empty string when nothing is restricted.
        """
        restrictions = self.movement_restrictions
        if not restrictions:
            return ""
        label = describe_movement_restrictions(restrictions)
        armor_names = get_restrictive_armor_names(self.equipment)
        if armor_names:
            label += f" ({', '.join(armor_names)})"
        return label

    @property
    def movement_modifier(self) -> int | None:
        """Movement Modifier: CON modifier + STR modifier + DEX modifier.

        Uses effective (post-aging) attributes, per the ruling on #773, and the
        same attribute-modifier table as everything else
        (``skills.calculate_attribute_modifier``). Armour's DEX penalty is not
        in it: movement.md names only the three modifiers, and armour limits
        movement through the modes it forbids (:attr:`movement_restrictions`).
        This is the base modifier the gait formulas add on top of -- it is
        distinct from :attr:`movement_penalty`, the further reduction from
        carrying too much weight.

        None when any of CON, STR or DEX is not recorded yet (issue #630):
        a movement rate derived from attributes nobody has entered would be
        an invented number, not a rules number.
        """
        from .skills import calculate_attribute_modifier

        constitution = self.effective_constitution
        strength = self.effective_strength
        dexterity = self.effective_dexterity
        if constitution is None or strength is None or dexterity is None:
            return None
        return _movement_modifier(
            calculate_attribute_modifier(constitution),
            calculate_attribute_modifier(strength),
            calculate_attribute_modifier(dexterity),
        )

    @property
    def gait_distances(self) -> dict[str, int | None]:
        """Map each of the loaded canon's gaits, fastest first, to hexes or None.

        None means the gait is unusable: forbidden by encumbrance or worn
        armor (:attr:`movement_restrictions`). A level with a walk limit (the
        default canon's Overloaded, "Walk only, 1 hex max") caps the slowest
        gait at it instead of the normal formula.

        Every gait is None when :attr:`movement_modifier` is (issue #630) --
        the attributes the formulas need are not recorded, so no gait has a
        distance to state.
        """
        modifier = self.movement_modifier
        if modifier is None:
            return dict.fromkeys(equipment_rules().gaits.order)
        return compute_gaits(
            modifier,
            self.movement_penalty,
            self.movement_restrictions,
            walk_limit=equipment_rules().encumbrance.walk_limit(self.encumbrance_level),
        )

    @property
    def gait_readout(self):
        """Gaits as a list of sheet-ready dicts, fastest to slowest.

        Each entry is ``{"key", "label", "distance", "na"}`` -- the template
        loops over this rather than re-deriving the restricted/label state
        itself (following the server-computed-label convention used by
        :attr:`movement_restriction_label`, issue #128). The keys and labels
        are the loaded canon's gait names.
        """
        return [
            {
                "key": gait,
                "label": gait.title(),
                "distance": distance,
                "na": distance is None,
            }
            for gait, distance in self.gait_distances.items()
        ]

    def _item_category(self, item: dict) -> str:
        """An equipment entry's category: the catalog's, or a custom item's own."""
        return entry_category(item)

    def _chosen_index(self, category: str) -> int | None:
        """The entry of ``category`` carried outside the pack whose ``equipped``
        flag is set, or None when nobody has chosen one."""
        return next(
            (
                index
                for index in self._carried_indices(category)
                if (self.equipment or [])[index].get("equipped")
            ),
            None,
        )

    def _held_index(self, category: str) -> int | None:
        """The entry of ``category`` in hand: the one chosen, else the first carried.

        Only an item carried outside the pack can be in hand -- a packed one is
        slung away, and a dropped pack is not with the character at all. Among
        those, the one whose ``equipped`` flag the player set is in hand;
        without a choice, the first carried. READY WEAPON in action-options.md
        ("Re-sling current, ready new weapon/shield") is the rule: one weapon
        and one shield at a time (issues #804, #846). A weapon used mounted
        only is never the one by default: a Game Master readies it or it stays
        out of the hand (#372).
        """
        chosen = self._chosen_index(category)
        if chosen is not None:
            return chosen
        return next(
            (
                index
                for index in self._carried_indices(category)
                if not barred_on_foot((self.equipment or [])[index])
            ),
            None,
        )

    def _carried_indices(self, category: str) -> list[int]:
        """Indices of the entries of ``category`` carried outside the pack."""
        return [
            index
            for index, item in enumerate(self.equipment or [])
            if self._item_category(item) == category and not item.get("in_pack")
        ]

    @property
    def carries_no_weapon(self) -> bool:
        """Whether the character has no weapon at all: none in hand, none
        carried, none in the pack (issue #524).

        The one meaning of "carries no weapon" on the adventure dashboard: its
        party row and person card read it, and a fighter's card adds what the
        table knows on top (nothing picked up since).
        """
        return not any(
            self._item_category(item) == Weapon.CATEGORY
            for item in self.equipment or []
        )

    def _is_two_handed(self, index: int) -> bool:
        """Whether the entry at ``index`` takes both hands (the catalog's flag)."""
        item = (self.equipment or [])[index]
        return is_two_handed(item.get("item_id", ""))

    @property
    def default_weapon_index(self) -> int | None:
        """The equipment index of the weapon ticked as the default, or None
        (issue #525).

        The tick is the entry's ``equipped`` flag, the one
        :attr:`weapon_in_hand_index` reads first, so the default is what the
        character holds when a fight starts, on both boards, unless they
        cannot fight with it (:attr:`fight_weapon_index`). No fight writes it
        back. With none ticked, that property's own rule chooses.
        """
        return self._chosen_index(Weapon.CATEGORY)

    @property
    def weapon_in_hand_index(self) -> int | None:
        """The equipment index of the weapon in hand, or None (issue #846).

        attack-rolls.md builds the to-hit bonus for one weapon, the one
        swung; the sheet's weapon tiles read this one, the Attack panel
        offers it first, and a fight starts with it when the boards can
        (:attr:`fight_weapon_index`).

        With no default ticked (:attr:`default_weapon_index`), a character
        carrying a shield holds the first one-handed weapon the battle board
        can seat, so a bow listed first does not take the shield's hand; without a shield, or with no such
        weapon, the first weapon carried (coordinator's ruling on the review).
        A custom weapon is not one the board can seat (it seats catalog
        weapons with rollable damage, :func:`board_can_seat_weapon`), so the
        default never names a weapon the board would pass over.
        """
        if self.default_weapon_index is not None:
            return self.default_weapon_index
        first = self._held_index(Weapon.CATEGORY)
        if first is None:
            return None
        if self._carried_indices("shield"):
            for index in self._carried_indices(Weapon.CATEGORY):
                item = (self.equipment or [])[index]
                if not self._is_two_handed(index) and board_can_seat_weapon(item):
                    return index
        return first

    @property
    def fight_weapon_index(self) -> int | None:
        """The equipment index of the weapon a fight starts with, or None for
        bare hands (issue #525).

        The weapon in hand when the boards can fight with it; otherwise the
        first weapon in the inventory they can. The battle board, the
        adventure dashboard and the equipment list's notes all read this.
        """
        equipment = self.equipment or []
        in_hand = self.weapon_in_hand_index
        if in_hand is not None and board_can_seat_weapon(equipment[in_hand]):
            return in_hand
        return next(
            (
                index
                for index, item in enumerate(equipment)
                if board_can_seat_weapon(item)
            ),
            None,
        )

    @property
    def weapon_notes(self) -> dict[int, str]:
        """What the equipment list says beside a weapon, by equipment index
        (issue #525): that no fight can start with it, or that one starts with
        it though it is not the default ticked."""
        said = refusal_words().pages
        notes: dict[int, str] = {}
        for index, item in enumerate(self.equipment or []):
            if self._item_category(item) != Weapon.CATEGORY:
                continue
            if not board_can_fight_with(item.get("item_id", "")):
                notes[index] = said.not_for_the_boards
            elif index == self.fight_weapon_index != self.default_weapon_index:
                notes[index] = said.starts_the_fight
        return notes

    @property
    def weapon_in_hand_is_two_handed(self) -> bool:
        """Whether the weapon in hand takes both hands (the catalog's flag)."""
        index = self.weapon_in_hand_index
        return index is not None and self._is_two_handed(index)

    @property
    def shield_in_use_index(self) -> int | None:
        """The equipment index of the shield in use, or None (issue #804).

        One shield at a time, carried outside the pack, and none beside a
        two-handed weapon. attack-rolls.md's "Shield bonus" is a shield in
        use: every shield in the inventory used to count, stacked, even in a
        dropped pack.
        """
        if self.weapon_in_hand_is_two_handed:
            return None
        return self._shield_carried_index

    @property
    def _shield_carried_index(self) -> int | None:
        """The equipment index of the shield carried ready, or None: the one in
        use, or the one that would be with the weapon in hand out of the way."""
        return self._held_index("shield")

    @property
    def shield_idle_reason(self) -> str:
        """Why no carried shield counts, or "" (issue #804).

        Readying a two-handed weapon puts the shield out of use without a
        refusal, so the shield's row says why its stops went away.
        """
        if self.weapon_in_hand_is_two_handed and self._carried_indices("shield"):
            return refusal_words().models.shield_beside_two_handed
        return ""

    def _sum_armor_field(
        self, base_field: str, mod_field: str, *, include_modifiers: bool = True
    ) -> int:
        """Sum base+mod for a field across equipped armor and the shield in use
        (:attr:`shield_in_use_index`, issue #804)."""
        return self._sum_armor_field_with(
            self.shield_in_use_index,
            base_field,
            mod_field,
            include_modifiers=include_modifiers,
        )

    def _sum_armor_field_with(
        self,
        shield_index: int | None,
        base_field: str,
        mod_field: str,
        *,
        include_modifiers: bool = True,
    ) -> int:
        """Sum base+mod for a field across equipped armor and one shield.

        Armour counts only when worn, equipped and out of the pack
        (:func:`characters.equipment.is_worn_armour`, issue #869). Custom items
        (no catalog entry) use their stored base value.

        Args:
            shield_index: The equipment index of the one shield that counts,
                or None for no shield.
            base_field: The item's own number, e.g. ``"stops"``.
            mod_field: The per-item modifier a Game Master may grant, e.g.
                ``"stops_mod"`` (issue #752).
            include_modifiers: False sums the base numbers alone, which is
                what the battle board seats (see :class:`BoardProtection`).
        """
        if not self.equipment:
            return 0
        total = 0
        for index, item in enumerate(self.equipment):
            modifier = item.get(mod_field, 0) if include_modifiers else 0
            category = self._item_category(item)
            if category == "armor" and not is_worn_armour(item):
                continue
            if category == "shield" and index != shield_index:
                continue
            if category not in ("armor", "shield"):
                continue
            total += own_number(item, base_field) + modifier
        return total

    @property
    def board_protection(self) -> BoardProtection:
        """What the battle board seats of the armour and the shield (#373)."""
        shield_index = self._shield_carried_index
        shield = None if shield_index is None else (self.equipment or [])[shield_index]
        dexterity = self._board_dexterity_with(shield_index)
        unshielded = self._board_dexterity_with(None)
        return BoardProtection(
            dexterity=dexterity,
            stops=self._sum_armor_field_with(
                shield_index, STOPS_FIELD, "stops_mod", include_modifiers=False
            ),
            shield_bonus=(
                0 if shield is None else get_shield_bonus(shield.get("item_id", ""))
            ),
            shield_stops=0 if shield is None else own_number(shield, STOPS_FIELD),
            # What DEX would be without the shield is what it goes back to, so
            # a penalty that DEX was too low to pay in full is not repaid.
            shield_dex_penalty=(
                0 if dexterity is None or unshielded is None else dexterity - unshielded
            ),
        )

    def _board_dexterity_with(self, shield_index: int | None) -> int | None:
        """Combat DEX under the armour worn and one shield, no modifiers.

        Args:
            shield_index: The equipment index of the shield, or None for none.
        """
        effective = self.effective_dexterity
        if effective is None:
            return None
        penalty = self._sum_armor_field_with(
            shield_index, "dex_penalty", "dex_mod", include_modifiers=False
        )
        return max(0, effective + penalty)

    @property
    def combat_dexterity_without_modifiers(self) -> int | None:
        """:attr:`combat_dexterity` with the armour's own DEX penalty only.

        Under the shield the sheet has in use. The battle board may fight with
        another: it seats a weapon the sheet doesn't have in hand when it can't
        seat that one, and the weapon may change, so it takes its DEX from
        :attr:`board_protection` (#373). :class:`BoardProtection` says why no
        modifier counts (issue #752).
        """
        return self._board_dexterity_with(self.shield_in_use_index)

    @property
    def armor_dex_penalty(self):
        """Total DEX penalty from equipped armor and shields."""
        return self._sum_armor_field("dex_penalty", "dex_mod")

    @property
    def armor_stops(self):
        """Total stops from equipped armor and shields."""
        return self._sum_armor_field(STOPS_FIELD, "stops_mod")

    def _sum_weapon_mod(self, mod_field: str) -> int:
        """A modifier of the weapon in hand, or 0 with none (issue #846).

        attack-rolls.md builds a swing's bonus from the one weapon swung, so
        the tiles read the weapon in hand (:attr:`weapon_in_hand_index`).
        They used to add up every weapon carried, a figure no swing gets.
        """
        index = self.weapon_in_hand_index
        if index is None:
            return 0
        return int((self.equipment or [])[index].get(mod_field, 0) or 0)

    @property
    def weapon_to_hit_mod(self):
        """The to-hit modifier of the weapon in hand."""
        return self._sum_weapon_mod("to_hit_mod")

    @property
    def weapon_damage_mod(self):
        """The damage modifier of the weapon in hand."""
        return self._sum_weapon_mod("damage_mod")

    @property
    def weapon_critical_mod(self):
        """The critical modifier of the weapon in hand."""
        return self._sum_weapon_mod("critical_mod")

    @property
    def weapon_strength_damage_bonus(self) -> int | None:
        """What a blow with the weapon in hand adds to its damage from STR.

        attack-rolls.md, STR and Damage (issue #293): STR on the attribute
        ladder, a dagger's or rapier's the larger of STR and combat DEX, a
        crossbow's nothing; bare hands (no weapon in hand) and a weapon whose
        damage is not a roll add nothing either. The Attack panel adds the
        same number, through the same :func:`characters.attack.blow_damage_bonus`.
        None when STR or DEX is not recorded (issue #630).
        """
        from .attack import blow_damage_bonus

        strength = self.effective_strength
        combat_dexterity = self.combat_dexterity
        if strength is None or combat_dexterity is None:
            return None
        index = self.weapon_in_hand_index
        item_data = (
            None
            if index is None
            else self._catalog_entry((self.equipment or [])[index])
        )
        return blow_damage_bonus(
            item_data, strength=strength, combat_dexterity=combat_dexterity
        ).value

    @property
    def lightest_load_limit(self) -> str | None:
        """The most the lightest level carries, as the sheet prints it.

        STR times the lightest level's multiplier (STR itself in the default
        canon), through :func:`characters.equipment.format_pounds`: the
        carrying capacity the encumbrance bar prints beside the load (issues
        #763 and #75). None when STR is not recorded, or when the lightest
        level is the only one and so carries any weight.
        """
        thresholds = self.encumbrance_thresholds
        if not thresholds:
            return None
        return format_pounds(next(iter(thresholds.values())))

    @property
    def encumbrance_thresholds(self) -> dict[str, float] | None:
        """The most each encumbrance level carries, in pounds, by level key.

        Every level with a multiplier (all but a heaviest that catches every
        weight the others do not): STR times the level's multiplier, rounded
        to one decimal, lightest first. None when STR is not recorded (issue
        #630): every threshold is a multiple of STR, so there is nothing to
        state. Effective (aged) STR, per the ruling on #773.
        """
        str_val = self.effective_strength
        if str_val is None:
            return None
        return {
            level.key: round(str_val * level.max_multiplier, 1)
            for level in equipment_rules().encumbrance.levels
            if level.max_multiplier is not None
        }


# Editable character fields - all fields except user, created_at, and dice_log.
# Lives here (not views.py) because character_import shares it too, and
# because it and clean_field_value() above are the single source of truth
# for what a single-field edit or an import may write (issue #89).
CHARACTER_FIELDS = {
    "name",
    # A player's people and the Game Master's Dragonborn secret (#810), and
    # his ruling at a "Consult DM" origin (#801).
    "people",
    "is_dragonborn",
    "origin_ruling",
    *CHARACTER_ATTRIBUTE_FIELDS,
    "appearance_roll",
    "height_roll",
    "weight_roll",
    "fatigue_roll",
    "provenance_class",
    "provenance_detail",
    "location",
    "wealth_level",
    "starting_coin",
    "total_xp",
}


def character_has_field(name: str) -> bool:
    """Whether ``Character`` has a model field called ``name``."""
    return any(field.name == name for field in Character._meta.local_fields)


#: The cells the sheetrules batch's fields bring (#801, #810): the Game
#: Master's ruling on a "Consult DM" origin, the character's people, and the
#: Game Master's secret that a character is Dragonborn. Named here, additive,
#: and joined to CHARACTER_FIELDS only where the model carries the field, so
#: this holds with and without that batch's migration 0022.
SHEET_RULES_CELL_FIELDS: tuple[str, ...] = ("origin_ruling", "people", "is_dragonborn")
CHARACTER_FIELDS |= {
    name for name in SHEET_RULES_CELL_FIELDS if character_has_field(name)
}
# Fields that must be integers, and their upper bounds. Each bound matches
# that field's actual model type rather than one flat number — attributes and
# fatigue_roll are PositiveSmallIntegerFields (32767, the DB's smallint
# limit), while starting_coin and total_xp are 32-bit PositiveIntegerFields
# (2147483647, Postgres's int4 limit). Applying the smallint cap to the
# latter two used to make manual XP correction impossible past level 6-7
# (512,000 XP at level 10) once add-term pushed total_xp over 32,767 (#136).
# This is the single source of truth for both the single-field edit endpoint
# and character_import's validation.
MAX_SMALLINT_FIELD_VALUE = 32767
MAX_INT_FIELD_VALUE = 2147483647
CHARACTER_INT_FIELD_MAX = {
    **dict.fromkeys(CHARACTER_ATTRIBUTE_FIELDS, MAX_SMALLINT_FIELD_VALUE),
    # The column's ceiling; the dice the roll is made of hold it far lower
    # (character_int_field_maximum, #653).
    "fatigue_roll": MAX_SMALLINT_FIELD_VALUE,
    "starting_coin": MAX_INT_FIELD_VALUE,
    "total_xp": MAX_INT_FIELD_VALUE,
    # The wounds carried (issue #751). Not in CHARACTER_FIELDS, so the
    # single-field editor never takes them; the bounds are for an import,
    # which carries them so a round trip keeps a hurt character hurt.
    "fatigue_damage": MAX_SMALLINT_FIELD_VALUE,
    "body_damage": MAX_SMALLINT_FIELD_VALUE,
    "mana_spent": MAX_SMALLINT_FIELD_VALUE,
    "mana_owed": MAX_SMALLINT_FIELD_VALUE,
    # The counts the rules derive (issue #940): written by a run of years, an
    # XP change or a Game Master's grant, never by the single-field editor.
    # Bounded here for an import, like the wounds above, so the import holds
    # them to their columns on SQLite as it does on Postgres.
    "age": MAX_SMALLINT_FIELD_VALUE,
    "experience_terms": MAX_SMALLINT_FIELD_VALUE,
    "free_skill_points": MAX_SMALLINT_FIELD_VALUE,
    "free_spell_points": MAX_SMALLINT_FIELD_VALUE,
    "skill_points_owed": MAX_INT_FIELD_VALUE,
    "money_earned": MAX_INT_FIELD_VALUE,
}
CHARACTER_INT_FIELDS = set(CHARACTER_INT_FIELD_MAX)
# Integer fields whose empty value means something: a Rich character's coin is
# "Consult DM" until a Game Master sets it (issue #749), so it exports as null
# and must import as null.
CHARACTER_NULLABLE_INT_FIELDS = {"starting_coin"}
# Minimum values for CHARACTER_INT_FIELDS, keyed per-field like
# CHARACTER_INT_FIELD_MAX above -- not every field's floor is the same. The
# six core attributes carry an explicit MinValueValidator(1) in
# ATTRIBUTE_VALIDATORS above: 0 STR isn't a valid character. The Fatigue roll
# floors at the lowest its dice can roll (#653) and the age at the starting
# age (#958), each the canon's: they have no entry here, so a direct read of
# either raises, and character_int_field_minimum reads the rule when asked.
# Every other int field here is a plain
# Positive(Small)IntegerField with no such validator, so 0 is genuinely
# storable and must round-trip. This used to be a flat
# "everything but starting_coin needs >=1" rule, which rejected a
# freshly-created character's total_xp=0 on its own export->import round trip
# (#164) even though 0 is the field's default.
MIN_ATTRIBUTE_VALUE = 1
CHARACTER_INT_FIELD_MIN = {
    **dict.fromkeys(CHARACTER_ATTRIBUTE_FIELDS, MIN_ATTRIBUTE_VALUE),
    "starting_coin": 0,
    "total_xp": 0,
    "fatigue_damage": 0,
    "body_damage": 0,
    "mana_spent": 0,
    "mana_owed": 0,
    "experience_terms": 0,
    "free_skill_points": 0,
    "free_spell_points": 0,
    "skill_points_owed": 0,
    "money_earned": 0,
}


def character_int_field_minimum(field: str) -> int:
    """The lowest value ``field`` may hold, the canon's rules applied.

    :data:`CHARACTER_INT_FIELD_MIN` holds what the column can store; the
    Fatigue roll's floor is the lowest its dice can roll and the age's is the
    starting age, read from the loaded canon when asked (issue #59).

    Args:
        field: A key of :data:`CHARACTER_INT_FIELD_MIN`.
    """
    rules = character_rules()
    if field == "fatigue_roll":
        return rules.fatigue_roll.minimum
    if field == "age":
        return rules.age.starting
    return CHARACTER_INT_FIELD_MIN[field]


def character_int_field_maximum(field: str) -> int:
    """The highest value ``field`` may hold, the canon's rules applied.

    :data:`CHARACTER_INT_FIELD_MAX` holds what the column can store; the
    Fatigue roll's ceiling is the highest its dice can roll (#653), read from
    the loaded canon when asked (issue #59).

    Args:
        field: A key of :data:`CHARACTER_INT_FIELD_MAX`.
    """
    if field == "fatigue_roll":
        return character_rules().fatigue_roll.maximum
    return CHARACTER_INT_FIELD_MAX[field]


# Max lengths for string fields, read off the model's own columns so the
# edit endpoint and the import cannot drift from them (issue #928).
CHARACTER_STRING_MAX_LENGTHS: dict[str, int] = {
    field_name: column_length(Character, field_name)
    for field_name in (
        "name",
        "appearance_roll",
        "height_roll",
        "weight_roll",
        "provenance_class",
        "provenance_detail",
        "location",
        "wealth_level",
        "origin_ruling",
        "people",
    )
}
# The fields that hold a row of a canon table, by the table in
# ``CharacterRules`` whose labels they may hold (issue #66). provenance_detail
# holds a row of whichever detail table the social class names, so it is not
# here; the system check that the labels fit the columns reads all four.
CHARACTER_TABLE_FIELDS: dict[str, str] = {
    "provenance_class": "social_class",
    "location": "location",
    "wealth_level": "wealth",
}
# Fields restricted to options of the model's own, which no canon changes.
CHARACTER_CHOICE_FIELDS: dict[str, dict[str, str]] = {
    "people": dict(Character.PEOPLES),
    "is_dragonborn": {"False": "No", "True": "Yes"},
}


def character_field_options(field: str) -> dict[str, str] | None:
    """The values ``field`` may hold, each with the label the sheet shows.

    The one statement of a restricted field's options: ``clean_field_value``
    refuses anything else, the sheet's select lists them, and the Games
    Master's executor spells a stated value as one of them. The table fields
    (:data:`CHARACTER_TABLE_FIELDS`) take the loaded canon's rows, so a canon
    that renames a row renames the option everywhere (issue #66); the
    model's own fields take :data:`CHARACTER_CHOICE_FIELDS`.

    Args:
        field: A ``Character`` field name.

    Returns:
        Stored value to shown label, or ``None`` for a field not restricted
        to a set of values.
    """
    table_name = CHARACTER_TABLE_FIELDS.get(field)
    if table_name is None:
        return CHARACTER_CHOICE_FIELDS.get(field)
    labels = getattr(character_rules(), table_name).labels
    if field == "provenance_class":
        return {label: social_class_display(label) for label in labels}
    return {label: label for label in labels}


# Yes-or-no fields, coerced from the strings and booleans a request or an
# import carries (#810).
CHARACTER_BOOLEAN_FIELDS = {"is_dragonborn"}


def characters_visible_to(user):
    """The Character rows ``user`` may READ: their own, any public one, or
    all of them for a DM/admin.

    The one statement of the app's character-visibility rule (the editor
    view, the character list, the exports, and the battle setup's
    saved-character picker all ask through it). Soft-deleted rows are out
    for everyone — the deleted list and restore endpoints are the
    deliberate exceptions and query for themselves.

    Visibility is a READ scope only. A public character (issue #273) is
    readable by every registered user, but writing to one still goes
    through ``common.helpers._can_edit_object`` (owner or DM/admin), which
    this widening never touches.

    "Registered" is now load-bearing rather than incidental: since issue
    #305 an unauthenticated visitor can reach the arena, so this function
    can be asked about ``AnonymousUser``, and the answer is nothing at all.
    Public means public to accounts, not to the internet — and the naive
    fall-through would have been worse than wrong, since ``Q(user=user)``
    with an anonymous user is not a query this rule ever meant to run.
    """
    if not getattr(user, "is_authenticated", False):
        return Character.objects.none()
    queryset = Character.objects.filter(is_deleted=False)
    if not user.can_manage_users:
        queryset = queryset.filter(models.Q(user=user) | models.Q(is_public=True))
    return queryset
