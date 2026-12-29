"""The one place a character changes (issue #571).

Every change to a saved character goes through here: the character editor's
endpoints, the importer and the Games Master. Each call locks the row
(``SELECT ... FOR UPDATE``), re-reads it, applies the change through the
rules, saves it and appends a line to its change history, all in one
transaction.

The rules themselves are the ``apply_*`` functions. They change a
``Character`` instance in memory and never save, so a caller holding a
character that is not a row yet (the Games Master's JSON draft, until it is
retired) prices a change by the same arithmetic as the editor.

Who may make a change is the caller's to decide and pass in:

* ``authorize`` is called with the locked row before anything changes, and
  raises :class:`~django.core.exceptions.PermissionDenied` to refuse;
* ``is_game_master`` lifts the limits a player is held to (issue #404);
* ``actor`` is who made the change, for the history and the "played" flag.

What nobody may do is decided here: a dead character's record takes no change
the rules govern, from a player or a Game Master, until a Game Master brings
the character back (issue #932). :func:`changing` refuses one on every path;
the few changes that may touch the dead name why (:class:`DeadCharacterWrite`).
"""

from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Protocol

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import F, Q, QuerySet
from django.utils import timezone
from tarmar_engine.engine import SURVIVAL_SAVE_DICE

from accounts.models import User
from battle.magic_rules import magic_schools
from battle.models import Battle, BattleCombatant
from battle.wording import words as battle_words
from common.roles import AI_GAME_MASTER, GAME_MASTER
from common.signed_numbers import signed, signed_term

from .constants import (
    CHARACTER_ATTRIBUTE_FIELDS,
    MAX_DEATH_CAUSE_LENGTH,
    MAX_EQUIPMENT_QUANTITY,
    PROVENANCE_FIELDS,
    too_long,
)
from .dice import (
    FATIGUE_LOG_LABEL,
    LITERACY_LOG_LABEL,
    Roller,
    dice_log_line,
    dice_log_text,
    is_point_buy_log_line,
    literacy_check_text,
    location_effects,
    location_skill_choices,
    point_buy_log_line,
    roll_appearance_logged,
    roll_attribute_logged,
    roll_d6_logged,
    roll_d100,
    roll_demon_die_logged,
    roll_dice_logged,
    roll_expression,
    roll_literacy_logged,
    roll_location_logged,
    roll_provenance_logged,
    roll_wealth_logged,
    starting_coin_for_wealth,
    wealth_gives_coin,
)
from .equipment import get_item_name
from .equipment_rules import equipment_catalog
from .equipment_service import custom_equipment_item
from .models import (
    CHARACTER_FIELDS,
    CHARACTER_INT_FIELD_MAX,
    DIE_ROLL_FIELDS,
    MAX_DICE_LOG_LINES,
    Character,
    CurrentCondition,
    mana_pool_text,
)
from .purse import (
    PurseError,
    catalog_price,
    charge_for_catalog_item,
    charge_for_custom_item,
    charge_for_more_of_custom_item,
    hold_purchase_to_wealth,
)
from .refusal_words import ServicesWords, refusal_words, unknown_starting_coin
from .rules import (
    D6_FACES,
    DiceRollRules,
    character_rules,
    game_master_origins_in_words,
)
from .skill_rules import skill_rules
from .skills import (
    MAX_EXPERIENCE_YEARS_PER_RUN,
    MAX_SKILL_POINTS,
    RANDOM_TRACK_KEY,
    calculate_skill_points_from_xp,
    calculate_skill_points_in_range,
    format_skill_level,
    get_random_track,
    glossary_skill,
    is_game_master_started,
    normalize_skill_name,
    simulate_experience_years,
    skill_name_refusal,
    specialised_skill_for_granted,
    split_specialised_skill,
    track_keys,
)
from .weapon_skill import adds_to_attacks

#: The refusal the Games Master can put right itself, in the same turn, by
#: recording the attributes it was given before the years (issue #457).
REFUSAL_ATTRIBUTES_NOT_RECORDED = "attributes_not_recorded"

#: Who a history line names when no user made the change.
UNATTRIBUTED = "system"


# ---------------------------------------------------------------------------
# Who may set each field (issue #748). One table, read by the field-update
# service, the sheet's cell tags and the equipment endpoints, so the page and
# the server cannot disagree about what a player may type.
# ---------------------------------------------------------------------------


class FieldAuthor(StrEnum):
    """Who may set a character's value as an edit.

    The standing rule (#404, Spencer's rulings of 2026-09-28): players are held
    to the rules exactly, and a Game Master (``can_manage_users``) may override.

    * ``PLAYER``: the rules let the player choose it (within their limits);
      a Game Master may too.
    * ``GAME_MASTER``: the dice or play decide it. A player reaches it only
      through a roll control or a rules service (years of experience, the
      skill workbench); only a Game Master sets it by hand.
    * ``NOBODY``: bookkeeping or derived from other values; no one sets it
      as an edit.
    """

    PLAYER = "player"
    GAME_MASTER = "game_master"
    NOBODY = "nobody"


@dataclass(frozen=True)
class FieldRule:
    """Who may set one value, and what a refused player is told.

    Attributes:
        author: Who may set it.
        explanation: For a Game-Master-only value, what :attr:`reason` says:
            the words, or a builder for words that state a number the
            loaded canon holds, called each time it is read (issue #68).
            Empty for the other two kinds.
    """

    author: FieldAuthor
    explanation: str | Callable[[], str] = ""

    @property
    def reason(self) -> str:
        """The persistent note the sheet prints beside a Game-Master-only
        value for a player, and the refusal a player's field update gets."""
        if callable(self.explanation):
            return self.explanation()
        return self.explanation


def _player() -> FieldRule:
    return FieldRule(FieldAuthor.PLAYER)


def _game_master(reason: str | Callable[[], str]) -> FieldRule:
    return FieldRule(FieldAuthor.GAME_MASTER, reason)


def _nobody() -> FieldRule:
    return FieldRule(FieldAuthor.NOBODY)


#: Fields whose value a player must never read, in the history either (#810).
SECRET_FIELDS: frozenset[str] = frozenset({"is_dragonborn"})
#: The history's field for a change to one of them; its note is the
#: services words' ``secret_history_note``.
SECRET_HISTORY_FIELD = "game_master_note"


def _attribute_reason() -> str:
    """Why a player may not change a recorded score: how scores are made.

    The canon's attribute dice and point-buy total (issue #68).
    """
    rules = character_rules()
    return refusal_words().services.field_attribute.format(
        dice=rules.attribute_roll.dice, points=rules.attributes.point_buy.total
    )


def _fatigue_roll_reason() -> str:
    """Why a player may not change the Fatigue roll, with the canon's dice."""
    return refusal_words().services.field_fatigue_roll.format(
        dice=character_rules().fatigue_roll.dice
    )


def _literacy_roll_reason() -> str:
    """Why a player may not change the literacy roll, with the canon's dice."""
    return refusal_words().services.field_literacy_roll.format(
        dice=character_rules().literacy_roll.dice
    )


def _origin_ruling_reason() -> str:
    """Why a player may not set the Game Master's ruling on an origin (#801).

    Names the origins the canon leaves to the Game Master, read off its
    location table as the Games Master's words do (issue #151), not typed.
    """
    words = refusal_words().services
    origins = game_master_origins_in_words(character_rules())
    if not origins:
        return words.origin_ruling_no_origin
    return words.origin_ruling_game_master_only.format(origin=origins)


def _said(pick: Callable[[ServicesWords], str]) -> Callable[[], str]:
    """A field reason read from the configured words each time it is asked
    (``config/characters-refusals.toml``, issue #85), never once at import."""
    return lambda: pick(refusal_words().services)


#: Reasons more than one field gives.
_PROVENANCE_REASON = _game_master(_said(lambda said: said.field_provenance))
_DEATH_REASON = _game_master(_said(lambda said: said.field_death))
_POOLS_REASON = _game_master(_said(lambda said: said.pools_game_master_only))


#: Every stored field of ``Character`` and who may set it (issue #748). A test
#: walks the model and holds this table to it, so a new field has to be decided
#: here before the suite passes.
FIELD_RULES: Mapping[str, FieldRule] = MappingProxyType(
    {
        # Identity and bookkeeping.
        "id": _nobody(),
        "user": _nobody(),
        "created_at": _nobody(),
        "is_played": _nobody(),
        "history": _nobody(),
        "combat_log": _nobody(),
        "dice_log": _nobody(),
        # The cap's count, and the two records a roll or a bought score
        # writes beside its dice-log line (issue #157).
        "dice_log_lines_dropped": _nobody(),
        "scores_bought": _nobody(),
        "rolled_fields": _nobody(),
        # The pools the last survival save was rolled against (issue #228):
        # written by the save and cleared when the pools move; carried over
        # only by a Game Master's import.
        "last_survival_save_pools": _nobody(),
        "last_survival_save_at": _nobody(),
        # What a player's import dropped (#744): written by the import,
        # cleared by the dismiss control.
        "import_notice": _nobody(),
        # Set by the delete and restore endpoints, not as an edit of the sheet.
        "is_deleted": _nobody(),
        "deleted_at": _nobody(),
        # The player's own choices.
        "name": _player(),
        "is_public": _player(),
        # attributes.md: "Height: Choose or roll 1d6"; "Base weight is
        # player's choice between 8 and 13 stones (or roll 1d6)". Fixed for a
        # player once rolled (#948, can_set_field).
        "height_roll": _player(),
        "weight_roll": _player(),
        # location.md: "Roll percentile dice or choose". Fixed for a player
        # once rolled (#970, can_set_field), and a chosen one once literacy
        # is rolled (#741, can_change_origin).
        "location": _player(),
        # Where free points go, through the skill workbench (allocation holds
        # a player to the points earned and to the glossary's skills, #862).
        "skills": _player(),
        # Picking catalog items, packing them, dropping the pack. An item's
        # modifiers are the Game Master's (ITEM_MODIFIER_RULE, issue #752).
        "equipment": _player(),
        "pack_dropped": _player(),
        # Rolled or awarded.
        **dict.fromkeys(CHARACTER_ATTRIBUTE_FIELDS, _game_master(_attribute_reason)),
        "appearance_roll": _game_master(_said(lambda said: said.field_appearance_roll)),
        "fatigue_roll": _game_master(_fatigue_roll_reason),
        "literacy_roll": _game_master(_literacy_roll_reason),
        # The Game Master's word at "Consult DM", which has no check (#743).
        "literacy_ruling": _game_master(
            _said(lambda said: said.literacy_ruling_game_master_only)
        ),
        # What an origin left to the Game Master is (#801): his word again.
        "origin_ruling": _game_master(_origin_ruling_reason),
        # A people is the player's choice; nobody rolls one (#810).
        "people": _player(),
        # The Game Master's secret (#810), never the player's to set or see.
        "is_dragonborn": _game_master(
            _said(lambda said: said.dragonborn_game_master_only)
        ),
        # Written by the first battle seat or played turn, never by hand (#803).
        "entered_play_at": _nobody(),
        # What a lowered XP could not take back; the next XP pays it (#769).
        "skill_points_owed": _nobody(),
        **dict.fromkeys(PROVENANCE_FIELDS, _PROVENANCE_REASON),
        "wealth_level": _game_master(_said(lambda said: said.field_wealth_level)),
        "starting_coin": _game_master(_said(lambda said: said.field_starting_coin)),
        "total_xp": _game_master(_said(lambda said: said.field_total_xp)),
        "age": _game_master(_said(lambda said: said.field_age)),
        "free_skill_points": _game_master(
            _said(lambda said: said.field_free_skill_points)
        ),
        "is_alive": _DEATH_REASON,
        "death_cause": _DEATH_REASON,
        # What fights left the character (issue #751, and spent mana by the
        # coordinator's ruling): written by a fight that writes to records
        # (record_fight) and set by a Game Master (set_current_pools); not a
        # sheet field edit for anyone, so they are not in CHARACTER_FIELDS.
        "fatigue_damage": _POOLS_REASON,
        "body_damage": _POOLS_REASON,
        "mana_spent": _POOLS_REASON,
        # Mana borrowed and not paid back (tarmar-engine #28): only a fight's
        # result writes it, and a Game Master settles it, as for mana spent.
        "mana_owed": _POOLS_REASON,
        # Written by the rules as a consequence of something else.
        "provenance_recorded": _nobody(),
        "location_recorded": _nobody(),
        "origin_skill": _nobody(),
        "wealth_recorded": _nobody(),
        "literacy_rolled": _nobody(),
        # The Mana Pool's maximum: the Magic track's Spell Points, and what a
        # Game Master grants through characters.magic.grant_mana (#774).
        "free_spell_points": _game_master(
            _said(lambda said: said.field_free_spell_points)
        ),
        # The spells known: a player puts free skill points into one through
        # characters.magic.learn_spell, as into a skill; never a field update
        # (spells is not in CHARACTER_FIELDS). #774.
        "spells": _player(),
        # The caster's school (issue #18): rolled once on the canon's table and
        # chosen from the row it lands on, through the school roll and
        # characters.magic.choose_school; never a field update.
        "magic_school_roll": _game_master(
            _said(lambda said: said.field_magic_school_roll)
        ),
        "magic_school": _game_master(_said(lambda said: said.field_magic_school)),
        # Moves only through characters.purse.move_coin: purchases, and a
        # Game Master giving or taking coin (#757).
        "coin_adjustment": _game_master(_said(lambda said: said.field_coin_adjustment)),
        "experience_terms": _nobody(),
        "experience_log": _nobody(),
        "money_earned": _nobody(),
        "aging_str_penalty": _nobody(),
        "aging_dex_penalty": _nobody(),
        "aging_int_penalty": _nobody(),
        "aging_wis_penalty": _nobody(),
        "aging_con_penalty": _nobody(),
    }
)

#: What the sheet's field update takes from a player: the fields it edits
#: (``CHARACTER_FIELDS``) that a player may set.
PLAYER_UPDATE_FIELDS: frozenset[str] = frozenset(
    name for name in CHARACTER_FIELDS if FIELD_RULES[name].author is FieldAuthor.PLAYER
)

#: What it takes from a Game Master: every field it edits, as before #748.
GAME_MASTER_UPDATE_FIELDS: frozenset[str] = frozenset(CHARACTER_FIELDS)


def update_fields_for(*, is_game_master: bool) -> frozenset[str]:
    """The fields this asker may set through the sheet's field update.

    The view refuses anything else and the sheet renders anything else
    read-only (``characters.templatetags.character_fields``), from this one
    answer.

    Args:
        is_game_master: Whether the asker is a Game Master (``can_manage_users``).
    """
    return GAME_MASTER_UPDATE_FIELDS if is_game_master else PLAYER_UPDATE_FIELDS


def field_refusal(field_name: str) -> str:
    """What a player is told about a field they may not set.

    Args:
        field_name: A field of ``Character``.

    Returns:
        The field's reason, or a plain one for a field nobody sets by hand.
    """
    rule = FIELD_RULES.get(field_name)
    if rule is not None and rule.reason:
        return rule.reason
    if field_name in ROLL_FIXED_REASONS:
        # A player's own field, refused only once a roll is recorded (#948,
        # #970).
        return roll_fixed_reason(field_name)
    return refusal_words().services.nobody_sets.format(field=field_name)


def can_set_field(
    character: Character, field_name: str, *, is_game_master: bool
) -> bool:
    """Whether this asker may set this field on this character now.

    The role's list (:func:`update_fields_for`), plus two exceptions the
    rules make for a player. An attribute nobody has recorded yet (a
    character started in a Games Master session, #571) may be bought, held to
    the 65-point buy (:func:`check_point_buy`), and locks once recorded.
    attributes.md: "Players can roll 3d6 to determine each attribute OR
    divide 65 points between the six core attributes". And a height, weight
    or Origin whose roll is on the record is fixed (:func:`field_rolled`,
    issues #948, #970).

    Args:
        character: The character, as it stands.
        field_name: A field of ``Character``.
        is_game_master: Whether the asker is a Game Master.
    """
    if (
        field_name in ROLL_FIXED_REASONS
        and not is_game_master
        and field_rolled(character, field_name)
    ):
        return False
    if field_name in update_fields_for(is_game_master=is_game_master):
        return True
    return (
        field_name in CHARACTER_ATTRIBUTE_FIELDS
        and getattr(character, field_name) is None
    )


def check_field_author(
    character: Character, field_name: str, *, is_game_master: bool
) -> None:
    """Refuse a field update this asker may not make (issue #748).

    Raises:
        CharacterChangeError: The field is not this asker's to set now.
    """
    if not can_set_field(character, field_name, is_game_master=is_game_master):
        raise CharacterChangeError(field_refusal(field_name))


def bought_not_rolled_reason() -> str:
    """Why a player who has typed a score may not roll the rest.

    The coordinator's ruling on the #748 review, applying the standing rule;
    the total is the canon's point buy (issue #68).
    """
    total = character_rules().attributes.point_buy.total
    return (
        f"Typed scores committed this character to the {total}-point buy; type "
        f"the rest (the six must total {total}), or ask a {GAME_MASTER}"
    )


def bought_scores(character: Character) -> bool:
    """Whether any of the character's scores were bought rather than rolled.

    attributes.md gives a player the roll "OR" the 65-point buy, not a mix: a
    typed score commits the character to the buy, and the roll is refused for
    the rest (a Game Master may still roll).

    This reads ``Character.scores_bought``, which the creation page's point
    buy and a player's typed score on the sheet (:func:`change_field`) set
    beside the dice-log line they write, and nothing clears (issue #157). A
    player's import never sets it (``FIELD_RULES``: nobody, so the #744
    branch gives the import a fresh character's ``False``); keep it that way,
    or a player could clear the hold by importing and roll the scores they
    had committed to buying.
    """
    return character.scores_bought


def check_point_buy(character: Character, name: str, value: int) -> str:
    """Hold a player's typed attribute to the 65-point buy (issue #748).

    A player types only a score nobody has recorded (:func:`can_set_field`).
    Typed scores are a point buy, so each is 3 to 18 and the six must be able
    to total exactly 65: the ones recorded, this one, and at least 3 and at
    most 18 for each still missing. The last one must make exactly 65.

    Args:
        character: The character, before the change.
        name: The attribute being typed.
        value: The score.

    Returns:
        The dice-log line recording the purchase.

    Raises:
        CharacterChangeError: A score outside what the buy leaves room for.
    """
    check_attribute(name, value, is_game_master=False)
    point_buy = character_rules().attributes.point_buy
    others = [
        getattr(character, other)
        for other in CHARACTER_ATTRIBUTE_FIELDS
        if other != name
    ]
    recorded = sum(score for score in others if score is not None)
    missing_after = sum(1 for score in others if score is None)
    lowest = max(
        point_buy.minimum,
        point_buy.total - recorded - point_buy.maximum * missing_after,
    )
    highest = min(
        point_buy.maximum,
        point_buy.total - recorded - point_buy.minimum * missing_after,
    )
    if lowest > highest:
        # A buyer may not roll the rest (bought_scores), so only a Game Master
        # can finish this character.
        instead = (
            f"ask a {GAME_MASTER} to record the rest"
            if bought_scores(character)
            else "roll the missing ones instead"
        )
        raise CharacterChangeError(
            f"The scores already recorded leave no {point_buy.total}-point buy "
            f"for the rest; {instead}"
        )
    if not lowest <= value <= highest:
        raise CharacterChangeError(
            f"Typed scores are a {point_buy.total}-point buy: with the scores "
            f"recorded, {name} can be {lowest} to {highest}; {value} was given"
        )
    return f"{point_buy_log_line(name, value)} (typed on the sheet)"


