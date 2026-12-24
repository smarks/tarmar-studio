"""The spells a character knows and the Mana Pool they cast from (#774, #755).

A saved character used to reach the battle with ``spells=()``: the record held
a Mana Pool (``free_spell_points``) and no spells, so a player's own caster
could never cast. The record now keeps ``Character.spells`` — ``{spell key:
skill points}`` against the combat spell catalog the engine casts from — and
:func:`battle_loadout` is what every seat reads, so the engine's existing
casting works for a saved character exactly as for a generated one.

The rules, from ``reference/content``:

* ``public-rules/magic/spell-mastery.md``: "Multiple skill points in a spell
  grant additional abilities", level 1 being "Can cast the spell". A spell is
  learned with skill points, on the ladder every skill climbs.
* ``public-rules/magic.md`` (as amended for #774): the Mana Pool is built
  from the Magic track's Spell Points, and skill points do not convert into
  it; a Game Master may grant mana.
* ``public-rules/magic/casting-spells.md``: "Spells cost mana equal to the
  spell's level" — the engine's own rule, unchanged here.
* ``public-rules/magic/schools-of-magic.md`` (issue #18): a caster's school is
  rolled on the canon's ``schools`` table (``services.apply_school_roll``) and
  chosen from the row it lands on (:func:`choose_school`); a player learns a
  new spell only from that school (:func:`school_refusal`), and a Game Master
  may teach any.
* Spencer's ruling on tarmar-studio#191: each element is its own track,
  learned from tier 1 and climbed tier by tier, so a player learns an
  Elemental spell only with the same element's tier below it on the record
  (:func:`ladder_refusal`); a Game Master may teach any.
* Spencer's ruling on tarmar-studio#208: Protection's Counter 1 to Counter 5
  are five spells on one ladder of their own, climbed rung by rung as an
  element's is, so the same gate holds a player to Counter N-1 before
  Counter N. A Counter is learned and never
  cast (the engine's ``Spell.generic_counter``): it is seated with the
  caster's other spells and left off every list of spells to cast
  (:func:`castable_spells`, :func:`cast_in_story`).
"""

from dataclasses import dataclass

from tarmar_engine.spells import ELEMENTS, SPELLS, Spell, lower_tier

from battle.magic_rules import (
    CASTING_DICE,
    SchoolRow,
    loaded_casting_success_ceiling,
    magic_rules,
    magic_schools,
)
from common.rolling import Roller
from common.signed_numbers import signed

from .constants import CORE_ATTRIBUTE_FIELDS
from .dice import roll_dice_logged
from .models import CHARACTER_INT_FIELD_MAX, Character, magic_school_refusal
from .refusal_words import game_master_call_note, refusal_words
from .rules import DiceRollRules
from .services import (
    CharacterChangeError,
    append_dice_log,
    seated_in_a_live_fight,
)
from .skill_checks import (
    attribute_not_recorded,
    check_stated_total,
    effective_score,
    injury_penalty,
    unconscious_refusal,
)
from .skills import MAX_SKILL_POINTS, format_skill_level, get_skill_level

#: The largest mana a Game Master grants in one step.
MAX_MANA_GRANT = 100

#: The largest Mana Pool the record holds: its column's, the bound the import
#: holds a file to as well (issue #940).
MAX_MANA_POOL = CHARACTER_INT_FIELD_MAX["free_spell_points"]


@dataclass(frozen=True)
class KnownSpell:
    """One spell on the sheet.

    Attributes:
        key: The catalog key.
        name: The spell's name.
        school: Its school of magic.
        spell_level: The spell's own level, which is also its mana cost.
        attribute: The attribute its casting roll is made against.
        points: Skill points invested in it.
        mastery: The mastery level those points buy.
        mastery_display: The mastery level as the sheet prints it.
        never_cast: For a spell that is learned and never cast (a Counter,
            tarmar-studio#208), the configured phrase saying so, which every
            listing prints in place of a mana cost and a casting roll
            (``never_cast_cell`` in ``config/characters-refusals.toml``);
            ``""`` for a spell that is cast.
    """

    key: str
    name: str
    school: str
    spell_level: int
    attribute: str
    points: int
    mastery: int
    mastery_display: str
    never_cast: str = ""


