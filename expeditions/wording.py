"""The words the adventure dashboard shows and refuses in (issue #427).

Content, not code (the house rule of 2026-10-17, issue #77): every sentence,
heading and button of the expedition pages lives in
``config/expeditions.toml``, one table per page or panel, which Spencer edits
with no Python. settings.py reads it once at startup into
``settings.EXPEDITIONS_WORDING`` through :func:`load_expeditions_wording`;
:func:`common.wording.load_wording` checks it there, so a missing key or a
stray ``{name}`` stops the server rather than reaching the Game Master.

settings.py imports this module while it is still loading, so nothing here
reads the settings at import time (``django.conf.settings`` is lazy).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from common.wording import load_wording, sentence


@dataclass(frozen=True)
class RefusalWords:
    """Why a request to an expedition is refused."""

    game_master_only: str = sentence()
    ended: str = sentence()
    no_party: str = sentence()
    has_party: str = sentence()
    unknown_party: str = sentence()
    already_member: str = sentence("name")
    not_found: str = sentence()
    cause_required: str = sentence()
    days_out_of_range: str = sentence("maximum")
    not_ended: str = sentence()
    name_required: str = sentence()
    name_too_long: str = sentence("maximum")
    name_one_line: str = sentence()
    notes_too_long: str = sentence("maximum")
    changed_elsewhere: str = sentence()
    unknown_terrain: str = sentence()
    unknown_beast: str = sentence("name")
    beast_name_required: str = sentence()
    unknown_kind: str = sentence()
    no_beast_matches: str = sentence()
    count_out_of_range: str = sentence("maximum")
    figure_name_required: str = sentence()
    figure_name_too_long: str = sentence("maximum")
    figure_name_taken: str = sentence("name")
    pools_nothing_given: str = sentence()
    pool_above_maximum: str = sentence("pool", "maximum", "given")
    pool_too_far: str = sentence("pool", "given")
    person_required: str = sentence()
    unknown_person: str = sentence("name", "archetypes")
    refine_person: str = sentence("name")
    refine_number: str = sentence("stat", "least", "most")
    refine_unknown_tier: str = sentence()
    refine_unknown_class: str = sentence("attack")
    refine_attack_name_required: str = sentence()
    refine_attack_name_too_long: str = sentence("maximum")
    refine_damage_too_long: str = sentence("maximum")
    refine_abilities_too_long: str = sentence("maximum")
    refine_too_many_attacks: str = sentence("maximum")
    refine_not_text: str = sentence()
    tables_monster: str = sentence("name")
    no_person_tables: str = sentence()
    unknown_fighter: str = sentence()
    paired_with_themself: str = sentence()
    unknown_arc: str = sentence()
    range_out_of_range: str = sentence("maximum")
    modifier_out_of_range: str = sentence(
        "lowest", "highest", required=("lowest", "highest")
    )
    not_seated: str = sentence("name")
    acts_while_down: str = sentence("name")
    stated_not_a_number: str = sentence()
    held_faces_do_not_fit: str = sentence()
    pressed_in_another_turn: str = sentence("turn")
    pressed_in_another_turn_before_first: str = sentence()
    turn_moved_on: str = sentence("turn")
    turn_moved_on_before_first: str = sentence()
    turn_not_over: str = sentence("still_open", required=("still_open",))
    end_turn_moved_on: str = sentence()
    nothing_seen: str = sentence()
    page_from_before: str = sentence()
    undo_moved_on: str = sentence("line")
    not_on_own_menu: str = sentence("name")
    own_action_rolls: str = sentence()
    charge_at_the_table: str = sentence()
    in_a_live_fight: str = sentence("name")
    no_attack_to_resolve: str = sentence("attacker", "target")
    not_on_the_menu: str = sentence("attacker", "target")
    undo_nothing: str = sentence()
    undo_dead: str = sentence("name", "revive", required=("revive",))
    undo_revive_card: str = sentence("name")
    undo_revive_sheet: str = sentence()
    undo_revive_either: str = sentence("name")
    already_dead: str = sentence("name")
    not_dead: str = sentence("name")
    undo_changed_since: str = sentence()
    undo_back_in_party: str = sentence("name")
    undo_gone: str = sentence()
    undo_left_party: str = sentence("name")
    undo_not_held: str = sentence()
    undo_name_taken: str = sentence("name")
    undo_nobody_named: str = sentence()
    undo_seat_in_the_way: str = sentence("name")
    undo_turn_not_asked: str = sentence("turn")
    undo_turn_not_asked_before_first: str = sentence()
    initiative_already_rolled: str = sentence("turn")
    initiative_already_rolled_before_first: str = sentence()
    initiative_no_party: str = sentence()
    initiative_no_foe: str = sentence()
    initiative_fighters_moved_on: str = sentence()
    initiative_order_moved_on: str = sentence()
    initiative_set_before_roll: str = sentence("turn")
    initiative_set_before_roll_before_first: str = sentence()
    initiative_not_in_order: str = sentence()
    initiative_set_fallen: str = sentence("name", "state")
    roll_of_a_set_refused: str = sentence("name", "reason", required=("reason",))
    saves_owed_moved_on: str = sentence()
    no_saves_owed: str = sentence()
    initiative_total_out_of_range: str = sentence(
        "lowest", "highest", required=("lowest", "highest")
    )
    workbench_moved_on: str = sentence()
    workbench_option_not_offered: str = sentence()
    workbench_response_not_offered: str = sentence()
    damage_set_not_aimed: str = sentence()
    damage_set_amount: str = sentence()
    damage_set_past_record: str = sentence("target")


@dataclass(frozen=True)
class ListPageWords:
    """The list of expeditions."""

    title: str = sentence()
    new_button: str = sentence()
    none: str = sentence()
    name_column: str = sentence()
    party_column: str = sentence()
    started_column: str = sentence()
    state_column: str = sentence()
    under_way: str = sentence()
    ended: str = sentence()
    no_party: str = sentence()
    pages_label: str = sentence()
    deleted_heading: str = sentence()
    restore_button: str = sentence()
    restore_confirm: str = sentence("name")
    deleted_pages_label: str = sentence()


@dataclass(frozen=True)
class CreatePageWords:
    """The form that starts an expedition."""

    title: str = sentence()
    name_label: str = sentence()
    required_mark: str = sentence()
    name_note: str = sentence()
    party_label: str = sentence()
    new_party_option: str = sentence()
    submit: str = sentence()
    cancel: str = sentence()


@dataclass(frozen=True)
class DashboardWords:
    """The dashboard's own frame: its headings, notices and lifecycle."""

    party_line: str = sentence("party")
    party_heading: str = sentence()
    log_heading: str = sentence()
    ended_notice: str = sentence()
    no_party_notice: str = sentence()
    no_party_ended_notice: str = sentence()
    choose_party_label: str = sentence()
    choose_party_button: str = sentence()
    choose_party_confirm: str = sentence("party", required=("party",))
    party_disbanded_notice: str = sentence("party")
    restore_party_button: str = sentence()
    end_button: str = sentence()
    end_confirm: str = sentence()
    delete_button: str = sentence()
    delete_confirm: str = sentence()
    delete_confirm_people: str = sentence()
    reopen_button: str = sentence()
    reopen_confirm: str = sentence()
    saves_note: str = sentence()
    request_failed: str = sentence()
    off_without_reason: str = sentence()
    dismiss_refusal: str = sentence()