#: attributes.md: "Height: Choose or roll 1d6" and "Base weight is player's
#: choice between 8 and 13 stones (or roll 1d6)". A player chooses one face;
#: the chain an exploding height roll can make comes only from the dice or a
#: Game Master (issue #748).
PLAYER_D6_FACES: frozenset[str] = frozenset(
    {"", *(str(face) for face in range(1, D6_FACES + 1))}
)


def player_chosen_face_reasons() -> Mapping[str, str]:
    """Each face a player chooses, and what a player is told outside it.

    The base weight's stones are the canon's ``weight.stones_by_face``, its
    lowest and highest (issue #68); the faces are the d6's.
    """
    stones = character_rules().weight.stones_by_face
    return MappingProxyType(
        {
            "height_roll": "A player chooses one height face, 1 to 6; a longer "
            f"chain comes only from a roll or a {GAME_MASTER}.",
            "weight_roll": "A player chooses one base-weight face, 1 to 6 "
            f"({min(stones)} to {max(stones)} stones).",
        }
    )


#: Why a player may not set a "choose or roll" field once it is rolled. The
#: rules let a player choose or roll each of these: attributes.md, "Height:
#: Choose or roll 1d6" and "Base weight is player's choice between 8 and 13
#: stones (or roll 1d6)"; location.md, "Roll percentile dice or choose".
#: Spencer's ruling on #948, 2026-10-09: "a rolled height or weight is fixed
#: for a player once rolled, as the Fatigue roll and attributes are (#590); a
#: player chooses OR rolls, and a roll is final. A Game Master may change it
#: at any time. The one-roll record applies at creation too." And on #970,
#: 2026-10-10: "a rolled Origin is fixed for a player once rolled, the same
#: rule as #948". Provenance and wealth are not here: a player never chooses
#: them (Spencer's rulings on #749), so ``FIELD_RULES`` gives them to the Game
#: Master outright and the player's one roll is ``check_first_roll``'s.
#: Each field's reason is read from the configured words when it is asked
#: (``config/characters-refusals.toml``, issue #85): :func:`roll_fixed_reason`.
ROLL_FIXED_REASONS: Mapping[str, Callable[[], str]] = MappingProxyType(
    {
        "height_roll": _said(lambda said: said.roll_fixed_height),
        "weight_roll": _said(lambda said: said.roll_fixed_weight),
        "location": _said(lambda said: said.roll_fixed_origin),
    }
)


def roll_fixed_reason(field_name: str) -> str:
    """Why a player may not change this field once it was rolled.

    Args:
        field_name: A field of :data:`ROLL_FIXED_REASONS`.
    """
    return ROLL_FIXED_REASONS[field_name]()


#: The label each of those fields' rolls is recorded under in the dice log:
#: the sheet's label for a height or weight (``models.DIE_ROLL_FIELDS``) and
#: the location table's own ("Location: d100=NN -> City",
#: ``dice.roll_location_logged``).
ROLL_LOG_LABELS: Mapping[str, str] = MappingProxyType(
    {**DIE_ROLL_FIELDS, "location": "Location"}
)


def field_rolled(character: Character, field_name: str) -> bool:
    """Whether the character's one roll of this field has been made.

    The one-roll record (issues #948, #970), ``Character.rolled_fields``
    (issue #157): a roll at creation, on the Games Master's roster, on the
    sheet, or one an import kept from the importer's own character, each
    recorded by the code that rolled it (``Character.record_roll``).
    Clearing or choosing over the cell does not clear it, and trimming the
    dice log does not either.

    Args:
        character: The character.
        field_name: A field of :data:`ROLL_FIXED_REASONS`.
    """
    return field_name in (character.rolled_fields or [])


def check_player_choice(
    field_name: str, value: object, *, is_game_master: bool
) -> None:
    """Hold a player's free choice to what the rules let them choose.

    Raises:
        CharacterChangeError: A player's height or weight outside one d6 face.
    """
    reason = player_chosen_face_reasons().get(field_name)
    if reason and not is_game_master and str(value).strip() not in PLAYER_D6_FACES:
        raise CharacterChangeError(reason)


#: The rules give equipment no modifiers: attack-rolls.md names the to-hit
#: sources (DEX, weapon skill, under-strength, situational) and the catalog
#: publishes each item's own numbers. A modifier is a Game Master's grant, a
#: magic item placed as loot (dm-rules/gm-tools/dungeons-ruins.md).
ITEM_MODIFIER_RULE = _game_master(_said(lambda said: said.field_item_modifiers))


def can_set_item_modifiers(*, is_game_master: bool) -> bool:
    """Whether this asker may set an equipment item's modifiers (issue #752)."""
    return is_game_master or ITEM_MODIFIER_RULE.author is FieldAuthor.PLAYER


class CharacterChangeError(Exception):
    """A change the rules do not allow; ``str()`` says why.

    Attributes:
        reason: A machine-readable kind of refusal, such as
            :data:`REFUSAL_ATTRIBUTES_NOT_RECORDED`, or ``""`` for a refusal
            only a person can resolve.
    """

    def __init__(self, message: str, reason: str = "") -> None:
        super().__init__(message)
        self.reason = reason


# ---------------------------------------------------------------------------
# The dead (issue #932). A dead character's record takes no change the rules
# govern, from anyone, on any path: the guard is in :func:`changing`, which
# every write goes through, so a path cannot be added without it.
# ---------------------------------------------------------------------------

#: The refusal's machine-readable kind (:attr:`CharacterChangeError.reason`).
REFUSAL_DEAD = "dead"


class DeadCharacterWrite(StrEnum):
    """Why a change may be written to a dead character (issue #932).

    The rule, extending #403/#404's ruling on years of experience to every
    path: a dead character's record takes no change the rules govern, for a
    player or a Game Master. A Game Master brings the character back to life
    first (:func:`revive`), and then every rule and override applies as it
    did before the death. :func:`changing` refuses a dead character unless
    its caller names one of these:

    * ``DEATH_AND_REVIVAL``: bringing a character back, and marking a death,
      whose own rule (:func:`apply_death`) refuses the already dead. Both are
      a Game Master's own (``FIELD_RULES["is_alive"]``).
    * ``FIGHT``: what a fight on the board did (:func:`record_fight`), which
      can be the death itself. Nobody asked for it, and a refusal would roll
      back the board's committed turn, so a report reaching the already dead
      is taken as nothing (:func:`apply_fight_report`) rather than refused.
    * ``SESSION``: withdrawing a character from a Games Master session, which
      changes the session and leaves a line on the character; a removal
      either side may make of a dead character as of a living one.
    * ``NO_RULE``: what no rule governs: the character's name
      (:data:`DEAD_EDITABLE_FIELDS`) and dismissing an import notice.
    """

    DEATH_AND_REVIVAL = "death and revival"
    FIGHT = "fight"
    SESSION = "session"
    NO_RULE = "no rule"


#: The sheet fields a dead character's editor may still set: no rule governs
#: a name, and a memorial may want one spelled right.
DEAD_EDITABLE_FIELDS: frozenset[str] = frozenset({"name"})


def dead_refusal(character: Character) -> str:
    """What anyone asking to change a dead character is told (issue #932)."""
    who = character.name or "The character"
    return f"{who} is dead; a {GAME_MASTER} must bring them back to life first"


def refuse_the_dead(character: Character) -> None:
    """Refuse any change to a dead character (issue #932).

    :func:`changing` calls it on every locked row; :func:`apply_experience_years`
    calls it too, for the in-memory character a caller prices a run on.

    Raises:
        CharacterChangeError: The character is dead.
    """
    if not character.is_alive:
        raise CharacterChangeError(dead_refusal(character), reason=REFUSAL_DEAD)


@dataclass
class Change:
    """A change in progress on a locked character.

    Attributes:
        character: The locked row, re-read inside the transaction.
        notes: The history lines this change appends, as ``(field, old, new)``.
    """

    character: Character
    notes: list[tuple[str, str, str]] = field(default_factory=list)
    discarded: bool = False

    def discard(self) -> None:
        """Leave the row as it was: nothing is saved when the block ends."""
        self.discarded = True

    def note(self, field_name: str, old: object, new: object) -> None:
        """Record a history line for this change."""
        self.notes.append((field_name, str(old), str(new)))


@dataclass(frozen=True)
class ChangeResult:
    """What a change did.

    Attributes:
        character: The saved character.
        note: One line saying what the rules did.
        run_result: The simulator's result, for a run of experience years.
        granted: Skill points a Games Master spent past those earned.
    """

    character: Character
    note: str
    run_result: dict[str, Any] | None = None
    granted: int = 0


def lock_characters(character_ids: Collection[int]) -> None:
    """Lock several characters' rows, in primary-key order, for a change that
    writes to more than one.

    Two changes that share characters and lock them one by one, each in an
    order of its own, can each hold the row the other waits for, and Postgres
    then ends one of them. So a change that will write to several takes all
    of them here first, and may write to them in any order afterwards. Call it
    inside ``transaction.atomic()``.
    """
    if character_ids:
        list(
            Character.objects.locked()
            .filter(pk__in=character_ids)
            .values_list("pk", flat=True)
        )


@contextmanager
def changing(
    character_id: int,
    *,
    actor: User | None = None,
    authorize: Callable[[Character], None] | None = None,
    is_deleted: bool = False,
    mark_played: bool = True,
    by: str = "",
    dead: DeadCharacterWrite | None = None,
) -> Iterator[Change]:
    """Lock a character, let the caller change it, then save it with history.

    Anything raised inside the block rolls the whole change back. A dead
    character is refused before the block runs (:func:`refuse_the_dead`,
    issue #932) unless ``dead`` says why this change may be written to one.

    Args:
        character_id: The character's primary key.
        actor: Who is making the change; ``None`` for the system.
        authorize: Called with the locked row first; raises
            ``PermissionDenied`` to refuse.
        is_deleted: The soft-delete state the row must be in.
        mark_played: Whether an owner's change marks the character played.
        by: Whom the history names, when that is not a user acting (a fight
            on the board, #750); empty names the actor, or the system.
        dead: Why this change may be written to a dead character; anything
            but a :class:`DeadCharacterWrite` (``None``, the default) refuses
            one.

    Every change that moves the pools of a character already on the record
    comes through here (the sheet, the Game Master's pools, a fight's
    report, a run of years), so this is where the last survival save's pools
    are let go once the pools are no longer those (:func:`release_survival_save`).

    Yields:
        The change, holding the locked character.

    Raises:
        Character.DoesNotExist: No character with that id and state.
        CharacterChangeError: The character is dead and ``dead`` names no
            :class:`DeadCharacterWrite`.
    """
    with transaction.atomic():
        character = Character.objects.select_for_update().get(
            pk=character_id, is_deleted=is_deleted
        )
        if authorize is not None:
            authorize(character)
        if not isinstance(dead, DeadCharacterWrite):
            refuse_the_dead(character)
        change = Change(character)
        yield change
        if change.discarded:
            return
        if not by:
            by = actor.username if actor is not None else UNATTRIBUTED
        for field_name, old, new in change.notes:
            character.record_field_change(field_name, old, new, by)
        if mark_played and actor is not None:
            character.mark_played_by(actor)
        release_survival_save(character)
        character.save()


# ---------------------------------------------------------------------------
# The rules. Each changes ``character`` in memory and returns what it did.
# ---------------------------------------------------------------------------


def check_attribute(name: str, value: int, is_game_master: bool) -> str:
    """Hold a stated score to the rules for its author (issue #404).

    A player is held to the workbench's own limits; a Game Master may set any
    score a character can hold, and the note says it is their call.

    Returns:
        "" within the player's limits, or the Game Master's note beyond them.

    Raises:
        CharacterChangeError: A player outside the limits, or anyone past
            what a character can hold.
    """
    if name not in CHARACTER_ATTRIBUTE_FIELDS:
        raise CharacterChangeError(f"{name} is not a core attribute")
    attribute_rules = character_rules().attributes
    point_buy = attribute_rules.point_buy
    if not 1 <= value <= attribute_rules.maximum:
        raise CharacterChangeError(
            f"{name} must be between 1 and {attribute_rules.maximum}, the most a "
            f"character can hold; {value} was given"
        )
    if point_buy.minimum <= value <= point_buy.maximum:
        return ""
    if not is_game_master:
        raise CharacterChangeError(
            f"{name} must be between {point_buy.minimum} and "
            f"{point_buy.maximum} for a player; {value} was given"
        )
    return (
        f" (outside the {point_buy.minimum}-{point_buy.maximum} a player "
        f"may set: {refusal_words().common.the_game_masters_call})"
    )


def attributes_known(character: Character) -> bool:
    """Whether all six core attributes are recorded."""
    return all(
        getattr(character, name) is not None for name in CHARACTER_ATTRIBUTE_FIELDS
    )


def apply_attribute(
    character: Character, name: str, value: int, *, is_game_master: bool = False
) -> str:
    """Set one attribute, held to the rules for its author."""
    beyond = check_attribute(name, value, is_game_master)
    setattr(character, name, value)
    return refusal_words().services.set_to.format(
        field=name, value=value, beyond=beyond
    )


def apply_recorded_attributes(
    character: Character, name: str, value: int, *, is_game_master: bool = False
) -> str:
    """Record stated attribute scores: all six (``name="all"``) or one (#391)."""
    if name == "all":
        beyond = check_attribute("strength", value, is_game_master)
        for attribute in CHARACTER_ATTRIBUTE_FIELDS:
            setattr(character, attribute, value)
        return f"all six attributes recorded as {value}{beyond}"
    beyond = check_attribute(name, value, is_game_master)
    setattr(character, name, value)
    return f"{name} recorded as {value}{beyond}"


def check_first_roll(already_rolled: bool, what: str, is_game_master: bool) -> None:
    """Hold a player to one roll of dice already rolled (issue #590).

    A player whose attributes or Fatigue roll are recorded does not get to
    roll them again for a better number; a Game Master may.

    Raises:
        CharacterChangeError: A player asking for dice already rolled.
    """
    if already_rolled and not is_game_master:
        raise CharacterChangeError(
            f"{what} already recorded; only a {GAME_MASTER} can roll again"
        )


def apply_rolled_attributes(
    character: Character, *, is_game_master: bool = False
) -> str:
    """Roll each of the six attributes on the canon's dice and record them
    (issue #590; 3d6 on the public pages).

    Code owns the dice: the faces go into the character's dice log.
    """
    check_first_roll(
        any(
            getattr(character, name) is not None for name in CHARACTER_ATTRIBUTE_FIELDS
        ),
        "The attributes are",
        is_game_master,
    )
    rolled = []
    for name in CHARACTER_ATTRIBUTE_FIELDS:
        total, log = roll_attribute_logged()
        setattr(character, name, total)
        rolled.append(f"{name} {log}")
        append_dice_log(character, f"{name}: {log}")
    return "rolled the six attributes: " + "; ".join(rolled)


def apply_fatigue_roll(character: Character, value: int | None = None) -> str:
    """Record the Fatigue roll: rolled by the server, or as stated.

    The dice are the canon's (``fatigue_roll.dice``, 2d6 on the public
    pages).

    Args:
        character: The character.
        value: A stated roll; ``None`` rolls it here (issue #391), because
            code owns the dice.

    Raises:
        CharacterChangeError: A stated roll outside what the dice can produce
            (issue #653). There is no Game Master override here, unlike
            ``check_attribute``: this is a die roll, not a build choice.
    """
    fatigue_roll = character_rules().fatigue_roll
    if value is not None:
        refusal = fatigue_roll.refusal(
            refusal_words().services.fatigue_roll_name, value
        )
        if refusal is not None:
            raise CharacterChangeError(refusal)
        character.fatigue_roll = value
        return refusal_words().history.fatigue_roll_set.format(
            dice=fatigue_roll.dice, value=value
        )
    rolls, total = roll_expression(fatigue_roll.dice)
    character.fatigue_roll = total
    # The dice log keeps the dice the server rolled, as creation's Fatigue
    # roll does (issue #147); a stated roll is in the history only.
    append_dice_log(
        character,
        dice_log_line(
            FATIGUE_LOG_LABEL, dice_log_text(fatigue_roll.dice, rolls, total)
        ),
    )
    # The word between the faces is the configured one, as in every list the
    # battle page prints (``common.and_word``, issue #213).
    faces = f" {battle_words().common.and_word} ".join(str(face) for face in rolls)
    return refusal_words().history.fatigue_roll_rolled.format(
        dice=fatigue_roll.dice, faces=faces, total=total
    )


def can_roll_literacy(character: Character, *, is_game_master: bool) -> bool:
    """Whether the literacy roll may be made now, by this asker (issue #741).

    The rule is quoted on :func:`apply_literacy_roll`, which enforces the same
    limits; this answers the question for the page, which offers the
    control only when the server would take it. "Consult DM" publishes no
    modifier, so there is no check to roll against, and nobody rolls it until
    the origin is one that has one. Otherwise a player rolls once, and only
    against an Origin somebody rolled or chose (#754), and a Game Master may
    roll again (issues #590, #636).
    """
    if character.origin_defers_to_game_master:
        return False
    if is_game_master:
        return True
    return character.location_recorded and not character.literacy_rolled


def literacy_before_origin_reason() -> str:
    """Why a player may not roll literacy before the Origin (the coordinator's
    ruling on the #754 review): the roll fixes the Origin
    (:func:`can_change_origin`), so rolled against one nobody rolled or chose
    it would fix the model's default Village for good, with no skill granted."""
    return refusal_words().services.literacy_before_origin


def origin_fixed_reason() -> str:
    """Why a player's Origin stops being editable (Spencer's ruling on #741).
    The field-update refusal says it, and the sheet's note beside the Origin
    says it."""
    return refusal_words().services.origin_fixed


def can_change_origin(character: Character, *, is_game_master: bool) -> bool:
    """Whether this asker may change the character's Origin (issue #741).

    The literacy roll is made against the origin's check, so once it is
    rolled a player may no longer move the origin under it: they would be
    choosing the check after seeing the dice. A Game Master still may, the
    same Game Master who may roll the check again (``can_manage_users``).
    Before any roll the Origin is as editable as it always was. "Rolled"
    means ever rolled (``Character.literacy_rolled``): a roll a Game Master
    cleared by moving the character to "Consult DM" keeps the lock. A Game
    Master's ruling at "Consult DM" (#743) locks it too: otherwise a player
    ruled illiterate could move to an origin with a check and roll it.
    """
    decided = character.literacy_rolled or character.literacy_ruling is not None
    return not decided or is_game_master