@dataclass(frozen=True)
class SpellLoadout:
    """What a seat carries into the battle: known spells and the Pool's maximum."""

    spells: tuple[str, ...]
    mana: int


def _parenthesised(note: str) -> str:
    """``note`` as it ends a history line: after a space, in parentheses."""
    return f" ({note})"


def learnable_spells() -> list[Spell]:
    """Every spell of the catalog, cast or not, by school, element and level.

    Each element's ladder reads in order, Missile to Bolt, and the elements
    in the order schools-of-magic.md lists them (``ELEMENTS``,
    tarmar-studio#191); a spell of no element comes first in its school, by
    level, so the Counter ladder (tarmar-studio#208) reads in order too.
    """
    return sorted(SPELLS.values(), key=_catalog_order)


def _catalog_order(spell: Spell) -> tuple[str, int, int]:
    """Where ``spell`` sorts: its school, its element's place on the page (a
    spell of no element before any), then its level."""
    element_place = -1 if spell.element is None else ELEMENTS.index(spell.element)
    return (spell.school, element_place, spell.level)


def never_cast_words(spell: Spell, *, in_a_list: bool = False) -> str:
    """What is said of a spell that is learned and never cast, in the words of
    ``config/characters-refusals.toml``; ``""`` for a spell that is cast.

    tarmar-studio#208: a Counter (the engine's ``Spell.generic_counter``) has
    no casting, so it has no mana cost and no casting roll to print. The one
    answer to "is this spell never cast" for every place a known spell is
    listed (the sheet's and the export's tables, through :class:`KnownSpell`)
    and for the cast off the board, which refuses one (:func:`cast_in_story`).

    Args:
        spell: A spell of the catalog.
        in_a_list: Whether the words fill a row that already names the spell
            (``never_cast_cell``); otherwise they are the whole sentence a
            refused cast is told (``never_cast``).
    """
    if not spell.generic_counter:
        return ""
    words = refusal_words().magic
    if in_a_list:
        return words.never_cast_cell
    return words.never_cast.format(spell=spell.name)


def spell_points(character: Character, spell_key: str) -> int:
    """The skill points the record holds in one spell; 0 for none.

    The record's ``spells`` may be empty, or hold a spell at 0 (a seat test's
    record does), so every reader of one spell's points asks here.
    """
    return int((character.spells or {}).get(spell_key, 0) or 0)


def school_refusal(character: Character, spell: Spell) -> str | None:
    """Why a player may not put points into ``spell``, by school (issue #18).

    The canon's reading of schools-of-magic.md and spell-descriptions.md (its
    ``school_gates_a_new_spell`` ruling): a player learns a spell they do not
    yet know only from their own school, rolled and chosen first. A spell
    already on the record, which a Game Master taught or which was learned
    before schools were rolled, may be raised whatever its school. A canon
    with no school table gates nothing. A Game Master is never asked this.

    Args:
        character: The character.
        spell: A spell of the catalog.

    Returns:
        The refusal, or ``None`` when the school allows it.
    """
    if magic_schools() is None:
        return None
    if spell_points(character, spell.key) > 0:
        return None
    school = character.magic_school
    words = refusal_words().magic
    if not school:
        return words.school_first
    if spell.school != school:
        return words.outside_school.format(
            spell=spell.name, spell_school=spell.school, school=school
        )
    return None


