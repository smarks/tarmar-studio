"""The words a Game Master's rulings on a battle are shown in (issues #867, #37;
tarmar-studio #208).

Content, not code (the house rule of 2026-10-17, issue #77): the panels'
headings and buttons, the battle-log lines, the refusals and the turn menu's
lines (#90), the battle log's other lines, the roster's notes and who
decides for a figure (#136), and True Magic's lines on the menu, the cast
stage, the roster card and the battle log (tarmar-studio #208) live in
``config/battle-rulings.toml``, which Spencer edits with no
Python, read once at startup into ``settings.BATTLE_RULINGS_WORDING`` by
:func:`load_rulings_wording`. A missing or unknown key, a value that is not
text, and a ``{name}`` a sentence may not use all stop the server then, not in
front of a player.

Each table of the file is one dataclass below and each key one field, so code
and templates read a sentence as an attribute (``words().magic_bounds.heading``)
and no key is spelled twice. A field's metadata names the ``{placeholders}`` its
sentence may use; a sentence may leave any of them out, except the names a field requires.

settings.py imports this module while it is still loading, so nothing here
reads the settings at import time (``django.conf.settings`` is lazy).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from django.conf import settings
from django.utils.html import conditional_escape
from django.utils.safestring import SafeString, mark_safe

from common.prose_list import listed_in_words
from common.wording import load_wording, phrase_lists, sentence, sentences


@dataclass(frozen=True)
class CommonWords:
    """Words the rulings share."""

    game_master: str = sentence("name")
    and_word: str = sentence()
    or_word: str = sentence()
    unknown_figure: str = sentence()
    spell_kept_by: str = sentence("spell", "caster", required=("spell", "caster"))
    undo_named: str = sentence("button", "line", required=("button", "line"))


@dataclass(frozen=True)
class TurnMenuWords:
    """The turn menu's words both profiles' lines use (#90)."""

    the_weapon: str = sentence("weapon")
    bare_hands: str = sentence()
    #: Over an engaged figure's menu (tarmar-studio #360): who engages it.
    engaged: str = sentence("names", required=("names",))
    #: The same, for an engaged figure with no clear hex to step back into,
    #: and for one that is down, whose menu is getting up.
    engaged_no_free_hex: str = sentence("names", required=("names",))
    engaged_down: str = sentence("names", required=("names",))
    with_odds: str = sentence("line", "odds", required=("line", "odds"))
    no_nearer: str = sentence("move", "aimed")
    ends_from: str = sentence("move", "distance", "aimed")
    standing: str = sentence("reason", required=("reason",))
    stand: str = sentence("reason", required=("reason",))
    reach: str = sentence("move", "hexes", required=("move",))
    no_attack_charge: str = sentence("aimed", "reason", required=("reason",))
    attack: str = sentence("aimed", "weapon")
    shoot: str = sentence("aimed", "weapon")
    last_shot: str = sentence("aimed", "weapon")
    cast: str = sentence("spell")
    cast_at: str = sentence("spell", "aimed")
    ready: str = sentence("weapon")
    ready_another: str = sentence()
    change_to: str = sentence("weapon")
    change_weapons: str = sentence()
    dropped: str = sentence("weapon")
    pick_up: str = sentence("weapon")
    stand_up: str = sentence()
    under_one: str = sentence()
    about: str = sentence("damage")
    armour_stops: str = sentence()
    shield_stops: str = sentence()
    protection_stops: str = sentence()
    parrying_weapon_stops: str = sentence("weapon", required=("weapon",))


@dataclass(frozen=True)
class TarmarMenuWords:
    """A Tarmar figure's turn menu's own words (#788, #56, #57, #90)."""

    odds: str = sentence("faces", "sides", "dice", "average")
    odds_armoured: str = sentence(
        "faces", "sides", "dice", "stops", "sources", "average", required=("sources",)
    )
    odds_natural_only: str = sentence("faces", "sides", "dice", "average")
    odds_armoured_natural_only: str = sentence(
        "faces", "sides", "dice", "stops", "sources", "average", required=("sources",)
    )
    clear_gait: str = sentence("gait")
    nearest_enemy: str = sentence()
    weapon_on_the_ground: str = sentence()
    nothing_to_run_to: str = sentence()
    run: str = sentence("hexes", "aimed")
    sprint: str = sentence("hexes", "aimed")
    fatigue: str = sentence("fatigue")
    fatigue_if_moving: str = sentence("fatigue")
    charge: str = sentence("aimed", "gait", "hexes", "weapon")
    charge_close: str = sentence("aimed", "gait", "hexes", "weapon", "bonus")
    dodge_guards: str = sentence()
    defend_guards: str = sentence()
    dodge: str = sentence("guards", required=("guards",))
    dodge_standing: str = sentence("line", "standing", required=("line", "standing"))
    dodge_toward: str = sentence("line", "aimed", required=("line",))
    defend: str = sentence("bonus", "guards", required=("bonus", "guards"))
    defend_parts: str = sentence("line", "parts", required=("line", "parts"))
    defend_no_parry_inside: str = sentence("line", "weapon", required=("line",))
    drop: str = sentence("gait", "hexes")
    leaves_hand: str = sentence("weapon")
    press_again: str = sentence("spell")
    press_again_at: str = sentence("spell", "aimed")
    cast_on: str = sentence("spell", "recipient", required=("recipient",))
    press_again_on: str = sentence("spell", "recipient", required=("recipient",))
    yourself: str = sentence()
    cast_hex: str = sentence("spell", "at", required=("at",))
    press_again_hex: str = sentence("spell", "at", required=("at",))
    pushing: str = sentence("line", "pushed", required=("line",))
    push_cost: str = sentence("total", "level", "pushed", "paid", required=("paid",))
    cast_cost: str = sentence("mana", "paid", required=("paid",))
    paid_on_success: str = sentence()
    paid_on_success_or_total: str = sentence("totals")
    borrowing: str = sentence("line", "owed", required=("line",))
    borrowing_cost: str = sentence("cost", "owed", required=("cost",))
    pressing_cost: str = sentence("cost", required=("cost",))
    anchor: str = sentence()
    self_anchor: str = sentence("spell", "dice", "attribute")
    helper_anchor: str = sentence("name", "spell", "dice", "attribute")
    helper_anchor_cost: str = sentence("mana")
    helper_caught: str = sentence("cost", "spell", required=("cost",))
    counter: str = sentence("name", "mana")
    counter_cost: str = sentence("mana", "name")
    an_enemy_caster: str = sentence()
    step_away: str = sentence()
    step_away_stuck: str = sentence("line", "stuck", required=("line", "stuck"))
    no_step_away: str = sentence("threat")
    grapple: str = sentence("aimed")
    close_strike: str = sentence("aimed", "weapon", "bonus")
    dropped_too_long: str = sentence("dropped", required=("dropped",))
    lost_if_closed: str = sentence("weapon")
    draw_dagger: str = sentence()
    step_inside: str = sentence(
        "aimed", "weapon", "theirs", "yours", required=("theirs", "yours")
    )
    theirs_too_long: str = sentence()
    theirs_swings: str = sentence("penalty", required=("penalty",))
    yours_strikes: str = sentence("bonus", required=("bonus",))
    yours_swings: str = sentence("weapon", "penalty", required=("penalty",))
    free_attack: str = sentence("aimed")
    no_free_attack: str = sentence("aimed", "reason", required=("reason",))
    free_attack_met: str = sentence(
        "cost", "aimed", "hexes", required=("cost", "hexes")
    )
    sheathe: str = sentence("weapon")
    range_zero: str = sentence("line", "penalty", required=("line", "penalty"))
    cost_and_dropped: str = sentence("cost", "dropped", required=("cost", "dropped"))
    break_away: str = sentence()
    break_away_stuck: str = sentence("line", "stuck", required=("line", "stuck"))
    break_away_steps: str = sentence("line", required=("line",))
    struggle_free: str = sentence("aimed")
    hold_still: str = sentence("aimed")
    squeeze: str = sentence("aimed")
    maintain: str = sentence("aimed")
    release: str = sentence("aimed")
    pick_up_any: str = sentence()
    yielded: str = sentence("line", required=("line",))
    yielded_blocked: str = sentence("line", required=("line",))
    cost_past_ruling: str = sentence("cost", "past", required=("cost", "past"))


@dataclass(frozen=True)
class ClassicMenuWords:
    """A classic Melee figure's turn menu's own words (#890, #56, #57, #90, #146)."""

    move_word: str = sentence()
    no_foe_in_reach: str = sentence("reason", "weapon", required=("reason",))
    charge: str = sentence("aimed", "hexes", "weapon")
    charge_another: str = sentence("aimed", "hexes", "struck", "weapon")
    charge_grapple: str = sentence("aimed", "hexes", "grapple")
    charge_grapple_another: str = sentence("aimed", "hexes", "struck", "grapple")
    grapple_words: str = sentence()
    shift_attack: str = sentence("aimed", "weapon")
    odds: str = sentence("needed", "dice", "chance")
    odds_damage: str = sentence("odds", "damage", "average", required=("odds",))
    odds_damage_armoured: str = sentence(
        "odds", "damage", "stops", "sources", "average", required=("odds", "sources")
    )
    odds_damage_armoured_special_only: str = sentence(
        "odds", "damage", "stops", "sources", "average", required=("odds", "sources")
    )
    charge_dice: str = sentence("damage", "extra", required=("damage",))
    charge_dice_armoured: str = sentence("damage", "extra", required=("damage",))
    move: str = sentence("hexes")
    move_toward: str = sentence("hexes", "aimed")
    half_move: str = sentence("hexes")
    half_move_toward: str = sentence("hexes", "aimed")
    dodge: str = sentence("how", "dice", "plain_dice", required=("how",))
    dodge_moving: str = sentence("hexes")
    dodge_moving_toward: str = sentence("hexes", "aimed")
    shift_defend: str = sentence("dice", "plain_dice")
    sling_weapon: str = sentence("weapon")
    slung: str = sentence("weapon")
    pick_up_any: str = sentence()
    crawl: str = sentence("hexes")
    disengage: str = sentence()
    hth_attack: str = sentence("aimed", "grapple")
    shift_grapple: str = sentence("struck", "grapple")
    then_grapple: str = sentence("line", "struck", "grapple", required=("line",))
    no_attack: str = sentence("line", "reason", required=("line", "reason"))
    no_foe_struck: str = sentence("weapon")
    no_grapple: str = sentence()
    cast_cost: str = sentence("strength")
    go_prone: str = sentence()
    kneel: str = sentence()
    do_nothing: str = sentence()
    pass_turn: str = sentence()


@dataclass(frozen=True)
class TurnPanelWords:
    """The turn panel's own words, around the server's lines (#94): the
    prompt, each option's cost and the AI's pick, the push, borrow and counter
    controls, the cast stage, a True mage's True casts and craft control
    (tarmar-studio #208), the hex picker and the buttons."""

    waiting: str = sentence("name", required=("name",))
    waiting_played: str = sentence("name", "player", required=("name",))
    ai_choose: str = sentence()
    ai_choose_busy: str = sentence()
    your_move: str = sentence("name", "turn", required=("name",))
    options_group: str = sentence()
    ai_pick: str = sentence()
    option_aimed: str = sentence("option", "aimed", required=("option", "aimed"))
    advice: str = sentence("score", "rationale", required=("rationale",))
    advice_own_move: str = sentence("score")
    show_scoring: str = sentence()
    hide_scoring: str = sentence()
    costs: str = sentence("cost", required=("cost",))
    costs_nothing: str = sentence()
    cast_option: str = sentence()
    casts_ready_one: str = sentence()
    casts_ready: str = sentence("count")
    ready_borrowing: str = sentence("ready", "count", required=("ready",))
    cast_advice: str = sentence("pool", "ready", required=("pool", "ready"))
    spells_group: str = sentence()
    pool: str = sentence("pool_label", "pool", "max_pool")
    pool_owing: str = sentence("pool_label", "pool", "max_pool", "owed")
    stage_pool: str = sentence("pool", required=("pool",))
    not_castable: str = sentence()
    stand_down: str = sentence()
    cast_target_label: str = sentence()
    cast_target_group: str = sentence("spell")
    cast_hex: str = sentence()
    cast_hex_only: str = sentence()
    pick_target: str = sentence()
    pick_aim: str = sentence()
    aimed_figure: str = sentence("name", required=("name",))
    aimed_figure_burst: str = sentence("name", "strikes", required=("name", "strikes"))
    aimed_hex: str = sentence("at", "strikes", required=("at", "strikes"))
    cast_lost: str = sentence("spell", required=("spell",))
    target_lost: str = sentence("spell", "name", required=("spell", "name"))
    hex_lost: str = sentence("spell", required=("spell",))
    mana_lost: str = sentence("spell", required=("spell",))
    aim_board: str = sentence("spell")
    aim_hex: str = sentence("at", "strikes", required=("at",))
    aim_figure: str = sentence("name", "hex", "strikes", required=("name",))
    aim_step: str = sentence("direction", required=("direction",))
    aim_step_closed: str = sentence()
    needs_action: str = sentence()
    needs_spell: str = sentence()
    needs_target: str = sentence()
    needs_mana: str = sentence("owed", required=("owed",))
    needs_push: str = sentence()
    push_label: str = sentence()
    push_label_channel: str = sentence("channel")
    push_none: str = sentence()
    push_amount: str = sentence("mana")
    push_group: str = sentence("spell")
    borrow_label: str = sentence()
    borrow_amount: str = sentence("borrowed")
    borrow_pushed: str = sentence("pushed", "borrowed")
    borrow_group: str = sentence("spell")
    the_caster: str = sentence()
    counter_label: str = sentence("caster")
    counter_amount: str = sentence("mana")
    counter_group: str = sentence("caster")
    presses_again: str = sentence()
    true_cast_tag: str = sentence()
    ready_crafting: str = sentence("ready", required=("ready",))
    ready_crafting_only: str = sentence()
    craft_group: str = sentence()
    craft_label: str = sentence("skill", "tier_cap")
    craft_label_uncapped: str = sentence("skill")
    craft_tier: str = sentence("tier", required=("tier",))
    craft_granted: str = sentence()
    craft_target_label: str = sentence()
    craft_target_group: str = sentence()
    craft_no_figure: str = sentence()
    craft_withheld: str = sentence("line", required=("line",))
    moving_to: str = sentence("bearing")
    move_board: str = sentence()
    move_hex: str = sentence("bearing")
    pick_hex: str = sentence("count")
    leave_hex: str = sentence()
    board_press: str = sentence()
    board_aims: str = sentence("spell")
    board_shifts: str = sentence()
    shift_closes: str = sentence()
    shift_gone: str = sentence()
    shift_target_lost: str = sentence("name", "spell", required=("name", "spell"))
    shift_hex_lost: str = sentence("spell", required=("spell",))
    confirm: str = sentence()
    confirm_busy: str = sentence()
    to_menu: str = sentence("name", required=("name",))
    to_cast: str = sentence("spell", required=("spell",))
    to_cast_own_side: str = sentence()
    to_ai_choice: str = sentence("name", required=("name",))
    to_result: str = sentence()
    #: The roster card's hand-off of a saved character (#853,
    #: tarmar-studio #334): its two buttons, and what a failed press was doing.
    take_for_owner: str = sentence()
    give_back: str = sentence()
    taking_over: str = sentence()
    giving_back: str = sentence()
    take_up: str = sentence()
    taking_up: str = sentence()
    hand_over: str = sentence()
    handing_over: str = sentence()
    #: The Advance button and Restart's confirm while their request is out
    #: (tarmar-studio #405), and what a failed press was doing.
    advancing: str = sentence()
    restarting: str = sentence()
    #: What a turn's choice being sent is called in its failure, and the
    #: failure's notice (the #405 review): ``{action}`` one of the doings
    #: above, ``{detail}`` the HTTP status and the server's error.
    sending_action: str = sentence()
    action_failed: str = sentence("action", "detail", required=("action", "detail"))
    free_for_all: str = sentence()


@dataclass(frozen=True)
class PushWords:
    """What a player is asked when their figure may push an enemy back
    (#385, :mod:`battle.push_menu`)."""

    follow_name: str = sentence()
    stand_name: str = sentence()
    blocked_name: str = sentence()
    let_be_name: str = sentence()
    follow: str = sentence("aimed", "bearing", required=("aimed", "bearing"))
    stand: str = sentence("aimed", "bearing", required=("aimed", "bearing"))
    blocked: str = sentence("aimed", required=("aimed",))
    let_be: str = sentence("aimed", required=("aimed",))
    ends_close: str = sentence("line", "aimed", required=("line",))
    ai_rule: str = sentence()


@dataclass(frozen=True)
class PushPanelWords:
    """The turn panel's words that a push's menu has its own of (#385): each
    key is one of :class:`TurnPanelWords`, and takes its place."""

    your_move: str = sentence("name", "turn", required=("name",))
    options_group: str = sentence()
    moving_to: str = sentence("bearing")
    move_board: str = sentence()
    move_hex: str = sentence("bearing")
    pick_hex: str = sentence("count")
    leave_hex: str = sentence()
    to_menu: str = sentence("name", required=("name",))


@dataclass(frozen=True)
class HthAgreementWords:
    """The HTH-by-agreement ruling's words (#867)."""

    heading: str = sentence()
    game_master_only: str = sentence()
    none_marked: str = sentence()
    whole_battle_line: str = sentence()
    pairs_line: str = sentence("pairs")
    pair_names: str = sentence("first", "second")
    log_battle_marked: str = sentence("by")
    log_battle_lifted: str = sentence("by")
    log_pair_marked: str = sentence("by", "pair")
    log_pair_lifted: str = sentence("by", "pair")
    mark_whole_battle: str = sentence()
    lift_whole_battle: str = sentence()
    lift_pair: str = sentence()
    mark_pair: str = sentence()
    first_of_pair: str = sentence()
    second_of_pair: str = sentence()
    refuse_scope: str = sentence()
    refuse_pair: str = sentence()
    refuse_pair_missing: str = sentence()
    refuse_same_side: str = sentence("first", "second")
    refuse_classic: str = sentence()
    #: Behind the panel's (?) (tarmar-studio #335).
    help: str = sentence()


@dataclass(frozen=True)
class MagicBoundsWords:
    """The magic-bounds ruling's words (#37)."""

    heading: str = sentence()
    channel: str = sentence()
    push_cap: str = sentence()
    counter_bounds: str = sentence()
    game_master_only: str = sentence()
    none_lifted: str = sentence("bounds")
    lifting_line: str = sentence("bound", "name", "by")
    log_lifted: str = sentence("by", "bounds", "name")
    log_held: str = sentence("by", "name", "bounds")
    past_by_ruling: str = sentence("bounds")
    figure_label: str = sentence()
    lift_button: str = sentence()
    hold_again: str = sentence()
    refuse_bounds: str = sentence("bounds")
    refuse_bounds_list: str = sentence()
    refuse_combatant: str = sentence()
    refuse_classic: str = sentence()
    #: Behind the panel's (?) (tarmar-studio #335): the bounds the panel can
    #: lift, and the button that holds a figure to one again.
    help: str = sentence("bounds", "hold_again", required=("bounds",))
    help_earlier_rules: str = sentence("bounds", required=("bounds",))


@dataclass(frozen=True)
class WorkingGrantsWords:
    """The words for a working a Game Master grants a figure (tarmar-studio
    #208): the panel's heading, lines and buttons, the refusals and the
    battle-log lines."""

    heading: str = sentence()
    none_granted: str = sentence()
    grant_line: str = sentence("working", "name", "by", required=("working",))
    figure_label: str = sentence()
    effect_label: str = sentence()
    tier_label: str = sentence()
    grant_button: str = sentence()
    withdraw_button: str = sentence()
    withdraw_note: str = sentence()
    game_master_only: str = sentence()
    refuse_classic: str = sentence()
    refuse_no_true_magic: str = sentence()
    refuse_working: str = sentence()
    refuse_needs_no_grant: str = sentence("working")
    refuse_combatant: str = sentence()
    refuse_no_true_level: str = sentence("name", "skill")
    log_granted: str = sentence("by", "name", "working", required=("working",))
    log_withdrawn: str = sentence("by", "name", "working", required=("working",))
    unbuilt_working: str = sentence("key", required=("key",))


@dataclass(frozen=True)
class RunawayCardWords:
    """A spell running away, on its caster's roster card (tarmar-engine #30)."""

    began: str = sentence("spell")
    fed_once: str = sentence("spell")
    fed: str = sentence("spell", "turns")
    caught_from: str = sentence("line", "name", required=("line",))
    drains: str = sentence("line", "drain", "pool", required=("line", "drain", "pool"))
    from_mana: str = sentence()
    from_mana_then: str = sentence("pool", required=("pool",))


@dataclass(frozen=True)
class ContestCardWords:
    """A countered spell on its caster's roster card (tarmar-engine #31)."""

    countered_once: str = sentence("spell")
    countered_times: str = sentence("spell", "times")
    countered_by: str = sentence("line", "defenders", required=("line",))
    press: str = sentence("line", required=("line",))
    press_at: str = sentence("line", "aimed", required=("line", "aimed"))
    press_hex: str = sentence("line", "at", required=("line", "at"))
    press_on: str = sentence("line", "recipient", required=("line", "recipient"))
    themselves: str = sentence()


@dataclass(frozen=True)
class TrueMagicWords:
    """True Magic on the turn menu, the cast stage and the roster card
    (tarmar-studio #208): a True cast of a spell, and a working crafted over
    several turns."""

    as_true_cast: str = sentence("line", required=("line",))
    craft_begin: str = sentence("working", required=("working",))
    craft_continue: str = sentence("working", "turn", "turns", required=("working",))
    craft_aimed: str = sentence("line", "aimed", required=("line",))
    craft_aimed_hex: str = sentence("line", "at", required=("line", "at"))
    craft_healing: str = sentence("line", "aimed", required=("line",))
    craft_named: str = sentence("line", "aimed", required=("line",))
    craft_cost: str = sentence("mana", "turns")
    craft_push_cost: str = sentence("total", "level", "pushed", "turns")
    craft_borrowing_cost: str = sentence("cost", "owed", required=("cost",))
    craft_share: str = sentence("share", "gathered", "mana")
    craft_no_share: str = sentence("gathered", "mana")
    craft_share_borrowed: str = sentence("cost", "owed", required=("cost",))
    craft_share_unpaid: str = sentence("cost", "mana_left", required=("cost",))
    drains: str = sentence("cost", "drain", "pool", "left", required=("cost",))
    stage_craft: str = sentence("turns")
    granted_waits: str = sentence("working", "name", required=("working",))
    card: str = sentence("working", "done", "turns", required=("working",))
    card_naming: str = sentence(
        "working", "target", "done", "turns", required=("working",)
    )


@dataclass(frozen=True)
class TrueMagicLogWords:
    """The battle log's lines for True Magic (tarmar-studio #208): a craft's
    turns and how it ends, a working going off, the drain, and a True cast."""

    craft_begun: str = sentence(
        "name",
        "working",
        "turn",
        "turns",
        "share",
        "gathered",
        "mana_total",
        "channel",
        required=("working", "share"),
    )
    craft_continued: str = sentence(
        "name",
        "working",
        "turn",
        "turns",
        "share",
        "gathered",
        "mana_total",
        "channel",
        required=("working", "share"),
    )
    share_none: str = sentence("mana_left")
    share_paid: str = sentence("share", "mana_left")
    share_borrowed: str = sentence("share", "borrowed", "mana_left", "debt")
    spell_let_go: str = sentence("name", "spell")
    craft_kept: str = sentence("name", "working", "natural", "target")
    craft_broken: str = sentence(
        "name", "working", "natural", "target", "margin", "band", required=("band",)
    )
    craft_broken_runaway: str = sentence(
        "name", "working", "natural", "target", "margin", "band", required=("band",)
    )
    lost_abandoned: str = sentence("name", "working", "mana_spent")
    lost_blocked: str = sentence("name", "working", "mana_spent")
    lost_unpaid: str = sentence("name", "working", "mana_spent")
    lost_interrupted: str = sentence("name", "working", "mana_spent")
    lost_unconscious: str = sentence("name", "working", "mana_spent")
    lost_grappled: str = sentence("name", "working", "mana_spent")
    lost_countered: str = sentence("name", "working", "mana_spent", "defenders")
    casting_roll: str = sentence("total", "dice", "versus", "target")
    completed: str = sentence(
        "name",
        "working",
        "roll",
        "mana",
        "mana_left",
        "channel",
        required=("working", "roll"),
    )
    failed_handed_back: str = sentence(
        "name",
        "working",
        "roll",
        "mana_returned",
        "mana_left",
        "channel",
        required=("working", "roll"),
    )
    debt_handed_back: str = sentence(
        "line", "debt_returned", "debt", required=("line",)
    )
    failed_spent: str = sentence(
        "name",
        "working",
        "roll",
        "mana",
        "mana_left",
        "channel",
        required=("working", "roll"),
    )
    # The word of those sentences that says how the working came out, marked as
    # a roll's outcome is (tarmar-studio #363).
    completed_word: str = sentence()
    failed_word: str = sentence()
    narrated: str = sentence(
        "name", "working", "tier", "magnitude", required=("working", "magnitude")
    )
    narrated_naming: str = sentence(
        "name",
        "working",
        "target",
        "tier",
        "magnitude",
        required=("working", "magnitude"),
    )
    magnitude_clause: str = sentence("magnitude")
    healed_teammate: str = sentence("name", "target", "healed", "pool", "left")
    drain: str = sentence("name", "cost", "pool", "left")
    drain_collapse: str = sentence("name")
    true_cast: str = sentence("line", required=("line",))


@dataclass(frozen=True)
class CastStageWords:
    """The cast stage's rows, both profiles (#145): each spell's name, its
    cost, its chance, and why it cannot be cast when it cannot."""

    mana_pool: str = sentence()
    mana_cost: str = sentence("school", "level")
    renews: str = sentence()
    not_beside_after: str = sentence()
    nothing_to_aim_at: str = sentence()
    no_kind_of_magic: str = sentence()
    past_channel: str = sentence("level", "limit")
    mana_short: str = sentence("level", "mana")
    mana_borrowable: str = sentence("level", "mana", "shortfall")
    mana_chance: str = sentence(
        "chance", "dice", "attribute", "floor", "aim", required=("floor", "aim")
    )
    under_fumble_floor: str = sentence("floor")
    dex_to_land: str = sentence()
    less_injury: str = sentence("attribute", "injury", required=("attribute",))
    less_off_balance: str = sentence(
        "attribute", "off_balance", required=("attribute",)
    )
    less_both: str = sentence(
        "attribute", "injury", "off_balance", required=("attribute",)
    )
    strength_pool: str = sentence()
    strength_cost: str = sentence("kind", "strength")
    nothing_to_cast_at: str = sentence()
    strength_short: str = sentence("needed", "strength")
    strength_chance: str = sentence("chance", "needed", "range", required=("range",))
    before_range: str = sentence()
    missile_spell: str = sentence()
    thrown_spell: str = sentence()
    creation_spell: str = sentence()
    special_spell: str = sentence()


#: What the rolls were for whose next line tells, won or lost, what came of
#: them: the keys of ``[battle_log.told_won]`` and ``[battle_log.told_lost]``.
#: They are among ``battle.roll_outcomes.WINNING_OUTCOMES``'s, which imports
#: this module.
TOLD_ROLLS: tuple[str, ...] = (
    "retreat save",
    "escape",
    "draw dagger",
    "concentration",
    "control",
    "debt",
    "anchor",
    "counter",
    "attack",
)


@dataclass(frozen=True)
class SpellAimWords:
    """Aiming a spell at a hex, and whom it would strike there (#365, #368)."""

    hex_where: str = sentence("who", "where", required=("who", "where"))
    own_hex_where: str = sentence("hex", "who", required=("hex", "who"))
    your_own_hex: str = sentence()
    your_moved_hex: str = sentence()
    their_own_hex: str = sentence()
    their_moved_hex: str = sentence()
    at_hex: str = sentence("hex", required=("hex",))
    hex_from: str = sentence("bearing", "origin", required=("bearing",))
    hex_from_off_line: str = sentence(
        "distance",
        "origin",
        "hexes",
        "direction",
        "aside_hexes",
        "aside",
        required=("distance", "hexes", "direction", "aside_hexes", "aside"),
    )
    from_you: str = sentence()
    from_you_moved: str = sentence()
    from_them: str = sentence()
    from_them_moved: str = sentence()
    stands: str = sentence("names", required=("names",))
    stand: str = sentence("names", required=("names",))
    lies: str = sentence("names", required=("names",))
    lie: str = sentence("names", required=("names",))
    strikes: str = sentence("names", required=("names",))
    strikes_nobody: str = sentence()
    burst: str = sentence("struck", "distance", required=("struck",))
    burst_full: str = sentence("names", required=("names",))
    burst_edge: str = sentence("share", "names", required=("names",))
    burst_both: str = sentence("first", "second", required=("first", "second"))
    burst_nobody: str = sentence()
    half: str = sentence()
    span: str = sentence("least", "most")
    you: str = sentence()
    friend: str = sentence("name", required=("name",))
    friend_down: str = sentence("name", required=("name",))
    foe: str = sentence("name", required=("name",))
    foe_down: str = sentence("name", required=("name",))


@dataclass(frozen=True)
class BattleLogWords:
    """The battle log's own words (tarmar-studio #205): the line a decision
    reads as in play, ahead of the AI's working, and the log's switches.

    ``options`` holds the line for each option an engine can choose, keyed by
    the option's name (:func:`battle.log_lines.chosen_option_names`);
    ``decision`` and ``decision_aimed`` are the fallback for an option it
    does not name, or one whose line needs a target or a spell the decision
    does not carry. The ``cast_`` lines stand in for the cast's own when the
    decision says on whom or where.
    """

    decision: str = sentence("name", "option", required=("name", "option"))
    decision_aimed: str = sentence(
        "name", "option", "target", required=("name", "option")
    )
    cast_at: str = sentence("name", "spell", "target", required=("name", "spell"))
    cast_on: str = sentence("name", "spell", "target", required=("name", "spell"))
    cast_on_themselves: str = sentence("name", "spell", required=("name", "spell"))
    cast_aimed: str = sentence("name", "spell", "at", required=("name", "spell"))
    dice_switch: str = sentence()
    options: dict[str, str] = sentences("name", "target", "spell", required=("name",))
    # The turn so far, while a player is awaited partway through it
    # (tarmar-studio #330): its heading, which names the turn, and the note
    # beneath it.
    so_far_heading: str = sentence("turn", required=("turn",))
    so_far_note: str = sentence()
    # Each turn group's heading, and the one over the lines filed before the
    # first turn, the battle's setup (tarmar-studio #351).
    turn_heading: str = sentence("turn", required=("turn",))
    setup_heading: str = sentence()
    # A roll as a sentence (tarmar-studio #410, :mod:`battle.roll_lines`): what
    # the roll is for, keyed by the engine's name for it, with what it was
    # made with where the log knows; then what the dice came up, what was
    # added and what was needed, each taking the {line} so far.
    roll: str = sentence("opening", "dice", required=("opening", "dice"))
    rolls: dict[str, str] = sentences("name", required=("name",))
    rolls_with: dict[str, str] = sentences(
        "name", "made_with", required=("name", "made_with")
    )
    one_die: str = sentence("sides", "face", required=("face",))
    several_dice: str = sentence("count", "sides", "faces", required=("faces",))
    dice_total: str = sentence("line", "total", required=("line", "total"))
    dice_plus: str = sentence(
        "line", "modifier", "total", required=("line", "modifier", "total")
    )
    dice_minus: str = sentence(
        "line", "modifier", "total", required=("line", "modifier", "total")
    )
    needed_or_more: str = sentence("line", "needed", required=("line", "needed"))
    needed_or_less: str = sentence("line", "needed", required=("line", "needed"))
    needed_or_less_on: str = sentence(
        "line", "needed", "attribute", required=("line", "needed")
    )
    # A figure that could not get in close to fight hand-to-hand or to grapple.
    no_way_in_close: str = sentence("name", "target", required=("name",))
    # What the initiative roll that won says after its total
    # (tarmar-studio #363).
    initiative_won: str = sentence()
    # What a Classic line says each outcome in, keyed by the outcome its
    # engine stores (tarmar-studio #371).
    classic_outcomes: dict[str, list[str]] = phrase_lists(
        "hits", "misses", "success", "failure"
    )
    # What the line after a Tarmar roll says of one that succeeded and of one
    # that failed, keyed by what the roll was for (tarmar-studio #363).
    told_won: dict[str, list[str]] = phrase_lists(*TOLD_ROLLS, "survival")
    # A survival save that fails is told by the line of the death.
    told_lost: dict[str, list[str]] = phrase_lists(*TOLD_ROLLS)


@dataclass(frozen=True)
class FigureStateWords:
    """A figure's state in a word (tarmar-studio #366): inside a sentence as
    it stands, and with a capital on its roster card and its token. A
    conscious figure's word is its posture (tarmar-studio #390)."""

    standing: str = sentence()
    kneeling: str = sentence()
    prone: str = sentence()
    unconscious: str = sentence()
    dead: str = sentence()


@dataclass(frozen=True)
class BattleResultWords:
    """How a finished battle came out (tarmar-studio #366,
    :mod:`battle.battle_result`): the headline, a sentence for each figure
    that is down, and the clauses that say what did it."""

    winner: str = sentence("name", required=("name",))
    winning_team: str = sentence("team", "names", required=("team",))
    draw: str = sentence()
    stalemate: str = sentence("turns", "names")
    fallen: str = sentence("name", "state", required=("name", "state"))
    fallen_because: str = sentence(
        "name", "state", "cause", required=("name", "state", "cause")
    )
    blow: str = sentence("name", "weapon", required=("name",))
    spell: str = sentence("name", "spell", required=("name",))
    own_spell: str = sentence("spell")
    own_runaway: str = sentence("spell")
    caught_runaway: str = sentence("spell", "name", required=("name",))
    spent: str = sentence("cost", "pool", "reason", required=("reason",))
    failed_save: str = sentence()
    failed_save_after: str = sentence("cause", required=("cause",))
    surrendered: str = sentence("name", required=("name",))


@dataclass(frozen=True)
class SurrenderWords:
    """A figure giving up the fight (tarmar-studio #411): its button, what the
    page asks first, and the log's line."""

    button: str = sentence()
    button_label: str = sentence("name", required=("name",))
    question: str = sentence("name", required=("name",))
    question_ends: str = sentence("name", required=("name",))
    confirm: str = sentence()
    log_line: str = sentence("name", required=("name",))


@dataclass(frozen=True)
class ServicesWords:
    """``battle.services``'s words that are not refusals (issue #136): the
    battle log's lines and the notes a fight's roster and seats carry. A cast
    option's cost is ``[cast_stage] mana_cost`` (#145)."""

    records_withheld: str = sentence("name", "reason", required=("reason",))
    withheld_other_players: str = sentence()
    withheld_not_game_master: str = sentence()
    a_character: str = sentence()
    pools_taken: str = sentence("pools", required=("pools",))
    figure_pools: str = sentence(
        "name",
        "fatigue_was",
        "fatigue",
        "body_was",
        "body",
        "mana_pool",
        "mana_was",
        "mana",
    )
    figure_owed: str = sentence("owed_was", "owed")
    choices_cleared: str = sentence()
    push_not_chosen: str = sentence("names", required=("names",))
    later_choices_cleared: str = sentence("names", required=("names",))
    stale_choice_dropped: str = sentence("name", required=("name",))
    play_resumed: str = sentence()
    stays_dead: str = sentence("names", required=("names",))
    stay_dead: str = sentence("names", required=("names",))
    stays_off: str = sentence("names", required=("names",))
    stay_off: str = sentence("names", required=("names",))
    seat_taken: str = sentence("taker", "name", "owner")
    seat_returned: str = sentence("name", "owner")
    seat_taken_up: str = sentence("name", "owner")
    leaves_fight: str = sentence("name", "owner")
    withdrawn_after_surrender: str = sentence("name", "owner")
    team_victorious: str = sentence("team", "names")
    victorious: str = sentence("name")
    stalemate: str = sentence("turns", "names")
    re_armed: str = sentence("names", required=("names",))
    no_spell_crosses: str = sentence("names", required=("names",))
    reach_no_spell: str = sentence("names", required=("names",))
    unarmed_one: str = sentence("names", required=("names",))
    unarmed: str = sentence("names", required=("names",))
    unarmed_attached: str = sentence("unarmed", required=("unarmed",))
    bare_handed_one: str = sentence("names", required=("names",))
    bare_handed: str = sentence("names", required=("names",))
    chosen_by: str = sentence("owner", "rationale", required=("rationale",))
    chosen_hex: str = sentence("owner", "picked", required=("picked",))
    open_seat: str = sentence("number")


@dataclass(frozen=True)
class ControlWords:
    """``battle.control``'s words (issue #136): who decides for a figure, the
    roster card's line about it, and the log line a change of mode writes."""

    ai_owner: str = sentence()
    guest_owner: str = sentence()
    you: str = sentence()
    manual_line: str = sentence("owner")
    automatic_line: str = sentence("ai")
    automatic_seated_line: str = sentence("ai", "holder", required=("holder",))
    played_by_hand: str = sentence("name", "decided_by")
    hands_to_ai: str = sentence("name", "ai")
    advance_turn: str = sentence()
    turns_played: str = sentence()
    battle_over: str = sentence()
    stalemate: str = sentence()
    pools_changed: str = sentence()
    resnapshot_button: str = sentence()
    resnapshot_confirm: str = sentence()
    resnapshot_confirm_button: str = sentence()
    waiting_on_move: str = sentence("name", required=("name",))
    a_player: str = sentence()
    nothing_waits: str = sentence("advance", required=("advance",))
    my_figures_lede: str = sentence("names", required=("names",))
    my_figure_heading: str = sentence()
    my_figures_heading: str = sentence()
    my_figures_help: str = sentence("ai", required=("ai",))
    players_heading: str = sentence()
    players_help: str = sentence("ai", "advance", required=("ai",))
    waiting_count: str = sentence("count", "total", required=("count", "total"))
    players_list: str = sentence("count", required=("count",))
    who_plays: str = sentence("name", required=("name",))
    set_player: str = sentence()
    set_who_plays: str = sentence("name", required=("name",))


@dataclass(frozen=True)
class BattleListWords:
    """The battle list's words (tarmar-studio #200): what a battle is, for a
    newcomer, and what the list says when it is empty."""

    heading: str = sentence()
    #: {ai} is [control] ai_owner, the one name of whoever plays a figure
    #: nobody plays by hand.
    lede: str = sentence("ai")
    quick_start_link: str = sentence()
    draft_count: str = sentence("count", required=("count",))
    places_taken_one: str = sentence("taken", "total")
    places_taken: str = sentence("taken", "total")
    empty: str = sentence()
    empty_guest: str = sentence()
    empty_filtered: str = sentence()
    empty_deleted: str = sentence()


@dataclass(frozen=True)
class BattleSetupWords:
    """The full setup's words about its roster, the list of who fights
    (tarmar-studio #200; it was called the muster), and the words around its
    inputs (#331, #332, #334, #336)."""

    lede: str = sentence()
    unnamed_draft: str = sentence()
    discard_draft: str = sentence("name", required=("name",))
    #: The name a new draft arrives with (#331); its number tells a maker's
    #: drafts apart, so it must be there.
    default_name: str = sentence("number", required=("number",))
    name_hint: str = sentence()
    seed_hint: str = sentence()
    seed_placeholder: str = sentence()
    terms_stage: str = sentence()
    roster_stage: str = sentence()
    march_stage: str = sentence()
    saved_as_you_go: str = sentence()
    roster_empty: str = sentence()
    #: Over the roster's sources once it is full (tarmar-studio #405):
    #: ``{full}`` is the refusal an add meets (battle-refusals ``muster_full``).
    roster_full: str = sentence("full", required=("full",))
    remove_button: str = sentence()
    remove_entry: str = sentence("name", required=("name",))
    disband_button: str = sentence()
    disband_team: str = sentence("team", required=("team",))
    roster_too_small_one: str = sentence("fewest", "total")
    roster_too_small: str = sentence("fewest", "total")
    opens_as_lobby: str = sentence()
    begins_at_once: str = sentence()
    capacity: str = sentence("count", "most", required=("count", "most"))
    remove_unavailable: str = sentence()
    party_joined_one: str = sentence("team", "count")
    party_joined: str = sentence("team", "count")
    party_skipped: str = sentence("notice", "skipped", required=("notice",))
    skipped_hidden: str = sentence("count")
    skipped_fallen: str = sentence("count")
    skipped_already: str = sentence("count")
    add_character: str = sentence()
    add_saved_character: str = sentence()
    guest_add_yours: str = sentence()
    saved_characters_hint: str = sentence()
    parties_hint: str = sentence()
    open_places_hint: str = sentence()
    add_open_place: str = sentence()
    open_place_entry: str = sentence()
    open_place_note: str = sentence()
    fighter_note: str = sentence()
    beast_gone_note: str = sentence()
    random_beast_entry: str = sentence()
    random_beast_note: str = sentence("filters", required=("filters",))
    random_beast_any_note: str = sentence()
    unavailable_entry: str = sentence()
    unavailable_note: str = sentence()
    saved_own_note: str = sentence()
    saved_other_note: str = sentence("owner")
    edit_button: str = sentence()
    move_button: str = sentence()
    entry_team_label: str = sentence("entry", required=("entry",))
    entry_numbered: str = sentence("number", "name", required=("number", "name"))
    entry_player_label: str = sentence("entry", required=("entry",))
    open_place_player: str = sentence()
    writes_to_records_hint: str = sentence()
    beasts_hint: str = sentence()
    fighters_hint: str = sentence()
    team_name_placeholder: str = sentence()
    new_team_button: str = sentence()
    add_beast: str = sentence()
    add_random_beast: str = sentence()
    any_category: str = sentence()
    any_difficulty: str = sentence()


#: What a setup input's help may name (#333), each filled from its one source
#: where the page draws it (``battle.templatetags.battle_help``): the rules
#: profiles' names, the Advance turn button, and the setup's own buttons and
#: choices.
SETUP_HELP_PLACEHOLDERS = (
    "tarmar",
    "classic",
    "advance",
    "ai",
    "free_for_all",
    "remove",
    "edit",
    "move",
    "add_beast",
    "add_random_beast",
    "any_category",
    "any_difficulty",
)


def _setup_field() -> Any:
    """One setup input's word, which may name any of
    :data:`SETUP_HELP_PLACEHOLDERS`."""
    return sentence(*SETUP_HELP_PLACEHOLDERS)


@dataclass(frozen=True)
class SetupFieldWords:
    """One word per input of the setup page (tarmar-studio #333).

    Two tables share it: ``[setup_labels]``, each input's label, and
    ``[setup_help]``, what the (?) beside it says. One dataclass for both, so
    the loader refuses a label without its help, or help without its label.
    """

    battle_name: str = _setup_field()
    rules_profile: str = _setup_field()
    writes_to_records: str = _setup_field()
    seed: str = _setup_field()
    fighters: str = _setup_field()
    saved_characters: str = _setup_field()
    parties: str = _setup_field()
    team_name: str = _setup_field()
    catalog_beast: str = _setup_field()
    random_category: str = _setup_field()
    random_difficulty: str = _setup_field()
    beasts: str = _setup_field()
    open_places: str = _setup_field()
    auto_start: str = _setup_field()
    roster: str = _setup_field()
    entry_team: str = _setup_field()
    played_by: str = _setup_field()


@dataclass(frozen=True)
class LobbyWords:
    """The lobby panel's words (tarmar-studio #200, #334): a roster's open
    places, taken, given up and released."""

    heading: str = sentence()
    lede_runner: str = sentence()
    lede_holder: str = sentence()
    lede_open: str = sentence()
    lede_full: str = sentence()
    auto_start_on: str = sentence()
    players_note: str = sentence()
    blocked_one: str = sentence("names", required=("names",))
    blocked_many: str = sentence("names", required=("names",))
    start_open_one: str = sentence()
    start_open_one_button: str = sentence()
    start_open_many: str = sentence("count")
    start_open_many_button: str = sentence()
    take_place: str = sentence()
    joins_as_it_stands: str = sentence()
    give_up_place: str = sentence()
    give_up_confirm: str = sentence("name")
    give_up_confirm_button: str = sentence()
    release_place: str = sentence()
    release_confirm: str = sentence("name", "player")
    release_confirm_button: str = sentence()


@dataclass(frozen=True)
class QuickStartWords:
    """The quick start's words (tarmar-studio #202): one of the player's
    characters against one beast of about its strength."""

    heading: str = sentence()
    lede: str = sentence("profile", "ai")
    character_label: str = sentence()
    begin: str = sentence()
    create_character: str = sentence()
    your_characters: str = sentence()
    sign_in: str = sentence()
    full_setup_note: str = sentence()
    full_setup: str = sentence()
    battle_name: str = sentence("character", "beast")


@dataclass(frozen=True)
class CardWords:
    """A figure's card: what is said under a Shield of +0 (#373), the spells
    the figure keeps up on others (#372), and what the length of its weapon
    does in hand-to-hand (#369)."""

    shield_of_stops_alone: str = sentence("stops")
    shield_beside_two_hands: str = sentence("weapon")
    shield_of_a_held_figure: str = sentence()
    kept_on_others_label: str = sentence()
    spell_kept_on: str = sentence(
        "spell", "figure", "mana", required=("spell", "figure", "mana")
    )
    length_long: str = sentence()
    length_medium: str = sentence("penalty", required=("penalty",))
    length_short: str = sentence("bonus", required=("bonus",))


@dataclass(frozen=True)
class RulingsWording:
    """The whole file: one table per ruling, and the words they share."""

    common: CommonWords
    turn_menu: TurnMenuWords
    tarmar_menu: TarmarMenuWords
    classic_menu: ClassicMenuWords
    turn_panel: TurnPanelWords
    push: PushWords
    push_panel: PushPanelWords
    hth_agreement: HthAgreementWords
    magic_bounds: MagicBoundsWords
    working_grants: WorkingGrantsWords
    runaway_card: RunawayCardWords
    contest_card: ContestCardWords
    true_magic: TrueMagicWords
    true_magic_log: TrueMagicLogWords
    cast_stage: CastStageWords
    spell_aim: SpellAimWords
    battle_log: BattleLogWords
    figure_state: FigureStateWords
    battle_result: BattleResultWords
    surrender: SurrenderWords
    services: ServicesWords
    control: ControlWords
    battle_list: BattleListWords
    battle_setup: BattleSetupWords
    setup_labels: SetupFieldWords
    setup_help: SetupFieldWords
    lobby: LobbyWords
    quick_start: QuickStartWords
    card: CardWords


def load_rulings_wording(path: Path) -> RulingsWording:
    """The rulings' words, read from ``path``.

    Args:
        path: The TOML file, normally ``config/battle-rulings.toml`` or
            whatever ``BATTLE_RULINGS_WORDING_FILE`` names.

    Returns:
        The words, one dataclass per table.

    Raises:
        ImproperlyConfigured: The file cannot be read or is not TOML; a table
            is missing, or has an unknown or a missing key; a value is not
            text; or a sentence uses a ``{name}`` it may not.
    """
    return load_wording(path, RulingsWording, "BATTLE_RULINGS_WORDING_FILE")


def words() -> RulingsWording:
    """The loaded words (``settings.BATTLE_RULINGS_WORDING``)."""
    return settings.BATTLE_RULINGS_WORDING


def battle_list_lede() -> str:
    """What a battle is, in a sentence, with the AI named (tarmar-studio #200).

    The battle list opens with it, and the home page's guide to the site says
    the same of Battles (issue #312), so the two cannot describe one thing two
    ways.

    Returns:
        ``battle_list.lede`` with ``{ai}`` filled from ``control.ai_owner``.
    """
    return words().battle_list.lede.format(ai=words().control.ai_owner)


def name_of(names: dict[int, str], combatant_id: int) -> str:
    """A figure's name, or the words for one no longer in the battle."""
    return names.get(combatant_id, words().common.unknown_figure)


def listed(items: Sequence[str]) -> str:
    """Items in prose: "A", "A and B", "A, B and C", with the configured
    ``common.and_word``. The one way the battle pages and the battle log list
    names in a sentence (tarmar-studio #390), as the engine's own log lines
    do (``tarmar_engine.combat_math.listed_text``)."""
    return listed_in_words(items, and_word=words().common.and_word)


def named_in(names: Sequence[str], one: str, several: str) -> str:
    """``one`` for a single name and ``several`` for more, its ``{names}``
    filled with ``names`` as :func:`listed` lists them: "Ada stays dead",
    "Ada and Bram stay dead" (tarmar-studio #390).

    Args:
        names: The names, at least one, in the order to name them.
        one: The sentence for one name.
        several: The sentence for more than one.
    """
    return (one if len(names) == 1 else several).format(names=listed(names))


def listed_markup(items: Sequence[SafeString]) -> SafeString:
    """:func:`listed` for items that are already markup (a name in bold),
    the configured words between them escaped."""
    return mark_safe(
        listed_in_words(items, and_word=conditional_escape(words().common.and_word))
    )


def game_master_name(username: str) -> str:
    """How the page and the log name the Game Master who made a ruling."""
    return words().common.game_master.format(name=username)