@dataclass(frozen=True)
class TopBarWords:
    """The facts in the bar across the top of the dashboard, the button of
    its menu, and the names of the three parts of the page under it (issue
    #526). What else is pressed in the bar is worded where it always was:
    New expedition with the list page's words, End and Reopen with the
    dashboard's."""

    day: str = sentence("day")
    terrain: str = sentence("terrain")
    no_terrain: str = sentence()
    in_combat: str = sentence("turn")
    in_combat_before_first: str = sentence()
    menu_button: str = sentence()
    field_zone: str = sentence()
    stage_zone: str = sentence()
    side_zone: str = sentence()


@dataclass(frozen=True)
class PartyPanelWords:
    """The party panel: each member's row and the controls under the list."""

    no_members: str = sentence()
    owner: str = sentence("player")
    deleted: str = sentence()
    incomplete: str = sentence("missing")
    dead: str = sentence()
    dead_of: str = sentence("cause")
    fatigue: str = sentence()
    body: str = sentence()
    pool_reading: str = sentence("pool", "current", "maximum")
    in_hand: str = sentence("weapon")
    bare_hands: str = sentence()
    carries_no_weapon: str = sentence()
    in_battle: str = sentence("name", "battle", required=("battle",))
    in_battles: str = sentence("name", "count", "battles", required=("battles",))
    set_pools_summary: str = sentence()
    set_pools_button: str = sentence()
    mark_dead_summary: str = sentence()
    cause_label: str = sentence()
    mark_dead_button: str = sentence()
    revive_button: str = sentence()
    revive_confirm: str = sentence("name")
    remove_button: str = sentence()
    remove_confirm: str = sentence("name", "party")
    add_heading: str = sentence()
    nothing_to_add: str = sentence()
    add_named: str = sentence("name")
    addable_count: str = sentence("count")
    addable_matching: str = sentence("count", "query")
    addable_none: str = sentence("query")
    more_button: str = sentence()
    add_button: str = sentence()
    create_character: str = sentence()


