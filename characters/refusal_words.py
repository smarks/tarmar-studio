"""The words the characters app refuses in and marks a Game Master's call with
(issues #85, #97).

Content, not code (the house rule of 2026-10-17, issue #77): the reasons the
field table gives a player for each Game-Master-only value, the service
refusals that share them, and the phrase that marks a Game Master's override
on a history line, a check's line and the skill check's options live in
``config/characters-refusals.toml``, which Spencer edits with no Python.
settings.py reads it once at startup into ``settings.CHARACTERS_REFUSAL_WORDS``
through :func:`load_refusal_words`; :func:`common.wording.load_wording` checks
it there, so a missing key or a stray ``{name}`` stops the server rather than
reaching a player.

Moving a refusal's words here changes only what the player reads, never who is
refused: the field table's authors and the checks in front of each refusal
decide that.

settings.py imports this module while it is still loading, so nothing here
reads the settings at import time (``django.conf.settings`` is lazy).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from django.conf import settings

from common.wording import load_wording, sentence


@dataclass(frozen=True)
class CommonWords:
    """Phrases more than one module uses."""

    the_game_masters_call: str = sentence()
    a_game_masters_call: str = sentence()
    mounted_only: str = sentence("weapon", required=("weapon",))
    not_complete: str = sentence("name", "missing", required=("missing",))
    invalid_number: str = sentence("field", required=("field",))


@dataclass(frozen=True)
class ServicesWords:
    """``characters.services``'s refusals: why a player may not set a value
    the field table gives a Game Master (issue #748), or start a skill only a
    Game Master starts (tarmar-studio #208), and why the sheet rolls no
    survival save (issue #839); and, moved out of the code with them
    (tarmar-studio #256), why the Origin, a skill, a rename, the school or
    the background is refused, the note a Game Master's start of a skill
    leaves, and the history's note for a field no player may read."""

    in_play: str = sentence()
    field_attribute: str = sentence("dice", "points")
    field_appearance_roll: str = sentence()
    field_fatigue_roll: str = sentence("dice")
    field_literacy_roll: str = sentence("dice")
    literacy_ruling_game_master_only: str = sentence()
    origin_ruling_game_master_only: str = sentence("origin", required=("origin",))
    origin_ruling_no_origin: str = sentence()
    dragonborn_game_master_only: str = sentence()
    field_provenance: str = sentence()
    field_wealth_level: str = sentence()
    field_starting_coin: str = sentence()
    field_total_xp: str = sentence()
    field_age: str = sentence()
    field_free_skill_points: str = sentence()
    field_death: str = sentence()
    pools_game_master_only: str = sentence()
    field_free_spell_points: str = sentence()
    field_magic_school_roll: str = sentence()
    field_magic_school: str = sentence()
    field_coin_adjustment: str = sentence()
    field_item_modifiers: str = sentence()
    roll_fixed_height: str = sentence()
    roll_fixed_weight: str = sentence()
    roll_fixed_origin: str = sentence()
    nobody_sets: str = sentence("field")
    game_master_started_skill: str = sentence("skill", required=("skill",))
    no_survival_save_due: str = sentence()
    survival_save_already_rolled: str = sentence()
    survival_save_on_the_board: str = sentence("name", required=("name",))
    literacy_before_origin: str = sentence()
    origin_fixed: str = sentence()
    allocation_refused: str = sentence()
    knowledge_field_refused: str = sentence()
    game_master_started_skill_note: str = sentence()
    rename_refused: str = sentence()
    school_set_by_game_master: str = sentence()
    background_already_rolled: str = sentence()
    secret_history_note: str = sentence()
    starting_coin_rolled_once: str = sentence()
    starting_coin_not_in_table: str = sentence(
        "wealth", "undecided_coin", required=("wealth",)
    )
    set_to: str = sentence("field", "value", "beyond", required=("field", "value"))
    fatigue_roll_name: str = sentence()


@dataclass(frozen=True)
class PurseWords:
    """``characters.purse``'s words (issue #136): how the purse prints, the
    history lines a coin movement writes, and its refusals."""

    held: str = sentence("coin", required=("coin",))
    undecided_coin: str = sentence()
    starting_coin_summary: str = sentence("coin", required=("coin",))
    undecided_starting_coin_summary: str = sentence(
        "undecided_coin", required=("undecided_coin",)
    )
    held_and_unknown: str = sentence("held", "unknown", required=("held", "unknown"))
    not_enough: str = sentence("reason", "cost", "held", "unknown", required=("cost",))
    starting_coin_unknown: str = sentence(
        "undecided_coin", required=("undecided_coin",)
    )
    paid: str = sentence("coin", "reason", "purse", required=("coin",))
    received: str = sentence("coin", "reason", "purse", required=("coin",))
    label_reason: str = sentence()
    wealth_first: str = sentence()
    before_wealth_note: str = sentence()
    quantity_of: str = sentence("quantity", "name", required=("name",))
    given_by_game_master: str = sentence("item", required=("item",))
    custom_combat_item: str = sentence()
    custom_item_price: str = sentence()
    custom_item_more: str = sentence()
    an_item: str = sentence()


@dataclass(frozen=True)
class ConstantsWords:
    """``characters.constants``'s words (issue #136): the point-buy note and
    the name a character takes when nothing names it."""

    point_buy_over: str = sentence("spent", "off", "budget")
    point_buy_under: str = sentence("spent", "off", "budget")
    unnamed_character: str = sentence()


@dataclass(frozen=True)
class ViewsAccessWords:
    """``characters.views.access``'s refusal: a character that is not there,
    as the sheet's fetch-only endpoints answer it (issue #136)."""

    not_found: str = sentence()


@dataclass(frozen=True)
class ImportServiceWords:
    """``characters.import_service``'s words: what the history records when a
    Game Master's import keeps a skill only a Game Master starts
    (tarmar-studio #208), and the notice a player's import answers with
    (#249)."""

    game_master_kept_skill: str = sentence(
        "skill", "points", required=("skill", "points")
    )
    player_import_dropped: str = sentence("dropped", required=("dropped",))
    own_export_kept: str = sentence("kept", required=("kept",))
    unrolled_wealth_buys_nothing: str = sentence()
    not_an_object: str = sentence()
    not_an_export: str = sentence()
    missing_data: str = sentence()
    equipment_not_a_list: str = sentence()
    dead_without_cause: str = sentence()
    equipment_item_not_an_object: str = sentence("index")
    equipment_item_invalid: str = sentence("index", "field", required=("field",))
    equipment_item_control_characters: str = sentence(
        "index", "field", required=("field",)
    )
    equipment_item_refused: str = sentence("index", "refusal", required=("refusal",))
    log_entry_not_an_object: str = sentence("index")
    log_entry_not_text: str = sentence("index", "field", required=("field",))
    log_entry_not_a_number: str = sentence("index", "field", required=("field",))
    log_entry_invalid: str = sentence("index", "field", required=("field",))
    log_entry_invalid_skill_gained: str = sentence("index")
    skills_not_a_mapping: str = sentence()
    log_not_a_list: str = sentence()
    skill_control_characters: str = sentence()
    skill_points_invalid: str = sentence("skill", "maximum", required=("skill",))
    failed: str = sentence("reason", required=("reason",))
    failed_on_field: str = sentence("field", "reason", required=("field", "reason"))


@dataclass(frozen=True)
class HistoryWords:
    """``characters.services``'s lines in a character's history
    (tarmar-studio #249): the Fatigue roll, stated or rolled."""

    fatigue_roll_set: str = sentence("dice", "value", required=("value",))
    fatigue_roll_rolled: str = sentence(
        "dice", "faces", "total", required=("faces", "total")
    )


@dataclass(frozen=True)
class EquipmentWords:
    """The equipment endpoints' refusals, the add path's and the update
    path's alike (tarmar-studio #246)."""

    index_required: str = sentence()
    item_id_required: str = sentence()
    custom_name_required: str = sentence()
    invalid_index: str = sentence()
    invalid_item_index: str = sentence()
    indices_not_a_list: str = sentence()
    unknown_item: str = sentence("item")
    quantity_at_least_one: str = sentence()
    quantity_too_large: str = sentence()
    invalid_quantity: str = sentence()
    invalid_category: str = sentence()
    invalid_weight: str = sentence()
    weight_out_of_range: str = sentence("maximum")
    damage_dice: str = sentence()
    stops_out_of_range: str = sentence("maximum")
    dex_penalty_out_of_range: str = sentence("lowest", required=("lowest",))
    invalid_cost: str = sentence()
    negative_cost: str = sentence()
    in_dropped_pack: str = sentence()
    both_hands_full: str = sentence()


@dataclass(frozen=True)
class ExperienceWords:
    """Prior experience's refusals, on the endpoint and in the service alike
    (tarmar-studio #246)."""

    years_not_whole: str = sentence()
    years_out_of_range: str = sentence("maximum")
    unknown_track: str = sentence("track")


@dataclass(frozen=True)
class ViewsCharactersWords:
    """``characters.views.characters``' refusals (tarmar-studio #246); the
    sheet's script says the missing cause of death too."""

    no_file: str = sentence()
    file_too_large: str = sentence()
    file_not_json: str = sentence()
    no_character_ids: str = sentence()
    public_not_boolean: str = sentence()
    literate_not_boolean: str = sentence()
    cause_of_death_required: str = sentence()
    already_alive: str = sentence()
    not_whole_number: str = sentence("field", required=("field",))


@dataclass(frozen=True)
class MechanicsWords:
    """``characters.views.mechanics``' refusals (tarmar-studio #246)."""

    value_required: str = sentence("field", required=("field",))
    coin_game_master_only: str = sentence()
    coin_out_of_range: str = sentence(
        "lowest", "highest", required=("lowest", "highest")
    )


@dataclass(frozen=True)
class PagesWords:
    """What the character pages print and their scripts repaint
    (tarmar-studio #246): who can see a character (badge and choice), the note
    for a viewer who cannot edit, and the sheet's equipment and experience
    text. The way back to the page that sent the reader is that page's own
    words (``common.return_links``), not these."""

    visibility_public: str = sentence()
    visibility_private: str = sentence()
    visibility_question: str = sentence()
    public_choice: str = sentence()
    private_choice: str = sentence("dms", required=("dms",))
    viewing_someone_elses: str = sentence("owner", "dms", required=("owner", "dms"))
    no_equipment: str = sentence()
    default_weapon: str = sentence()
    starts_the_fight: str = sentence()
    not_for_the_boards: str = sentence()
    in_hand_and_in_use: str = sentence()
    select_item: str = sentence()
    survival_target: str = sentence("dice", "target", required=("target",))
    survival_target_varies: str = sentence("dice")


#: The names the help entries fill the engine's dice under (issue #168):
#: ``characters.help_text`` fills them, the entries below may use them.
SURVIVAL_SAVE_DICE_NAME = "survival_save_dice"
CASTING_DICE_NAME = "casting_dice"


@dataclass(frozen=True)
class HelpTextWords:
    """``characters.help_text``'s configured words: every sentence of the
    sheet's help (tarmar-studio #230). What the help beside the free skill
    points says of the skills only a Game Master starts (#208), and each core
    attribute's help (#201), whose ``<field>_governs`` keys
    ``characters.help_text.GOVERNS_KEY_SUFFIX`` names. The entries that
    state no number a rules file holds, each in whole, under the keys
    ``<entry>_help`` (``characters.help_text.WRITTEN_KEY_SUFFIX``). The rest
    are the sentences the loaded rules' numbers are filled into. The
    entries that name the survival save's or the casting roll's dice take
    them from the engine (:data:`SURVIVAL_SAVE_DICE_NAME`,
    :data:`CASTING_DICE_NAME`)."""

    game_master_started_skills: str = sentence("skills", required=("skills",))
    strength_governs: str = sentence()
    dexterity_governs: str = sentence()
    intelligence_governs: str = sentence()
    wisdom_governs: str = sentence()
    constitution_governs: str = sentence()
    charisma_governs: str = sentence()
    literacy_check: str = sentence("check", required=("check",))
    fatigue_counts: str = sentence()
    fatigue_counts_best_of: str = sentence("attributes", required=("attributes",))
    skill_modifier: str = sentence("attribute", "dice", required=("attribute",))
    attribute_check: str = sentence("attribute", "dice", required=("attribute",))
    any_attribute: str = sentence()
    body_help: str = sentence()
    injury_thresholds_help: str = sentence(SURVIVAL_SAVE_DICE_NAME)
    survival_save_help: str = sentence(SURVIVAL_SAVE_DICE_NAME)
    physical_help: str = sentence()
    mental_help: str = sentence()
    appearance_help: str = sentence()
    provenance_class_help: str = sentence()
    free_spell_points_help: str = sentence(CASTING_DICE_NAME)
    experience_term_help: str = sentence()
    total_xp_help: str = sentence()
    armor_stops_help: str = sentence()
    armor_dex_penalty_help: str = sentence()
    weapon_to_hit_help: str = sentence()
    strength_damage_help: str = sentence()
    dex_combat_mod_help: str = sentence()
    dodge_modifier_help: str = sentence()
    attack_resolution_help: str = sentence()
    fatigue: str = sentence("formula", required=("formula",))
    fatigue_roll_term: str = sentence()
    fatigue_roll: str = sentence("dice", required=("dice",))
    wealth_level: str = sentence("coins", required=("coins",))
    location_intro: str = sentence()
    origin_grants: str = sentence("grants", required=("grants",))
    origin_grant: str = sentence("origin", "skills", required=("origin", "skills"))
    origin_grant_choice: str = sentence("grant", required=("grant",))
    grant_moves_one: str = sentence()
    grant_moves_many: str = sentence("points", required=("points",))
    location_rules: str = sentence(
        "moves",
        "dice",
        "hardest_origin",
        required=("moves", "dice"),
    )
    hardest_origin: str = sentence("origin", required=("origin",))
    game_master_origin: str = sentence("origins", required=("origins",))
    free_skill_points: str = sentence("arcane_cost")
    arcane_cost: str = sentence("skill", "multiple", required=("multiple",))
    cost_double: str = sentence()
    cost_triple: str = sentence()
    cost_times: str = sentence("multiplier", required=("multiplier",))
    skill_check: str = sentence(
        "dice",
        "success",
        "failure",
        "checks",
        required=("dice", "checks"),
    )
    encumbrance: str = sentence("levels", required=("levels",))
    encumbrance_level: str = sentence("level", "bound", required=("level", "bound"))
    load_bound_above: str = sentence()
    load_bound_strength: str = sentence()
    load_bound_multiple: str = sentence("multiplier", required=("multiplier",))
    movement: str = sentence("distances", "caps", required=("distances",))
    movement_distance: str = sentence("gait", "distance", required=("gait", "distance"))
    movement_cap: str = sentence(
        "level", "gait", "hexes", required=("level", "gait", "hexes")
    )


@dataclass(frozen=True)
class CreatePageWords:
    """The Create a Character page's guidance for a newcomer (tarmar-studio
    #199, #201): what the six core attributes are, how the two ways of setting
    them differ, and what each form's visibility question covers."""

    attributes_intro: str = sentence()
    methods_intro: str = sentence()
    attributes_rules_link: str = sentence()
    roll_dice_explained: str = sentence(
        "dice", "count", "sides", "minimum", "maximum", required=("dice",)
    )
    score_guide: str = sentence(
        "average_low",
        "average_high",
        "best_modifier",
        "best_score",
        "worst_modifier",
        "worst_score",
        required=("average_low", "average_high"),
    )
    visibility_note_roll: str = sentence()
    visibility_note_point_buy: str = sentence()
    name_required: str = sentence()


@dataclass(frozen=True)
class MagicWords:
    """``characters.magic``'s words, and the school and spell checks of
    ``characters.models`` that it shares.

    Learning a spell: why a player may not learn one outside their school
    (issue #18) or above a rung they do not hold, an element's
    (tarmar-studio#191) or the Counter ladder's (#208), how a Game Master
    teaching one past either is recorded, and the history line of a learning
    (tarmar-studio#194). Choosing a school, granting mana and casting off the
    board: each refusal and each history line they write (#194). And why nobody
    casts a spell that is learned and never cast (#208), with what a list of
    known spells prints for one in place of a cost and a roll.
    """

    school_first: str = sentence()
    outside_school: str = sentence(
        "spell", "spell_school", "school", required=("spell_school", "school")
    )
    game_master_outside_school: str = sentence("school", required=("school",))
    lower_rung_first: str = sentence("spell", "rung_below", required=("rung_below",))
    game_master_past_the_rung: str = sentence("rung_below", required=("rung_below",))
    never_cast: str = sentence("spell", required=("spell",))
    never_cast_cell: str = sentence()
    unchosen: str = sentence()
    school_already_held: str = sentence("school", required=("school",))
    school_roll_first: str = sentence()
    school_already_chosen: str = sentence("held", required=("held",))
    school_not_opened: str = sentence("roll", "label", "schools", required=("schools",))
    school_change_line: str = sentence("held", "school", required=("school",))
    game_master_school_no_roll: str = sentence()
    game_master_school_outside_roll: str = sentence("label")
    no_schools_named: str = sentence()
    not_a_named_school: str = sentence("school", "schools", required=("school",))
    school_roll_range: str = sentence("top", "value", required=("value",))
    unknown_spell: str = sentence("spell_key", required=("spell_key",))
    invest_at_least_one: str = sentence()
    spell_points_at_most: str = sentence("max_points", required=("max_points",))
    not_enough_free_points: str = sentence(
        "spell", "points", "free", required=("points", "free")
    )
    learn_line: str = sentence(
        "spell", "held", "points", "mastery", required=("spell", "points")
    )
    spells_not_a_table: str = sentence()
    spell_points_not_whole: str = sentence("spell_key", required=("spell_key",))
    spell_points_out_of_range: str = sentence(
        "spell_key", "max_points", required=("spell_key",)
    )
    grant_game_master_only: str = sentence()
    grant_out_of_range: str = sentence(
        "lowest", "highest", required=("lowest", "highest")
    )
    pool_cannot_go: str = sentence("before", "after", required=("after",))
    pool_below_spent: str = sentence("before", "spent", "after", required=("after",))
    grant_line: str = sentence("before", "after", required=("before", "after"))
    cast_on_the_board: str = sentence("name", required=("name",))
    spell_not_castable: str = sentence("spell", required=("spell",))
    stated_dice_game_master_only: str = sentence()
    pool_short: str = sentence("spell", "cost", "pool", required=("cost", "pool"))
    cast_call_unconscious: str = sentence()
    cast_call_not_on_the_record: str = sentence("spell", required=("spell",))
    cast_call_dice_stated: str = sentence()
    cast_call_past_the_pool: str = sentence("short", required=("short",))
    cast_against: str = sentence("attribute", "score", required=("attribute", "score"))
    cast_against_injured: str = sentence(
        "attribute", "score", "penalty", required=("attribute", "score", "penalty")
    )
    cast_line_succeeded: str = sentence(
        "spell", "dice", "ceiling", "against", required=("dice", "ceiling", "against")
    )
    cast_line_failed: str = sentence(
        "spell", "dice", "ceiling", "against", required=("dice", "ceiling", "against")
    )
    cast_tier: str = sentence("tier", required=("tier",))
    cast_mana_spent: str = sentence("spent", "left", required=("spent", "left"))
    cast_mana_spent_after_refund: str = sentence(
        "spent", "refund", "left", required=("spent", "refund", "left")
    )
    cast_runaway: str = sentence()
    cast_hit: str = sentence("hit", required=("hit",))
    hit_landed: str = sentence(
        "rolled_by", "dice", "target", required=("rolled_by", "dice", "target")
    )
    hit_missed: str = sentence(
        "rolled_by", "dice", "target", required=("rolled_by", "dice", "target")
    )
    hit_rolled_by_the_server: str = sentence()
    dice_log_cast: str = sentence("spell", "dice", required=("dice",))
    dice_log_to_hit: str = sentence("spell", "dice", required=("dice",))


@dataclass(frozen=True)
class SkillChecksWords:
    """``characters.skill_checks``' refusals that every roll off the board
    shares, a cast included (tarmar-studio #194): why a dead or unconscious
    character rolls nothing, why a roll under an unrecorded attribute is
    refused, and why a stated total the dice cannot make is."""

    dead: str = sentence("name", required=("name",))
    unconscious: str = sentence("name", required=("name",))
    attribute_not_recorded: str = sentence("attribute", required=("attribute",))
    stated_total_range: str = sentence(
        "dice", "minimum", "maximum", required=("dice", "minimum", "maximum")
    )
    stated_dice: str = sentence("dice", "total", required=("dice", "total"))
    named_by: str = sentence("attribute", required=("attribute",))
    modifier_set_by: str = sentence("modifier", required=("modifier",))
    unknown_skill: str = sentence("skill")
    luck_is_not_a_check: str = sentence()
    game_master_sets_the_check: str = sentence()
    unknown_attribute: str = sentence("attribute")
    no_governing_attribute: str = sentence("skill")
    difficulty_out_of_range: str = sentence("maximum")
    game_master_sets_the_modifier: str = sentence()
    modifier_out_of_range: str = sentence(
        "lowest", "highest", required=("lowest", "highest")
    )
    illiterate: str = sentence()
    literacy_unsettled: str = sentence("ruled")
    literacy_ruled_at: str = sentence("origins", required=("origins",))


@dataclass(frozen=True)
class SheetWords:
    """What the character sheet says about its own records (issue #157),
    about a roll or a pick it did not send (issue #255), and about itself
    deleted in the adventure dashboard's edit panel (#427)."""

    dice_log_dropped: str = sentence("kept", "dropped")
    earlier_save_not_kept: str = sentence()
    deleted_in_panel: str = sentence("name")


@dataclass(frozen=True)
class AttackWords:
    """``characters.attack``'s refusals of a request it cannot resolve, and
    the words its breakdown names a blow's STR (or finesse) bonus and the
    weapon's own damage modifier by."""

    damage_not_rollable: str = sentence()
    strength_damage_term: str = sentence()
    finesse_damage_term: str = sentence()
    weapon_damage_term: str = sentence()
    choice_length: str = sentence("length", required=("length",))
    invalid_weapon_index: str = sentence()
    custom_item: str = sentence()
    not_a_weapon: str = sentence()
    no_combat_class: str = sentence()
    unknown_armour_tier: str = sentence("tier")
    unknown_shield: str = sentence()
    unknown_named_shield: str = sentence("shield")
    out_of_range: str = sentence(
        "field", "minimum", "maximum", required=("field", "minimum", "maximum")
    )
    situational_modifier: str = sentence()


@dataclass(frozen=True)
class AttackDiceLogWords:
    """The dice lines ``characters.attack`` writes under a resolved attack
    (#297): each line's {names} are the numbers the swing threw."""

    attack: str = sentence(
        "dice",
        "face",
        "modifier",
        "injured",
        "total",
        "target",
        "outcome",
        required=("face", "injured", "total", "outcome"),
    )
    injured: str = sentence("penalty", required=("penalty",))
    confirm: str = sentence(
        "dice",
        "face",
        "modifier",
        "total",
        "target",
        "verdict",
        required=("face", "verdict"),
    )
    fumble: str = sentence("dice", "face", "result", required=("face", "result"))
    damage: str = sentence("label", "roll", required=("roll",))
    damage_dice_only: str = sentence("label", "roll", required=("roll",))
    weapon_modifier: str = sentence("modifier", required=("modifier",))
    strength_bonus: str = sentence("term", "bonus", required=("bonus",))
    armour: str = sentence("raw_total", "applied", "final", required=("final",))


@dataclass(frozen=True)
class AttackPanelWords:
    """The sheet's Attack Resolution panel as the template draws it (#297):
    its labels and sentences, the Weapon select's choices (which
    character-edit.js rewrites after an equipment change) and the lines of
    Recent attacks (which the attack endpoint renders as well)."""

    heading: str = sentence()
    weapon_choice: str = sentence(
        "name", "weapon_class", "damage", "length", required=("name",)
    )
    weapon_choice_in_hand: str = sentence(
        "name", "weapon_class", "damage", "length", required=("name",)
    )
    incomplete: str = sentence()
    weapon_label: str = sentence()
    armour_tier_label: str = sentence()
    stops_label: str = sentence()
    shield_label: str = sentence()
    dodge_label: str = sentence()
    supplied_by: str = sentence()
    no_shield: str = sentence()
    situational_label: str = sentence()
    resolve_button: str = sentence()
    no_weapons: str = sentence()
    not_listed: str = sentence()
    not_listed_reason: str = sentence()
    mounted_only_reason: str = sentence()
    recent_attacks: str = sentence()
    no_attacks: str = sentence()
    log_roll: str = sentence(
        "die", "total", "target_number", "armour_tier", required=("total",)
    )
    log_damage: str = sentence("damage", required=("damage",))


@dataclass(frozen=True)
class AttackBreakdownWords:
    """The rows attack-panel.js prints for a resolved attack, and what it
    says when one fails (#297). The script fills each ``{name}``; a line's
    total is required, since a breakdown without it says nothing."""

    skill_label: str = sentence()
    skill_line: str = sentence("skill", "level", "rule", required=("skill",))
    untrained: str = sentence()
    target_number_label: str = sentence()
    target_number_line: str = sentence(
        "base", "shield", "dodge", "total", required=("total",)
    )
    to_hit_label: str = sentence()
    to_hit_line: str = sentence(
        "dex",
        "skill",
        "strength",
        "weapon",
        "situational",
        "injured",
        "total",
        required=("injured", "total"),
    )
    to_hit_injured: str = sentence("injury", required=("injury",))
    attack_roll_label: str = sentence()
    attack_roll_line: str = sentence(
        "die", "modifier", "total", "target", required=("die", "total")
    )
    confirmation_label: str = sentence()
    confirmation_line: str = sentence(
        "die", "total", "verdict", required=("die", "verdict")
    )
    confirmed: str = sentence()
    not_confirmed: str = sentence()
    fumble_label: str = sentence()
    fumble_line: str = sentence("die", "result", required=("result",))
    fumble_effect_line: str = sentence(
        "die", "result", "effect", required=("result", "effect")
    )
    damage_dice_label: str = sentence()
    damage_dice_line: str = sentence(
        "rolls",
        "multiplier",
        "weapon_modifier",
        "weapon_term",
        "strength_bonus",
        "strength_term",
        "total",
        required=("rolls", "total"),
    )
    armour_label: str = sentence()
    armour_line: str = sentence("applied", "stops", required=("applied",))
    armour_hybrid_line: str = sentence("applied", "stops", required=("applied",))
    damage_through_label: str = sentence()
    severe_label: str = sentence()
    severe_line: str = sentence()
    bleeding_label: str = sentence()
    bleeding_line: str = sentence()
    reaches_body_label: str = sentence()
    reaches_body_yes: str = sentence()
    reaches_body_no: str = sentence()
    resolve_failed: str = sentence()
    resolve_failed_because: str = sentence("error", required=("error",))


@dataclass(frozen=True)
class CombatTileWords:
    """Each of the sheet's combat tiles' title and the line under its
    number (#297; the STR Damage tile's line, #293)."""

    armor_stops_title: str = sentence()
    armor_stops_detail: str = sentence()
    armor_dex_penalty_title: str = sentence()
    armor_dex_penalty_detail: str = sentence()
    dex_combat_mod_title: str = sentence()
    dex_combat_mod_detail: str = sentence()
    dodge_title: str = sentence()
    dodge_detail: str = sentence()
    weapon_to_hit_title: str = sentence()
    weapon_to_hit_detail: str = sentence()
    weapon_damage_title: str = sentence()
    weapon_damage_detail: str = sentence()
    strength_damage_title: str = sentence()
    strength_damage_detail: str = sentence()
    weapon_critical_title: str = sentence()
    weapon_critical_detail: str = sentence()


@dataclass(frozen=True)
class InjuryTableWords:
    """What being hurt costs a character's rolls (#372), on the sheet, in its
    history and in its export."""

    roll_penalty: str = sentence("penalty", required=("penalty",))
    minus_one_row: str = sentence("penalty", required=("penalty",))
    minus_two_row: str = sentence("penalty", required=("penalty",))
    counts_against: str = sentence()
    rules_link: str = sentence()


@dataclass(frozen=True)
class ModelsWords:
    """``characters.models``' refusals: why a one-roll record
    (``Character.rolled_fields``) is not valid (issue #157)."""

    rolled_fields_not_list: str = sentence()
    rolled_fields_unknown: str = sentence("allowed", "given", required=("given",))
    rolled_fields_repeated: str = sentence()
    shield_beside_two_handed: str = sentence()


@dataclass(frozen=True)
class CharactersRefusalWords:
    """The whole file: one table per module, and the phrases they share."""

    common: CommonWords
    services: ServicesWords
    purse: PurseWords
    constants: ConstantsWords
    views_access: ViewsAccessWords
    import_service: ImportServiceWords
    history: HistoryWords
    equipment: EquipmentWords
    experience: ExperienceWords
    views_characters: ViewsCharactersWords
    mechanics: MechanicsWords
    pages: PagesWords
    help_text: HelpTextWords
    create_page: CreatePageWords
    magic: MagicWords
    skill_checks: SkillChecksWords
    sheet: SheetWords
    attack: AttackWords
    attack_dice_log: AttackDiceLogWords
    attack_panel: AttackPanelWords
    attack_breakdown: AttackBreakdownWords
    combat_tiles: CombatTileWords
    injury_table: InjuryTableWords
    models: ModelsWords


def load_refusal_words(path: Path) -> CharactersRefusalWords:
    """The characters app's refusals, read from ``path``.

    Args:
        path: The TOML file, normally ``config/characters-refusals.toml`` or
            whatever ``CHARACTERS_REFUSAL_WORDS_FILE`` names.

    Returns:
        The words, one dataclass per table.

    Raises:
        ImproperlyConfigured: as :func:`common.wording.load_wording` does.
    """
    return load_wording(path, CharactersRefusalWords, "CHARACTERS_REFUSAL_WORDS_FILE")


def refusal_words() -> CharactersRefusalWords:
    """The loaded words (``settings.CHARACTERS_REFUSAL_WORDS``)."""
    return settings.CHARACTERS_REFUSAL_WORDS


def unknown_starting_coin() -> str:
    """What a Rich character's starting coin reads as until a Game Master
    records it (wealth.md; issues #749, #160): the purse's configured phrase,
    its role filled as it loaded (#321). The sheet, the purse, the export,
    the dice log and the Games Master's panel all print this, and none types
    it."""
    return refusal_words().purse.undecided_coin


def starting_coin_summary(coin: int | None) -> str:
    """The starting coin on one line, the figure or :func:`unknown_starting_coin`
    (tarmar-studio #258): a character's background and the Games Master's
    Characters pane both print it.

    Args:
        coin: The starting coin, or None while a Game Master is to decide it.
    """
    words = refusal_words().purse
    if coin is None:
        return words.undecided_starting_coin_summary.format(
            undecided_coin=unknown_starting_coin()
        )
    return words.starting_coin_summary.format(coin=coin)


def visibility_label(is_public: bool) -> str:
    """Who can see a character, as its badge says it (tarmar-studio #246).

    Args:
        is_public: Whether any registered user may read the sheet.
    """
    words = refusal_words().pages
    return words.visibility_public if is_public else words.visibility_private


def game_master_call_note(call: str) -> str:
    """What a check's or a cast's line ends with when a Game Master called it
    past the rules (issues #863, #840), or ``""`` when nothing was.

    Args:
        call: What the Game Master called the line past, as the line's
            ``game_master_call`` holds it.
    """
    if not call:
        return ""
    return f" ({refusal_words().common.a_game_masters_call}: {call})"