def rung_not_held(character: Character, spell: Spell) -> Spell | None:
    """The rung below ``spell`` that a new learning of it lacks (#191, #208).

    Spencer's ruling on #191: tier N of an element needs tier N-1 of the
    same element on the record, so a mage who takes up another element
    starts it at tier 1. His ruling on #208 climbs the Counter ladder the
    same way: Counter N needs Counter N-1 on the record. A spell already on
    the record lacks nothing, whatever is below it, and may be raised. Which
    spell stands below which is the engine's
    (``tarmar_engine.spells.lower_tier``).

    Args:
        character: The character.
        spell: A spell of the catalog.

    Returns:
        The spell one rung down the same ladder, when the character holds no
        points in it and none in ``spell``; otherwise ``None``, as for a
        ladder's first rung or a spell on no ladder.
    """
    if spell_points(character, spell.key) > 0:
        return None
    rung_below = lower_tier(spell)
    if rung_below is None or spell_points(character, rung_below.key) > 0:
        return None
    return rung_below


def ladder_refusal(character: Character, spell: Spell) -> str | None:
    """Why a player may not put points into ``spell``, by its ladder: its
    element's, or the Counter ladder.

    tarmar-studio#191 and #208 (Spencer's rulings on each):
    :func:`rung_not_held`'s rung, in the words of
    ``config/characters-refusals.toml``. A Game Master is never asked this.

    Args:
        character: The character.
        spell: A spell of the catalog.

    Returns:
        The refusal, or ``None`` when the ladder allows it.
    """
    rung_below = rung_not_held(character, spell)
    if rung_below is None:
        return None
    return refusal_words().magic.lower_rung_first.format(
        spell=spell.name, rung_below=rung_below.name
    )


def learning_refusal(character: Character, spell: Spell) -> str | None:
    """Why a player may not put points into ``spell``: its school, then its
    ladder (issues #18, #191, #208); ``None`` when both allow it."""
    return school_refusal(character, spell) or ladder_refusal(character, spell)


def spells_open_to(character: Character, *, is_game_master: bool) -> list[Spell]:
    """The spells this asker may put points into, in catalog order (#18, #191).

    The sheet's learn control lists these; :func:`learn_spell` refuses the
    rest with :func:`learning_refusal`'s reason.
    """
    return [
        spell
        for spell in learnable_spells()
        if is_game_master or learning_refusal(character, spell) is None
    ]


def rolled_school_row(character: Character) -> SchoolRow | None:
    """The row of the canon's school table the character's roll landed on.

    ``None`` with no roll, or under a canon with no school table (#18).
    """
    table = magic_schools()
    roll = character.magic_school_roll
    if table is None or roll is None:
        return None
    return table.row_for(roll)


def schools_to_choose(character: Character, *, is_game_master: bool) -> tuple[str, ...]:
    """The schools this asker may make the character's school now (#18).

    A Game Master: any the canon's table names but the one held. A player:
    the schools the rolled row names, until one is chosen; none before the
    roll, and none once chosen.
    """
    table = magic_schools()
    if table is None:
        return ()
    if is_game_master:
        return tuple(
            school for school in table.schools if school != character.magic_school
        )
    opened = rolled_school_row(character)
    if character.magic_school or opened is None:
        return ()
    return opened.schools


def choose_school(character: Character, school: str, *, is_game_master: bool) -> str:
    """Make ``school`` the character's school of magic (issue #18).

    The canon's ``school_roll_opens_a_list`` ruling: the school roll lands on
    a row of the canon's table, and the player chooses one of the schools it
    names, once. A Game Master may set any school the table names, rolled or
    not, which the history records as his choice where the roll did not open
    it.

    Args:
        character: The character, changed in memory and not saved.
        school: The school chosen.
        is_game_master: Whether a Game Master asked.

    Returns:
        The history line.

    Raises:
        CharacterChangeError: The canon has no school table, the school is not
            one it names or is already held; or a player before the roll,
            after choosing, or naming a school the roll did not open.
    """
    if refusal := magic_school_refusal(school):
        raise CharacterChangeError(refusal)
    words = refusal_words().magic
    held = character.magic_school
    if school == held:
        raise CharacterChangeError(words.school_already_held.format(school=school))
    opened = rolled_school_row(character)
    if not is_game_master:
        if opened is None:
            raise CharacterChangeError(words.school_roll_first)
        if held:
            raise CharacterChangeError(words.school_already_chosen.format(held=held))
        if school not in opened.schools:
            raise CharacterChangeError(
                words.school_not_opened.format(
                    roll=character.magic_school_roll,
                    label=opened.label,
                    schools=", ".join(opened.schools),
                )
            )
    character.magic_school = school
    line = words.school_change_line.format(held=held or words.unchosen, school=school)
    if opened is None and is_game_master:
        return line + _parenthesised(words.game_master_school_no_roll)
    if opened is not None and school not in opened.schools:
        return line + _parenthesised(
            words.game_master_school_outside_roll.format(label=opened.label)
        )
    return line