@dataclass(frozen=True)
class EncountersPanelWords:
    """The encounters panel: the roll, and beasts added by hand."""

    heading: str = sentence()
    generate_label: str = sentence()
    roll_button: str = sentence()
    by_hand_summary: str = sentence()
    beast_label: str = sentence()
    count_label: str = sentence()
    add_button: str = sentence()
    random_summary: str = sentence()
    kind_label: str = sentence()
    any_kind: str = sentence()
    difficulty_label: str = sentence()
    any_difficulty: str = sentence()
    random_button: str = sentence()
    person_summary: str = sentence()
    person_label: str = sentence()
    person_button: str = sentence()
    person_checking: str = sentence()
    picks_unreadable: str = sentence()
    ended: str = sentence()


@dataclass(frozen=True)
class MonstersPanelWords:
    """The monsters panel: each standing encounter and each figure's card."""

    heading: str = sentence()
    none: str = sentence("generate", required=("generate",))
    encounter_title: str = sentence("entry", "count")
    encounter_title_dead: str = sentence("title", "dead", required=("title", "dead"))
    met_rolled: str = sentence("terrain", "day")
    met_by_hand: str = sentence("day")
    no_stats: str = sentence()
    no_figures: str = sentence()
    person_gone: str = sentence()
    clear_button: str = sentence()
    clear_confirm: str = sentence("entry")
    clear_confirm_people: str = sentence("entry")
    armour: str = sentence()
    stops: str = sentence()
    movement: str = sentence()
    size: str = sentence()
    attacks_heading: str = sentence()
    attack: str = sentence("name", "damage", "weapon_class")
    attack_no_damage: str = sentence("name", "weapon_class")
    abilities_heading: str = sentence()
    rename_summary: str = sentence()
    name_label: str = sentence()
    rename_button: str = sentence()
    name_unchanged: str = sentence("name")
    remove_button: str = sentence()
    remove_confirm: str = sentence("name")
    remove_person_confirm: str = sentence("name")
    refine_summary: str = sentence()
    refine_button: str = sentence()
    refine_unchanged: str = sentence()
    fatigue_pool_label: str = sentence()
    body_pool_label: str = sentence()
    refine_attack_legend: str = sentence("number")
    refine_new_attack_legend: str = sentence()
    refine_attack_note: str = sentence()
    attack_name_label: str = sentence()
    attack_damage_label: str = sentence()
    attack_class_label: str = sentence()
    abilities_label: str = sentence()
    tables_roll_button: str = sentence("page")
    tables_roll_again_button: str = sentence("page")
    tables_roll_again_confirm: str = sentence("name", "page")
    tables_die: str = sentence("die", "face")