def can_rule_literacy(character: Character, *, is_game_master: bool) -> bool:
    """Whether this asker may record a literacy ruling now (issue #743).

    A Game Master, at an origin of "Consult DM": the one origin the rules
    publish no check for, so the one where there is nothing to roll and the
    table decides. Everywhere else literacy is rolled.
    """
    return is_game_master and character.origin_defers_to_game_master


def apply_literacy_ruling(
    character: Character, literate: bool | None, *, is_game_master: bool
) -> str:
    """Record, change or withdraw the Game Master's literacy ruling (#743).

    Spencer's house rule: players are held to the rules and a Game Master
    overrides. Here the rules have nothing to hold anyone to -- location.md
    publishes no modifier for "Consult DM" -- so the Game Master's word is
    the record, stored as a ruling rather than as a roll, and shown as one.

    Args:
        character: The character.
        literate: ``True`` or ``False``; ``None`` withdraws a ruling.
        is_game_master: Whether a Game Master asked.

    Raises:
        CharacterChangeError: A player asking, or an origin that has a check
            to roll.
    """
    if not is_game_master:
        raise CharacterChangeError(
            refusal_words().services.literacy_ruling_game_master_only
        )
    if character.location_literacy_modifier is not None:
        refusal = f"The {character.location} origin has a literacy check to roll"
        origins = game_master_origins_in_words(character_rules())
        if origins:
            refusal += f"; a {GAME_MASTER}'s ruling is for an origin of {origins}"
        raise CharacterChangeError(refusal)
    character.literacy_ruling = literate
    if literate is None:
        return f"the {GAME_MASTER}'s literacy ruling withdrawn"
    return f"ruled {'literate' if literate else 'illiterate'} by the {GAME_MASTER}"


def apply_literacy_roll(character: Character, *, is_game_master: bool = False) -> str:
    """Roll the literacy check on the canon's dice and record them (issue #741).

    The rule, from reference/content/public-rules/characters/location.md:

        "The literacy modifier is a penalty — letters are harder to come by
        the further you live from a city. Add it to the 3d6 literacy roll, or
        equivalently subtract it from INT. City literacy is 3d6 ≤ INT; Village
        literacy is 3d6 ≤ INT − 2; Rural literacy is 3d6 ≤ INT − 4. This is
        the check to be literate at all, and is separate from the Literacy
        skill."

    Code owns the dice. Only the roll is stored; whether it passes is read
    from the current origin and INT (``Character.is_literate``), so a
    corrected INT re-reads these dice. A changed origin does not: once the
    roll is made only a Game Master may change the origin, and that rolls the
    check again against the new one (:func:`apply_origin_to_literacy`).

    Args:
        character: The character.
        is_game_master: Whether a Game Master asked, who may roll again.

    Raises:
        CharacterChangeError: The origin is "Consult DM", which publishes no
            check; a player whose Origin nobody has rolled or chosen
            (:func:`literacy_before_origin_reason`); or a player asking for
            dice already rolled.
    """
    if character.origin_defers_to_game_master:
        raise CharacterChangeError(
            f"The rules publish no literacy check for an origin of "
            f"{character.location}; the {GAME_MASTER} decides whether this "
            "character can read"
        )
    if not is_game_master and not character.location_recorded:
        raise CharacterChangeError(literacy_before_origin_reason())
    check_first_roll(character.literacy_rolled, "The literacy roll is", is_game_master)
    # A Game Master's roll against an Origin nobody rolled or chose makes it
    # the Origin, as migration 0021 does for a check already rolled: the roll
    # fixes it for the player (can_change_origin), who must not be left
    # waiting on an Origin roll they can no longer make, or without its skill.
    adopted = ""
    if not character.location_recorded:
        character.location_recorded = True
        granted = [line for *_, line in apply_origin_skill(character, None)]
        adopted = "; ".join(
            [
                f"the {character.location} origin recorded, as the check was "
                "rolled against it",
                *granted,
            ]
        )
    total, log = roll_literacy_logged()
    character.literacy_roll = total
    character.literacy_rolled = True
    # Kept in the dice log with the sheet's other rolls (issue #147).
    append_dice_log(character, dice_log_line(LITERACY_LOG_LABEL, log))
    note = f"rolled the literacy check ({character.location_literacy_check}), {log}"
    if adopted:
        note = f"{note}; {adopted}"
    threshold = character.literacy_threshold
    if threshold is None:
        return f"{note}; INT is not recorded yet, so it reads once INT is"
    passed = total <= threshold
    comparison = "≤" if passed else ">"
    outcome = "literate" if passed else "illiterate"
    return f"{note}; {total} {comparison} {threshold}, {outcome}"


def death_cause_refusal(cause: str) -> str:
    """Why a cause of death is refused for its length, or ``""`` when it
    fits what the record holds (:data:`MAX_DEATH_CAUSE_LENGTH`, issue #928).

    The one statement of it, for the record's own :func:`apply_death` and
    for a death written anywhere else in the same words (a monster's on the
    Game Master's adventure dashboard, tarmar-studio #427).
    """
    return too_long("Cause", cause, MAX_DEATH_CAUSE_LENGTH)


#: The words of a character's line for a death by the Game Master's word that
#: say what came of it, before its cause; the adventure log colours them.
MARKED_DEAD = "marked dead"


def apply_death(character: Character, cause: str) -> str:
    """Mark a living character dead, with the cause (a Game Master's call).

    The sheet's mark-dead control and the Games Master chat's ``mark_dead``
    action both write a death through here (issue #802); a fight on the board
    writes its own through :func:`apply_fight_report`. Undone by
    :func:`apply_revive`, which keeps the cause in the log.

    Raises:
        CharacterChangeError: The character is already dead, or the cause is
            past :data:`MAX_DEATH_CAUSE_LENGTH`.
    """
    if not character.is_alive:
        raise CharacterChangeError("Character is already dead")
    # Refused rather than cut short (issue #928): the cause is what the Game
    # Master wrote, and the sheet refuses the same text.
    refusal = death_cause_refusal(cause)
    if refusal:
        raise CharacterChangeError(refusal)
    character.is_alive = False
    character.death_cause = cause
    return f"{MARKED_DEAD}: {character.death_cause}"


def apply_revive(character: Character) -> str:
    """Bring a dead character back, keeping how they died in the log (#403).

    Raises:
        CharacterChangeError: The character is alive.
    """
    if character.is_alive:
        raise CharacterChangeError("is alive; there is nothing to bring back")
    cause = character.death_cause
    character.is_alive = True
    character.death_cause = ""
    return (
        f"brought back to life (had died: {cause})" if cause else "brought back to life"
    )


#: The most damage a pool column holds.
MAX_POOL_DAMAGE = CHARACTER_INT_FIELD_MAX["fatigue_damage"]


#: Whom the history names for what a Games Master session's fight did: the
#: side that dealt it belongs to the Game Master (#762), not to the player who
#: started the fight.
GAMES_MASTER_AUTHOR = AI_GAME_MASTER

#: Why a fight's one history line is written for a character: it ended.
FIGHT_ENDED = "ended"
#: ...or it was restarted, and what the abandoned run took was handed back.
FIGHT_RESTARTED = "restarted"


@dataclass(frozen=True)
class LastSave:
    """The last survival save as a record holds it.

    Attributes:
        pools: The pools it was rolled against, ``""`` for no save.
        at: When it was, or ``None`` for no save or one of no known time.
    """

    pools: str
    at: datetime | None


class HoldsLastSave(Protocol):
    """What keeps a last survival save: a :class:`Character`, or a monster's
    figure on the adventure dashboard (``expeditions.models
    .ExpeditionFigure``)."""

    last_survival_save_pools: Any
    last_survival_save_at: Any


def last_save_of(record: HoldsLastSave) -> LastSave:
    """The last survival save a record holds."""
    return LastSave(record.last_survival_save_pools, record.last_survival_save_at)


def put_back_last_save(
    record: HoldsLastSave, pools: str, saves: Iterable[LastSave]
) -> None:
    """Give a record back a save it held before a change now taken back, so
    that putting a mistake right asks for no other.

    Args:
        record: The record, in memory, its pools put back already.
        pools: The pools it has now.
        saves: The saves it held before the change, the one wanted most
            first. The first made against these pools is put back; with none,
            the record is left as it is.
    """
    for save in saves:
        if save.pools == pools:
            keep_survival_save(record, save.pools, save.at)
            return


def keep_survival_save(
    record: HoldsLastSave, pools: str, saved_at: datetime | None = None
) -> None:
    """Set the record of the last survival save: the pools it was rolled
    against, and when. The one place either is written, so that neither is
    ever held without the other.

    Args:
        record: The character or the monster's figure, in memory.
        pools: The pools; ``""`` for no save.
        saved_at: When. A save whose time nobody kept is taken to have been
            made now (ruled in tarmar-studio #561), so that nobody is asked
            twice for one they have made.
    """
    record.last_survival_save_pools = pools
    record.last_survival_save_at = (saved_at or timezone.now()) if pools else None


@dataclass(frozen=True)
class FightReport:
    """What a fight on the hex board tells a character's record (#750, #751).

    The one contract between the battle app and the character record. The
    battle sends it at two moments, always inside the transaction that
    changed the board, so the record never lags what the board shows and no
    later step (a chat message, a detach, a restart) stands between the two:

    * **a committed turn** -- for each saved character whose figure the turn
      hurt, healed or killed: what the turn took from each pool, and whether
      the figure died. The turn that ends the fight reports every saved
      character, ``closes`` set to :data:`FIGHT_ENDED`;
    * **a restart** -- the negative of everything the fight has taken from
      each pool so far, because the replay takes it again from the same
      starting snapshot, ``closes`` set to :data:`FIGHT_RESTARTED`. A restart
      never reports a revival: a death stays recorded, and bringing a
      character back is a Game Master's act (:func:`revive`).

    Only a Games Master session's fight and a battle a Game Master runs send
    these (``Battle.writes_to_records``); a player's own battle writes
    nothing to any record.

    The Game Master's adventure dashboard sends them too (tarmar-studio
    #427, ``expeditions.resolve``): one for each blow it resolves at a real
    table, where an action stands for a turn; the negative of one when that
    blow is undone; and the closing one when the fight there ends
    (``expeditions.services.close_fight``).

    Changes rather than totals, because a character can leave one fight
    unfinished, be hurt in another and come back: a total from the first
    board would write its stale pools over the second fight's wounds.

    The pools are written on every turn; the history gets one line per
    fight -- when it ends, kills the character, or is restarted -- carrying
    the pools the fight found them at, so a long fight does not push the
    character's other history out of its fifty lines.

    Attributes:
        character_id: The ``Character`` the figure is.
        fight: The battle's name, for the history and the cause of death.
        turn: The turn just committed, or the turn a restart abandoned.
        fatigue_lost: Fatigue the turn took (negative when it restored some).
        body_lost: Body the turn took (negative when it restored some).
        mana_spent: Mana the turn spent (negative when a restart hands it
            back). Spent mana stays spent on the record, like a wound, until
            a Game Master restores it: the rules publish no recovery.
        debt_incurred: Mana the turn borrowed, less any it paid back
            (tarmar-engine #28; negative when a refund paid more than was
            borrowed, or a restart hands it back). It stays owed on the
            record until a refund pays it or a Game Master settles it.
        died: The figure died this turn.
        closes: ``""`` mid-fight, else why the fight's history line is due.
        started_fatigue: The figure's Fatigue when the fight began, the
            history line's old value; ``None`` to use the record's own.
        started_body: The figure's Body when the fight began, likewise.
        started_mana: The figure's Mana when the fight began, likewise.
        started_debt: The mana the figure owed when the fight began,
            likewise; ``None`` under rules with no Borrowing to owe by.
        author: Whom the fight's history lines name: the Game Master
            (:data:`GAMES_MASTER_AUTHOR`) for a fight whose foes are theirs,
            so a player is never credited with marking their own death; the
            battle's maker for a battle a Game Master chose to count.
        survival_save_pools: ``(Fatigue, Body)`` on the board when the turn's
            phase 6 rolled the figure's survival save, or ``None`` when it
            rolled none. Spencer's ruling on #248: a save the board rolls
            counts toward the rule that holds a player to one survival save
            per state of the pools, so the record keeps these as
            ``Character.last_survival_save_pools``, as an off-board save
            does (:func:`apply_survival_save`).
        saves_put_back: For a report that takes back what an earlier one
            took: the last saves the record held before it
            (:func:`put_back_last_save`).
    """

    character_id: int
    fight: str
    turn: int
    fatigue_lost: int = 0
    body_lost: int = 0
    mana_spent: int = 0
    debt_incurred: int = 0
    died: bool = False
    closes: str = ""
    started_fatigue: int | None = None
    started_body: int | None = None
    started_mana: int | None = None
    started_debt: int | None = None
    author: str = ""
    survival_save_pools: tuple[int, int] | None = None
    saves_put_back: tuple[LastSave, ...] = ()

    @property
    def changes_anything(self) -> bool:
        """Whether there is anything for the record to take or say."""
        return bool(
            self.fatigue_lost
            or self.body_lost
            or self.mana_spent
            or self.debt_incurred
            or self.died
            or self.closes
            or self.survival_save_pools is not None
        )


def _add_damage(damage: int, lost: int) -> int:
    """``damage`` plus ``lost``, floored at unhurt and capped at the column.

    The floor matters when a Game Master healed the record mid-fight and the
    fight then gives back what it had taken: nobody goes above full.
    """
    return min(MAX_POOL_DAMAGE, max(0, damage + lost))


def _fight_line(report: FightReport) -> str:
    """How the fight's history line names the moment it was written: by its
    turn, or, with none begun (turn 0), as before the first."""
    moment = f"turn {report.turn}" if report.turn else "before turn 1"
    if report.died:
        return f"killed in {report.fight}, {moment}"
    if report.closes == FIGHT_RESTARTED:
        return f"{report.fight} restarted"
    return f"at the end of {report.fight}, {moment}"


def apply_fight_report(
    character: Character, report: FightReport
) -> tuple[str, str] | None:
    """Take one fight report onto the record, in memory (#750, #751).

    A character already dead on the record takes nothing: a restarted fight
    may put its figure back on the board, but the record's death stands.

    A survival save the board rolled is kept as the pools it was rolled
    against (#248), in the record's words for them, when those are the
    record's pools now. Where they are not (a Game Master healed the record
    mid-fight), the save was not rolled against the record's wounds, and
    holds nobody to anything.

    Returns:
        ``(old, new)`` for the fight's history line when one is due and the
        fight changed the character, else ``None``.
    """
    if not character.is_alive:
        return None
    before = character.condition
    mana_before = character.mana_text
    character.fatigue_damage = _add_damage(
        character.fatigue_damage, report.fatigue_lost
    )
    character.body_damage = _add_damage(character.body_damage, report.body_lost)
    character.mana_spent = _add_damage(character.mana_spent, report.mana_spent)
    character.mana_owed = _add_damage(character.mana_owed, report.debt_incurred)
    if report.died:
        character.is_alive = False
        # Written here, not typed: cut to the column rather than refused.
        character.death_cause = f"Killed in battle — {report.fight}"[
            :MAX_DEATH_CAUSE_LENGTH
        ]
    after = character.condition
    if report.survival_save_pools is not None and after is not None:
        # The record that holds a player to one save for these pools (#248).
        saved_fatigue, saved_body = report.survival_save_pools
        saved_against = CurrentCondition.pools_text(
            saved_fatigue, after.fatigue_maximum, saved_body, after.body_maximum
        )
        if saved_against == after.pools:
            keep_survival_save(character, saved_against)
    if after is not None:
        put_back_last_save(character, after.pools, report.saves_put_back)
    if not (report.closes or report.died) or before is None or after is None:
        return None
    pool = character.free_spell_points
    if report.started_fatigue is not None and report.started_body is not None:
        old = CurrentCondition.pools_text(
            report.started_fatigue,
            after.fatigue_maximum,
            report.started_body,
            after.body_maximum,
        )
        if pool and report.started_mana is not None:
            # Rules with no Borrowing owe nothing new: the record's own.
            started_owed = (
                character.mana_owed
                if report.started_debt is None
                else report.started_debt
            )
            old += "; " + mana_pool_text(report.started_mana, pool, started_owed)
    else:
        old = before.pools + (f"; {mana_before}" if mana_before else "")
    now = after.pools + (f"; {character.mana_text}" if character.mana_text else "")
    if old == now and not report.died:
        return None
    mana = f"; {character.mana_text}" if character.mana_text else ""
    return old, f"{after.summary}{mana}, {_fight_line(report)}"


#: What the history calls a change to the pools a character has now.
CURRENT_POOLS_NOTE = "current pools"


def record_fight(report: FightReport) -> ChangeResult | None:
    """Write one fight report to the character's record (#750, #751).

    Through :func:`changing`, like every other change: the row is locked and
    nobody is marked as having played it. The pools are written every turn;
    the history gets the fight's one line when it ends, kills the character
    (beside the ``is_alive`` line the Game Master's mark-dead writes), or is
    restarted (see :class:`FightReport`). A survival save the board rolled
    holds a player to it off the board, as one rolled there does (#248).

    Returns:
        The change, or ``None`` when the record had nothing to take.
    """
    if not report.changes_anything:
        return None
    with changing(
        report.character_id,
        by=report.author,
        mark_played=False,
        dead=DeadCharacterWrite.FIGHT,
    ) as change:
        character = change.character
        was = (
            character.fatigue_damage,
            character.body_damage,
            character.mana_spent,
            character.mana_owed,
            character.last_survival_save_pools,
            character.last_survival_save_at,
            character.is_alive,
        )
        line = apply_fight_report(character, report)
        now = (
            character.fatigue_damage,
            character.body_damage,
            character.mana_spent,
            character.mana_owed,
            character.last_survival_save_pools,
            character.last_survival_save_at,
            character.is_alive,
        )
        if was == now and line is None:
            change.discard()
            return None
        if line is not None:
            change.note(CURRENT_POOLS_NOTE, *line)
        if was[-1] and not character.is_alive:
            change.note("is_alive", True, False)
    return ChangeResult(change.character, line[1] if line else "")


def take_back_fight_line(character_id: int, *, note: str, author: str) -> ChangeResult:
    """Say in a character's history that the close of a fight was taken back.

    For the adventure dashboard, whose Undo takes back a change that closed
    one (tarmar-studio #592). The line the close wrote
    (:func:`record_fight`) stays, since the history is only ever added to,
    and this one after it says that the fight goes on. The record's pools
    are what the fight left them, and are not touched.

    Args:
        character_id: The character's primary key.
        note: The history line's words, the caller's.
        author: Whom the history names.

    Raises:
        Character.DoesNotExist: The character is gone or deleted.
        CharacterChangeError: The character is dead: a fight closed before a
            death stays closed.
    """
    with changing(character_id, by=author, mark_played=False) as change:
        condition = change.character.condition
        pools = condition.pools if condition is not None else ""
        change.note(CURRENT_POOLS_NOTE, pools, note)
    return ChangeResult(change.character, note)