def known_spells(character: Character) -> list[KnownSpell]:
    """The character's spells with their mastery, in catalog order."""
    rows = []
    for spell in learnable_spells():
        points = spell_points(character, spell.key)
        if points <= 0:
            continue
        rows.append(
            KnownSpell(
                key=spell.key,
                name=spell.name,
                school=spell.school,
                spell_level=spell.level,
                attribute=spell.attribute,
                points=points,
                mastery=get_skill_level(points),
                mastery_display=format_skill_level(points),
                never_cast=never_cast_words(spell, in_a_list=True),
            )
        )
    return rows


def current_mana(character: Character) -> int:
    """The mana the character has now: the Pool less what fights spent.

    The pools batch (#750/#751) keeps ``Character.mana_spent`` beside the
    Fatigue and Body damage: no page gives mana a recovery rule, so spent
    mana stays spent until a Game Master sets the pools (coordinator's ruling
    on the #774 review). The seam battle seating calls; the arithmetic is
    ``Character.current_mana``'s, which the sheet's templates read, so the
    two cannot disagree.
    """
    return character.current_mana


def battle_loadout(character: Character) -> SpellLoadout:
    """The spells and Mana Pool a saved character is seated with (issue #755).

    Only spells at mastery 1 or above ("Can cast the spell") are carried.
    ``mana`` is the Pool's maximum, ``free_spell_points``: the seat's
    ``snapshot_character`` takes it as ``max_mana`` and, with the pools
    batch, seats ``max_mana - mana_spent`` as the mana in hand, so passing
    the current figure here would take the spent mana off twice.
    """
    return SpellLoadout(
        spells=tuple(spell.key for spell in known_spells(character) if spell.mastery),
        mana=character.free_spell_points,
    )


def spell_mastery(character: Character, spells: tuple[str, ...]) -> dict[str, int]:
    """The Spell Mastery level of each seated spell the record holds points in.

    ``public-rules/magic/spell-mastery.md``: level 2 casts with no gestures,
    level 3 with no incantation either, which is what a grappled caster needs
    to renew (2+) or cast (3+) a spell (tarmar-engine 0.9.5, #821). The seat
    also carries these levels as the spells' skill levels, which a canon's
    Channel may derive from (#960). A seated spell the record holds no points
    in is left out, and the engine reads the two maps differently there: its
    mastery at level 1, "Can cast the spell", and its skill level at 0, so a
    Channel derived from the spell's level is 0 for it.

    Args:
        character: The character being seated.
        spells: The spell keys the seat carries.

    Returns:
        ``{spell key: mastery level}`` for the seated spells on the record.
    """
    mastery: dict[str, int] = {}
    for key in spells:
        points = spell_points(character, key)
        if points > 0:
            mastery[key] = get_skill_level(points)
    return mastery