@dataclass(frozen=True)
class CombatPanelWords:
    """The combat panel: who is set against whom, and what each needs."""

    heading: str = sentence()
    turn: str = sentence("turn")
    turn_before_first: str = sentence()
    next_turn_button: str = sentence()
    initiative_heading: str = sentence("turn")
    initiative_heading_before_first: str = sentence()
    initiative_entry: str = sentence("name", "total")
    initiative_joiner: str = sentence()
    initiative_none: str = sentence("turn")
    initiative_none_before_first: str = sentence()
    initiative_note: str = sentence("next_turn", "end_turn", "accept_all")
    initiative_waiting: str = sentence()
    initiative_others: str = sentence("others", "count", required=("others", "count"))
    initiative_others_one: str = sentence(
        "others", "count", required=("others", "count")
    )
    initiative_others_why_not: str = sentence(
        "others", "names", required=("others", "names")
    )
    initiative_others_why_not_one: str = sentence(
        "others", "names", required=("others", "names")
    )
    initiative_cannot_act: str = sentence("reason", required=("reason",))
    set_initiative_summary: str = sentence()
    set_initiative_fighter_label: str = sentence()
    set_initiative_total_label: str = sentence()
    set_initiative_button: str = sentence()
    initiative_total_same: str = sentence("name", "total")
    no_dice_note: str = sentence("roll", "accept")
    party_heading: str = sentence()
    others_heading: str = sentence()
    nobody: str = sentence()
    unconscious: str = sentence()
    dead: str = sentence()
    defending: str = sentence()
    dodging: str = sentence()
    down: str = sentence()
    off_balance: str = sentence()
    reloading: str = sentence("turns")
    last_shot_spent: str = sentence()
    exchanges_heading: str = sentence()
    none: str = sentence()
    pair_title: str = sentence("attacker", "target")
    arc_label: str = sentence()
    arc_front: str = sentence()
    arc_side: str = sentence()
    arc_rear: str = sentence()
    range_label: str = sentence()
    modifier_label: str = sentence()
    unpair_button: str = sentence()
    attack_name: str = sentence("weapon")
    attack_name_how: str = sentence("weapon", "how")
    attack_last_shot: str = sentence()
    attack_hand_to_hand: str = sentence()
    attack_how_joiner: str = sentence()
    attack_details: str = sentence("needs", "damage")
    needs: str = sentence("face")
    needs_natural: str = sentence("face")
    damage: str = sentence("dice")
    damage_less_armour: str = sentence("dice", "stops")
    damage_stopped: str = sentence("dice", "stops")
    response_needs: str = sentence("face")
    defend_name: str = sentence()
    defend_details: str = sentence("bonus")
    defend_hand_to_hand: str = sentence("bonus")
    dodge_name: str = sentence()
    dodge_details: str = sentence("bonus")
    stand_up_name: str = sentence()
    ready_name: str = sentence("weapon")
    change_name: str = sentence("weapon")
    pick_up_name: str = sentence("weapon")
    sheathe_name: str = sentence("weapon")
    takes_the_action: str = sentence()
    draw_dagger_name: str = sentence()
    draw_dagger_details: str = sentence()
    attack_said: str = sentence("name", "details")
    no_blow: str = sentence("attacker", "target")
    no_shot: str = sentence("attacker", "target")
    is_dead: str = sentence("name")
    is_down: str = sentence("name")
    target_is_down: str = sentence("name")
    arc_not_placed: str = sentence()
    left_off_note: str = sentence("attacker", "names")
    left_off_joiner: str = sentence()
    distance_note: str = sentence("attacker", "target")
    option_cost: str = sentence("cost")
    end_combat_button: str = sentence()
    end_combat_confirm: str = sentence()
    no_combat_to_end: str = sentence()
    closed_left: str = sentence()
    charge_note: str = sentence()
    attack_where: str = sentence("where")
    arc_option: str = sentence("arc", "bonus")
    arc_moot: str = sentence("name", "bonus")
    from_front: str = sentence()
    from_side: str = sentence()
    from_rear: str = sentence()
    from_down: str = sentence()
    breakdown: str = sentence("bonus", "position", "where", "modifier", "rest")
    log_not_defending: str = sentence()
    log_not_dodging: str = sentence()
    log_down: str = sentence()
    ended: str = sentence()


@dataclass(frozen=True)
class DaysPanelWords:
    """The days panel: the count and the controls that change it."""

    heading: str = sentence()
    more_button: str = sentence()
    set_summary: str = sentence()
    set_label: str = sentence()
    set_button: str = sentence()
    already: str = sentence("days")
    changed_since: str = sentence("days")
    terrain_changed_since: str = sentence()
    terrain_label: str = sentence()
    terrain_held: str = sentence()
    terrain_already: str = sentence("terrain")
    more_at_most: str = sentence("maximum")
    set_same: str = sentence("days")
    set_invalid: str = sentence("maximum")


@dataclass(frozen=True)
class FreeOptionWords:
    """What a fighter may do without taking an action
    (:mod:`expeditions.free_options`)."""

    stop_defending_name: str = sentence()
    stop_defending_details: str = sentence()
    stop_dodging_name: str = sentence()
    stop_dodging_details: str = sentence()
    calls_legend: str = sentence()
    goes_down_name: str = sentence()
    goes_down_details: str = sentence()
    ready_name: str = sentence()
    ready_loads: str = sentence()
    ready_last_shot: str = sentence()