#: What the record keeps of each pool a Game Master sets (#751): the amount
#: gone from it, by the pool's name. :func:`apply_current_pools` takes each
#: pool by that name in lower case.
POOL_LOSS_FIELDS: Mapping[str, str] = MappingProxyType(
    {"Fatigue": "fatigue_damage", "Body": "body_damage", "Mana": "mana_spent"}
)


def pool_maxima(character: Character) -> dict[str, int | None]:
    """Each pool's maximum, by the pool's name; ``None`` while not known.

    Fatigue and Body come from the attributes and the Fatigue roll; Mana is
    the Mana Pool, ``free_spell_points``.
    """
    return {
        "Fatigue": character.fatigue,
        "Body": character.body,
        "Mana": character.free_spell_points,
    }


def apply_current_pools(
    character: Character,
    *,
    fatigue: int | None = None,
    body: int | None = None,
    mana: int | None = None,
    owed: int | None = None,
    is_game_master: bool = False,
) -> str:
    """Set current Fatigue, Body and/or Mana, for a Game Master only (#751).

    A player's pools are what the fights did to them; healing, rest, mana
    restored and a blow off the board are the Game Master's to rule, and the
    rules publish no recovery rate to apply for any of them. The mana owed
    (tarmar-engine #28) likewise: a fight's result writes it, and settling
    it is the Game Master's override.

    Args:
        character: The character.
        fatigue: Current Fatigue, or ``None`` to leave it.
        body: Current Body, or ``None`` to leave it.
        mana: Current Mana, or ``None`` to leave it.
        owed: The mana owed, or ``None`` to leave it.
        is_game_master: Whether a Game Master asked.

    Raises:
        CharacterChangeError: A player asking, pools not known yet, a value
            above the pool's maximum, Mana or the mana owed below 0, or a
            pool or a debt further than the record can hold.
    """
    if not is_game_master:
        raise CharacterChangeError(refusal_words().services.pools_game_master_only)
    if fatigue is None and body is None and mana is None and owed is None:
        raise CharacterChangeError(
            "Give a current Fatigue, Body or Mana, or the mana owed, to set"
        )
    if owed is not None and not 0 <= owed <= MAX_POOL_DAMAGE:
        raise CharacterChangeError(
            f"The mana owed is 0 to {MAX_POOL_DAMAGE}; {owed} was given"
        )
    maxima = pool_maxima(character)
    if (fatigue is not None or body is not None) and (
        maxima["Fatigue"] is None or maxima["Body"] is None
    ):
        raise CharacterChangeError(
            "Fatigue and Body are not known until the attributes and the Fatigue "
            "roll are recorded"
        )
    spent: dict[str, int] = {}
    for label, value, maximum, floor in (
        ("Fatigue", fatigue, maxima["Fatigue"], -MAX_POOL_DAMAGE),
        ("Body", body, maxima["Body"], -MAX_POOL_DAMAGE),
        ("Mana", mana, maxima["Mana"], 0),
    ):
        if value is None:
            continue
        top = int(maximum or 0)
        if value > top:
            raise CharacterChangeError(
                f"{label} cannot be above its maximum of {top}; {value} was given"
            )
        if top - value > MAX_POOL_DAMAGE or value < floor:
            below = "below 0" if floor == 0 else "further down than a record holds"
            raise CharacterChangeError(f"{label} {value} is {below}")
        spent[label] = top - value
    for label, loss_field in POOL_LOSS_FIELDS.items():
        if label in spent:
            setattr(character, loss_field, spent[label])
    if owed is not None:
        character.mana_owed = owed
    condition = character.condition
    now = [condition.summary] if condition is not None else []
    if character.mana_text:
        now.append(character.mana_text)
    return f"set by the {GAME_MASTER} to {'; '.join(now)}"


def set_current_pools(
    character_id: int,
    *,
    fatigue: int | None = None,
    body: int | None = None,
    mana: int | None = None,
    owed: int | None = None,
    actor: User | None = None,
    authorize: Callable[[Character], None] | None = None,
    is_game_master: bool = False,
    saves_put_back: tuple[LastSave, ...] = (),
) -> ChangeResult:
    """Set a saved character's current Fatigue, Body and/or Mana (issue #751).

    See :func:`apply_current_pools`: a Game Master only. ``saves_put_back``
    is for the adventure dashboard's Undo of such a change: the last saves
    the record held before it (:func:`put_back_last_save`).
    """
    with changing(
        character_id, actor=actor, authorize=authorize, mark_played=False
    ) as change:
        character = change.character
        before = character.condition
        was = [before.pools] if before is not None else []
        if character.mana_text:
            was.append(character.mana_text)
        note = apply_current_pools(
            character,
            fatigue=fatigue,
            body=body,
            mana=mana,
            owed=owed,
            is_game_master=is_game_master,
        )
        if character.condition is not None:
            put_back_last_save(character, character.condition.pools, saves_put_back)
        change.note(CURRENT_POOLS_NOTE, "; ".join(was), note)
    return ChangeResult(change.character, note)


def allocation_target(skills: Mapping[str, int] | None, skill: str) -> str:
    """The stored name an allocation to ``skill`` lands on (issue #808).

    A bare "maker skill" beside "maker skill (smith)" is that skill, as a
    track's grant is. :func:`apply_skill_points` writes here, and the sheet's
    allocate endpoint builds the row it answers from the same name.

    Args:
        skills: The character's stored skills.
        skill: The name as asked for.
    """
    return specialised_skill_for_granted(
        dict(skills or {}), normalize_skill_name(skill)
    )


def allocation_refused_reason() -> str:
    """Why a player may not start a skill the rules do not name (issue #862)."""
    return refusal_words().services.allocation_refused


def knowledge_field_refused_reason() -> str:
    """Why a player may not start a Knowledge field (issue #862), as a rename
    may not focus one (:func:`rename_refused_reason`)."""
    return refusal_words().services.knowledge_field_refused


def game_master_started_skill_note() -> str:
    """What the history and the Games Master ledger record when a Game Master
    starts a skill a player could not (issue #902): the override is named,
    not silent. Worded to hold for every reason :func:`allocation_refusal`
    gives -- a name the glossary does not know, a Knowledge field, and a skill
    the canon leaves to a Game Master to start (tarmar-studio #208) alike."""
    return refusal_words().services.game_master_started_skill_note


def allocation_refusal(skills: Mapping[str, int] | None, skill: str) -> str | None:
    """Why a player may not put a free point into ``skill``, or None (#862).

    A player spends a free point on a skill the character already holds, or
    starts one the skills glossary names
    (:func:`characters.skill_checks.is_glossary_skill`): a Weapon skill, the
    Maker Skill with its craft (the choice a rename also leaves a player,
    :data:`PLAYER_CHOSEN_PARTS`), and so on. A name no rule knows,
    "brawling" among them, and a Knowledge field are the Game Master's to
    allow. The standing rule applied (players held to the rules, a Game
    Master overrides): coordinator's ruling, Spencer may overrule.

    A skill the canon lists under ``game_master_started`` (tarmar-studio
    #208: Arcane, which comes by invitation) is the Game Master's to start
    though the glossary names it; a player whose character holds it raises
    it as any other skill (Spencer's ruling on #208).

    Args:
        skills: The character's stored skills.
        skill: The name as asked for.
    """
    from .skill_checks import is_glossary_skill

    target = allocation_target(skills, skill)
    if target in (skills or {}):
        return None
    if is_game_master_started(target, skill_rules()):
        return refusal_words().services.game_master_started_skill.format(skill=target)
    under, chosen_part = split_specialised_skill(target)
    if chosen_part and under not in PLAYER_CHOSEN_PARTS:
        return knowledge_field_refused_reason()
    if not is_glossary_skill(target):
        return allocation_refused_reason()
    return None


def _hold_skill_name(skills: Mapping[str, int], name: str) -> None:
    """Refuse a new skill name longer than the record keeps (issue #928).

    A storage bound, not a rule of play, so it holds a Game Master too: the
    importer refuses a longer name, and a character must survive its own
    export. A skill already held keeps its name.

    Args:
        skills: The character's stored skills.
        name: The stored (normalised) name a change would write.

    Raises:
        CharacterChangeError: A new name past :data:`MAX_SKILL_NAME_LENGTH`.
    """
    if name in skills:
        return
    refusal = skill_name_refusal(name)
    if refusal:
        raise CharacterChangeError(refusal)


def apply_skill_points(
    character: Character,
    skill: str,
    points: int,
    *,
    is_game_master: bool = False,
) -> tuple[str, int]:
    """Spend free skill points on one skill.

    A player is held to :func:`allocation_refusal` on every path that spends
    a point -- the sheet's allocate endpoint and the Games Master chat's
    ``spend_skill_points`` alike (issues #862, #902): the rule follows the
    authority, not an argument a caller may forget. A Game Master may start
    any skill, and the note says when he started one a player could not.

    Args:
        character: The character, changed in memory.
        skill: The skill's name as asked for.
        points: How many points to spend.
        is_game_master: Whether a Game Master asked; he may grant points
            past those earned and start a skill the glossary does not name.

    Returns:
        ``(note, granted)``: what was done, and how many points a Game Master
        spent past those earned (issue #404).

    Raises:
        CharacterChangeError: Too few free points for a player, a name
            :func:`allocation_refusal` refuses a player, a name (as asked for
            or as stored) past :data:`MAX_SKILL_NAME_LENGTH`, or the skill
            would pass the storage ceiling.
    """
    if points < 1:
        raise CharacterChangeError("A skill purchase must be at least one point")
    # As asked for, before it is normalized: a storage bound, the same for a
    # Game Master (issue #52).
    received_refusal = skill_name_refusal(skill)
    if received_refusal:
        raise CharacterChangeError(received_refusal)
    granted = 0
    if character.free_skill_points < points:
        if not is_game_master and not character.free_skill_points:
            raise CharacterChangeError(
                f"No free skill points available (0 free skill point(s); "
                f"{points} asked for)"
            )
        if not is_game_master:
            raise CharacterChangeError(
                f"Only {character.free_skill_points} free skill point(s) available; "
                f"{points} were asked for"
            )
        granted = points - character.free_skill_points
        character.free_skill_points = points
    refusal = allocation_refusal(character.skills, skill)
    if refusal is not None and not is_game_master:
        raise CharacterChangeError(refusal)
    skills = dict(character.skills or {})
    name = allocation_target(skills, skill)
    _hold_skill_name(skills, name)
    current = int(skills.get(name, 0))
    if current + points > MAX_SKILL_POINTS:
        raise CharacterChangeError(
            f"Skill would pass the maximum storable points ({MAX_SKILL_POINTS})"
        )
    skills[name] = current + points
    character.skills = skills
    character.free_skill_points -= points
    # Both figures are named, and the one that matters next is given rather
    # than left to be worked out. "(now I (+1), 2 pts)" put the skill's own
    # points beside the words "skill point(s)" and never said how many free
    # points were left, so the GM subtracted for itself and sometimes told a
    # player 0 when the record held 1 (issue #356).
    left = character.free_skill_points
    total = skills[name]
    note = (
        f"spent {points} skill point(s) on {name} "
        f"({name} is now {format_skill_level(total, name)}, "
        f"{total} point{'' if total == 1 else 's'} in it); "
        f"{left} free skill point{'' if left == 1 else 's'} left"
    )
    if granted:
        note += f"; {granted} past the points earned, granted by the {GAME_MASTER}"
    if refusal is not None:
        note += f"; {name} {game_master_started_skill_note()}"
    return note, granted


def in_play_reason() -> str:
    """Why a player may not add prior experience to a character in play
    (#803), in the configured words (``[services] in_play``)."""
    return refusal_words().services.in_play


def character_in_play(character: Character) -> bool:
    """Whether the character has entered play (issue #803).

    The coordinator's ruling under the standing rule (Spencer may overrule):
    in play means seated in a battle, or attached to a Games Master session
    that has played a turn -- not ``is_played``, which any owner's edit sets.
    It is stored once, when it first happens (``entered_play_at``,
    :func:`record_entry_into_play`, which states which turns are play), and
    never cleared, so detaching a character from its session does not take it
    out of play.

    Args:
        character: The character.
    """
    return character.entered_play_at is not None


def _complete_rows():
    """The saved characters complete enough to play: six scores and Fatigue."""
    return Character.objects.filter(
        entered_play_at__isnull=True,
        fatigue_roll__isnull=False,
        **{f"{name}__isnull": False for name in CHARACTER_ATTRIBUTE_FIELDS},
    )


def record_entry_into_play(
    *, session_id: int | None = None, battle_id: int | None = None
) -> int:
    """Mark characters as entered play, once (issue #803).

    The coordinator's ruling on #803 under the standing rule (Spencer may
    overrule): play begins only with a campaign action -- ``move_party``,
    ``advance_time``, the supply, entity and thread actions, or a house
    ruling recorded -- or with a fight, in either session mode. Narration and
    questions never count, so a player may ask which track to take and then
    play years. A turn that both plays years and runs a campaign action
    enters play after that turn's years apply. Called when such a Games
    Master turn completes (``gm.turn_record.turn_is_play``), for every
    complete character attached to its session, and when a battle starts
    (``battle.services``), for every seat holding a complete character. A
    character still being built -- no scores or no Fatigue roll -- is not in
    play.

    Args:
        session_id: A Games Master session whose turn of play completed.
        battle_id: A battle that started.

    Returns:
        How many characters entered play now.
    """
    from django.utils import timezone

    rows = _complete_rows()
    if session_id is not None:
        rows = rows.filter(gm_sessions__pk=session_id)
    elif battle_id is not None:
        rows = rows.filter(battle_combatants__battle_id=battle_id)
    else:
        return 0
    entering = list(rows.values_list("pk", flat=True))
    with transaction.atomic():
        lock_characters(entering)
        # Asked again: another start may have put one of them in play since.
        return rows.filter(pk__in=entering).update(entered_play_at=timezone.now())


def apply_experience_years(
    character: Character, track: str, years: int, *, is_game_master: bool = False
) -> tuple[str, dict[str, Any]]:
    """Play ``years`` of prior experience through the simulator.

    Simulates the run from the character's base attributes, prices the XP
    thresholds crossed, and hands both to ``Character.apply_experience_run``.

    prior-experience.md: "Characters start at 16 years of age and level 1.
    They can begin playing immediately or acquire additional skills through
    prior experience." So a player adds years before play only
    (:func:`character_in_play`, issue #803); a Game Master may after, and the
    note says it was his call.

    Returns:
        ``(note, run_result)``.

    Raises:
        CharacterChangeError: A dead character, for everyone
            (:func:`refuse_the_dead`), missing attributes, a bad number of
            years, an unknown track, or a player's character that has
            entered play.
    """
    refuse_the_dead(character)
    if not attributes_known(character):
        raise CharacterChangeError(
            "Roll or buy the six core attributes before taking years of experience",
            reason=REFUSAL_ATTRIBUTES_NOT_RECORDED,
        )
    if years < 1 or years > MAX_EXPERIENCE_YEARS_PER_RUN:
        raise CharacterChangeError(
            refusal_words().experience.years_out_of_range.format(
                maximum=MAX_EXPERIENCE_YEARS_PER_RUN
            )
        )
    chosen = get_random_track() if track in ("", RANDOM_TRACK_KEY) else track
    if chosen not in track_keys():
        raise CharacterChangeError(
            refusal_words().experience.unknown_track.format(track=track)
        )
    in_play = character_in_play(character)
    if in_play and not is_game_master:
        raise CharacterChangeError(in_play_reason())
    run_result = simulate_experience_years(
        years_requested=years,
        years_completed=character.experience_years,
        current_age=character.age,
        track=chosen,
        strength=character.strength,
        dexterity=character.dexterity,
        intelligence=character.intelligence,
        wisdom=character.wisdom,
        constitution=character.constitution,
        charisma=character.charisma,
        starting_skills=character.skills,
    )
    xp_before = character.total_xp
    # What a lowered XP left owed is paid first (#769).
    skill_points_from_xp = pay_owed_skill_points(
        character,
        calculate_skill_points_in_range(
            xp_before, xp_before + run_result["xp_awarded"]
        ),
    )
    run_result["track"] = chosen
    character.apply_experience_run(run_result, chosen, skill_points_from_xp)
    played = len(run_result["years"])
    outcome = "" if run_result["alive"] else f", and died: {character.death_cause}"
    note = (
        f"played {played} of {years} year(s) on the {chosen.replace('_', ' ')} "
        f"track ({signed(run_result['xp_awarded'])} XP, "
        f"{signed(run_result['money_earned'])} coin, "
        f"{signed(run_result['free_points_awarded'])} free skill point(s)){outcome}"
    )
    if in_play:
        note += (
            "; after the character entered play: "
            f"{refusal_words().common.the_game_masters_call}"
        )
    return note, run_result


def pay_owed_skill_points(character: Character, earned: int) -> int:
    """Pay what a lowered XP left owed out of newly earned points (#769).

    Returns:
        The points left to grant after the debt is paid.
    """
    paid = min(character.skill_points_owed, earned)
    character.skill_points_owed -= paid
    return earned - paid


def apply_xp_change(character: Character, new_xp: int) -> str:
    """Set lifetime XP and grant the skill points it earns (issue #769).

    prior-experience.md: "Skill points are granted cumulatively as XP is
    earned. For example, at 3,000 XP you would have earned 2 skill points."
    The same arithmetic a run of years is priced by
    (``calculate_skill_points_in_range``), into the same free points. Only a
    Game Master sets XP by hand (``FIELD_RULES``).

    Lowering XP takes back the points the lower total no longer earns, from
    the free points; what was already spent stays where it is and is owed
    (``skill_points_owed``), paid from the next points XP earns, so lowering
    and raising XP never makes points. Coordinator's ruling under the
    standing rule (a Game Master's correction; no refunds of what was
    bought); Spencer may overrule.

    Args:
        character: The character, changed in memory.
        new_xp: The new lifetime XP, already validated.

    Returns:
        What happened to the free points, or ``""`` when nothing did.
    """
    old_xp = character.total_xp
    character.total_xp = new_xp
    if new_xp >= old_xp:
        earned = calculate_skill_points_in_range(old_xp, new_xp)
        if not earned:
            return ""
        owed_before = character.skill_points_owed
        granted = pay_owed_skill_points(character, earned)
        character.free_skill_points += granted
        note = (
            f"{signed(granted)} free skill point(s) earned by the XP "
            f"({character.free_skill_points} free)"
        )
        if owed_before != character.skill_points_owed:
            note += (
                f"; {owed_before - character.skill_points_owed} paid what a "
                "lowered XP left owed"
            )
        return note
    lost = calculate_skill_points_from_xp(old_xp) - calculate_skill_points_from_xp(
        new_xp
    )
    if not lost:
        return ""
    taken = min(lost, character.free_skill_points)
    character.free_skill_points -= taken
    character.skill_points_owed += lost - taken
    note = (
        f"{signed(-taken)} free skill point(s) the lower XP no longer earns "
        f"({character.free_skill_points} free)"
    )
    if taken < lost:
        note += (
            f"; {lost - taken} already spent stay where they are, owed from "
            "the next XP earned"
        )
    return note