def learn_spell(
    character: Character, spell_key: str, points: int = 1, *, is_game_master: bool
) -> str:
    """Put skill points into a spell, learning it at mastery 1.

    The rule, ``public-rules/magic/spell-mastery.md``: "Multiple skill points
    in a spell grant additional abilities ... 1: Can cast the spell". The
    points come from the character's free skill points, the way a skill's
    do. A Game Master teaching a spell spends none of them (coordinator's
    ruling on the #774 review, marked for Spencer). A player learns a new
    spell only from their school of magic (:func:`school_refusal`, issue
    #18), and a rung above a ladder's first only with the rung below it on
    the record (:func:`ladder_refusal`: an element's tier, Spencer's ruling
    on #191, or a Counter, his ruling on #208); a Game Master teaching one
    past either is recorded as such.

    Args:
        character: The character, changed in memory and not saved.
        spell_key: A key of the combat spell catalog.
        points: How many skill points to invest.
        is_game_master: Whether a Game Master asked.

    Returns:
        The history line.

    Raises:
        CharacterChangeError: An unknown spell, a bad amount, or a player
            without the free points, learning outside their school or above a
            rung they do not hold.
    """
    words = refusal_words().magic
    spell = SPELLS.get(spell_key)
    if spell is None:
        raise CharacterChangeError(words.unknown_spell.format(spell_key=spell_key))
    if points < 1:
        raise CharacterChangeError(words.invest_at_least_one)
    spells = dict(character.spells or {})
    held = spell_points(character, spell_key)
    if held + points > MAX_SKILL_POINTS:
        raise CharacterChangeError(
            words.spell_points_at_most.format(max_points=MAX_SKILL_POINTS)
        )
    free = character.free_skill_points
    game_master_notes = ""
    if is_game_master:
        if held == 0 and school_refusal(character, spell) is not None:
            school = character.magic_school or words.unchosen
            game_master_notes += _parenthesised(
                words.game_master_outside_school.format(school=school)
            )
        if (rung_below := rung_not_held(character, spell)) is not None:
            game_master_notes += _parenthesised(
                words.game_master_past_the_rung.format(rung_below=rung_below.name)
            )
    else:
        if refusal := learning_refusal(character, spell):
            raise CharacterChangeError(refusal)
        if points > free:
            raise CharacterChangeError(
                words.not_enough_free_points.format(
                    spell=spell.name, points=points, free=free
                )
            )
        character.free_skill_points = free - points
    spells[spell_key] = held + points
    character.spells = spells
    line = words.learn_line.format(
        spell=spell.name,
        held=held,
        points=held + points,
        mastery=format_skill_level(held + points),
    )
    return line + game_master_notes


def grant_mana(character: Character, amount: int, *, is_game_master: bool) -> str:
    """A Game Master raises (or lowers) the Mana Pool's maximum.

    ``free_spell_points`` only; what fights spent is the pools batch's
    ``mana_spent``, which its Game-Master-only pool setting restores.

    The rule, ``public-rules/magic.md`` as amended for #774: the Pool "grows
    only with the Spell Points the Magic track grants ... A Game Master may
    grant mana." A player is refused; skill points never convert to mana.

    The Pool is never lowered below the mana already spent from it (issue
    #940): the record would hold Mana below 0, which the pools setting
    (``services.apply_current_pools``) refuses. A Game Master restores the
    spent mana first.

    Raises:
        CharacterChangeError: A player asked, the amount is out of range, or
            it would lower the Pool below the mana spent.
    """
    words = refusal_words().magic
    if not is_game_master:
        raise CharacterChangeError(words.grant_game_master_only)
    if amount == 0 or abs(amount) > MAX_MANA_GRANT:
        raise CharacterChangeError(
            words.grant_out_of_range.format(
                lowest=signed(-MAX_MANA_GRANT), highest=signed(MAX_MANA_GRANT)
            )
        )
    before = character.free_spell_points
    after = before + amount
    if not 0 <= after <= MAX_MANA_POOL:
        raise CharacterChangeError(
            words.pool_cannot_go.format(before=before, after=after)
        )
    if amount < 0 and after < character.mana_spent:
        raise CharacterChangeError(
            words.pool_below_spent.format(
                before=before, spent=character.mana_spent, after=after
            )
        )
    character.free_spell_points = after
    return words.grant_line.format(before=before, after=after)