@dataclass(frozen=True)
class ActionPanelWords:
    """An action's dice, thrown before it is accepted
    (:mod:`expeditions.action_due`)."""

    moved_on: str = sentence()
    no_rolls_moved_on: str = sentence()
    result_moved_on: str = sentence()
    number_changed: str = sentence()
    still_to_roll: str = sentence()
    die_replaced: str = sentence("was", "dice")
    heading: str = sentence()
    attack_title: str = sentence()
    confirm_title: str = sentence()
    damage_title: str = sentence()
    second_damage_title: str = sentence()
    third_damage_title: str = sentence()
    other_title: str = sentence("purpose")
    second_shot_title: str = sentence("title", required=("title",))
    attack_needs: str = sentence("face", "highest")
    attack_needs_highest: str = sentence("face", "highest")
    confirm_needs: str = sentence("face", "highest")
    confirm_needs_highest: str = sentence("face", "highest")
    dice_then_added: str = sentence("dice", "modifier")
    dice_then_taken_off: str = sentence("dice", "modifier")
    throws: str = sentence("dice")
    damage_less_armour: str = sentence("dice", "stops")
    more_damage: str = sentence("dice")
    no_damage: str = sentence()
    other_needs: str = sentence("dice", "target")
    other_needs_or_less: str = sentence("dice", "target")
    severe: str = sentence()
    not_severe: str = sentence()
    points_legend: str = sentence()
    fatigue_label: str = sentence()
    body_label: str = sentence()
    by_dice: str = sentence("fatigue", "body")
    roll_button: str = sentence()
    reroll_button: str = sentence()
    roll_owed_button: str = sentence()
    accept_button: str = sentence()
    cannot_show: str = sentence("dice", "minimum", "maximum")
    points_wrong: str = sentence()
    not_saved: str = sentence()
    correct_first: str = sentence()
    row_said: str = sentence("title", "total", "verdict")
    row_said_plain: str = sentence("title", "total")
    loss_said: str = sentence("fatigue", "body")


@dataclass(frozen=True)
class DiceWords:
    """What the dice with a name of their own are called
    (:func:`expeditions.dice.dice_in_words`)."""

    percentile: str = sentence()


@dataclass(frozen=True)
class RollWords:
    """A roll the dashboard asks for, shown before it is accepted
    (:mod:`expeditions.due`, #561)."""

    moved_on: str = sentence()
    miss: str = sentence()
    hit: str = sentence()
    critical: str = sentence()
    fumble: str = sentence()
    comes_to: str = sentence("total", "purpose")
    label: str = sentence("dice", "purpose", "minimum", "maximum")
    row_label: str = sentence("name", "roll", required=("name", "roll"))
    adds: str = sentence("modifier")
    note: str = sentence("note")
    needs: str = sentence("lowest")
    needs_or_less: str = sentence("highest")
    save_past_making: str = sentence()
    save_penalty: str = sentence("constitution", "penalty")
    save_purpose: str = sentence()
    save_made: str = sentence("name")
    save_failed: str = sentence("name")
    saves_waiting: str = sentence()
    saves_waiting_link: str = sentence("names")
    save_waiting_link: str = sentence("name")
    saves_label: str = sentence()
    saves_newly_due: str = sentence("names")
    said_with_saves: str = sentence("said", "saves")
    cannot_show: str = sentence("dice", "minimum", "maximum")
    roll_button: str = sentence()
    accept_button: str = sentence()
    accept_all_button: str = sentence()
    set_why_not: str = sentence()
    thrown_again: str = sentence("total")


@dataclass(frozen=True)
class DayEncountersWords:
    """The day checks: whether a day added in the wilderness meets anything.

    The odds are the loaded canon's (:mod:`expeditions.encounter_checks`);
    these are only the words that say them.
    """

    step_unknown: str = sentence()
    checked: str = sentence("terrain", "by_day", "in_the_evening", "follow_up")
    odds: str = sentence("dice", "faces")
    faces_run: str = sentence("first", "last")
    faces_or_word: str = sentence()
    odds_never: str = sentence("dice")
    no_table: str = sentence()
    no_table_here: str = sentence("terrain")
    no_terrain: str = sentence()
    check_by_day: str = sentence()
    check_in_the_evening: str = sentence()
    check_follow_up: str = sentence()
    log_encounter: str = sentence(
        "day", "check", "dice", "roll", "needed", required=("needed",)
    )
    log_none: str = sentence(
        "day", "check", "dice", "roll", "needed", required=("needed",)
    )
    encounter_outcome: str = sentence()
    none_outcome: str = sentence()
    needed: str = sentence("encounter", "none", required=("encounter", "none"))
    needed_always: str = sentence()
    needed_never: str = sentence()
    too_many: str = sentence("maximum")
    undone_with: str = sentence("line")