def rename_refused_reason() -> str:
    """A player's rename that would move points to another rule (issue #768)."""
    return refusal_words().services.rename_refused


def _village_choice(character: Character, old_skill: str, new_skill: str) -> bool:
    """Whether this rename is the Origin's choice of skill (location.md).

    "Village: Street smarts OR survival (choose)": the one point the Origin
    granted (``origin_skill``) moves to another skill its grant may be held
    in, and nothing else rides with it. Any origin whose row in the canon's
    location table names more than one skill offers the choice; on the
    public pages that is Village alone.
    """
    choices = _grant_skills(character.location)
    return (
        len(choices) > 1
        and character.origin_skill == old_skill
        and old_skill in choices
        and new_skill in choices
        and old_skill != new_skill
        and int((character.skills or {}).get(old_skill, 0))
        == character_rules().location.skill_points
    )


#: The chosen parts a player names: Maker Skill is "A **chosen craft**"
#: (skills glossary). Knowledge's field is not here: "the GM may let you
#: focus a field", so focusing it is the Game Master's.
PLAYER_CHOSEN_PARTS: tuple[str, ...] = ("maker skill",)


def _names_chosen_part(old_skill: str, new_skill: str) -> bool:
    """Whether this rename is a player naming the Maker Skill's craft.

    The choice is made once, from the bare skill, the way a Weapon skill is
    tied to its weapon once (#753); moving it afterwards is the Game Master's.
    """
    skill, detail = split_specialised_skill(new_skill)
    return old_skill in PLAYER_CHOSEN_PARTS and skill == old_skill and bool(detail)


def apply_skill_rename(
    character: Character, old_skill: str, new_skill: str, *, is_game_master: bool
) -> tuple[str, int]:
    """Rename one of the character's skills (issue #768).

    The rule: a rename never changes which rule a skill falls under
    (:func:`~characters.skills.glossary_skill`). A player may make the two
    choices the rules leave them -- a Village origin's Street Smarts or
    Survival (joining one already held), and the Maker Skill's craft; a
    Knowledge field is the Game Master's to allow -- and a
    Weapon skill is tied through its own control (#753). Anything else moves
    points to another skill (15 points of a track's Coins into a weapon, a
    skill out of Arcane's double cost), which only a Game Master may do.

    Args:
        character: The character, changed in memory.
        old_skill: The stored (normalised) name.
        new_skill: The new name, normalised.
        is_game_master: Whether a Game Master asked.

    Returns:
        ``(what the history records as the new name, points)``: the new name,
        with a note when a Game Master moved points to another skill. Moving
        the Origin's point between the skills its row lists is the player's
        choice whoever makes it, so it carries no note (#67).

    Raises:
        CharacterChangeError: No such skill, a name already held, a name
            past :data:`MAX_SKILL_NAME_LENGTH`, or a player moving points to
            another skill.
    """
    skills = dict(character.skills or {})
    if old_skill not in skills:
        raise CharacterChangeError(f"Skill '{old_skill}' not found")
    # Read before the rename changes the character: the row's choice is the
    # player's on every path below, so neither refused nor noted as a call.
    origin_choice = _village_choice(character, old_skill, new_skill)
    if new_skill in skills and origin_choice:
        # The Origin's point joins a Survival or Street Smarts the character
        # already holds from a track (location.md: "choose").
        del skills[old_skill]
        skills[new_skill] += character_rules().location.skill_points
        character.skills = skills
        character.origin_skill = new_skill
        return new_skill, skills[new_skill]
    if new_skill in skills:
        raise CharacterChangeError(f"Skill '{new_skill}' already exists")
    _hold_skill_name(skills, new_skill)
    if not is_game_master:
        if adds_to_attacks(old_skill) or adds_to_attacks(new_skill):
            # Every name an attack reads (issue #753).
            raise CharacterChangeError(
                "A skill that adds to attacks (Weapon or Archery) cannot "
                "be renamed, nor another skill renamed into one; only a "
                f"{GAME_MASTER} can"
            )
        if not (origin_choice or _names_chosen_part(old_skill, new_skill)):
            raise CharacterChangeError(rename_refused_reason())
    points = skills.pop(old_skill)
    skills[new_skill] = points
    character.skills = skills
    # The Origin's point goes with the skill that holds it, so an Origin
    # change then moves that point and no other (issue #754).
    if character.origin_skill == old_skill:
        character.origin_skill = new_skill
    recorded = new_skill
    if not origin_choice and glossary_skill(old_skill) != glossary_skill(new_skill):
        recorded += (
            " (points moved from another skill: "
            f"{refusal_words().common.the_game_masters_call})"
        )
    return recorded, points


def catalog_item_id(name: str) -> str:
    """The catalog id this name means, or ``""`` for a custom item (#719).

    Matched on the catalog's own name, ignoring case, so "broadsword" and
    "Broadsword" are the same thing the sheet sells.

    Args:
        name: What the item was called.
    """
    wanted = name.strip().casefold()
    for item_id, item in equipment_catalog().all_items.items():
        if item.name.casefold() == wanted:
            return item_id
    return ""


def apply_equipment(
    character: Character,
    name: str,
    quantity: int,
    *,
    purchase: bool = False,
    price: Decimal | None = None,
    combat: Mapping[str, object] | None = None,
) -> str:
    """Add ``quantity`` of a named item, stacking onto one already carried.

    With ``purchase``, a player's Games Master session gets gear the way the
    sheet does (coordinator's ruling on the #757 review): a catalog item is
    bought at the catalog's price through ``characters.purse``, and an item
    the catalog does not sell is held to the sheet's custom-item rule
    (:func:`characters.purse.charge_for_custom_item`, #927) -- bought at the
    price stated for it, refused with no price, and refused with combat
    numbers, which are a Game Master's to give (#845). Without ``purchase``
    a Game Master's session gives the item free, combat numbers and all, and
    the history line says the Game Master gave it.

    The name is resolved against the catalog first. It used to be compared
    against each stored entry's ``name``, which a catalog entry does not
    carry -- it stores only ``item_id``, ``quantity``, ``in_pack`` and
    ``notes`` -- so the comparison was always false against one. A character
    who bought a broadsword on the sheet and was then handed a broadsword by
    the Game Master ended up with two lines, the second of them with no
    ``item_id``, resolving no weight, damage or category anywhere (#719).

    Args:
        character: The character, changed in memory and not saved.
        name: What the item is called.
        quantity: How many.
        purchase: A player's session buying it, rather than a Game Master's
            giving it.
        price: The price of one in MU, for an item the catalog does not sell;
            None when none was stated. A catalog item's price is the
            catalog's, whatever is stated.
        combat: A custom item's combat numbers -- ``category`` (weapons,
            armor or shield) with ``damage``, ``stops`` or ``dex_penalty`` --
            held to the sheet's bounds. Such an item is a line of its own.

    Raises:
        CharacterChangeError: A quantity out of range, combat numbers for a
            catalog item, or whatever the purse refuses.
    """
    if quantity < 1:
        raise CharacterChangeError("An item's quantity must be at least one")
    equipment = list(character.equipment or [])
    item_id = catalog_item_id(name)
    if combat and item_id:
        raise CharacterChangeError(
            f"{get_item_name(item_id)} is sold from the catalog, which sets its "
            "numbers; an item with its own needs a name the catalog does not use"
        )
    custom_item = None
    if not item_id:
        custom_item, refusal = custom_equipment_item(
            {"name": name, "cost": price or 0, **(combat or {})}
        )
        if refusal:
            raise CharacterChangeError(refusal)
        name = custom_item["name"]
    carried_item = None
    # An item with its own combat numbers is never stacked onto another of
    # the same name, whose numbers may differ; the sheet adds it as a line.
    for item in () if combat else equipment:
        stored_id = str(item.get("item_id", ""))
        carried = (
            stored_id == item_id
            if item_id and stored_id
            else str(item.get("name", "")).casefold() == name.casefold()
        )
        if carried:
            carried_item = item
            break
    # One line holds at most what the sheet and the importer accept, so a
    # character always survives its own export (issue #800): two gifts of 999
    # used to stack to 1,998, which the importer refuses.
    held = int(carried_item.get("quantity", 1)) if carried_item is not None else 0
    if held + quantity > MAX_EQUIPMENT_QUANTITY:
        raise CharacterChangeError(
            f"One line of equipment holds at most {MAX_EQUIPMENT_QUANTITY}; "
            f"{held} are carried and {quantity} more would make {held + quantity}"
        )
    paid = ""
    try:
        if purchase and item_id:
            # A player's session buys nothing before the wealth roll, as the
            # sheet does not (issue #851); a purchase is a player's.
            if catalog_price(item_id) > 0:
                hold_purchase_to_wealth(character, is_game_master=False)
            paid = f"; {charge_for_catalog_item(character, item_id, quantity)}"
        elif carried_item is not None and custom_item is not None:
            # More of a custom item already carried is bought at its stored
            # cost, as the sheet's quantity raise buys it, whatever price the
            # plan states (review of #927).
            name = str(carried_item.get("name", name))
            line = charge_for_more_of_custom_item(
                character, carried_item, quantity, is_game_master=not purchase
            )
            paid = f"; {line}" if line else ""
        elif custom_item is not None:
            line = charge_for_custom_item(
                character,
                name,
                str(custom_item["category"]),
                price,
                quantity,
                is_game_master=not purchase,
            )
            paid = f"; {line}" if line else ""
    except PurseError as refusal:
        raise CharacterChangeError(str(refusal)) from refusal
    if carried_item is not None:
        carried_item["quantity"] = held + quantity
        character.equipment = equipment
        stored_id = str(carried_item.get("item_id", ""))
        called = (
            get_item_name(stored_id)
            if stored_id and stored_id != "custom"
            else carried_item.get("name", name)
        )
        return f"now carrying {carried_item['quantity']} × {called}{paid}"
    # A catalog item is stored the way the sheet stores one, so what the
    # Game Master hands over weighs and fights like the thing it is named
    # after; anything the catalog does not sell is the sheet's custom item.
    if custom_item is None:
        equipment.append({"item_id": item_id, "quantity": quantity})
        name = get_item_name(item_id)
    else:
        custom_item["quantity"] = quantity
        equipment.append(custom_item)
    character.equipment = equipment
    numbers = _custom_combat_numbers(custom_item)
    return f"picked up {quantity} × {name}{numbers}{paid}"


def _custom_combat_numbers(item: dict[str, Any] | None) -> str:
    """A custom item's combat numbers for its history line, or ``""``."""
    if item is None:
        return ""
    if item.get("category") == "weapons":
        return f" (damage {item.get('damage')})"
    if item.get("category") in ("armor", "shield"):
        return f" ({item.get('stops')} Stops, DEX {signed(int(item.get('dex_penalty') or 0))})"
    return ""


#: The background fields a Games Master records as changes (issue #571).
BACKGROUND_FIELDS: tuple[str, ...] = ("provenance_class", "location", "wealth_level")


def apply_name(character: Character, name: str) -> str:
    """Rename the character. The record keeps its id.

    Held to the one name rule, ``Character.clean_field_value("name", ...)``,
    as the sheet's rename, the creation page and the import are (issue #870).

    Raises:
        ValidationError: The name breaks the rule.
    """
    character.name = str(Character.clean_field_value("name", name))
    return f"named {character.name}"


# ---------------------------------------------------------------------------
# The locked calls: lock, apply, save, append to history.
# ---------------------------------------------------------------------------


def _single(
    character_id: int,
    field_name: str,
    apply: Callable[[Character], str],
    *,
    actor: User | None,
    authorize: Callable[[Character], None] | None,
    dead: DeadCharacterWrite | None = None,
) -> ChangeResult:
    with changing(character_id, actor=actor, authorize=authorize, dead=dead) as change:
        note = apply(change.character)
        change.note(field_name, "", note)
    return ChangeResult(change.character, note)


def set_attribute(
    character_id: int,
    name: str,
    value: int,
    *,
    actor: User | None = None,
    is_game_master: bool = False,
    authorize: Callable[[Character], None] | None = None,
) -> ChangeResult:
    """Record one attribute, or all six with ``name="all"``."""
    return _single(
        character_id,
        name,
        lambda character: apply_recorded_attributes(
            character, name, value, is_game_master=is_game_master
        ),
        actor=actor,
        authorize=authorize,
    )


def roll_fatigue(
    character_id: int,
    *,
    value: int | None = None,
    actor: User | None = None,
    authorize: Callable[[Character], None] | None = None,
    once_for_players: bool = True,
    is_game_master: bool = False,
) -> ChangeResult:
    """Roll (or record a stated) Fatigue roll.

    Args:
        once_for_players: Refuse a player a second roll (issue #590). On by
            default (issue #748), so a new caller is held unless it says
            otherwise.
        is_game_master: Whether a Game Master asked, who may roll again.
    """

    def apply(character: Character) -> str:
        if once_for_players:
            check_first_roll(
                character.fatigue_roll is not None,
                "The Fatigue roll is",
                is_game_master,
            )
        return apply_fatigue_roll(character, value)

    return _single(
        character_id, "fatigue_roll", apply, actor=actor, authorize=authorize
    )


def apply_origin_to_literacy(
    character: Character, old_origin: str
) -> list[tuple[str, object, str]]:
    """Follow an Origin change through to the literacy record (#741, #743).

    Spencer's ruling: when a Game Master changes the Origin of a character
    whose literacy has been decided, literacy is rolled again against the new
    origin's check, through :func:`apply_literacy_roll`, and the player's
    Origin lock survives. "Decided" is a roll ever made, or a Game Master's
    ruling at "Consult DM" (#743): a ruling belongs to "Consult DM", so a move
    to an origin with a check withdraws it and rolls the check. A new origin
    of "Consult DM" publishes no check, so there is nothing to roll: a stored
    roll is cleared and the Game Master decides, while ``literacy_rolled``
    stays set so the player is still held to the roll they had. Nothing
    happens before any roll or ruling, or when the origin did not actually
    change. A player never reaches here with a decided check:
    :func:`change_field` refuses them first.

    Args:
        character: The character, its ``location`` already changed.
        old_origin: The origin it had before the change.

    Returns:
        The history lines, as ``(field, old value, line)``: the ruling's
        withdrawal under ``literacy_ruling``, the roll's under
        ``literacy_roll``.
    """
    new_origin = character.location
    if new_origin == old_origin:
        return []
    because = f"because Origin changed from {old_origin} to {new_origin}"
    has_check = character.location_literacy_modifier is not None
    lines: list[tuple[str, object, str]] = []
    ruling = character.literacy_ruling
    if has_check and ruling is not None:
        character.literacy_ruling = None
        lines.append(
            (
                "literacy_ruling",
                ruling,
                f"the {GAME_MASTER}'s ruling "
                f"({'literate' if ruling else 'illiterate'}) withdrawn {because}, "
                "which has a check to roll",
            )
        )
    roll_before = character.literacy_roll
    if has_check and (character.literacy_rolled or ruling is not None):
        note = apply_literacy_roll(character, is_game_master=True)
        lines.append(
            ("literacy_roll", roll_before, f"literacy rerolled {because}: {note}")
        )
    elif not has_check and character.literacy_roll is not None:
        character.literacy_roll = None
        lines.append(
            (
                "literacy_roll",
                roll_before,
                f"literacy roll {roll_before} cleared {because}, which publishes "
                f"no check; the {GAME_MASTER} decides whether this character can "
                "read",
            )
        )
    return lines


def _grant_skills(origin: str) -> tuple[str, ...]:
    """The skills ``origin``'s grant may be held in, the granted one first."""
    return tuple(normalize_skill_name(name) for name in location_skill_choices(origin))


def held_origin_skill(origin: str, skills: object) -> str:
    """The skill ``skills`` holds the ``origin``'s grant in, or ``""``.

    For a character whose grant was never recorded (``origin_skill``): the
    first skill its Origin's grant may be held in that it has, the rule
    migration ``0021`` applies to existing characters (it keeps a frozen copy
    of it). A Game Master's import of a file written before #754 comes here,
    so its grant is not given a second time on the next Origin change.

    Args:
        origin: The Origin (``location``).
        skills: The character's skills; anything but a mapping holds nothing.
    """
    if not isinstance(skills, Mapping):
        return ""
    held = {normalize_skill_name(str(name)) for name in skills}
    for choice in _grant_skills(origin):
        if choice in held:
            return choice
    return ""


def apply_origin_skill(
    character: Character, old_origin: str | None
) -> list[tuple[str, object, str]]:
    """Move the point the Origin grants to follow the Origin (issue #754).

    location.md: "City: Street smarts ... Village: Street smarts OR survival
    (choose) ... Rural: Survival", one point each (the canon's
    ``location.skill_points``).
    The grant was made at creation and never again, so a City character moved
    to Rural kept Street Smarts and got no Survival.

    The grant is on the record (``Character.origin_skill``), so exactly that
    point moves: it is taken off the skill holding it, and the new Origin's
    point is added, to a skill the character may already have bought points
    in. A grant the new Origin gives too stays where it is: City and Village
    share Street Smarts, and a Village character who took Survival holds the
    Rural grant already.

    The rule holds for whoever may move the Origin: a player who chose it,
    before literacy is rolled (``can_change_origin``; a rolled one is fixed for
    them, ``field_rolled``), a Game Master at any time.

    Args:
        character: The character, its ``location`` already changed.
        old_origin: The Origin before the change, or ``None`` when nobody had
            rolled or chosen one (``location_recorded`` was off), which is the
            first time an Origin is set even when it names the same one.

    Returns:
        The history lines, as ``(field, old value, line)``, all under
        ``skills``.
    """
    new_origin = character.location
    if old_origin == new_origin:
        return []
    new_choices = _grant_skills(new_origin)
    skill_points = character_rules().location.skill_points
    held = character.origin_skill
    skills = dict(character.skills or {})
    if held and held in new_choices and held in skills:
        return []
    lines: list[tuple[str, object, str]] = []
    if held and held in skills:
        before = dict(skills)
        skills[held] -= skill_points
        if skills[held] <= 0:
            del skills[held]
        lines.append(
            (
                "skills",
                before,
                f"{held} {skill_points} taken back: the "
                f"{old_origin or 'earlier'} origin's grant, which the "
                f"{new_origin} origin does not give",
            )
        )
    character.origin_skill = ""
    if new_choices:
        before = dict(skills)
        granted = new_choices[0]
        skills[granted] = skills.get(granted, 0) + skill_points
        character.origin_skill = granted
        lines.append(
            (
                "skills",
                before,
                f"{granted} {skill_points} granted by the {new_origin} origin",
            )
        )
    character.skills = skills
    return lines