#: The casting roll as a roll whose totals a stated total is held to, on the
#: engine's dice, which ``battle.magic_rules`` imports (``CASTING_DICE``,
#: issues #48 and #168): the drift test holds them to casting-spells.md and
#: the dice-fidelity test to the board's own casting roll.
CASTING_ROLL = DiceRollRules(CASTING_DICE)

#: The dice of the DEX roll a spell that must hit adds. casting-spells.md
#: names the roll ("Magic requiring hitting a target needs an additional DEX
#: roll") and gives it no dice; the engine reads it as the rules' standard
#: attribute check, 3d6 ≤ DEX (``tarmar_engine.spells``), and so does this.
AIM_DICE = "3d6"

#: The attribute field each spell's short attribute name reads.
_ATTRIBUTE_FIELD_BY_SHORT_NAME = {
    short_name: field_name for field_name, short_name in CORE_ATTRIBUTE_FIELDS
}


@dataclass(frozen=True)
class StoryCast:
    """One spell cast outside a battle (issue #18), every number the line prints.

    Attributes:
        spell: The spell's catalog key.
        spell_name: Its name.
        attribute: The attribute the roll is made under, as the spell names it.
        attribute_score: The character's effective (aged) score in it.
        injury_penalty: The injury table's -1 or -2, or 0.
        ceiling: The highest total that succeeds: the score less the injury,
            capped under the canon's fumble floor
            (``battle.magic_rules.loaded_casting_success_ceiling``).
        dice: The dice as the line prints them, or the Game Master's stated
            total.
        total: The casting roll's total.
        succeeded: Whether the spell is cast.
        tier: The success tier's label (``casting_success_tiers``), or ``""``.
        mana_cost: The spell's cost, its level.
        mana_spent: Mana taken from the Pool, less any refund.
        mana_refund: Mana a success tier gave back.
        mana_left: Mana in the Pool afterwards.
        runaway: Whether the total starts a Runaway, which the Game Master runs.
        hit: For a spell that must hit, the DEX roll's line; ``""`` otherwise
            or when the spell failed.
        game_master_call: What a Game Master cast past, which a player could
            not; ``""`` for an ordinary cast.
    """

    spell: str
    spell_name: str
    attribute: str
    attribute_score: int
    injury_penalty: int
    ceiling: int
    dice: str
    total: int
    succeeded: bool
    tier: str
    mana_cost: int
    mana_spent: int
    mana_refund: int
    mana_left: int
    runaway: bool
    hit: str
    game_master_call: str

    @property
    def line(self) -> str:
        """The history line: the dice, the ceiling, the outcome and the mana,
        in the words of ``config/characters-refusals.toml``."""
        words = refusal_words().magic
        against = (
            words.cast_against_injured if self.injury_penalty else words.cast_against
        ).format(
            attribute=self.attribute,
            score=self.attribute_score,
            penalty=signed(self.injury_penalty),
        )
        line = words.cast_line_succeeded if self.succeeded else words.cast_line_failed
        text = line.format(
            spell=self.spell_name,
            dice=self.dice,
            ceiling=self.ceiling,
            against=against,
        )
        if self.tier:
            text += words.cast_tier.format(tier=self.tier)
        mana = (
            words.cast_mana_spent_after_refund
            if self.mana_refund
            else words.cast_mana_spent
        )
        text += mana.format(
            spent=self.mana_spent, refund=self.mana_refund, left=self.mana_left
        )
        if self.runaway:
            text += words.cast_runaway
        if self.hit:
            text += words.cast_hit.format(hit=self.hit)
        return text + game_master_call_note(self.game_master_call)


def castable_spells(character: Character, *, is_game_master: bool) -> list[Spell]:
    """The spells this asker may cast off the board, in catalog order (#18).

    A player: the record's spells at mastery 1 or more (spell-mastery.md,
    "Can cast the spell"), which :func:`cast_in_story` holds a player to. A
    Game Master: every spell of the catalog that can be cast, a spell off the
    record being one of his overrides. A Counter is on neither list
    (tarmar-studio#208): it is learned and never cast, which
    :func:`cast_in_story` holds everyone to.
    """
    return [
        spell
        for spell in learnable_spells()
        if not spell.generic_counter
        and (is_game_master or get_skill_level(spell_points(character, spell.key)))
    ]