@dataclass(frozen=True)
class NotesPanelWords:
    """The notes panel: the Game Master's own free text."""

    heading: str = sentence()
    none: str = sentence()


@dataclass(frozen=True)
class LogWords:
    """The log: one sentence for each kind of event, by the kind's name."""

    none: str = sentence()
    shown: str = sentence("shown", "total")
    by: str = sentence("who")
    headings_joiner: str = sentence()
    started: str = sentence()
    ended: str = sentence()
    party_chosen: str = sentence("party")
    member_added: str = sentence("name")
    member_removed: str = sentence("name")
    pools: str = sentence("name", "note")
    survival_save: str = sentence("name", "note")
    death: str = sentence("name", "note")
    revive: str = sentence("name", "note")
    days: str = sentence("before", "after")
    terrain_set: str = sentence("terrain")
    renamed: str = sentence("before", "after")
    reopened: str = sentence()
    encounter_rolled: str = sentence("terrain", "entry", "count")
    numbers_varied: str = sentence("line", required=("line",))
    table_roll: str = sentence("table", "dice", "roll", "entry")
    count_roll: str = sentence("dice", "faces", "total")
    beasts_added: str = sentence("name", "count")
    random_pick: str = sentence("kind", "difficulty")
    group_strength: str = sentence("dice", "roll", "strength", "leader")
    group_member: str = sentence("dice", "roll", "role")
    encounter_cleared: str = sentence("entry")
    figure_renamed: str = sentence("before", "after")
    figure_pools: str = sentence(
        "name", "fatigue", "fatigue_maximum", "body", "body_maximum"
    )
    stat_change: str = sentence("stat", "before", "after")
    figure_removed: str = sentence("name")
    people_added: str = sentence("name", "count")
    person_stood: str = sentence("name", "person", "archetype")
    figure_refined: str = sentence("name")
    refined_attacks: str = sentence()
    refined_abilities: str = sentence()
    person_tables_rolled: str = sentence("name", "page")
    table_also: str = sentence("column", "entry")
    stance: str = sentence("name", "stance")
    readied: str = sentence("name")
    turn: str = sentence("turn")
    fight_closed: str = sentence("name", "reason")
    left_table: str = sentence("name", "reason")
    undone: str = sentence("line")
    undo_pools_now: str = sentence("name", "fatigue", "body")
    undo_action_new_dice: str = sentence()
    undo_initiative_new_dice: str = sentence()
    undo_left_table: str = sentence("name")
    undo_place_given_up: str = sentence()
    undo_attacks_not_put_back: str = sentence()
    undo_pairing_left: str = sentence("attacker", "target")
    undo_button: str = sentence()
    undo_would: str = sentence("line")
    undo_cannot: str = sentence("line", "reason", required=("reason",))
    undo_next_mark: str = sentence()
    undo_stopped_mark: str = sentence()
    undo_show: str = sentence()
    undo_older: str = sentence()
    undo_attacks_let_go: str = sentence()
    undo_choices_let_go: str = sentence()
    undo_turn_confirm: str = sentence("turn", "into")
    undo_turn_confirm_before_first: str = sentence()
    undo_stood_confirm: str = sentence("line", "count")
    undo_stood_confirm_people: str = sentence("line", "count")
    undone_mark: str = sentence()
    combat_ended: str = sentence("turn")
    combat_ended_before_first: str = sentence()
    initiative_rolled: str = sentence("turn", "order", "joined")
    initiative_rolled_before_first: str = sentence("order", "joined")
    initiative_joined: str = sentence("names", required=("names",))
    initiative_set: str = sentence("name", "turn", "total", "before", "order")
    initiative_set_before_first: str = sentence("name", "total", "before", "order")
    action: str = sentence("attacker", "option", "where", "against", "stated")
    action_stated: str = sentence()
    stated_faces: str = sentence("total", "again")
    rolled_faces: str = sentence("faces", "again")
    rolled_again_once: str = sentence()
    rolled_again: str = sentence("times")
    save_made: str = sentence()
    save_failed: str = sentence()
    save_made_outcome: str = sentence()
    save_failed_outcome: str = sentence()
    save_taken_back: str = sentence()
    fight_open_again: str = sentence("expedition")
    marked_dead: str = sentence("cause")
    marked_dead_outcome: str = sentence()
    monster_revived: str = sentence()
    roll_marked: str = sentence("line", "roll")
    action_against: str = sentence("target")
    action_summary: str = sentence("summary", "stated")
    action_summary_joiner: str = sentence()
    dice_set_aside: str = sentence("attacker", "target", "totals")
    dice_set_aside_joiner: str = sentence()
    damage_set_line: str = sentence("name", "fatigue", "body")
    damage_by_dice: str = sentence("fatigue", "body")