def follow_origin(
    character: Character, old_origin: str, *, was_recorded: bool
) -> list[tuple[str, object, str]]:
    """Follow an Origin change to what hangs on it: the skill and literacy.

    The one place all three are followed, so the editor, the chat's
    ``set_background`` and the Origin roll cannot follow one and not the
    other (issues #741, #754), and the Game Master's origin ruling (#801).

    Args:
        character: The character, its ``location`` already changed.
        old_origin: The Origin before the change.
        was_recorded: Whether anybody had rolled or chosen that Origin.

    Returns:
        The history lines, as ``(field, old value, line)``.
    """
    return [
        *apply_origin_skill(character, old_origin if was_recorded else None),
        *apply_origin_to_literacy(character, old_origin),
        *withdraw_origin_ruling(character),
    ]


def withdraw_origin_ruling(character: Character) -> list[tuple[str, object, str]]:
    """Drop the Game Master's origin ruling off "Consult DM" (issue #801).

    The ruling says what a Consult DM origin is, so it belongs to that row,
    as the literacy ruling does (#743); an Origin moved to a row of the
    table, chosen or rolled, withdraws it.

    Returns:
        The history line, as ``(field, old value, line)``, or nothing.
    """
    ruling = character.origin_ruling
    if not ruling or character.origin_defers_to_game_master:
        return []
    character.origin_ruling = ""
    return [
        (
            "origin_ruling",
            ruling,
            f"the {GAME_MASTER}'s origin ruling ({ruling}) withdrawn because "
            f"Origin changed to {character.location}",
        )
    ]


def change_field(
    change: Change, field_name: str, value: object, *, is_game_master: bool
) -> list[str]:
    """Set one validated field on a locked row, with its history (#741).

    The one place the Origin lock and a Game Master's literacy reroll are
    enforced, so every way the Origin changes is held to them: the editor's
    :func:`update_field` and the Games Master's :func:`set_background` both
    come through here.

    Args:
        change: The change in progress.
        field_name: A field ``Character.clean_field_value`` has validated.
        value: Its cleaned value.
        is_game_master: Whether a Game Master asked. A player may not change
            the Origin once literacy is rolled (:func:`can_change_origin`); a
            Game Master's change rolls it again (:func:`apply_origin_to_literacy`)
            as its own history line.

    Returns:
        The history lines, one for the field and one for each change to the
        literacy record.

    Raises:
        CharacterChangeError: A field this asker may not set
            (:func:`check_field_author`, issue #748), or a player changing a
            rolled character's Origin.
    """
    character = change.character
    check_field_author(character, field_name, is_game_master=is_game_master)
    check_player_choice(field_name, value, is_game_master=is_game_master)
    if field_name == "location" and not can_change_origin(
        character, is_game_master=is_game_master
    ):
        raise CharacterChangeError(origin_fixed_reason())
    if (
        field_name == "origin_ruling"
        and value
        and not character.origin_defers_to_game_master
    ):
        raise CharacterChangeError(
            f"The {character.location} origin is a row of the table; a "
            f"{GAME_MASTER}'s origin ruling is for the origin the rules leave to him"
        )
    if field_name == "total_xp":
        old_xp = character.total_xp
        points_before = character.free_skill_points
        granted = apply_xp_change(character, int(str(value)))
        change.note(field_name, old_xp, value)
        notes = [f"{field_name} set to {value}"]
        if granted:
            change.note("free_skill_points", points_before, character.free_skill_points)
            notes.append(granted)
        return notes
    beyond = ""
    if field_name in CHARACTER_ATTRIBUTE_FIELDS and is_game_master:
        # The same limits the Games Master's stated scores are held to.
        beyond = check_attribute(field_name, int(str(value)), is_game_master)
    elif field_name in CHARACTER_ATTRIBUTE_FIELDS:
        append_dice_log(
            character, check_point_buy(character, field_name, int(str(value)))
        )
        # A typed score commits the character to the buy (bought_scores).
        character.scores_bought = True
    origin_was_recorded = character.location_recorded
    old = character.apply_field_change(field_name, value)
    if field_name in SECRET_FIELDS:
        # The history is the player's to read (Recent Changes): it records
        # that the Game Master wrote something, never what (#810).
        secret_note = refusal_words().services.secret_history_note
        change.note(SECRET_HISTORY_FIELD, "", secret_note)
        return [secret_note]
    change.note(field_name, old, value)
    notes = [
        refusal_words().services.set_to.format(
            field=field_name, value=value, beyond=beyond
        )
    ]
    if field_name == "location":
        # Chosen is on the record as much as rolled (location.md: "Roll
        # percentile dice or choose").
        character.location_recorded = True
        for followed_field, before, line in follow_origin(
            character, str(old), was_recorded=origin_was_recorded
        ):
            change.note(followed_field, before, line)
            notes.append(line)
    if field_name in ("provenance_class", "provenance_detail"):
        character.provenance_recorded = True
    if field_name == "wealth_level":
        coin_before = character.starting_coin
        coin_note = apply_wealth_to_coin(character)
        change.note("starting_coin", coin_before, character.starting_coin)
        notes.append(coin_note)
    return notes


def append_dice_log(character: Character, line: str) -> None:
    """Add a line to the character's dice log, keeping the newest lines.

    Every die the server throws for the character off the battle board goes
    here, at creation, on the sheet and through the Games Master's record
    changes: the attribute, physical, background, Fatigue and literacy rolls,
    the survival save, skill and attribute checks, a sheet attack and a cast
    (issue #147). Two kinds of roll keep their own record instead: a battle's
    in its events, and the prior-experience years' in the experience log. A
    total a Game Master states from his table is in the history only.

    The log keeps the newest :data:`~characters.models.MAX_DICE_LOG_LINES`
    lines and counts the ones it drops (``dice_log_lines_dropped``), which
    the sheet says (issue #157). A save that names its fields names
    :data:`~characters.models.DICE_LOG_FIELDS`.
    """
    if not line:
        return
    lines = [*(character.dice_log or "").splitlines(), *line.splitlines()]
    dropped = max(0, len(lines) - MAX_DICE_LOG_LINES)
    character.dice_log = "\n".join(lines[dropped:])
    character.dice_log_lines_dropped = (character.dice_log_lines_dropped or 0) + dropped


def _format_coin(coin: int | None) -> str:
    return unknown_starting_coin() if coin is None else str(coin)


def apply_wealth_to_coin(character: Character) -> str:
    """Follow a Game Master's wealth setting through to the coin (issue #749).

    Spencer's ruling: starting coin is rolled once, when wealth is first
    recorded, and is never rolled again by re-selecting the same or another
    level; a Game Master may reroll it explicitly
    (:func:`apply_starting_coin_roll`) or type it. So the first recorded level
    sets the coin from the wealth table (a Merchant's d100 into the dice log,
    a Rich character's "Consult DM" as no number), and any later change keeps
    the coin as it is.

    Args:
        character: The character, its ``wealth_level`` already changed.

    Returns:
        The history line saying what happened to the coin.
    """
    if character.wealth_recorded:
        return (
            f"starting coin kept at {_format_coin(character.starting_coin)}; "
            f"a {GAME_MASTER} may reroll it"
        )
    coin, detail = starting_coin_for_wealth(character.wealth_level)
    character.starting_coin = coin
    character.wealth_recorded = True
    append_dice_log(
        character,
        f"Wealth: set to {character.wealth_level}, starting coin = {detail}",
    )
    return f"starting coin set to {detail}"


def apply_provenance_roll(character: Character, *, is_game_master: bool = False) -> str:
    """Roll the provenance tables and record the result (issue #749).

    provenance.md: "Roll percentile dice or choose Merchant/Commoner. You must
    roll for Nobility". Spencer's ruling (2026-09-28) closes the choice: a
    player rolls provenance once and cannot choose it; a Game Master may set it
    or roll again.

    Raises:
        CharacterChangeError: A player asking for a provenance already recorded.
    """
    check_first_roll(character.provenance_recorded, "Provenance is", is_game_master)
    social_class, detail, log = roll_provenance_logged()
    character.provenance_class = social_class
    character.provenance_detail = detail
    character.provenance_recorded = True
    append_dice_log(character, log)
    return f"rolled provenance: {log}"


def apply_wealth_roll(character: Character, *, is_game_master: bool = False) -> str:
    """Roll the wealth table, and the coin with it, once (issue #749).

    wealth.md: "Roll percentile dice (or choose if you don't want to be
    rich)"; Merchant coin is 100 + percentile dice and Rich is "Consult DM".
    Spencer's ruling: a player rolls wealth and cannot choose it; the coin is
    rolled with it and never again by re-selecting; a Game Master may roll
    again.

    Raises:
        CharacterChangeError: A player asking for a wealth already recorded.
    """
    check_first_roll(character.wealth_recorded, "Wealth is", is_game_master)
    level, coin, log = roll_wealth_logged()
    character.wealth_level = level
    character.starting_coin = coin
    character.wealth_recorded = True
    append_dice_log(character, log)
    return f"rolled wealth: {log}"


def school_set_by_game_master_reason() -> str:
    """Why a player may not roll the school (issue #18): a Game Master set it."""
    return refusal_words().services.school_set_by_game_master


def can_roll_school(character: Character, *, is_game_master: bool) -> bool:
    """Whether this asker may roll the character's school of magic now (#18).

    The rule is :func:`apply_school_roll`'s, which enforces the same limits.
    A canon with no school table has nothing to roll. A player rolls once,
    and not over a school a Game Master set without a roll; a Game Master may
    roll again.
    """
    if magic_schools() is None:
        return False
    if is_game_master:
        return True
    return character.magic_school_roll is None and not character.magic_school


def apply_school_roll(character: Character, *, is_game_master: bool = False) -> str:
    """Roll the caster's school of magic on the canon's table (issue #18).

    schools-of-magic.md heads its lists "Common Schools (0-70%)" and "Less
    Common Schools (71-100%)"; the canon's ``schools`` block carries them
    (``battle.magic_rules``). The d100 lands on a row: a row naming one
    school makes it the caster's, one naming several leaves the choice among
    them to the player (``characters.magic.choose_school``). A Game Master's
    roll over a school the new row does not name clears it, so the record
    never holds a school its roll does not open; the history keeps it.

    Raises:
        CharacterChangeError: The canon has no school table; a player asking
            for a roll already made, or over a school a Game Master set.
    """
    table = magic_schools()
    if table is None:
        raise CharacterChangeError(
            "This canon names no schools of magic, so there is no school to roll"
        )
    check_first_roll(
        character.magic_school_roll is not None,
        "The school of magic is",
        is_game_master,
    )
    if character.magic_school and not is_game_master:
        raise CharacterChangeError(school_set_by_game_master_reason())
    roll = roll_d100()
    row = table.row_for(roll)
    log = f"School of magic: d100={roll} -> {row.label} ({', '.join(row.schools)})"
    append_dice_log(character, log)
    character.magic_school_roll = roll
    held = character.magic_school
    if len(row.schools) == 1:
        character.magic_school = row.schools[0]
        return f"rolled the school of magic: {log}; the school is {row.schools[0]}"
    if held in row.schools:
        return f"rolled the school of magic: {log}; the {held} school stands"
    character.magic_school = ""
    cleared = f"; the {held} school, not on this list, is cleared" if held else ""
    return f"rolled the school of magic: {log}{cleared}; choose one of them"


def apply_origin_roll(character: Character, *, is_game_master: bool = False) -> str:
    """Roll the location table for the Origin and follow it (issue #754).

    location.md: "Roll percentile dice or choose". The dice log gets the
    creation page's two lines, the roll and the Origin's effects; the skill
    and literacy follow as they do for a chosen Origin (:func:`follow_origin`).

    A player rolls an Origin nobody has recorded, once (the #636 rule, as
    for provenance and wealth), and the roll is final for them
    (:func:`field_rolled`, Spencer's ruling on #970); one they chose they may
    choose again on the sheet, before literacy fixes it. A Game Master may
    roll again.

    Raises:
        CharacterChangeError: A player whose Origin is fixed by a literacy
            roll or ruling (:func:`can_change_origin`), or already recorded.
    """
    if not can_change_origin(character, is_game_master=is_game_master):
        raise CharacterChangeError(origin_fixed_reason())
    check_first_roll(character.location_recorded, "The origin is", is_game_master)
    old_origin = character.location
    was_recorded = character.location_recorded
    location, log = roll_location_logged()
    character.location = location
    character.location_recorded = True
    append_dice_log(character, log)
    character.record_roll("location")
    followed = follow_origin(character, old_origin, was_recorded=was_recorded)
    granted = any(
        line.endswith(f"granted by the {location} origin") for *_, line in followed
    )
    # The creation page's effects line when the grant was made here; when the
    # Origin's grant was already held (a reroll onto the same Origin, or one
    # sharing it), the log says the point stayed rather than claiming a new one.
    if granted or not character.origin_skill:
        append_dice_log(character, location_effects(location)[1])
    else:
        append_dice_log(
            character,
            f"Location effects: {character.origin_skill} "
            f"{character_rules().location.skill_points} "
            f"point kept from before, {literacy_check_text(location)}",
        )
    return "; ".join([f"rolled the origin: {log}", *(line for *_, line in followed)])


def background_already_rolled() -> str:
    """Why a player's second background roll is refused (issue #754, the #636
    one-roll rule, and Spencer's rulings on #749)."""
    return refusal_words().services.background_already_rolled


def apply_background_roll(
    character: Character, *, is_game_master: bool = False
) -> list[str]:
    """Roll origin, provenance and wealth, as the creation page does (#754).

    The same table functions and dice-log lines as
    ``dice.roll_secondary_character_stats``, in its order: provenance, origin
    (with its effects and skill), wealth (with its coin). A player rolls each
    part nobody has recorded, once; an Origin fixed by literacy is left for a
    Game Master. A Game Master rolls all three again.

    Args:
        character: The character.
        is_game_master: Whether a Game Master asked.

    Returns:
        One note per roll made.

    Raises:
        CharacterChangeError: A player with nothing left to roll.
    """
    roll_provenance = is_game_master or not character.provenance_recorded
    roll_origin = is_game_master or not character.location_recorded
    roll_wealth = is_game_master or not character.wealth_recorded
    origin_fixed = roll_origin and not can_change_origin(
        character, is_game_master=is_game_master
    )
    roll_origin = roll_origin and not origin_fixed
    if not (roll_provenance or roll_origin or roll_wealth):
        raise CharacterChangeError(
            origin_fixed_reason() if origin_fixed else background_already_rolled()
        )
    notes = []
    if roll_provenance:
        notes.append(apply_provenance_roll(character, is_game_master=is_game_master))
    if roll_origin:
        notes.append(apply_origin_roll(character, is_game_master=is_game_master))
    if roll_wealth:
        notes.append(apply_wealth_roll(character, is_game_master=is_game_master))
    return notes


def apply_starting_coin_roll(
    character: Character, *, is_game_master: bool = False
) -> str:
    """Reroll the starting coin for the recorded wealth level (issue #749).

    Only a Game Master may: the ruling rolls the coin once, and this is the
    explicit reroll it leaves them.

    Raises:
        CharacterChangeError: A player, or a level whose coin the table does
            not give (Rich, "Consult DM"), which a Game Master types instead.
    """
    if not is_game_master:
        raise CharacterChangeError(refusal_words().services.starting_coin_rolled_once)
    if not wealth_gives_coin(character.wealth_level):
        raise CharacterChangeError(
            refusal_words().services.starting_coin_not_in_table.format(
                wealth=character.wealth_level, undecided_coin=unknown_starting_coin()
            )
        )
    coin, detail = starting_coin_for_wealth(character.wealth_level)
    character.starting_coin = coin
    append_dice_log(character, f"Starting coin rerolled: {detail}")
    return f"starting coin rerolled: {detail}"


def apply_appearance_roll(character: Character, *, is_game_master: bool = False) -> str:
    """Roll the 1d6 appearance and record it (issue #748).

    attributes.md: "Roll 1d6: 1 is pretty, 6 is ugly. If you roll a 1 or 6,
    ask the GM to further qualify." A player rolls once; a Game Master may
    roll again, or qualify the result by typing it.

    Raises:
        CharacterChangeError: A player asking for an appearance already rolled.
    """
    check_first_roll(bool(character.appearance_roll), "Appearance is", is_game_master)
    value, log = roll_appearance_logged()
    character.appearance_roll = str(value)
    append_dice_log(character, f"Appearance: {log}")
    note = f"rolled appearance, {log}"
    if value in (1, 6):
        note += f"; a 1 or a 6 is for the {GAME_MASTER} to qualify"
    return note


def roll_lines(dice_log: str, field_name: str) -> list[str]:
    """The dice-log lines that record a roll of a "choose or roll" field.

    Before issue #157 these lines were the one-roll record; now
    ``Character.rolled_fields`` is, and this reads only a log written before
    it (:func:`roll_records_in_log`). The dice log is written by code alone
    (``FIELD_RULES``: nobody), so each line is a roll this site made: a
    height or weight at creation
    (``dice.roll_physical_features``), on the Games Master's roster, or on
    the sheet (:func:`apply_physical_roll`), issue #941; an Origin at
    creation, on the roster or on the sheet (:func:`apply_origin_roll`),
    issue #970; and the line an import writes for a roll it kept from the
    importer's own character. Each starts with the field's
    :data:`ROLL_LOG_LABELS` label; the Origin's effects line ("Location
    effects: ...") does not.

    Args:
        dice_log: A character's dice log.
        field_name: A field of :data:`ROLL_FIXED_REASONS`.

    Returns:
        The lines, oldest first.
    """
    prefix = f"{ROLL_LOG_LABELS[field_name]}: "
    return [line for line in dice_log.splitlines() if line.startswith(prefix)]


@dataclass(frozen=True)
class RollRecords:
    """The two records a dice log written before issue #157 held.

    Attributes:
        scores_bought: Whether a line records a bought score
            (:func:`characters.dice.is_point_buy_log_line`).
        rolled_fields: The fields of :data:`ROLL_FIXED_REASONS` a line
            records a roll of (:func:`roll_lines`), in that table's order.
    """

    scores_bought: bool
    rolled_fields: list[str]


def roll_records_in_log(dice_log: str) -> RollRecords:
    """What a dice log written before issue #157 says of the two records.

    Read where nothing else holds them: a Game Master's import of a file
    exported before the records had fields of their own
    (``characters.import_service``). Migration 0031 froze the same readers
    for the characters that existed then.

    Args:
        dice_log: The log.
    """
    return RollRecords(
        scores_bought=any(
            is_point_buy_log_line(line) for line in dice_log.splitlines()
        ),
        rolled_fields=[
            field_name
            for field_name in ROLL_FIXED_REASONS
            if roll_lines(dice_log, field_name)
        ],
    )


def _roll_height() -> tuple[str, str]:
    """attributes.md: height is 1d6, rolled again on a 1 or a 6."""
    return roll_demon_die_logged()


def _roll_weight() -> tuple[str, str]:
    """attributes.md: base weight is a plain 1d6."""
    value, log = roll_d6_logged()
    return str(value), log


#: The dice each physical roll the sheet offers throws, the same dice
#: ``dice.roll_physical_features`` throws at creation.
_PHYSICAL_ROLLERS: Mapping[str, Callable[[], tuple[str, str]]] = MappingProxyType(
    {"height_roll": _roll_height, "weight_roll": _roll_weight}
)