def cast_in_story(
    character: Character,
    spell_key: str,
    *,
    is_game_master: bool,
    stated_total: int | None = None,
    roller: Roller | None = None,
) -> StoryCast:
    """Cast a spell outside a battle, from the sheet (issue #18).

    The rules, from ``reference/content/public-rules/magic/``:
    casting-spells.md, "Spells cost mana equal to the spell's level" and
    "Roll: 3d6 ≤ INT or WIS (depending on the spell)", with "Magic requiring
    hitting a target needs an additional DEX roll"; the very high totals are
    the canon's ``casting_failure`` block, the very low its
    ``casting_success_tiers``, each read as the board reads them. The roll is
    judged by the board's own ceiling
    (``battle.magic_rules.loaded_casting_success_ceiling``), so a total
    succeeds here exactly when it would on the board. The injury table's
    penalty lowers the attribute, as it does every roll off the board.

    The mana is spent from the record's Pool (``Character.mana_spent``, the
    pools batch's field) on a success, and on a failure only on the canon's
    ``mana_lost_totals``; a success tier's refund comes back, never more than
    was spent. A Runaway the total starts is recorded on the line, and the
    Game Master runs it: nothing off the board drains a Pool turn by turn.
    Push, Channel and Borrowing are the board's and are not offered here.

    A player is held to the rules: a spell on the record at mastery 1 or more
    (spell-mastery.md, "Can cast the spell"), the whole cost in the Pool, a
    conscious caster, and dice the server rolls. A Game Master may cast a
    spell the record does not hold, past the Pool (spending only what is
    there), for an unconscious caster, or with a total rolled at his table,
    each named on the line. Nobody casts here for a dead character, an
    attribute nobody has recorded (DEX too, for a spell that must hit), or a
    character fighting on a live board, whose own turns cast; and nobody, a
    Game Master included, casts a Counter, which is learned and never cast
    (tarmar-studio#208, the engine's ``Spell.generic_counter``: the board
    refuses it the same way, and there is no casting for an override to
    make). Every refusal is made before any die is rolled or any mana moves.

    Args:
        character: The character, changed in memory and not saved.
        spell_key: A key of the combat spell catalog.
        is_game_master: Whether a Game Master asked.
        stated_total: A Game Master's casting total from the table.
        roller: Roll through this roller instead of the dice module default.

    Returns:
        The cast.

    Raises:
        CharacterChangeError: Any refusal above.
    """
    words = refusal_words().magic
    spell = SPELLS.get(spell_key)
    if spell is None:
        raise CharacterChangeError(words.unknown_spell.format(spell_key=spell_key))
    if never_cast := never_cast_words(spell):
        raise CharacterChangeError(never_cast)
    overridden: list[str] = []
    unconscious = unconscious_refusal(character)
    if unconscious is not None:
        if not is_game_master or not character.is_alive:
            raise CharacterChangeError(unconscious)
        overridden.append(words.cast_call_unconscious)
    if seated_in_a_live_fight(character):
        raise CharacterChangeError(words.cast_on_the_board.format(name=character.name))
    if not get_skill_level(spell_points(character, spell.key)):
        if not is_game_master:
            raise CharacterChangeError(
                words.spell_not_castable.format(spell=spell.name)
            )
        overridden.append(words.cast_call_not_on_the_record.format(spell=spell.name))
    if stated_total is not None:
        if not is_game_master:
            raise CharacterChangeError(words.stated_dice_game_master_only)
        check_stated_total(CASTING_ROLL, stated_total)
        overridden.append(words.cast_call_dice_stated)
    attribute_field = _ATTRIBUTE_FIELD_BY_SHORT_NAME[spell.attribute]
    score = effective_score(character, attribute_field)
    if score is None:
        raise CharacterChangeError(attribute_not_recorded(attribute_field))
    # Every refusal comes before any die is rolled or any mana moves, so a
    # refused cast leaves the record as it was.
    aim_dexterity = character.combat_dexterity_without_modifiers
    if spell.targeted and aim_dexterity is None:
        raise CharacterChangeError(attribute_not_recorded("dexterity"))
    pool = character.current_mana
    cost = spell.level
    if pool < cost:
        if not is_game_master:
            raise CharacterChangeError(
                words.pool_short.format(spell=spell.name, cost=cost, pool=pool)
            )
        overridden.append(words.cast_call_past_the_pool.format(short=cost - pool))
    if stated_total is not None:
        total = stated_total
        dice = refusal_words().skill_checks.stated_dice.format(
            dice=CASTING_DICE, total=stated_total
        )
    else:
        total, dice = roll_dice_logged(CASTING_DICE, roller)
        # The dice log keeps the dice the server rolled, as the sheet's
        # creation and background rolls and the survival save do; a total
        # stated from the table is in the history only.
        append_dice_log(
            character, words.dice_log_cast.format(spell=spell.name, dice=dice)
        )
    injured = injury_penalty(character)
    ceiling = loaded_casting_success_ceiling(score + injured)
    succeeded = total <= ceiling
    rules = magic_rules()
    casting_failure = rules.casting_failure
    pays = succeeded or (
        casting_failure is not None and total in casting_failure.mana_lost_totals
    )
    spent = min(cost, pool) if pays else 0
    tier = rules.success_tier(total) if succeeded else None
    refund = min(tier.mana_refund, spent) if tier is not None else 0
    character.mana_spent += spent - refund
    runaway = (
        not succeeded
        and casting_failure is not None
        and total == casting_failure.runaway_total
    )
    hit = ""
    if succeeded and aim_dexterity is not None and spell.targeted:
        hit, aim_dice = _hit_roll(
            aim_dexterity + injured, roller, server_rolled=stated_total is not None
        )
        append_dice_log(
            character, words.dice_log_to_hit.format(spell=spell.name, dice=aim_dice)
        )
    return StoryCast(
        spell=spell.key,
        spell_name=spell.name,
        attribute=spell.attribute,
        attribute_score=score,
        injury_penalty=injured,
        ceiling=ceiling,
        dice=dice,
        total=total,
        succeeded=succeeded,
        tier=tier.label if tier is not None else "",
        mana_cost=cost,
        mana_spent=spent - refund,
        mana_refund=refund,
        mana_left=character.current_mana,
        runaway=runaway,
        hit=hit,
        game_master_call=", ".join(overridden),
    )


def _hit_roll(
    target: int, roller: Roller | None, *, server_rolled: bool
) -> tuple[str, str]:
    """The DEX roll a spell that must hit adds (casting-spells.md).

    "Magic requiring hitting a target needs an additional DEX roll": the aim
    dice under the board's DEX for the caster, the effective score less worn
    armour's own DEX penalty (``Character.combat_dexterity_without_modifiers``,
    which the battle seats), less the injury table's penalty. The board's
    aim adds its own situation (a dodging target, an off-balance caster),
    which off the board is the table's. What the spell hits is the table's
    too.

    Args:
        target: The highest total that hits.
        roller: Roll through this roller instead of the dice module default.
        server_rolled: Whether to say the server rolled the aim: so a Game
            Master who stated the casting total from his table reads that
            the aim was not his dice.

    Returns:
        ``(line, dice)``: the roll's part of the history line, and the dice
        as the dice log keeps them.
    """
    total, dice = roll_dice_logged(AIM_DICE, roller)
    words = refusal_words().magic
    line = words.hit_landed if total <= target else words.hit_missed
    rolled_by = words.hit_rolled_by_the_server if server_rolled else ""
    return line.format(rolled_by=rolled_by, dice=dice, target=target), dice