@dataclass(frozen=True)
class CreateCharacterWords:
    """The party panel's "Create a character": one press makes a character
    at random and puts it in the party (``expeditions.new_character``).
    The button's own words are the party panel's ``create_character``."""

    character_created: str = sentence("name", "archetype")
    undo_confirm: str = sentence("line", "name")
    undo_kept: str = sentence("name")


@dataclass(frozen=True)
class ReturnLinkWords:
    """The way back to a dashboard from a page it sent the Game Master to
    (``expeditions.return_links``)."""

    back: str = sentence()
    note: str = sentence()


@dataclass(frozen=True)
class WorkbenchWords:
    """The combat workbench: one action chosen, then rolled and resolved."""

    heading: str = sentence()
    actor_label: str = sentence()
    target_label: str = sentence()
    choose_one: str = sentence()
    choice_not_made: str = sentence()
    nobody: str = sentence()
    actor_entry: str = sentence("name", "initiative", required=("name",))
    initiative: str = sentence("total", required=("total",))
    initiative_not_rolled: str = sentence()
    next_actor_button: str = sentence()
    select_pairing_button: str = sentence()
    pairing_chosen: str = sentence()
    next_actor_none: str = sentence()
    actor_has_acted: str = sentence("name", "next_actor", required=("name",))
    actor_has_acted_last: str = sentence("name", "next_turn", required=("name",))
    actor_has_acted_owed: str = sentence("name", "owed", required=("name", "owed"))
    initiative_still_owed: str = sentence()
    acted_free_left: str = sentence()
    acted_nothing_left: str = sentence("name")
    turn_over: str = sentence("next_turn")
    turn_over_heading: str = sentence("turn")
    turn_over_heading_before_first: str = sentence()
    turn_over_note: str = sentence()
    turn_over_change: str = sentence()
    turn_over_idle: str = sentence()
    end_turn_button: str = sentence()
    not_acted: str = sentence("names", required=("names",))
    not_acted_one: str = sentence("names", required=("names",))
    owes_initiative: str = sentence("names", required=("names",))
    owes_initiative_one: str = sentence("names", required=("names",))
    end_turn_confirm: str = sentence("still_open", required=("still_open",))
    end_turn_confirm_owing: str = sentence("still_open", required=("still_open",))
    acting_now: str = sentence()
    held_by_a_battle: str = sentence()
    not_playable: str = sentence()
    deed_attacked: str = sentence("target", required=("target",))
    deed_attacked_departed: str = sentence()
    deed_defended: str = sentence()
    deed_dodged: str = sentence()
    deed_own: str = sentence("option", required=("option",))
    waits_for_initiative: str = sentence("next_actor")
    waits_too: str = sentence()
    nobody_to_act: str = sentence()
    choose_actor_first: str = sentence()
    choose_target_first: str = sentence()
    actor_unchosen: str = sentence("reason", required=("reason",))
    target_unchosen: str = sentence("reason", required=("reason",))
    target_unchosen_last: str = sentence(
        "reason", "instead", required=("reason", "instead")
    )
    nobody_to_attack: str = sentence("end_turn")
    choose_option_first: str = sentence()
    actor_box_heading: str = sentence()
    target_box_heading: str = sentence()
    stats: str = sentence("strength", "dexterity", "intelligence", "stops")
    options_legend: str = sentence()
    options_none: str = sentence()
    options_none_alone: str = sentence()
    played_at_the_table: str = sentence()
    responses_legend: str = sentence()
    response_none: str = sentence()
    response_defending: str = sentence()
    response_dodging: str = sentence()
    responses_nobody: str = sentence()
    response_not_offered: str = sentence("name", "response")
    response_changes_nothing: str = sentence("name", "response")
    target_has_acted: str = sentence("name", required=("name",))
    response_spends_action: str = sentence(
        "name", "responses", required=("name", "responses")
    )
    choose_response_first: str = sentence(
        "target", "responses", required=("target", "responses")
    )
    last_blow_heading: str = sentence("actor", "target")
    last_own_heading: str = sentence("actor")
    outcome_would_take: str = sentence("name", "fatigue", "body")
    outcome_took: str = sentence("name", "fatigue", "body")
    outcome_unhurt: str = sentence()
    bleeding_to_settle: str = sentence()