def may_roll_physical(
    character: Character, field_name: str, *, is_game_master: bool
) -> bool:
    """Whether this asker may roll a height or weight now (issue #941).

    A Game Master may roll any time. A player rolls a blank one, once: a
    character whose roll of it is on the record (:func:`field_rolled`) has
    had its roll, so clearing the cell does not buy another. A player who would rather choose
    a face types it instead, before any roll (:func:`player_chosen_face_reasons`);
    after one the cell is fixed for them (:func:`field_rolled`, #948).
    """
    if is_game_master:
        return True
    return not getattr(character, field_name) and not field_rolled(
        character, field_name
    )


def apply_physical_roll(
    character: Character, field_name: str, *, is_game_master: bool = False
) -> str:
    """Roll a height or weight on the sheet and record it (issue #941).

    A player's import blanks a height chain the importer's own records do
    not hold (#939), and the sheet offered no way to roll it again: this is
    that way, with the dice creation uses, written to the dice log.

    Raises:
        CharacterChangeError: A player whose character has a value or has
            had its roll.
    """
    label = DIE_ROLL_FIELDS[field_name]
    if not may_roll_physical(character, field_name, is_game_master=is_game_master):
        raise CharacterChangeError(
            f"{label} is already recorded or rolled; only a {GAME_MASTER} can "
            "roll it again"
        )
    value, log = _PHYSICAL_ROLLERS[field_name]()
    setattr(character, field_name, value)
    append_dice_log(character, f"{label}: {log}")
    character.record_roll(field_name)
    return f"rolled {label.lower()}, {log}"


def _physical_sheet_roll(field_name: str) -> "SheetRoll":
    """The sheet's roll for a height or weight (issue #941)."""
    label = DIE_ROLL_FIELDS[field_name].lower()
    return SheetRoll(
        (field_name,),
        lambda character, is_game_master=False: apply_physical_roll(
            character, field_name, is_game_master=is_game_master
        ),
        lambda character, is_game_master: may_roll_physical(
            character, field_name, is_game_master=is_game_master
        ),
        lambda character: bool(getattr(character, field_name)),
        f"Roll {label} again? The recorded {label} is replaced; the history keeps it.",
    )


def apply_sheet_attribute_roll(
    character: Character, *, is_game_master: bool = False
) -> str:
    """The sheet's attribute roll: the missing scores, or all six again.

    A character with scores missing (#571) rolls the canon's attribute dice
    for each missing one:
    the rules roll a score nobody has recorded. A player who has bought any
    score is held to the buy instead (:func:`bought_scores`). With all six
    recorded it is :func:`apply_rolled_attributes`, which only a Game Master
    may ask for. The chat's roll keeps its own all-or-nothing rule.
    """
    missing = [
        name for name in CHARACTER_ATTRIBUTE_FIELDS if getattr(character, name) is None
    ]
    if not missing:
        return apply_rolled_attributes(character, is_game_master=is_game_master)
    if bought_scores(character) and not is_game_master:
        raise CharacterChangeError(bought_not_rolled_reason())
    rolled = []
    for name in missing:
        total, log = roll_attribute_logged()
        setattr(character, name, total)
        rolled.append(f"{name} {log}")
        append_dice_log(character, f"{name}: {log}")
    return "rolled the missing attributes: " + "; ".join(rolled)


@dataclass(frozen=True)
class SheetRoll:
    """One roll the character sheet offers (issues #748, #749).

    Attributes:
        fields: The fields the roll writes; each one's old and new value goes
            into the history, so a Game Master's reroll keeps what it replaced.
        apply: The rule, as ``apply(character, is_game_master=...)``.
        may_roll: Whether the page should offer it to this asker now; the
            rule enforces the same limit, so a hidden control is never the
            only guard.
        rerolls: Whether rolling now replaces a recorded value, which the page
            asks a Game Master to confirm first.
        confirm: What the page asks when it does.
    """

    fields: tuple[str, ...]
    apply: Callable[..., str]
    may_roll: Callable[[Character, bool], bool]
    rerolls: Callable[[Character], bool]
    confirm: str


@dataclass(frozen=True)
class RollOffer:
    """What the page offers for one roll.

    Attributes:
        available: Render the control.
        confirm: The question to ask before rolling, when the roll would
            replace a recorded value; empty otherwise.
    """

    available: bool
    confirm: str


#: The rolls the sheet offers besides Fatigue and literacy, which keep their
#: own endpoints (#636, #741). A player rolls each once; a Game Master may
#: roll again.
SHEET_ROLLS: Mapping[str, SheetRoll] = MappingProxyType(
    {
        "attributes": SheetRoll(
            CHARACTER_ATTRIBUTE_FIELDS,
            apply_sheet_attribute_roll,
            lambda character, is_game_master: is_game_master
            or not (attributes_known(character) or bought_scores(character)),
            attributes_known,
            "Roll all six attributes again? The recorded scores are replaced; "
            "the history keeps them.",
        ),
        "appearance": SheetRoll(
            ("appearance_roll",),
            apply_appearance_roll,
            lambda character, is_game_master: is_game_master
            or not character.appearance_roll,
            lambda character: bool(character.appearance_roll),
            "Roll appearance again? The recorded appearance is replaced; "
            "the history keeps it.",
        ),
        # A blank height or weight, which a player's import leaves when the
        # file's chain is not on the importer's own record (issue #941).
        "height": _physical_sheet_roll("height_roll"),
        "weight": _physical_sheet_roll("weight_roll"),
        "provenance": SheetRoll(
            ("provenance_class", "provenance_detail"),
            apply_provenance_roll,
            lambda character, is_game_master: is_game_master
            or not character.provenance_recorded,
            lambda character: character.provenance_recorded,
            "Roll provenance again? The recorded class and detail are replaced; "
            "the history keeps them.",
        ),
        # location.md: "Roll percentile dice or choose" (issue #754). A player
        # rolls an Origin nobody rolled or chose, unless literacy fixes it; a
        # Game Master may roll again. The skill and literacy follow.
        "origin": SheetRoll(
            ("location", "skills", "literacy_roll", "literacy_ruling", "origin_ruling"),
            apply_origin_roll,
            lambda character, is_game_master: is_game_master
            or (
                not character.location_recorded
                and can_change_origin(character, is_game_master=False)
            ),
            lambda character: character.location_recorded,
            "Roll the origin again? The recorded origin is replaced, its skill "
            "moves, and a rolled literacy check is rolled again; the history "
            "keeps them.",
        ),
        "wealth": SheetRoll(
            ("wealth_level", "starting_coin"),
            apply_wealth_roll,
            lambda character, is_game_master: is_game_master
            or not character.wealth_recorded,
            lambda character: character.wealth_recorded,
            "Roll wealth again? The recorded level and coin are replaced; "
            "the history keeps them.",
        ),
        # schools-of-magic.md's d100 lists (issue #18). A player rolls once; a
        # Game Master may roll again, which clears a school the new row does
        # not name.
        "magic_school": SheetRoll(
            ("magic_school_roll", "magic_school"),
            apply_school_roll,
            lambda character, is_game_master: can_roll_school(
                character, is_game_master=is_game_master
            ),
            lambda character: character.magic_school_roll is not None,
            "Roll the school of magic again? The recorded roll is replaced, and "
            "the school with it unless the new roll's list names it; the history "
            "keeps them.",
        ),
        "starting_coin": SheetRoll(
            ("starting_coin",),
            apply_starting_coin_roll,
            lambda character, is_game_master: is_game_master
            and wealth_gives_coin(character.wealth_level),
            lambda character: True,
            "Roll the starting coin again? The recorded coin is replaced; "
            "the history keeps it.",
        ),
    }
)


def sheet_rolls_for(
    character: Character, *, is_game_master: bool
) -> dict[str, RollOffer]:
    """What the page offers this asker for each of :data:`SHEET_ROLLS` now."""
    return {
        kind: RollOffer(
            available=roll.may_roll(character, is_game_master),
            confirm=roll.confirm if roll.rerolls(character) else "",
        )
        for kind, roll in SHEET_ROLLS.items()
    }


def _history_value(value: object) -> object:
    """A value as the history prints it: an unset one is empty, not "None"."""
    return "" if value is None else value


def roll_on_sheet(
    character_id: int,
    kind: str,
    *,
    actor: User | None = None,
    authorize: Callable[[Character], None] | None = None,
    is_game_master: bool = False,
) -> ChangeResult:
    """Make one of the sheet's rolls on a saved character.

    Raises:
        CharacterChangeError: An unknown roll, or one the rules refuse.
    """
    roll = SHEET_ROLLS.get(kind)
    if roll is None:
        raise CharacterChangeError(f"There is no {kind} roll on the sheet")
    with changing(character_id, actor=actor, authorize=authorize) as change:
        character = change.character
        before = {name: getattr(character, name) for name in roll.fields}
        note = roll.apply(character, is_game_master=is_game_master)
        # One line per value the roll moved, old and new, so a Game Master's
        # reroll of a recorded value keeps what it replaced; the dice are in
        # the dice log.
        for name in roll.fields:
            change.note(
                name,
                _history_value(before[name]),
                _history_value(getattr(character, name)),
            )
    return ChangeResult(change.character, note)


#: What a background roll can move, each kept in the history old and new.
BACKGROUND_ROLL_FIELDS: tuple[str, ...] = (
    "provenance_class",
    "provenance_detail",
    "location",
    "skills",
    "literacy_roll",
    "literacy_ruling",
    "origin_ruling",
    "wealth_level",
    "starting_coin",
)


def roll_background(
    character_id: int,
    *,
    actor: User | None = None,
    authorize: Callable[[Character], None] | None = None,
    is_game_master: bool = False,
) -> ChangeResult:
    """Roll a saved character's background (issue #754).

    See :func:`apply_background_roll` for the rule. The Games Master's
    ``roll_background`` action comes here.
    """
    with changing(character_id, actor=actor, authorize=authorize) as change:
        character = change.character
        before = {name: getattr(character, name) for name in BACKGROUND_ROLL_FIELDS}
        notes = apply_background_roll(character, is_game_master=is_game_master)
        for name in BACKGROUND_ROLL_FIELDS:
            change.note(
                name,
                _history_value(before[name]),
                _history_value(getattr(character, name)),
            )
    return ChangeResult(change.character, "; ".join(notes))


def roll_literacy(
    character_id: int,
    *,
    actor: User | None = None,
    authorize: Callable[[Character], None] | None = None,
    is_game_master: bool = False,
) -> ChangeResult:
    """Roll the literacy check on a saved character (issue #741).

    See :func:`apply_literacy_roll` for the rule. A player rolls once; a Game
    Master may roll again.
    """
    return _single(
        character_id,
        "literacy_roll",
        lambda character: apply_literacy_roll(character, is_game_master=is_game_master),
        actor=actor,
        authorize=authorize,
    )


def rule_literacy(
    character_id: int,
    literate: bool | None,
    *,
    actor: User | None = None,
    authorize: Callable[[Character], None] | None = None,
    is_game_master: bool = False,
) -> ChangeResult:
    """Record the Game Master's literacy ruling on a saved character (#743).

    See :func:`apply_literacy_ruling` for the rule. The editor's ruling
    control and the Games Master's ``rule_literacy`` action both come here.
    """
    return _single(
        character_id,
        "literacy_ruling",
        lambda character: apply_literacy_ruling(
            character, literate, is_game_master=is_game_master
        ),
        actor=actor,
        authorize=authorize,
    )


def no_survival_save_due() -> str:
    """Why there is no survival save to roll (issue #839)."""
    return refusal_words().services.no_survival_save_due


def survival_save_already_rolled() -> str:
    """Why a player rolls no second save against the same wounds (#839 review)."""
    return refusal_words().services.survival_save_already_rolled


def survival_save_on_the_board(name: str) -> str:
    """Why the sheet rolls no save for ``name``, on a live board's turn."""
    return refusal_words().services.survival_save_on_the_board.format(name=name)


#: The history field a survival save is kept under.
SURVIVAL_SAVE_FIELD = "survival save"
#: How a survival save's line ends, by how it came out. The rest of the line
#: is the engine's form for a roll that must come in at or under a number
#: ("= 12 vs CON 12 (need 12 or less)"), which says what each outcome took
#: (tarmar-studio #549).
SURVIVAL_SAVE_MADE = "survives this turn"
SURVIVAL_SAVE_FAILED = "fails, and dies"


def release_survival_save(character: Character) -> None:
    """Let go of the last survival save once the pools have moved (#228).

    A player rolls one save for each state of the pools, and the next "when
    the pools change" (:func:`survival_save_already_rolled`). A character
    healed and then wounded back to the very same pools has had them change
    twice and is owed a save, so the record is cleared as soon as the pools
    differ from it, and a later return to them does not bring it back.
    :func:`changing` calls this before every save of a change, and a Game
    Master's import before it saves the character it brings in.

    The pools are compared as ``Character.save`` will leave them: it sets
    the aging penalties from the age (``reconcile_aging_penalties``), which
    moves effective CON and with it the pools' maxima, so a change of age is
    reconciled here first. Reconciling is idempotent, so the save then
    changes nothing more.

    A save that is held keeps its time, and one brought in without a time
    (an import's file carries none) is given one (:func:`keep_survival_save`).

    Args:
        character: The character about to be saved, in memory.
    """
    pools = character.last_survival_save_pools
    if not pools:
        return
    character.reconcile_aging_penalties()
    condition = character.condition
    held = condition is not None and condition.pools == pools
    keep_survival_save(
        character, pools if held else "", character.last_survival_save_at
    )


def live_fights_of(
    characters: Collection[int] | QuerySet[Character],
) -> dict[int, tuple[Battle, ...]]:
    """The live record-writing fights that have each character on their boards.

    A lobby has no board yet. A figure on the board is the one rule
    (tarmar-studio #414): a row is not one, so a character that surrendered
    (#411), or was withdrawn and then attached to the session again, is not
    fighting. One its owner withdrew is not held by the session either (#871
    review).

    Args:
        characters: The characters, by primary key or as a query for them:
            one query is made however many there are.

    Returns:
        Every battle that holds a character, the oldest first, by the
        character's primary key. A character no battle holds has no key.
    """
    seats = (
        BattleCombatant.objects.filter(
            Q(battle__gm_sessions__isnull=True)
            | Q(battle__gm_sessions__characters=F("character")),
            character__in=characters,
            battle__writes_to_records=True,
            battle__is_deleted=False,
        )
        .exclude(
            battle__status__in=(
                Battle.STATUS_LOBBY,
                Battle.STATUS_FINISHED,
                Battle.STATUS_STALEMATE,
            )
        )
        .select_related("battle")
        .order_by("battle_id")
    )
    fights: dict[int, tuple[Battle, ...]] = {}
    for seat in seats:
        held_by = fights.get(seat.character_id, ())
        # The join to the sessions can bring one seat back more than once.
        if seat.battle not in held_by and seat.is_on_the_board():
            fights[seat.character_id] = (*held_by, seat.battle)
    return fights


def seated_in_a_live_fight(character: Character) -> bool:
    """Whether a live record-writing fight has this character on its board
    (:func:`live_fights_of`)."""
    return character.pk in live_fights_of([character.pk])


@dataclass(frozen=True)
class SurvivalSaveOwed:
    """The survival save a character's wounds call for now.

    Attributes:
        pools: The pools it is rolled against (``CurrentCondition.pools``).
        constitution: The CON the dice must come in at or under.
        penalty: What the wounds take off that, 0 or less.
    """

    pools: str
    constitution: int
    penalty: int

    @property
    def target(self) -> int:
        """The most the dice may show for the save to be made."""
        return self.constitution + self.penalty


def survival_save_owed(character: Character) -> SurvivalSaveOwed | None:
    """The survival save a character's wounds call for now, by the injury
    table, or ``None`` for one who is dead, not deep enough below nothing or
    unfinished. Whether it may be rolled here and now is
    :func:`survival_save_refusal`'s to say."""
    condition = character.condition
    if (
        not character.is_alive
        or condition is None
        or condition.survival_save_penalty is None
        or condition.survival_save_target is None
    ):
        return None
    return SurvivalSaveOwed(
        pools=condition.pools,
        constitution=condition.survival_save_target,
        penalty=condition.survival_save_penalty,
    )


@dataclass(frozen=True)
class AcceptedSave:
    """The dice of a survival save as a Game Master accepted them on the
    adventure dashboard (:func:`apply_survival_save`).

    Attributes:
        total: What the dice showed.
        faces: The faces the site rolled; ``None`` for a number typed in.
        said: The dice as the save's line writes them, in the caller's
            words: rolled or typed in, and how often Roll was pressed.
    """

    total: int
    faces: tuple[int, ...] | None
    said: str


def survival_save_refusal(character: Character, *, is_game_master: bool) -> str | None:
    """Why the sheet may not roll a survival save now, or None (#839 review).

    The review's ruling under the standing rule (Spencer may overrule): a
    player rolls one save for each state of the pools, refused until the
    pools change; a Game Master may call further saves; and nobody rolls one
    from the sheet while the character is on a live record-writing board,
    whose own phase 6 rolls it.

    The pools of the last save are ``Character.last_survival_save_pools``,
    which :func:`apply_survival_save` writes (issue #228): read from the
    history, they were lost once 50 other changes had pushed the save's
    entry out, and a player could roll again on the same wounds.

    Returns:
        The refusal, or None when a save may be rolled.
    """
    owed = survival_save_owed(character)
    if owed is None:
        return no_survival_save_due()
    if seated_in_a_live_fight(character):
        return survival_save_on_the_board(character.name)
    if not is_game_master and character.last_survival_save_pools == owed.pools:
        return survival_save_already_rolled()
    return None


def apply_survival_save(
    character: Character,
    roller: Roller | None = None,
    *,
    is_game_master: bool = False,
    accepted: AcceptedSave | None = None,
) -> tuple[str, str]:
    """Make one survival save off the board (issue #839).

    The rule, from
    ``reference/content/public-rules/characters/injury-thresholds-death.md``:
    at minus half a pool's starting value the character "makes a survival
    save (3d6 ≤ CON) every turn", penalized past minus the full starting
    value by how far past it is, and "Survival saves continue each turn until
    the character is healed above the threshold or fails a save and dies".
    The board rolls it in its own phase 6; this is the same save for a
    character the record says is dying off the board.

    Code owns the dice (Spencer's ruling: a survival save is rolled once, by
    code, and recorded), everywhere but on the Game Master's adventure
    dashboard. There, by his ruling of 2026-12-26 (tarmar-studio #561), the
    save is shown before it counts: the Game Master accepts the roll, rolls
    it again or types what the dice at the table showed, and hands the dice
    in here as ``accepted``. The rule they are held to is the same.

    Each call is one save, with the pools it was rolled against kept in
    ``Character.last_survival_save_pools`` (issue #228); a failure marks the
    character dead, which only a Game Master's revive undoes. What limits
    the calls is :func:`survival_save_refusal`, which reads those pools.
    Dice the site threw go into the dice log; a number typed in was not
    thrown here, and is in the history alone, as any stated total is.

    Args:
        character: The locked character.
        roller: Roll through this roller instead of the dice module default.
        is_game_master: Whether a Game Master called the save.
        accepted: The dice a Game Master accepted on the dashboard, in place
            of a throw.

    Returns:
        ``(pools, line)``: the pools the save was rolled against, and the
        save's line: the dice, what was needed, and the outcome.

    Raises:
        PermissionDenied: Dice were handed in for somebody who is not a Game
            Master: a player's save is thrown here and nowhere else.
        CharacterChangeError: :func:`survival_save_refusal`'s reason, or a
            number handed in that the dice cannot show.
    """
    if accepted is not None and not is_game_master:
        raise PermissionDenied
    refusal = survival_save_refusal(character, is_game_master=is_game_master)
    if refusal is not None:
        raise CharacterChangeError(refusal)
    owed = survival_save_owed(character)
    assert owed is not None, "a save not refused is owed"
    if accepted is None:
        total, log = roll_dice_logged(SURVIVAL_SAVE_DICE, roller)
        shown = log
    else:
        total, log, shown = _accepted_dice(accepted)
    target = owed.target
    against = f"CON {owed.constitution}" + (
        f" {signed_term(owed.penalty)}" if owed.penalty else ""
    )
    survived = total <= target
    line = f"survival save, {shown} vs {against} (need {target} or less): " + (
        SURVIVAL_SAVE_MADE if survived else SURVIVAL_SAVE_FAILED
    )
    if log:
        append_dice_log(character, f"Survival save at {owed.pools}: {log}")
    # The record that holds a player to one save for these pools (#228).
    keep_survival_save(character, owed.pools)
    if not survived:
        character.is_alive = False
        character.death_cause = f"Failed a survival save ({total} > {target})"
    return owed.pools, line


def _accepted_dice(accepted: AcceptedSave) -> tuple[int, str, str]:
    """Dice a Game Master accepted, for :func:`apply_survival_save`.

    Returns:
        The total; the roll as the dice log keeps it, ``""`` for a number
        typed in; and the dice as the save's line writes them.

    Raises:
        CharacterChangeError: The total is one the dice cannot show.
    """
    # Imported here: the checks are built on this module and import it.
    from .skill_checks import check_stated_total

    check_stated_total(DiceRollRules(dice=SURVIVAL_SAVE_DICE), accepted.total)
    shown = f"{SURVIVAL_SAVE_DICE}: {accepted.said}"
    if accepted.faces is None:
        return accepted.total, "", shown
    log = dice_log_text(SURVIVAL_SAVE_DICE, accepted.faces, accepted.total)
    return accepted.total, log, f"{shown} = {accepted.total}"


def roll_survival_save(
    character_id: int,
    *,
    actor: User | None = None,
    authorize: Callable[[Character], None] | None = None,
    roller: Roller | None = None,
    is_game_master: bool = False,
    accepted: AcceptedSave | None = None,
) -> ChangeResult:
    """Roll a dying character's survival save off the board (issue #839), or
    make it on the dice a Game Master accepted on the adventure dashboard
    (``accepted``, #561).

    See :func:`apply_survival_save`. Whoever may edit the character rolls it:
    the owner for their own dying character, and a Game Master for any. The
    history line keeps the pools it was rolled against (its old value), for a
    reader of the history; what holds a player to one save for each state of
    them is ``Character.last_survival_save_pools`` (issue #228). Not marked
    as played, like a fight's wounds: the save is the rules acting.
    """
    with changing(
        character_id, actor=actor, authorize=authorize, mark_played=False
    ) as change:
        pools, line = apply_survival_save(
            change.character,
            roller,
            is_game_master=is_game_master,
            accepted=accepted,
        )
        change.note(SURVIVAL_SAVE_FIELD, pools, line)
        if not change.character.is_alive:
            change.note("is_alive", True, False)
    return ChangeResult(change.character, line)


def take_back_survival_save(
    character_id: int,
    *,
    pools_before: str,
    at_before: datetime | None = None,
    note: str,
    actor: User | None = None,
    authorize: Callable[[Character], None] | None = None,
) -> ChangeResult:
    """Take back what a survival save that was made left on the record.

    For the Game Master's adventure dashboard, whose Undo takes back a save
    it rolled (tarmar-studio #427). A save that was made leaves one thing:
    the pools it was rolled against, which hold a player to one save for
    each state of them (``Character.last_survival_save_pools``, #228), and
    when it was. Both are put back as they were before the save. The dice
    log and the history keep the save, and the history gains a line saying
    it was taken back.

    A save that was failed is a death, and this is not the way back from
    one: :func:`changing` refuses the dead, and only :func:`revive` brings a
    character back.

    Args:
        character_id: The character's primary key.
        pools_before: What the record held before the save.
        at_before: And when the save it held was rolled, where that is known.
        note: The history line's words, the caller's.
        actor: Who is taking it back.
        authorize: Called with the locked row first; raises to refuse, as
            the caller does when the record no longer holds what the save
            left.

    Raises:
        CharacterChangeError: The character is dead.
    """
    with changing(
        character_id, actor=actor, authorize=authorize, mark_played=False
    ) as change:
        left = change.character.last_survival_save_pools
        keep_survival_save(change.character, pools_before, at_before)
        change.note(SURVIVAL_SAVE_FIELD, left, note)
    return ChangeResult(change.character, note)


def dismiss_import_notice(
    character_id: int,
    *,
    actor: User | None = None,
    authorize: Callable[[Character], None] | None = None,
) -> ChangeResult:
    """Clear what a player's import said it dropped (issue #744).

    Reading a notice is not playing the character, so this does not mark it
    played; the history keeps the notice that was dismissed.
    """
    with changing(
        character_id,
        actor=actor,
        authorize=authorize,
        mark_played=False,
        dead=DeadCharacterWrite.NO_RULE,
    ) as change:
        old = change.character.import_notice
        change.character.import_notice = ""
        change.note("import_notice", old, "dismissed")
    return ChangeResult(change.character, "import notice dismissed")


def record_attributes(
    character_id: int,
    scores: Mapping[str, int],
    *,
    actor: User | None = None,
    is_game_master: bool = False,
    authorize: Callable[[Character], None] | None = None,
) -> ChangeResult:
    """Record stated scores in one change, all or none (issue #590).

    Args:
        scores: Attribute names to scores; ``"all"`` sets all six.
    """
    with changing(character_id, actor=actor, authorize=authorize) as change:
        note = "; ".join(
            apply_recorded_attributes(
                change.character, name, value, is_game_master=is_game_master
            )
            for name, value in scores.items()
        )
        change.note("attributes", "", note)
    return ChangeResult(change.character, note)


def roll_attributes(
    character_id: int,
    *,
    actor: User | None = None,
    is_game_master: bool = False,
    authorize: Callable[[Character], None] | None = None,
) -> ChangeResult:
    """Roll and record all six attributes (issue #590)."""
    return _single(
        character_id,
        "attributes",
        lambda character: apply_rolled_attributes(
            character, is_game_master=is_game_master
        ),
        actor=actor,
        authorize=authorize,
    )


def revive(
    character_id: int,
    *,
    actor: User | None = None,
    authorize: Callable[[Character], None] | None = None,
) -> ChangeResult:
    """Bring a dead character back to life."""
    return _single(
        character_id,
        "is_alive",
        apply_revive,
        actor=actor,
        authorize=authorize,
        dead=DeadCharacterWrite.DEATH_AND_REVIVAL,
    )


#: The columns a soft delete sets, and the only ones it saves.
SOFT_DELETE_FIELDS = ("is_deleted", "deleted_at")


def _soft_delete_values(*, deleted: bool = True) -> dict[str, Any]:
    """What ``SOFT_DELETE_FIELDS`` hold for a character deleted now, or for
    one that is not deleted.

    The one place the flag's value and the time's source are stated; the
    functions below write nothing else.
    """
    flag, moment = SOFT_DELETE_FIELDS
    return {flag: deleted, moment: timezone.now() if deleted else None}


def soft_delete(character: Character) -> None:
    """Soft-delete one character whose row the caller holds.

    The sheet's Delete and the adventure dashboard's removal of a person it
    generated (tarmar-studio #427) both end here, so "deleted" is one thing:
    the flag and the time, together. A soft delete can be restored. Several
    rows at once go through :func:`soft_delete_all`, which writes the same
    values.

    The caller decides who may, and holds the character's row locked inside
    its own transaction: a deletion is a decision about the row as it now
    stands. Only the two columns are written, so nothing else on a row read a
    moment ago is saved back over a newer value.

    Args:
        character: The character, its row locked by the caller.
    """
    values = _soft_delete_values()
    for column, value in values.items():
        setattr(character, column, value)
    character.save(update_fields=list(values))


def soft_delete_all(characters: QuerySet[Character]) -> int:
    """Soft-delete every character a queryset names, in one UPDATE.

    The same columns and values as :func:`soft_delete`, for the paths that
    delete by query: the AI-Game Master roster sending an unfinished
    character home, and (through :func:`soft_delete_locked`) the list's bulk
    delete. The queryset's own conditions are the UPDATE's, so a condition
    written into it is checked as the row is written; one the caller checked
    beforehand in Python is not.

    No row is loaded, so ``Character.save`` does not run. The count says how
    many rows were written, not which: a caller that must name them reads
    them locked first, as :func:`soft_delete_locked` does.

    Args:
        characters: The characters to delete. Whose they are, and who may,
            is the caller's to have decided.

    Returns:
        How many rows the UPDATE wrote.
    """
    return characters.update(**_soft_delete_values())


def soft_delete_locked(
    characters: QuerySet[Character], *fields: str
) -> list[dict[str, Any]]:
    """Soft-delete a queryset's characters, and say which, from rows it locked.

    For the paths that must report what they deleted: a count, an audit line
    for each. One UPDATE cannot say which rows it wrote (Django's ``update``
    returns only a number), so a report read before it can name a character
    that another request deleted in between (tarmar-studio #464). Here the
    rows are read locked (:meth:`CharacterQuerySet.locked`) in one
    transaction and the UPDATE is made on those rows, so a delete elsewhere
    waits, or has already finished and left its character out of the read.
    What is returned is what the UPDATE wrote.

    Args:
        characters: The characters to delete, every condition of who and
            what in it, as for :func:`soft_delete_all`.
        *fields: What to report of each deleted character, as ``values()``
            names them; ``pk`` is always reported.

    Returns:
        One dict of ``pk`` and ``fields`` for each character deleted, by pk.
    """
    with transaction.atomic():
        rows = list(characters.locked().values("pk", *fields))
        soft_delete_all(characters.filter(pk__in=[row["pk"] for row in rows]))
        return rows


def restore_deleted(character: Character) -> None:
    """Bring back one soft-deleted character whose row the caller holds.

    :func:`soft_delete` undone: the flag cleared and the time with it, those
    two columns alone. The sheet's Restore ends here. Who may is the
    caller's to have decided.

    Args:
        character: The character, its row locked by the caller.
    """
    values = _soft_delete_values(deleted=False)
    for column, value in values.items():
        setattr(character, column, value)
    character.save(update_fields=list(values))


def restore_deleted_all(characters: QuerySet[Character]) -> int:
    """Bring back every soft-deleted character a queryset names, in one
    UPDATE: :func:`soft_delete_all` undone.

    An adventure restored brings back the people it took with it this way
    (tarmar-studio #427).

    Returns:
        How many rows the UPDATE wrote.
    """
    return characters.update(**_soft_delete_values(deleted=False))


def mark_dead(
    character_id: int,
    cause: str,
    *,
    actor: User | None = None,
    authorize: Callable[[Character], None] | None = None,
    is_game_master: bool = False,
) -> ChangeResult:
    """Record a character's death outside a fight (issue #802).

    Only a Game Master marks a death (``FIELD_RULES``); nobody is marked as
    having played the character, as on the sheet.

    Raises:
        CharacterChangeError: A player asking, or a character already dead.
    """
    with changing(
        character_id,
        actor=actor,
        authorize=authorize,
        mark_played=False,
        dead=DeadCharacterWrite.DEATH_AND_REVIVAL,
    ) as change:
        # A death is not a field the sheet's editor sets, so it is held to
        # its FIELD_RULES row here rather than through check_field_author.
        if not is_game_master:
            raise CharacterChangeError(field_refusal("is_alive"))
        note = apply_death(change.character, cause)
        change.note("is_alive", True, False)
    return ChangeResult(change.character, note)


def award_xp(
    character_id: int,
    xp: int,
    *,
    actor: User | None = None,
    authorize: Callable[[Character], None] | None = None,
    is_game_master: bool = False,
) -> ChangeResult:
    """Add XP earned in play to a character's lifetime total (issue #802).

    Through :func:`change_field`, the path the sheet's XP field takes, so
    whatever a change of XP carries with it there -- the skill points the XP
    earns (issue #769) -- it carries here too. Only a Game Master awards XP
    (``FIELD_RULES``).

    Raises:
        CharacterChangeError: A player asking.
        ValidationError: A total past what the field holds.
    """
    with changing(character_id, actor=actor, authorize=authorize) as change:
        total = Character.clean_field_value("total_xp", change.character.total_xp + xp)
        notes = change_field(change, "total_xp", total, is_game_master=is_game_master)
    return ChangeResult(change.character, f"awarded {xp} XP; " + "; ".join(notes))


def rename(
    character_id: int,
    name: str,
    *,
    actor: User | None = None,
    authorize: Callable[[Character], None] | None = None,
) -> ChangeResult:
    """Rename a character; its id, and so its identity, stay the same.

    A dead character may be renamed: no rule governs a name (issue #932).
    """
    with changing(
        character_id,
        actor=actor,
        authorize=authorize,
        dead=DeadCharacterWrite.NO_RULE,
    ) as change:
        old = change.character.name
        note = apply_name(change.character, name)
        change.note("name", old, change.character.name)
    return ChangeResult(change.character, note)


def add_equipment(
    character_id: int,
    name: str,
    quantity: int,
    *,
    actor: User | None = None,
    authorize: Callable[[Character], None] | None = None,
    purchase: bool = False,
    price: Decimal | None = None,
    combat: Mapping[str, object] | None = None,
) -> ChangeResult:
    """Add a named item to what the character carries; see ``apply_equipment``."""
    return _single(
        character_id,
        "equipment",
        lambda character: apply_equipment(
            character, name, quantity, purchase=purchase, price=price, combat=combat
        ),
        actor=actor,
        authorize=authorize,
    )


def allocate_skill_points(
    character_id: int,
    skill: str,
    points: int = 1,
    *,
    actor: User | None = None,
    is_game_master: bool = False,
    authorize: Callable[[Character], None] | None = None,
) -> ChangeResult:
    """Spend free skill points on a skill, held to :func:`apply_skill_points`.

    The Games Master chat's ``spend_skill_points`` runs here, so a player's
    session is held to the skills glossary as the sheet is (issue #902).

    Args:
        character_id: The character's id.
        skill: The skill's name as asked for.
        points: How many points to spend.
        actor: Who asked, for the history.
        is_game_master: Whether a Game Master asked.
        authorize: Raises when ``actor`` may not change the character.

    Raises:
        CharacterChangeError: Whatever :func:`apply_skill_points` refuses.
    """
    with changing(character_id, actor=actor, authorize=authorize) as change:
        note, granted = apply_skill_points(
            change.character, skill, points, is_game_master=is_game_master
        )
        change.note("skills", "", note)
    return ChangeResult(change.character, note, granted=granted)


def add_experience_years(
    character_id: int,
    track: str,
    years: int,
    *,
    actor: User | None = None,
    is_game_master: bool = False,
    authorize: Callable[[Character], None] | None = None,
) -> ChangeResult:
    """Play a run of prior-experience years."""
    with changing(character_id, actor=actor, authorize=authorize) as change:
        note, run_result = apply_experience_years(
            change.character, track, years, is_game_master=is_game_master
        )
        change.note("experience", "", note)
    return ChangeResult(change.character, note, run_result=run_result)


def update_field(
    character_id: int,
    field_name: str,
    value: object,
    *,
    actor: User | None = None,
    authorize: Callable[[Character], None] | None = None,
    is_game_master: bool = False,
) -> ChangeResult:
    """Set one already-validated editable field (a background field, say).

    ``Character.clean_field_value`` validates; this applies the derived
    recompute the field needs and keeps the history.

    Args:
        is_game_master: Whether a Game Master asked; see :func:`change_field`
            for the Origin lock and the literacy reroll it decides.

    Raises:
        CharacterChangeError: A player changing a rolled character's Origin,
            or any field but those in :data:`DEAD_EDITABLE_FIELDS` on a dead
            character (issue #932).
    """
    with changing(
        character_id,
        actor=actor,
        authorize=authorize,
        dead=(
            DeadCharacterWrite.NO_RULE if field_name in DEAD_EDITABLE_FIELDS else None
        ),
    ) as change:
        notes = change_field(change, field_name, value, is_game_master=is_game_master)
    return ChangeResult(change.character, "; ".join(notes))


def set_background(
    character_id: int,
    values: Mapping[str, object],
    *,
    actor: User | None = None,
    authorize: Callable[[Character], None] | None = None,
    is_game_master: bool = False,
) -> ChangeResult:
    """Record background fields (provenance, location, wealth) in one change.

    Args:
        is_game_master: Whether a Game Master asked; the Origin is held to
            the same lock and reroll as the editor's (:func:`change_field`).

    Raises:
        CharacterChangeError: A player changing a rolled character's Origin;
            nothing in the change is saved.
    """
    with changing(character_id, actor=actor, authorize=authorize) as change:
        notes = []
        for field_name, value in values.items():
            cleaned = Character.clean_field_value(field_name, value)
            unrecorded_origin = (
                field_name == "location" and not change.character.location_recorded
            )
            if getattr(change.character, field_name) == cleaned and not (
                unrecorded_origin
            ):
                # Restating a value is not changing it: an unchanged wealth
                # beside a new Origin is not a player choosing wealth. An
                # Origin nobody rolled or chose is the exception: naming it
                # is the first time it is set, and grants its skill (#754).
                continue
            notes.extend(
                change_field(change, field_name, cleaned, is_game_master=is_game_master)
            )
    return ChangeResult(change.character, "; ".join(notes))


# ---------------------------------------------------------------------------
# Creating a character, and replacing one wholesale (the importer).
# ---------------------------------------------------------------------------


def create_character(
    user: User,
    name: str,
    fields: Mapping[str, Any],
    *,
    validate: Callable[[Character], None] | None = None,
) -> Character:
    """Create ``user``'s character from already-checked field values.

    Args:
        user: The owner.
        name: The name. Names need not be unique (issue #571).
        fields: Every other field value.
        validate: Called on the unsaved instance before it is saved; raises
            to refuse.

    Returns:
        The saved character.
    """
    character = Character(user=user, **{**fields, "name": name})
    if validate is not None:
        validate(character)
    character.save()
    return character