@dataclass(frozen=True)
class EditPanelWords:
    """The edit panel: a character's sheet, framed on the dashboard (#427)."""

    open_editor: str = sentence("name", required=("name",))
    name_cue: str = sentence()
    heading: str = sentence("name", required=("name",))
    frame_title: str = sentence("name", required=("name",))
    close: str = sentence()
    waiting: str = sentence()
    not_kept: str = sentence()
    no_answer: str = sentence()


@dataclass(frozen=True)
class ExpeditionsWording:
    """The whole file: one table per page or panel."""

    refusals: RefusalWords
    list_page: ListPageWords
    create_page: CreatePageWords
    dashboard: DashboardWords
    top_bar: TopBarWords
    party_panel: PartyPanelWords
    encounters_panel: EncountersPanelWords
    monsters_panel: MonstersPanelWords
    combat_panel: CombatPanelWords
    free_options: FreeOptionWords
    action_panel: ActionPanelWords
    days_panel: DaysPanelWords
    dice: DiceWords
    roll: RollWords
    day_encounters: DayEncountersWords
    notes_panel: NotesPanelWords
    log: LogWords
    return_link: ReturnLinkWords
    create_character: CreateCharacterWords
    edit_panel: EditPanelWords
    workbench: WorkbenchWords


def load_expeditions_wording(path: Path) -> ExpeditionsWording:
    """The expedition pages' words, read from ``path``.

    Args:
        path: The TOML file, normally ``config/expeditions.toml`` or whatever
            ``EXPEDITIONS_WORDING_FILE`` names.

    Returns:
        The words, one dataclass per table.

    Raises:
        ImproperlyConfigured: as :func:`common.wording.load_wording` does.
    """
    return load_wording(path, ExpeditionsWording, "EXPEDITIONS_WORDING_FILE")


def words() -> ExpeditionsWording:
    """The loaded words (``settings.EXPEDITIONS_WORDING``)."""
    return settings.EXPEDITIONS_WORDING


#: What ends the key of a sentence that names no turn, said in place of the one it
#: is named after while a fight's first turn has not begun (turn 0 on the record).
BEFORE_FIRST = "_before_first"


def of_turn(table: object, key: str, turn: int, /, **fields: object) -> str:
    """A sentence about a turn, filled; before the first, the one that names none.

    Args:
        table: The words it is one of, e.g. ``words().log``.
        key: Its key there.
        turn: The turn it is about; 0 before a fight's first.
        **fields: What else fills it.
    """
    said = getattr(table, key if turn else key + BEFORE_FIRST)
    return said.format(**{"turn": turn, **fields})


#: How many characters the Add a character search shows at once when
#: ``EXPEDITION_ADD_SEARCH_RESULTS`` names no other number.
DEFAULT_ADD_SEARCH_RESULTS = 8


def positive_search_size(raw: str | None) -> int:
    """``EXPEDITION_ADD_SEARCH_RESULTS`` as the search's page size.

    Checked as the settings load, so a size no search could use stops the
    server there, not at the first search.

    Args:
        raw: The variable as set; ``None`` or empty means the default.

    Returns:
        The size, a whole number above 0.

    Raises:
        ImproperlyConfigured: Anything else.
    """
    if raw is None or not raw.strip():
        return DEFAULT_ADD_SEARCH_RESULTS
    try:
        size = int(raw)
    except ValueError:
        size = 0
    if size < 1:
        raise ImproperlyConfigured(
            f"EXPEDITION_ADD_SEARCH_RESULTS must be a whole number above 0, not {raw!r}"
        )
    return size
