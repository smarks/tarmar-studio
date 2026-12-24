"""What a seated player is offered on their turn, and how it reads.

Two things the engine's candidate menu does not do for a person choosing by
hand, both done here, at the pause, from the live state the menu was built
from:

* **Every legal target** (issue #775). The engine's policy aims each attack
  where the AI would: ATTACK at the adjacent enemy it scores best, CHARGE,
  MISSILE and ONE LAST SHOT at the nearest, a hand-to-hand strike or grapple
  at one of the enemies an entry condition admits. So a player offered one
  "Strike Gray Wolf" could not strike the other wolf beside them, or shoot
  the wizard at the back. A seated figure's menu is the engine's own
  every-target menu (``choose_option(..., every_target=True)``, built by
  :func:`battle.profiles.decider`; tarmar-engine #21): each aimed option,
  casts included, at every enemy it may be aimed at, scored and forecast by
  the engine for that target, with the AI's own choice unchanged among them.

* **A choice a player can weigh** (issue #788). The menu used to lead with
  the AI's scoring sheet: "score 0.178 — Strike Gray Wolf: bare hands at 1
  hex, d20 -3 vs TN 16 — P(hit) 0.100 ...". :func:`describe` gives each
  option a plain line built from the same figures, the engine's own
  ``Candidate.forecast`` (tarmar-engine #22: who it is aimed at, the chance
  to hit as "2 in 20", the damage dice and what a hit does on average), what
  it costs, and which option the AI would take. The score and its working
  stay on the payload for the page to show on request.

Only the Tarmar profile's menu is widened to every target. A classic
figure's menu comes from the classic policy, whose candidates and state are
shaped differently (a ``GameState`` of ``Figure`` s): it keeps the engine's
own options and targets, and each option is described the same way (issue
#890) from the classic figures' own numbers, read through the classic
engine at the pause -- its attack forecast (``GameState.attack_forecast``,
tarmar-engine #23: the adjDX to roll under on 3d6 or 4d6, the weapon's dice
less the target's armour, what a hit does on average), the ST a spell
invests -- because the classic policy's rationale is a tactic label ("already
in reach: stand and strike"), not a forecast. Either way the AI's own pick is
marked, which both profiles' pages read.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field, fields

from hexarena.hex import Hex
from tarmar_engine import actions, combat_math, hexes, movement, weapons
from tarmar_engine.classic import ai as classic_ai
from tarmar_engine.classic import policy as classic_policy
from tarmar_engine.classic.ai import BlowKind
from tarmar_engine.classic.combat import AttackForecast
from tarmar_engine.classic.data import DIE_FACES as CLASSIC_DIE_FACES
from tarmar_engine.classic.data import MAIN_GAUCHE, THREE_DICE, DamageDice
from tarmar_engine.classic.facing import FRONT, REAR
from tarmar_engine.classic.figure import Figure
from tarmar_engine.classic.options import MOVEMENT_ONLY_OPTIONS
from tarmar_engine.classic.options import Option as ClassicOption
from tarmar_engine.classic.options import spec as classic_spec
from tarmar_engine.classic.ruleset import main_gauche_parry
from tarmar_engine.classic.state import BARE_HANDS_CHOICE, GameState
from tarmar_engine.magic import SpellEffectKind
from tarmar_engine.movement import RUN_FATIGUE_COST, SPRINT_FATIGUE_COST
from tarmar_engine.policy import (
    ANCHOR_OPTION,
    Candidate,
    Forecast,
    casting_drops_the_weapon,
    score_text,
)
from tarmar_engine.resolution import DIE_FACES
from tarmar_engine.spells import SPELLS, Spell
from tarmar_engine.state import BattleState, CombatantState

from common.prose_list import listed_in_words
from common.rolling import dice_expression
from common.signed_numbers import signed

from . import magic_bounds, mounted_only, profiles, workings
from .classic_adaptation import figure_by_id as classic_figure_by_id
from .magic_rules import loaded_spell, magic_rules, totals_in_words
from .persistence import TARMAR_PROFILE
from .spell_aim import cast_aimed_where, hex_key, shifted_to
from .wording import (
    ClassicMenuWords,
    TarmarMenuWords,
    TrueMagicWords,
    TurnMenuWords,
    listed,
    words,
)

logger = logging.getLogger(__name__)

#: A menu entry's keys the page reads beyond the engine's own: the hexes an
#: option may place the figure at (#819, #866) and each one's bearing from
#: the figure (tarmar-engine #97), both stored with the menu, and the
#: option's letter for its badge, added as the menu is served
#: (:func:`stored_menu`).
DESTINATIONS_KEY = "destinations"
DESTINATION_BEARINGS_KEY = "destination_bearings"
#: The pending menu's key on an option that would put a weapon used mounted
#: only in a hand: its catalog id (:func:`battle.mounted_only.barred_weapon`).
#: Only a Game Master may choose it (Spencer's ruling of 2026-12-15, #372);
#: ``battle.services.record_player_action`` holds everyone else to it.
MOUNTED_ONLY_KEY = "mounted_only"
#: The key, on a decision's cast aimed at a hex, for where that was (#365).
AIMED_AT_KEY = "aimed_at"
#: The pending menu's key on an option that Shifts first, for how it reads
#: from each hex it may Shift to (#382), by ``spell_aim.hex_key``.
SHIFT_READINGS_KEY = "shift_readings"
#: A described option's line and cost, in its payload and in a Shift's
#: reading of it; and the engine's names for its score as printed and its
#: rationale (``Candidate.to_payload``), which a reading carries too.
PLAIN_KEY = "plain"
COST_KEY = "cost"
SCORE_TEXT_KEY = "score_text"
RATIONALE_KEY = "rationale"
RULES_LETTER_KEY = "rules_letter"

#: ATTEMPT HTH, whose grapple the engine makes only after the Shift chosen
#: with it (action-options.md's o).
ATTEMPT_HTH_OPTION = "o"

#: The key of whom an option strikes, added as the menu is served.
STRIKES_KEY = "strikes"

#: The menu keys of a push's three answers (#385, :mod:`battle.push_menu`).
#: The engine lettered no option so, and the rules give them no letter.
PUSH_AND_FOLLOW = "push_follow"
PUSH_AND_STAND = "push_stand"
LET_BE = "push_none"
PUSH_OPTIONS = frozenset({PUSH_AND_FOLLOW, PUSH_AND_STAND, LET_BE})


def _shared() -> TurnMenuWords:
    """The menu's words both profiles use: every sentence a player reads on
    the menu is configuration (``config/battle-rulings.toml``, issue #90)."""
    return words().turn_menu


def _tarmar() -> TarmarMenuWords:
    """A Tarmar figure's own menu words (issue #90)."""
    return words().tarmar_menu


def _classic() -> ClassicMenuWords:
    """A classic figure's own menu words (issue #90)."""
    return words().classic_menu


def _true_magic() -> TrueMagicWords:
    """The menu's words for a True cast and a craft (tarmar-studio #208)."""
    return words().true_magic


#: The options that walk the engine's own route toward their target and say
#: where it takes them, so a route that goes nowhere is read as standing
#: (issue #57). A CHARGE says its reach instead.
STANDING_MOVERS: frozenset[str] = frozenset({"a", "sprint", "c"})

#: The options headed by their name alone though they carry an enemy (#415):
#: the moves toward one, a push's answers, and the classic options that strike
#: nobody, every one of which the classic engine stores with its figure's foe.
_HEADED_BY_NAME_ALONE: frozenset[str] = (
    STANDING_MOVERS
    | PUSH_OPTIONS
    | MOVEMENT_ONLY_OPTIONS
    | frozenset(
        {
            ClassicOption.DODGE,
            ClassicOption.READY_WEAPON,
            ClassicOption.CHANGE_WEAPONS,
            ClassicOption.PICK_UP,
            ClassicOption.SHIFT_DEFEND,
            ClassicOption.DISENGAGE,
            ClassicOption.STAND_UP,
            ClassicOption.GO_PRONE,
            ClassicOption.KNEEL,
            ClassicOption.DO_NOTHING,
            ClassicOption.PASS,
        }
    )
)

#: The winning faces of a d20 attack that only a natural 20 lands: the 20
#: always hits (``tarmar_rules.combat.hit_probability``), so a forecast with
#: one winning face has no ordinary hit (issue #307).
LONE_WINNING_FACE = 1

#: The damage multiplier of a classic hit that is neither a double nor a
#: triple (``AttackForecast.hit_multipliers``: "1 plain, 2 double, 3 triple").
CLASSIC_PLAIN_HIT = 1


#: What stops some of a blow, each source by the words that name it, and how
#: much it stops: a list, not a mapping, so two sources configured in the same
#: words are both kept.
StopShares = list[tuple[str, int]]


def tarmar_stop_shares(defender: CombatantState) -> StopShares:
    """What each source stops of a blow at ``defender``, by the words that
    name it, every source that stops nothing left out (issue #361).

    The engine counts the figure's stops whole, the shield's share with them
    while the shield protects it (``combat_math.stops_counted``); its armour
    stops the rest, ``stops`` less the shield's share, whether or not the
    shield counts. The shares add up to ``stops_counted`` (a test holds the
    two together), before a Heavy weapon halves the whole.
    """
    shared = _shared()
    shield = defender.shield_stops if combat_math.shield_protects(defender) else 0
    shares = [
        (shared.armour_stops, defender.stops - defender.shield_stops),
        (shared.shield_stops, shield),
    ]
    return [(source, share) for source, share in shares if share]


def classic_stop_shares(target: Figure, forecast: AttackForecast) -> StopShares:
    """What each source stops of a classic blow, by the words that name it,
    every source that stops nothing left out (issue #361).

    The engine's own parts of ``Ruleset.blow_stops``: the armour; a shield,
    ready in front or slung behind (``Figure.hits_stopped``, less the armour);
    a protection spell; and a ready Main-Gauche's parry. The shares add up to
    the forecast's ``armour_stops`` (a test holds the two together).
    """
    shared = _shared()
    zone = forecast.zone
    covered = target.hits_stopped(from_front=zone == FRONT, from_rear=zone == REAR)
    shares = [
        (shared.armour_stops, target.armor.stops),
        (shared.shield_stops, covered - target.armor.stops),
        (shared.protection_stops, target.spell_protection),
        (
            shared.parrying_weapon_stops.format(weapon=MAIN_GAUCHE.name),
            main_gauche_parry(target, forecast.weapon, zone),
        ),
    ]
    return [(source, share) for source, share in shares if share]


def _with_stops(
    sentence: str, shares: StopShares, counted: int, **fills: object
) -> str:
    """An armoured odds sentence, its ``{sources}`` what stops the blow:
    "armour", "shield", "armour and shield".

    The shares must add up to what the engine counts (``counted``). When
    they do not, the engine counts stops this does not know of: the line is
    printed without its sources, so a live board keeps serving, and the
    error is logged, which a test that builds menus over whole battles turns
    into a failure (issue #361).
    """
    if shares and sum(share for _source, share in shares) == counted:
        return sentence.format(
            sources=listed([source for source, _share in shares]), **fills
        )
    logger.error(
        "What stops a blow does not add up to the engine's %d: %r", counted, shares
    )
    # The placeholder's own spacing goes with it.
    return " ".join(sentence.format(sources="", **fills).split())


def _odds(forecast: Forecast | None, defender: CombatantState | None) -> str:
    """ "2 in 20 to hit, 1d6-1 less 1 armour (about 2 a hit)", from a forecast.

    Read off the engine's own forecast (``Candidate.forecast``,
    tarmar-engine #22), the figures its rationale is written from, so the
    plain line and the score line a player can open never disagree. Empty
    for an option with no d20 forecast (DEFEND, DISENGAGE, a grapple, a
    charge that falls short). A blow whose average is all a natural 20's
    says so: "1 in 20 to hit, 1d6 less 6 armour (about 2 a hit, only on a
    natural 20)" (:func:`_only_a_natural_twenty_hurts`, issue #307). What
    stops the blow is named, the armour, the shield or both, from
    ``defender``, the figure the forecast strikes (:func:`tarmar_stop_shares`,
    issue #361): "1d6 less 1 shield".
    """
    if forecast is None or forecast.winning_faces is None:
        return ""
    tarmar = _tarmar()
    figures = {
        "faces": forecast.winning_faces,
        "sides": DIE_FACES,
        "dice": forecast.damage_expression,
        "average": _average_hit(forecast.expected_damage),
    }
    natural_only = _only_a_natural_twenty_hurts(forecast)
    if not forecast.armour_stops:
        sentence = tarmar.odds_natural_only if natural_only else tarmar.odds
        return sentence.format(**figures)
    sentence = (
        tarmar.odds_armoured_natural_only if natural_only else tarmar.odds_armoured
    )
    # A blow that loses stops yet strikes nobody has no sources to name, and
    # is printed and logged as one whose sources do not add up.
    return _with_stops(
        sentence,
        [] if defender is None else tarmar_stop_shares(defender),
        forecast.armour_stops
        if defender is None
        else combat_math.stops_counted(defender),
        stops=forecast.armour_stops,
        **figures,
    )


def _only_a_natural_twenty_hurts(forecast: Forecast) -> bool:
    """Does every point of a d20 forecast's average come from a natural 20?

    It does when no ordinary hit deals damage: the armour stops a hit's one
    damage roll entirely, by the engine's own expectation of that roll past
    the stops (``combat_math.expected_damage``, which its forecast is built
    from), or the die's one winning face is the natural 20, which always
    hits. Either way every hit that hurts is a critical, whose dice are
    rolled twice or three times, so the dice the line names cannot make the
    average beside them, and the line says where the average comes from
    (issue #307). A blow nothing gets through, critical or not, has no
    average to account for.
    """
    if not forecast.expected_damage:
        return False
    return forecast.winning_faces == LONE_WINNING_FACE or not (
        combat_math.expected_damage(forecast.damage_expression, forecast.armour_stops)
    )


def _average_hit(expected_damage: float) -> str:
    """ "about 4", or "under 1": what a hit does on average, in either
    profile's odds, from the engine's own expected damage."""
    shared = _shared()
    if expected_damage < 0.5:
        return shared.under_one
    return shared.about.format(damage=round(expected_damage))


def _weapon_words(weapon_name: str | None) -> str:
    """ "the Saber", or "bare hands" for ``None``, in either profile."""
    shared = _shared()
    if weapon_name is None:
        return shared.bare_hands
    return shared.the_weapon.format(weapon=weapon_name)


def _weapon_phrase(actor: CombatantState) -> str:
    """ "the Saber", or "bare hands" for a figure with no weapon in hand."""
    return _weapon_words(actor.weapon.name if actor.weapon.item_id else None)


def _close_weapon_phrase(actor: CombatantState) -> str:
    """What an HTH strike (t) is made with: a short weapon in hand, the
    dagger or another the catalog calls short (#369), else bare hands, so a
    sword in hand strikes with bare hands (tarmar-engine #19)."""
    return _weapon_words(actor.weapon.name if weapons.has_short_weapon(actor) else None)


def _dropped(weapon_name: str) -> str:
    """ "the Broadsword, which you drop": the cost of an option that leaves the
    weapon in hand on the ground, in either profile."""
    return _shared().dropped.format(weapon=weapon_name)


def _drops_weapon_in_hand(actor: CombatantState) -> str:
    """:func:`_dropped` for the weapon a Tarmar figure holds."""
    return _dropped(actor.weapon.name)


def _defend_line(actor: CombatantState) -> str:
    """ "Defend: +6 to your Target Number against ... (+4 Defend, +2 Weapon
    Parry)": what this figure's DEFEND adds, skill included (#372).

    Both the number and its parts are the engine's, so the line says what the
    log says when the figure defends. A figure without the skill reads the
    plain +4 and no parts. A long weapon parries nothing in hand-to-hand, so
    one that parries now says that an enemy who gets inside ends it (#369).
    """
    tarmar = _tarmar()
    line = tarmar.defend.format(
        bonus=signed(combat_math.defend_bonus(actor)), guards=tarmar.defend_guards
    )
    parts = combat_math.defend_parts_text(actor)
    if not parts:
        return line
    line = tarmar.defend_parts.format(line=line, parts=parts)
    if weapons.too_long_in_close(actor):
        line = tarmar.defend_no_parry_inside.format(line=line, weapon=actor.weapon.name)
    return line


def _dropped_to_close(state: BattleState, actor: CombatantState) -> str:
    """The cost of going into or striking in hand-to-hand: "the Broadsword,
    which you drop" for a weapon in hand that is not a short one, else nothing.

    Hand-to-hand needs free hands or a short weapon in hand, and a figure
    holding another drops it, free, the same turn, to grapple (o), strike in
    close (t) or charge into hand-to-hand (Spencer's rulings of 2026-12-08,
    tarmar-engine #116; ``weapons.holds_weapon_unusable_in_close``). To a
    figure in hand-to-hand with a long weapon the cost says why the menu has
    no swing of it: it is too long to strike with there (#369).
    """
    if not weapons.holds_weapon_unusable_in_close(actor):
        return ""
    dropped = _drops_weapon_in_hand(actor)
    if weapons.too_long_in_close(actor) and movement.in_hand_to_hand(state, actor):
        return _tarmar().dropped_too_long.format(dropped=dropped)
    return dropped


def _lost_if_closed(state: BattleState, actor: CombatantState) -> str:
    """What a swing of the weapon in hand risks: a long one chosen now is
    lost if an enemy gets into hand-to-hand with the figure before it is made
    (#369). Nothing for any other weapon, which swings there too."""
    if not weapons.too_long_in_close(actor) or movement.in_hand_to_hand(state, actor):
        return ""
    return _tarmar().lost_if_closed.format(weapon=actor.weapon.name)


def _offered_hexes(
    state: BattleState,
    actor: CombatantState,
    letter: str,
    target: CombatantState | None,
) -> tuple[tuple[int, int], ...]:
    """Every hex the engine would take for this option aimed at this target,
    from its own rule (``tarmar_engine.movement``), in a fixed order. The
    target is named whatever the option: the engine decides which must end
    beside it (#369).

    An ATTEMPT HTH keeps only the hexes its grapple may then be made from
    (#382): the engine asks "Entering Hand-to-Hand" of the grapple once the
    Shift is made, and from a hex that admits none (no longer at the
    enemy's rear, say) the Shift is made and the grapple refused. The menu
    reads the same rule (``combat_math.hth_entry_reason``) of the Shift's hex
    on the board as it stands at the choice. That is not a promise of entry:
    before the grapple is made in phase 5, another figure closing in too, or
    the target's own Shift, can still change it.
    """
    target_id = target.combatant_id if target is not None else None
    cells = movement.legal_destinations(state, actor, letter, target_id)
    if actions.base_option(letter) == ATTEMPT_HTH_OPTION and target is not None:
        cells = frozenset(
            cell for cell in cells if _grapple_admitted_from(state, actor, cell, target)
        )
    return tuple(sorted(cells))


def _grapple_admitted_from(
    state: BattleState,
    actor: CombatantState,
    cell: tuple[int, int],
    target: CombatantState,
) -> bool:
    """Whether a grapple of ``target`` may be made after a Shift to ``cell``."""
    board, moved = shifted_to(state, actor, cell, target.combatant_id)
    return (
        combat_math.hth_entry_reason(board, moved, board.by_id(target.combatant_id))
        is not None
    )


def _step_inside_line(
    state: BattleState, actor: CombatantState, target: CombatantState
) -> tuple[str, str]:
    """STEP INSIDE (y) at ``target``: what it gains, and what it risks (#369).

    It gains hand-to-hand with no attack made, where each weapon does what its
    length lets it: the enemy's longer one swings at range zero's penalty or
    cannot strike or parry at all, and the figure's own strikes at the
    hand-to-hand bonus or swings at that penalty too. It risks the one free
    attack the enemy makes first, which keeps the figure out if it does
    damage. An enemy that would get none as the board stands says why, in the
    engine's own words (``movement.why_no_free_strike``); the engine asks
    again when the figure acts. The figure may first shift to a hex beside the
    enemy. One that gets a free attack engages the figure, and a shift keeps
    every engagement, so it gets one at each hex offered; where it gets none,
    the cost names each hex that would give it one. The line is so true for
    whichever hex is chosen.

    Returns:
        The plain line and the cost.
    """
    tarmar = _tarmar()
    penalty, bonus = signed(hexes.RANGE_ZERO_TO_HIT), signed(hexes.HTH_TO_HIT_BONUS)
    plain = tarmar.step_inside.format(
        aimed=target.name,
        weapon=target.weapon.name,
        theirs=tarmar.theirs_too_long
        if weapons.too_long_in_close(target)
        else tarmar.theirs_swings.format(penalty=penalty),
        yours=tarmar.yours_swings.format(weapon=actor.weapon.name, penalty=penalty)
        if weapons.swings_in_close(actor)
        else tarmar.yours_strikes.format(bonus=bonus),
    )
    unopposed = movement.why_no_free_strike(state, target, actor)
    if unopposed is None:
        return plain, tarmar.free_attack.format(aimed=target.name)
    cost = tarmar.no_free_attack.format(aimed=target.name, reason=unopposed)
    in_front = [
        profiles.tarmar_hex_bearing(actor.position, cell)
        for cell in _offered_hexes(state, actor, actions.STEP_INSIDE_OPTION, target)
        if movement.why_no_free_strike(state, target, actor, cell) is None
    ]
    if in_front:
        cost = tarmar.free_attack_met.format(
            cost=cost,
            aimed=target.name,
            hexes=listed_in_words(in_front, and_word=words().common.or_word),
        )
    return plain, cost


def _dropped_to_cast(
    state: BattleState, actor: CombatantState, spell_key: str, cost: str
) -> str:
    """A cast's or a craft's ``cost``, saying the weapon in hand is dropped
    where the engine would drop it: in hand-to-hand, for a spell or working
    the figure needs its hands for (Spencer's ruling of 2026-12-08,
    tarmar-engine #116; ``policy.casting_drops_the_weapon``)."""
    if not (
        movement.in_hand_to_hand(state, actor)
        and casting_drops_the_weapon(actor, spell_key)
    ):
        return cost
    dropped = _drops_weapon_in_hand(actor)
    return (
        _tarmar().cost_and_dropped.format(cost=cost, dropped=dropped)
        if cost
        else dropped
    )


def _swings_at_range_zero(
    state: BattleState, actor: CombatantState, target: CombatantState | None
) -> bool:
    """Is the figure's melee attack (j) at ``target`` made at range zero?

    A figure in hand-to-hand that keeps a medium weapon swings it at range
    zero, at a figure beside it (Spencer's rulings of 2026-12-08 and 16 of
    2026-12-09, tarmar-engine #116; #369), as the engine
    reads it (``combat_math.blow_lands_in_close``,
    ``combat_math.swings_at_range_zero``).
    """
    if target is None:
        return False
    return combat_math.swings_at_range_zero(
        actor,
        close=combat_math.blow_lands_in_close(
            actor, target, attacker_in_close=movement.in_hand_to_hand(state, actor)
        ),
    )


def _joined_odds(sentence: str, odds: str) -> str:
    """``sentence`` and its odds, or the sentence alone when there are none,
    in either profile."""
    return _shared().with_odds.format(line=sentence, odds=odds) if odds else sentence


def _with_odds(
    sentence: str, forecast: Forecast | None, defender: CombatantState | None
) -> str:
    return _joined_odds(sentence, _odds(forecast, defender))


def _ends_from(move: str, distance: int, aimed: str) -> str:
    """ "a clear jog of up to 7 hexes ends 2 hexes from Foe": where a move
    that falls short stops, in either profile."""
    return _shared().ends_from.format(
        move=move, distance=combat_math.hexes_text(distance), aimed=aimed
    )


def _no_attack_charge_line(aimed: str, reason: str) -> str:
    """The sentence for a charge that strikes nobody, in either profile
    (issue #56)."""
    return _shared().no_attack_charge.format(aimed=aimed, reason=reason)


def _clear_gait(option: str) -> str:
    """ "clear jog": the move a Tarmar option makes, as :func:`_no_nearer`
    names it, at the engine's gait for it (``movement.option_gait``)."""
    return _tarmar().clear_gait.format(gait=movement.option_gait(option))


def _no_nearer(move: str, aimed: str) -> str:
    """ "no clear jog gets nearer to Foe": why a figure's move stays put."""
    return _shared().no_nearer.format(move=move, aimed=aimed)


def _standing(reason: str) -> str:
    """ "standing, since ...": a DODGE that does not move, in either profile."""
    return _shared().standing.format(reason=reason)


def _stand_line(reason: str) -> str:
    """The sentence for a move the engine would not make, in either profile."""
    return _shared().stand.format(reason=reason)


def _ready_line(weapon_name: str | None) -> str:
    """ "Ready the Dagger", or "Ready another weapon", in either profile."""
    shared = _shared()
    if not weapon_name:
        return shared.ready_another
    return shared.ready.format(weapon=weapon_name)


def _change_line(weapon_name: str | None) -> str:
    """ "Change to the Dagger", or "Change weapons", in either profile."""
    shared = _shared()
    if not weapon_name:
        return shared.change_weapons
    return shared.change_to.format(weapon=weapon_name)


def _cast_line(spell_name: str, aimed: str) -> str:
    """ "Cast Fire Missile at Foe", or with no one aimed at, in either
    profile."""
    shared = _shared()
    if aimed:
        return shared.cast_at.format(spell=spell_name, aimed=aimed)
    return shared.cast.format(spell=spell_name)


def recipient_name(actor: CombatantState, recipient: CombatantState) -> str:
    """Whom a Heal or a Shield goes on, to the one casting it (#372): a
    friend by name, the caster as "yourself"."""
    return _tarmar().yourself if recipient is actor else recipient.name


def naming_the_caster(choice: dict, caster_id: int | str) -> dict:
    """A menu option or a recorded choice, its Heal or Shield on the caster
    when it names nobody.

    A spell that may go on a friend beside the caster
    (:attr:`~tarmar_engine.spells.Spell.friend_beside`, #372) is on the menu
    once for each figure it may go on, the caster among them, and the option
    names that figure. A menu and a choice stored before that name nobody. It
    was the caster's own, and the engine still reads it so
    (``policy.same_recipient``); without this the player would be asked again.

    Args:
        choice: The option's payload or the choice, as the battle stores it.
            It is left as it is.
        caster_id: The figure whose choice it is.
    """
    spell = SPELLS.get(choice.get("spell_key") or "")
    if spell is None or not spell.friend_beside:
        return choice
    if choice.get("target_id") is not None:
        return choice
    return {**choice, "target_id": caster_id}


def _no_step_away(state: BattleState, actor: CombatantState, letter: str) -> str:
    """Why a step away the engine would not take stays put, or "".

    With no hex picked, a DISENGAGE (n) or a break away from hand-to-hand
    (v) steps straight back from the figure the engine names
    (:func:`tarmar_engine.movement.step_away_from`, tarmar-engine #62), else
    to either flank (:func:`tarmar_engine.movement.step_away_hex`), and the
    engine logs "nowhere to disengage to" (n) or "nowhere to step to" (v)
    when none of the three is clear. A hex the player picks is stepped to as
    picked.

    Args:
        state: The live state the menu was built from.
        actor: The figure choosing.
        letter: The step option, ``n`` or ``v``.

    Returns:
        The reason, e.g. "with no hex picked you stay where you are, since no
        hex straight back from Foe or to either flank is clear", or "" when
        the engine has a hex to step to (or nothing to step away from).
    """
    threat = movement.step_away_from(state, actor, letter)
    if threat is None or movement.step_away_hex(state, actor, threat) is not None:
        return ""
    return _tarmar().no_step_away.format(threat=threat.name)


def _makes_for_a_weapon(actor: CombatantState, candidate: Candidate) -> bool:
    """Does the option move a figure with no weapon in hand to a weapon lying
    on the ground?

    Such a figure's MOVE and DODGE do (tarmar-engine #115), and the engine
    carries the move as the candidate's own hex, the one the weapon can be
    picked up from or the nearest the move reaches, with no enemy to name.
    Which weapon it is the engine says only in its rationale, so the line
    names none: read off the board it was a guess, and a wrong one where two
    weapons lie as near.
    """
    return candidate.destination is not None and not weapons.is_armed(actor)


def _mover_line(
    actor: CombatantState,
    letter: str,
    target: CombatantState | None,
    fatigue: int,
    *,
    stands: bool,
    makes_for_a_weapon: bool = False,
    goes_nowhere: bool = False,
) -> tuple[str, str]:
    """A MOVE or SPRINT's sentence and cost (issue #57).

    The move the engine would make: toward the target along its own route
    (``movement.default_approach``), or no move at all when that route is
    empty, and then no Fatigue either, since the engine charges a gait's
    Fatigue only for hexes walked. A hex the player picks is walked, and
    charged, as picked. The gait and its allowance are the engine's for the
    option (``movement.option_gait``, ``movement.option_allowance``).

    A figure with no weapon in hand runs for a weapon lying on the ground,
    and with neither that nor an enemy it may fight in close its run goes
    nowhere (tarmar-engine #115): the line says it runs toward a weapon on
    the ground, or that the figure stands.

    Args:
        actor: The figure choosing.
        letter: The option's key ("a", "sprint", or a yielded one).
        target: The figure it closes on, or None when the option names none.
        fatigue: The Fatigue the gait costs.
        stands: Whether the engine's route toward ``target`` is empty.
        makes_for_a_weapon: Whether the move is to a weapon lying on the
            ground (:func:`_makes_for_a_weapon`).
        goes_nowhere: Whether the option of a figure with no weapon in hand
            names no enemy and no hex while an enemy stands, so the engine
            would move the figure nowhere.

    Returns:
        ``(plain, cost)``, as :func:`_plain_line` gives them.
    """
    tarmar = _tarmar()
    if target is not None and stands:
        return (
            _stand_line(_no_nearer(_clear_gait(letter), target.name)),
            tarmar.fatigue_if_moving.format(fatigue=fatigue),
        )
    if goes_nowhere:
        return (
            _stand_line(tarmar.nothing_to_run_to),
            tarmar.fatigue_if_moving.format(fatigue=fatigue),
        )
    if makes_for_a_weapon:
        aimed = tarmar.weapon_on_the_ground
    else:
        aimed = target.name if target is not None else tarmar.nearest_enemy
    sentence = tarmar.sprint if actions.base_option(letter) == "sprint" else tarmar.run
    return (
        sentence.format(hexes=movement.option_allowance(actor, letter), aimed=aimed),
        tarmar.fatigue.format(fatigue=fatigue),
    )


def _anchor_line(
    actor: CombatantState, target: CombatantState | None
) -> tuple[str, str]:
    """An anchor option's sentence and cost (tarmar-engine #30).

    Read from the Runaway on the figure the option names and the canon's
    injected rules: the roll the engine will make (the caster's own, or a
    helper's), and for a helper the mana the engine takes whatever comes of
    it (:meth:`~tarmar_engine.magic.RunawayRules.helper_cost`) and whether a
    failure catches them. The roll's target, less the casting penalties, is
    the engine's, in the option's rationale.

    Args:
        actor: The figure choosing.
        target: The figure whose Runaway the option anchors.

    Returns:
        ``(plain, cost)``, as :func:`_plain_line` gives them.
    """
    tarmar = _tarmar()
    rules = magic_rules().runaway
    if target is None or target.runaway is None or rules is None:
        return tarmar.anchor, ""
    spell = loaded_spell(target.runaway.spell_key)
    if target.combatant_id == actor.combatant_id:
        roll = rules.self_anchor
        return (
            tarmar.self_anchor.format(
                spell=spell.name, dice=roll.dice, attribute=roll.attribute
            ),
            "",
        )
    roll = rules.helper_anchor
    cost = tarmar.helper_anchor_cost.format(
        mana=rules.helper_cost(target.runaway.original_cost)
    )
    if rules.helper_failure_catches_helper:
        cost = tarmar.helper_caught.format(cost=cost, spell=spell.name)
    return (
        tarmar.helper_anchor.format(
            name=target.name,
            spell=spell.name,
            dice=roll.dice,
            attribute=roll.attribute,
        ),
        cost,
    )


def _when_mana_is_paid() -> str:
    """When a casting pays its mana, in words, from the canon's casting failure
    rules (tarmar-engine #46).

    A success pays it, and so does a failing natural total the canon names in
    ``casting_failure.mana_lost_totals``; every other failure keeps it
    (tarmar-studio #816). With no such totals, only a success pays.

    Returns:
        The phrase, e.g. "paid only if it succeeds or the roll is 12 or 13".
    """
    tarmar = _tarmar()
    casting_failure = magic_rules().casting_failure
    lost_totals = (
        frozenset() if casting_failure is None else casting_failure.mana_lost_totals
    )
    if not lost_totals:
        return tarmar.paid_on_success
    totals = totals_in_words(lost_totals, or_word=words().common.or_word)
    return tarmar.paid_on_success_or_total.format(totals=totals)


def _counter_line(mana: int, caster: CombatantState | None) -> tuple[str, str]:
    """A counter option's sentence and cost (tarmar-engine #31).

    The counter names a caster, not a spell, and meets whatever that caster
    casts this turn; its mana is spent whether a cast comes or not (the
    canon's ``committed_mana_is_spent``). The opposed roll and the bonus the
    commitment buys are the engine's, in the option's rationale.

    Args:
        mana: The mana the counter commits.
        caster: The enemy caster it opposes.

    Returns:
        ``(plain, cost)``, as :func:`_plain_line` gives them.
    """
    tarmar = _tarmar()
    name = caster.name if caster is not None else tarmar.an_enemy_caster
    return (
        tarmar.counter.format(name=name, mana=mana),
        tarmar.counter_cost.format(mana=mana, name=name),
    )


def with_drain(cost: str, actor: CombatantState, spell: Spell, push_mana: int) -> str:
    """A True cast's or a craft's cost, and what the casting drains from its
    caster when it goes off (tarmar-engine #77).

    The drain is the engine's count (:func:`battle.workings.casting_drain`);
    a casting that drains nothing, an unpushed True cast, keeps its cost as
    it is.

    Args:
        cost: The cost in words so far.
        actor: The caster.
        spell: The spell True cast, or the working crafted.
        push_mana: The mana pushed past the spell's cost.
    """
    drain = workings.casting_drain(actor, spell, push_mana)
    if not drain.amount:
        return cost
    return _true_magic().drains.format(
        cost=cost, drain=drain.amount, pool=drain.pool, left=drain.left
    )


def craft_continuation_line(craft: workings.CraftReading) -> str:
    """ "Go on crafting Sear (tier 2): turn 3 of 6": the continuation of a
    craft that stands, naming its working and which of its turns the next
    craft action is, for the menu's option and the cast stage alike.

    Args:
        craft: The standing craft, as :func:`battle.workings.reading` reads it.
    """
    return _true_magic().craft_continue.format(
        working=craft.working.name, turn=craft.next_turn, turns=craft.turns
    )


def _craft_naming(line: str, kind: SpellEffectKind | None, aimed: str) -> str:
    """A craft action's line with the figure it names, said by what the
    working does when it goes off: aimed at the one it damages, restoring the
    one it heals, or named for an effect the Game Master describes.

    Args:
        line: The craft action's line.
        kind: The working's effect, ``None`` for a narrated one.
        aimed: The figure's name.
    """
    said = _true_magic()
    if kind is SpellEffectKind.DAMAGE:
        sentence = said.craft_aimed
    elif kind is SpellEffectKind.HEALING:
        sentence = said.craft_healing
    else:
        sentence = said.craft_named
    return sentence.format(line=line, aimed=aimed)


def _craft_line(
    actor: CombatantState, candidate: Candidate, aimed: str, aimed_at_hex: str
) -> tuple[str, str]:
    """A craft option's sentence and cost (tarmar-engine #77).

    With no craft standing the option begins one: the working, the figure it
    names, the mana it gathers over its turns and any pushed into it, and
    what borrowing would borrow as things stand. With a craft standing it is
    that craft's continuation: which of its turns this is, and the share of
    mana this turn gathers, borrowed where the craft borrows and the pool
    falls short, and lost where it does not. Either says what the working
    drains when it goes off. Every number is the engine's
    (:mod:`battle.workings`).

    Args:
        actor: The figure choosing.
        candidate: The craft option, whose ``spell_key`` is the working's.
        aimed: The name of the figure the option names, or "".
        aimed_at_hex: Where the hex is that it names in place of one
            (:func:`battle.spell_aim.aimed_where`), or "".

    Returns:
        ``(plain, cost)``, as :func:`_plain_line` gives them.
    """
    said, tarmar = _true_magic(), _tarmar()
    standing = actor.crafting
    craft = workings.reading(
        standing
        if standing is not None
        else workings.not_yet_begun(
            candidate.spell_key,
            push_mana=candidate.push_mana,
            borrow=candidate.borrow,
        )
    )
    working = craft.working
    if standing is None:
        plain = said.craft_begin.format(working=working.name)
    else:
        plain = craft_continuation_line(craft)
    if aimed:
        plain = _craft_naming(plain, craft.kind, aimed)
    elif aimed_at_hex:
        plain = said.craft_aimed_hex.format(line=plain, at=aimed_at_hex)
    if standing is not None:
        share = workings.share_due(standing)
        cost = (
            said.craft_share.format(
                share=share, gathered=craft.gathered, mana=craft.mana
            )
            if share
            else said.craft_no_share.format(gathered=craft.gathered, mana=craft.mana)
        )
        # How the engine will pay the share, which it has no public call for
        # (:func:`mana_short`).
        short = mana_short(actor, share)
        if short and standing.borrow:
            cost = said.craft_share_borrowed.format(cost=cost, owed=short)
        elif short:
            cost = said.craft_share_unpaid.format(cost=cost, mana_left=actor.mana)
        return plain, with_drain(cost, actor, working, standing.push_mana)
    if candidate.push_mana:
        plain = tarmar.pushing.format(line=plain, pushed=candidate.push_mana)
        cost = said.craft_push_cost.format(
            total=craft.mana,
            level=working.level,
            pushed=candidate.push_mana,
            turns=craft.turns,
        )
    else:
        cost = said.craft_cost.format(mana=craft.mana, turns=craft.turns)
    if candidate.borrow:
        owed = borrowed_mana(actor, candidate)
        plain = tarmar.borrowing.format(line=plain, owed=owed)
        cost = said.craft_borrowing_cost.format(cost=cost, owed=owed)
    return plain, with_drain(cost, actor, working, candidate.push_mana)


def _plain_line(
    state: BattleState,
    actor: CombatantState,
    candidate: Candidate,
    target: CombatantState | None,
) -> tuple[str, str]:
    """The sentence a player reads for one option, and what it costs.

    Returns:
        ``(plain, cost)``: the sentence, and the cost in words ("1 Fatigue",
        "3 mana, paid only if it succeeds", "the Dagger, which leaves your hand"), or
        "" when it costs nothing. A spell's mana is paid on a success or on a
        failing total the canon names, and kept on any other failure
        (tarmar-studio #816, :func:`_when_mana_is_paid`).
    """
    option = actions.base_option(candidate.letter)
    aimed = target.name if target is not None else ""
    aimed_at_hex = cast_aimed_where(state, actor, candidate, to_caster=True)
    weapon = _weapon_phrase(actor)
    forecast = candidate.forecast
    plain, cost = "", ""
    # A mover the engine would walk nowhere says so (issue #57): its default
    # route toward the target is empty (``movement.default_approach``).
    stands = (
        option in STANDING_MOVERS
        and target is not None
        and not movement.default_approach(state, actor, candidate.letter, target).route
    )
    # A charge the engine's jog cannot bring beside its target says so
    # (issue #56): the engine's own row when every enemy is out of reach.
    # Both of a CHARGE ATTACK's endings jog at their target, the melee
    # attack and the strike into hand-to-hand (tarmar-engine #116).
    charge = (
        movement.default_approach(state, actor, candidate.letter, target)
        if option in actions.CHARGE_OPTIONS and target is not None
        else None
    )
    falls_short = charge is not None and not movement.charge_reaches(charge)
    shared, tarmar = _shared(), _tarmar()
    # Where a figure with no weapon in hand goes (tarmar-engine #115): to a
    # weapon on the ground, which its MOVE or DODGE makes for, or nowhere,
    # when its MOVE names neither an enemy nor a hex while an enemy stands.
    makes_for_a_weapon = _makes_for_a_weapon(actor, candidate)
    if option == "a":
        plain, cost = _mover_line(
            actor,
            candidate.letter,
            target,
            RUN_FATIGUE_COST,
            stands=stands,
            makes_for_a_weapon=makes_for_a_weapon,
            goes_nowhere=(
                target is None
                and candidate.destination is None
                and not weapons.is_armed(actor)
                and bool(state.enemies_of(actor))
            ),
        )
    elif option == "sprint":
        plain, cost = _mover_line(
            actor, candidate.letter, target, SPRINT_FATIGUE_COST, stands=stands
        )
    elif option in actions.CHARGE_OPTIONS and charge is not None and falls_short:
        gait = _clear_gait(candidate.letter)
        plain = _no_attack_charge_line(
            aimed,
            _ends_from(
                shared.reach.format(
                    move=gait,
                    hexes=movement.option_allowance(actor, candidate.letter),
                ),
                charge.distance,
                aimed,
            )
            if charge.route
            else _no_nearer(gait, aimed),
        )
    elif option == "b":
        plain = _with_odds(
            tarmar.charge.format(
                aimed=aimed,
                gait=movement.option_gait(candidate.letter),
                hexes=movement.option_allowance(actor, candidate.letter),
                weapon=weapon,
            ),
            forecast,
            target,
        )
        cost = _lost_if_closed(state, actor)
    elif option == actions.CHARGE_HTH_OPTION:
        # A strike with bare hands or a short weapon under HTH ATTACK's entry
        # conditions, any other weapon dropped first (Spencer's rulings of
        # 2026-12-08, tarmar-engine #116).
        plain = _with_odds(
            tarmar.charge_close.format(
                aimed=aimed,
                gait=movement.option_gait(candidate.letter),
                hexes=movement.option_allowance(actor, candidate.letter),
                weapon=_close_weapon_phrase(actor),
                bonus=signed(hexes.HTH_TO_HIT_BONUS),
            ),
            forecast,
            target,
        )
        cost = _dropped_to_close(state, actor)
    elif option == "c":
        plain = tarmar.dodge.format(guards=tarmar.dodge_guards)
        if stands:
            plain = tarmar.dodge_standing.format(
                line=plain,
                standing=_standing(_no_nearer(_clear_gait(candidate.letter), aimed)),
            )
        elif makes_for_a_weapon:
            plain = tarmar.dodge_toward.format(
                line=plain, aimed=tarmar.weapon_on_the_ground
            )
        elif target is not None:
            plain = tarmar.dodge_toward.format(line=plain, aimed=aimed)
    elif option == "d":
        # DROP makes no move toward a target, so ``option_allowance`` refuses
        # it; its placed move is bounded by the engine's own gait for a
        # placed DROP (``movement.PLACED_GAITS``, "Jog or less").
        drop_gait = movement.PLACED_GAITS[option]
        plain = tarmar.drop.format(
            gait=drop_gait, hexes=movement.gait_allowance(actor, drop_gait)
        )
    elif option == "e":
        choice = mounted_only.taken_up(state, actor, option)
        plain = _ready_line(choice.name if choice else None)
    elif option == "f":
        plain = _with_odds(
            shared.shoot.format(aimed=aimed, weapon=weapon), forecast, target
        )
        if actor.weapon.is_thrown and not actor.weapon.is_missile:
            cost = tarmar.leaves_hand.format(weapon=actor.weapon.name)
    elif option in ("g", "p"):
        plain = shared.stand_up
    elif option in ("h", "r") and candidate.spell_key:
        spell = loaded_spell(candidate.spell_key)
        if spell.friend_beside:
            on = tarmar.press_again_on if candidate.escalate else tarmar.cast_on
            plain = on.format(
                spell=spell.name, recipient=recipient_name(actor, target or actor)
            )
        elif aimed_at_hex:
            at_hex = tarmar.press_again_hex if candidate.escalate else tarmar.cast_hex
            plain = at_hex.format(spell=spell.name, at=aimed_at_hex)
        elif not candidate.escalate:
            plain = _cast_line(spell.name, aimed)
        elif aimed:
            plain = tarmar.press_again_at.format(spell=spell.name, aimed=aimed)
        else:
            plain = tarmar.press_again.format(spell=spell.name)
        paid_when = _when_mana_is_paid()
        if candidate.push_mana:
            # A pushed copy of the cast (issue #960): the engine's menu offers
            # it, with the Control Roll's working in its rationale.
            plain = tarmar.pushing.format(line=plain, pushed=candidate.push_mana)
            cost = tarmar.push_cost.format(
                total=spell.level + candidate.push_mana,
                level=spell.level,
                pushed=candidate.push_mana,
                paid=paid_when,
            )
        else:
            cost = tarmar.cast_cost.format(mana=spell.level, paid=paid_when)
        if candidate.borrow:
            # A borrowing copy (tarmar-engine #28): the engine offers it for a
            # cast the caster cannot afford, with the debt roll's working in
            # its rationale.
            owed = borrowed_mana(actor, candidate)
            plain = tarmar.borrowing.format(line=plain, owed=owed)
            cost = tarmar.borrowing_cost.format(cost=cost, owed=owed)
        if candidate.escalate:
            # A cast pressing a countered spell again (tarmar-engine #31):
            # the engine marks it, for a player; the opposed roll comes again
            # if a counter meets it.
            cost = tarmar.pressing_cost.format(cost=cost)
        if candidate.true_cast:
            # The same spell cast as a True cast (tarmar-engine #77): the
            # engine offers it under the cast's own letter, its Channel by
            # the True skill, and it drains its caster for what it pushes.
            plain = _true_magic().as_true_cast.format(line=plain)
            cost = with_drain(cost, actor, spell, candidate.push_mana)
        cost = _dropped_to_cast(state, actor, candidate.spell_key, cost)
    elif option == actions.CRAFT_OPTION and candidate.spell_key:
        plain, cost = _craft_line(actor, candidate, aimed, aimed_at_hex)
        cost = _dropped_to_cast(state, actor, candidate.spell_key, cost)
    elif option == ANCHOR_OPTION:
        plain, cost = _anchor_line(actor, target)
    elif option == actions.COUNTER_OPTION and candidate.counter_mana is not None:
        plain, cost = _counter_line(candidate.counter_mana, target)
    elif option == "j":
        plain = shared.attack.format(aimed=aimed, weapon=weapon)
        if _swings_at_range_zero(state, actor, target):
            plain = tarmar.range_zero.format(
                line=plain, penalty=signed(hexes.RANGE_ZERO_TO_HIT)
            )
        plain = _with_odds(plain, forecast, target)
        cost = _lost_if_closed(state, actor)
    elif option == "k":
        plain = _defend_line(actor)
    elif option == "l":
        plain = _with_odds(
            shared.last_shot.format(aimed=aimed, weapon=weapon), forecast, target
        )
    elif option == "m":
        choice = mounted_only.taken_up(state, actor, option)
        plain = _change_line(choice.name if choice else None)
        if actor.weapon.item_id:
            cost = _drops_weapon_in_hand(actor)
    elif option == "n":
        plain = tarmar.step_away
        stuck = _no_step_away(state, actor, option)
        if stuck:
            plain = tarmar.step_away_stuck.format(line=plain, stuck=stuck)
    elif option == ATTEMPT_HTH_OPTION:
        plain = tarmar.grapple.format(aimed=aimed)
        cost = _dropped_to_close(state, actor)
    elif option == "q":
        choice = mounted_only.taken_up(state, actor, option)
        plain = (
            shared.pick_up.format(weapon=choice.name) if choice else tarmar.pick_up_any
        )
        if actor.weapon.item_id:
            cost = _drops_weapon_in_hand(actor)
    elif option == "t":
        plain = _with_odds(
            tarmar.close_strike.format(
                aimed=aimed,
                weapon=_close_weapon_phrase(actor),
                bonus=signed(hexes.HTH_TO_HIT_BONUS),
            ),
            forecast,
            target,
        )
        cost = _dropped_to_close(state, actor)
    elif option == "u":
        plain = tarmar.draw_dagger
    elif option == actions.STEP_INSIDE_OPTION and target is not None:
        plain, cost = _step_inside_line(state, actor, target)
    elif option in actions.SHEATHE_OPTIONS:
        plain = tarmar.sheathe.format(weapon=weapon)
    elif option == "v" and actor.grappled_by is None:
        stuck = _no_step_away(state, actor, option)
        plain = (
            tarmar.break_away_stuck.format(line=tarmar.break_away, stuck=stuck)
            if stuck
            else tarmar.break_away_steps.format(line=tarmar.break_away)
        )
    elif option == "v":
        plain = tarmar.struggle_free.format(aimed=aimed)
    elif option == "hold_still":
        plain = tarmar.hold_still.format(aimed=aimed)
    elif option == "squeeze":
        plain = tarmar.squeeze.format(aimed=aimed)
    elif option == "maintain":
        plain = tarmar.maintain.format(aimed=aimed)
    elif option == "release":
        plain = tarmar.release.format(aimed=aimed)
    else:
        plain = candidate.name.capitalize()
    if actions.is_yielded(candidate.letter) and (stands or falls_short):
        # The engine walks a yielded mover's route from the board as it is
        # in Final Movement, so a way opened by then is taken.
        plain = tarmar.yielded_blocked.format(line=plain)
    elif actions.is_yielded(candidate.letter):
        plain = tarmar.yielded.format(line=plain)
    # A cast or counter past a bound a Game Master lifted for this figure
    # (#37) says so, as its log line will: the engine's own answer, carried
    # on the option (``Candidate.lifted_bounds``).
    past = magic_bounds.past_by_ruling(candidate.lifted_bounds)
    if past:
        cost = tarmar.cost_past_ruling.format(cost=cost, past=past) if cost else past
    return plain, cost


@dataclass(frozen=True)
class ShiftReading:
    """How an option that Shifts first reads from one hex it may Shift to
    (tarmar-studio #382): what the page shows of it once that hex is picked.

    The menu describes its options where the figure stands, but the Shift
    comes first, and from the hex it goes to the figure may strike another
    side of its enemy, or have other enemies facing it.

    Attributes:
        plain: The option's sentence read from there.
        cost: What it costs from there, or "" when nothing.
        score_text: The AI's score of it from there, as the engine prints it.
        rationale: The AI's working of that score.
    """

    plain: str
    cost: str
    score_text: str
    rationale: str

    def to_payload(self) -> dict:
        """The reading under the keys the option's own payload uses for the
        same things, so the page may read either alike."""
        return {
            PLAIN_KEY: self.plain,
            COST_KEY: self.cost,
            SCORE_TEXT_KEY: self.score_text,
            RATIONALE_KEY: self.rationale,
        }


def shift_reading(
    board: BattleState, figure: CombatantState, option: Candidate
) -> ShiftReading:
    """How ``option`` reads with its figure in the hex of its Shift.

    Args:
        board: The board after the Shift (``spell_aim.after_the_shift``).
        figure: The figure on it.
        option: The engine's same option on that board, priced there.
    """
    target = (
        board.by_id(int(option.target_id)) if option.target_id is not None else None
    )
    plain, cost = _plain_line(board, figure, option, target)
    return ShiftReading(
        plain=plain,
        cost=cost,
        score_text=score_text(option.score),
        rationale=option.rationale,
    )


@dataclass
class DescribedCandidate(Candidate):
    """An engine candidate as a player weighs it (issue #788).

    The engine's own fields, and the payload it writes, plus whether it is
    the option the AI would take, and for a Tarmar figure the plain line,
    the cost in words and the target's name. Being a ``Candidate``, it is
    what the decider returns and what the engine logs, so the decision the
    log records lists exactly the options the player was offered.

    Attributes:
        ai_choice: The option the AI chose from the engine's own menu.
        plain: The sentence a player reads ("" when not described).
        cost: What it costs in words, or "" when nothing.
        target_name: Who it is aimed at, or "".
        described: Whether ``plain``, ``cost`` and ``target_name`` were
            written (a Tarmar figure's option, or a classic one read from
            its ``GameState``, #890); otherwise it carries the AI's mark
            alone.
        destinations: The hexes this option may place the figure at, from
            ``tarmar_engine.movement.legal_destinations`` on the live state
            (#819, #866), for the target it names (#369); empty for an option
            that takes none and for a classic figure's.
        destination_bearings: Each of ``destinations`` named as the engine
            names a far hex, by how far and which way it lies from the
            figure (``battle.profiles.tarmar_hex_bearing``, tarmar-engine #97), in
            the same order: the words the picker reads for it.
        borrowed: The mana a borrowing cast borrows (tarmar-engine #28,
            :func:`borrowed_mana`), for the battle screen's borrow control
            to name; 0 for every other option, and then not in the payload.
            For a borrowing craft (tarmar-engine #77) it is what the craft
            would borrow over the turns it has still to take, as things
            stand: for one not yet begun its whole mana less the pool, and
            for the continuation of one that stands the mana still to
            gather less the pool. That is not the ``owed`` a continuation's
            cost names, which is what this turn's share alone borrows.
        mounted_only_weapon: The catalog id of the mounted-only weapon the
            option would put in hand (:data:`MOUNTED_ONLY_KEY`), or "".
        aimed_at: Where the hex is that a cast is aimed at, as the battle
            log says it (:func:`battle.spell_aim.aimed_where`), or "": the
            decision keeps the hex, and not where its caster then stood or
            who was in it.
        shift_readings: For an option that Shifts first, how it reads from
            each hex of ``destinations`` it may Shift to (#382), as
            ``(hex, reading)`` pairs, without a hex the engine would offer no
            such option from (so empty when it offers none from any); ``None``
            for an option the readings were not taken of, which the page
            reads as one that takes no Shift.
    """

    ai_choice: bool = False
    plain: str = ""
    cost: str = ""
    target_name: str = ""
    described: bool = False
    destinations: tuple[tuple[int, int], ...] = ()
    destination_bearings: tuple[str, ...] = ()
    borrowed: int = 0
    mounted_only_weapon: str = ""
    aimed_at: str = ""
    shift_readings: tuple[tuple[tuple[int, int], ShiftReading], ...] | None = None

    def to_payload(self) -> dict:
        payload = super().to_payload()
        payload["ai_choice"] = self.ai_choice
        if self.described:
            payload[PLAIN_KEY] = self.plain
            payload[COST_KEY] = self.cost
            payload["target_name"] = self.target_name
        if self.borrowed:
            payload["borrowed"] = self.borrowed
        if self.aimed_at:
            payload[AIMED_AT_KEY] = self.aimed_at
        return payload

    def menu_payload(self) -> dict:
        """The payload the pending menu stores: :meth:`to_payload` plus the
        hexes this option may place the figure at (#819, #866), for the
        arena's picker and for checking a submitted hex, each with its
        bearing from the figure (tarmar-engine #97) for the picker to name
        it by. Only an option that takes one carries the keys, and the
        decision the log records does not: the hex chosen is on its
        ``chosen``, and the board's every legal hex would swell each manual
        decision by hundreds of entries. An option that Shifts first carries
        how it reads from each of its hexes (#382) the same way, an empty
        reading when no hex has one, so the page can tell it Shifts first."""
        payload = self.to_payload()
        if self.destinations:
            payload[DESTINATIONS_KEY] = [list(cell) for cell in self.destinations]
            payload[DESTINATION_BEARINGS_KEY] = list(self.destination_bearings)
        if self.shift_readings is not None:
            payload[SHIFT_READINGS_KEY] = {
                hex_key(cell): reading.to_payload()
                for cell, reading in self.shift_readings
            }
        if self.mounted_only_weapon:
            payload[MOUNTED_ONLY_KEY] = self.mounted_only_weapon
        return payload


def rules_letter(key: str) -> str:
    """The letter action-options.md gives the option a menu key performs,
    for the badge a player reads.

    The engine keys a variant of a lettered option by a token of its own,
    and names it after its row (``actions.MOVE_VARIANTS``): "sprint" is
    "MOVE (SPRINT)", option a at the Sprint gait (tarmar-engine 0.9.5), and
    "charge_hth" is "CHARGE ATTACK (HTH)", option b ending in hand-to-hand
    (tarmar-engine #116). A yielded copy keeps its option's letter. Every
    other key, a classic option's and a grapple token ("hold_still") among
    them, is its own letter; but a push's answers (:data:`PUSH_OPTIONS`) have
    none, "", and the page then draws no badge.

    Raises:
        LookupError: a variant whose name begins with no row's name, or
            with more than one, a change to the engine's naming this has to
            follow.
    """
    if key in PUSH_OPTIONS:
        return ""
    base = actions.base_option(key)
    variant = actions.MOVE_VARIANTS.get(base)
    if variant is None:
        return base
    rows = [
        letter
        for letter, name in actions.ALL_OPTIONS.items()
        if variant.startswith(f"{name} (")
    ]
    if len(rows) != 1:
        raise LookupError(f"no one action-options.md row names the variant {variant!r}")
    return rows[0]


def struck_by(entry: dict) -> str:
    """Whom an option strikes, for its heading to name (#415), or "".

    The menu holds an attack once for each enemy it may be aimed at, and two
    cards headed "HTH ATTACK" read as one printed twice. An option that
    strikes nobody keeps its name alone (:data:`_HEADED_BY_NAME_ALONE`).

    Args:
        entry: The option, as the pending menu stores it.
    """
    if actions.base_option(entry["letter"]) in _HEADED_BY_NAME_ALONE:
        return ""
    return entry.get("target_name") or ""


def menu_payload(candidate: Candidate) -> dict:
    """A pending menu entry: a described option's :meth:`DescribedCandidate.
    menu_payload`, any other candidate's own payload."""
    if isinstance(candidate, DescribedCandidate):
        return candidate.menu_payload()
    return candidate.to_payload()


def stored_menu(
    candidates: list[dict],
    origin: Callable[[], tuple[int, int]],
    figure_id: int | str,
) -> list[dict]:
    """A pending menu as the page reads it, from the menu as stored.

    Each entry gains its :func:`rules_letter` for the badge and, for its
    heading, whom it strikes (:func:`struck_by`). Both are worked out here
    rather than stored: they follow from the entry's own fields, so the stored
    menu, the token hashed from it (``battle.services.menu_token``) and the
    decision the log records hold the engine's option alone.

    A battle parked on a player keeps the menu built at the pause, so one
    stored before tarmar-engine v0.9.31 has, beside its
    :data:`DESTINATIONS_KEY`, no :data:`DESTINATION_BEARINGS_KEY` for the
    hex picker to name each hex by (#97). Those are filled here as
    :meth:`DescribedCandidate.menu_payload` would have written them. All of
    it goes into a copy: the stored menu and its token are left as they
    are, so a choice made on the page is checked against the menu as
    stored.

    One stored before a Heal or a Shield could go on a friend names nobody
    for it, and is read as naming the caster (:func:`naming_the_caster`), as
    the cast stage's rows name everyone (#372).

    Args:
        candidates: The menu, as ``pending_input_json`` stores it.
        origin: The awaited figure's hex, called only for a stored menu
            with hexes and no bearings. A figure moves in Initial Movement
            only after its own choice, so its hex at the pause is its hex on
            the stored board.
        figure_id: The awaited figure.

    Returns:
        The menu with every key the page reads.
    """
    filled = []
    for candidate in candidates:
        entry = {**naming_the_caster(candidate, figure_id)}
        entry[RULES_LETTER_KEY] = rules_letter(entry["letter"])
        entry[STRIKES_KEY] = struck_by(entry)
        cells = entry.get(DESTINATIONS_KEY)
        if cells and DESTINATION_BEARINGS_KEY not in entry:
            start = origin()
            entry[DESTINATION_BEARINGS_KEY] = [
                profiles.tarmar_hex_bearing(start, tuple(cell)) for cell in cells
            ]
        filled.append(entry)
    return filled


def mana_short(actor: CombatantState, cost: int) -> int:
    """The mana a casting of ``cost`` would borrow: the cost less the pool.

    The studio's one reading of the shortfall (tarmar-engine #28), for the
    menu (:func:`borrowed_mana`) and the cast stage
    (``battle.services.caster_magic``) alike. The engine's
    :class:`~tarmar_engine.policy.Candidate` does not carry it; the engine
    borrows exactly this when the cast pays (``TurnRunner.cast_spell``,
    whose action payload's ``borrowed`` ``battle.tests.test_magic_seating``
    compares it to). 0 when the pool covers the cost.

    A craft pays share by share (tarmar-engine #77), so for the continuation
    of a craft ``cost`` is the share its next turn gathers
    (:func:`_craft_line`), and for all the craft has still to gather it is
    that mana (:func:`borrowed_mana`). The engine has no public call for
    either: its craft action borrows exactly this of a share where the craft
    borrows, and where it does not, and this is above 0, takes nothing and
    loses the working unpaid (``TurnRunner.craft_working``).
    ``battle.tests.test_true_magic_menu`` plays the turns and compares both
    readings with the craft actions' ``borrowed`` and the working lost.
    """
    return max(0, cost - actor.mana)


def borrowed_mana(actor: CombatantState, candidate: Candidate) -> int:
    """The mana a borrowing cast borrows: its whole cost less the pool.

    A craft borrows share by share (tarmar-engine #77), so for a craft this
    is what the craft would borrow as things stand: for one not yet begun its
    whole mana less the pool, and for the continuation of one that stands
    the mana it has still to gather less the pool.

    0 for a cast or a craft that does not borrow.
    """
    if not candidate.borrow or not candidate.spell_key:
        return 0
    standing = actor.crafting
    if candidate.letter == actions.CRAFT_OPTION and standing is not None:
        craft = workings.reading(standing)
        return mana_short(actor, craft.mana - craft.gathered)
    return mana_short(
        actor, loaded_spell(candidate.spell_key).level + candidate.push_mana
    )


def _base_fields(candidate: Candidate) -> dict:
    """A candidate's own engine fields, to rebuild it as a described one.

    Every field the engine's ``Candidate`` declares, read from the dataclass
    itself, so a field the engine adds (``forecast``, tarmar-engine #22) is
    carried rather than silently dropped from the menu.
    """
    return {
        declared.name: getattr(candidate, declared.name)
        for declared in fields(Candidate)
    }


def describe(
    state: BattleState,
    actor: CombatantState,
    candidate: Candidate,
    *,
    ai_choice: bool,
) -> DescribedCandidate:
    """One Tarmar option as the turn panel draws it.

    A classic figure's option is :func:`describe_classic`'s (issue #890).
    """
    target = (
        state.by_id(int(candidate.target_id))
        if candidate.target_id is not None
        else None
    )
    plain, cost = _plain_line(state, actor, candidate, target)
    # Every hex the engine would take for this option, from the engine's own
    # rule (tarmar_engine.movement), so the picker offers nothing the engine
    # refuses on this board; each named as the engine names a far hex.
    destinations = _offered_hexes(state, actor, candidate.letter, target)
    return DescribedCandidate(
        **_base_fields(candidate),
        ai_choice=ai_choice,
        plain=plain,
        cost=cost,
        target_name=target.name if target is not None else "",
        described=True,
        borrowed=borrowed_mana(actor, candidate),
        destinations=destinations,
        destination_bearings=tuple(
            profiles.tarmar_hex_bearing(actor.position, cell) for cell in destinations
        ),
        mounted_only_weapon=mounted_only.barred_weapon(state, actor, candidate.letter),
        aimed_at=cast_aimed_where(state, actor, candidate, to_caster=False),
    )


#: The classic options that strike a blow.
_CLASSIC_STRIKES = frozenset(
    {
        ClassicOption.ATTACK,
        ClassicOption.SHIFT_ATTACK,
        ClassicOption.CHARGE_ATTACK,
        ClassicOption.MISSILE_ATTACK,
        ClassicOption.ONE_LAST_SHOT,
    }
)


#: The classic options that move toward their target and say so, read as
#: standing when the engine's plan for them walks nowhere (issue #57). A
#: MOVE, HALF MOVE or CRAWL that cannot get nearer is not offered at all
#: (tarmar-engine #73), so only a DODGE, which defends where it stands, is
#: read so.
_CLASSIC_STANDING_MOVERS = frozenset({ClassicOption.DODGE})


@dataclass(frozen=True)
class _ClassicBlow:
    """A classic option as the engine would carry it out, and the attack the
    combat phase would then declare (issues #56, #146).

    Attributes:
        path: The hexes the option walks.
        struck: The foe it attacks, from the live game, or None when it
            attacks nobody.
        grapples: Whether that attack is a grapple (bare hands, or a figure
            already in one: ``BlowKind.HAND_TO_HAND``, settled by the
            defender's roll) rather than a weapon's blow.
        forecast: A striking option's weapon blow's forecast from where the
            option leaves the figure (``GameState.attack_forecast`` on the
            rehearsal), its facing bonus and a pole's charge die included;
            None for a grapple, no blow, or an option that does not strike.
        only_a_special_roll_hurts: Whether every point of that forecast's
            average comes from a roll that doubles or triples the damage
            (:func:`_only_a_special_roll_hurts`); False with no forecast.
        stop_shares: What each source stops of that blow, from the foe as
            the rehearsal strikes it (:func:`classic_stop_shares`); empty
            with no forecast.
    """

    path: list[Hex]
    struck: Figure | None
    grapples: bool
    forecast: AttackForecast | None
    only_a_special_roll_hurts: bool = False
    stop_shares: StopShares = field(default_factory=list)


def _classic_rehearsed_blow(
    game: GameState, figure: Figure, candidate: Candidate, plan: classic_ai.Plan
) -> _ClassicBlow:
    """A classic option, rehearsed: where it moves, whom the attack after it
    strikes and how, and what a weapon's blow faces from there.

    Asked of every option but a pass (issue #146), since the attack is the
    combat phase's, not the option's: a charge may strike a foe other than
    the one it closes on, or nobody (issue #56); a weapon strikes the foe its
    front hexes reach; and bare hands grapple under any option but a dodge,
    a defence, a disengage or a cast (``classic.ai.attack_blow``, melee
    #275), so a bare-handed ATTACK, a move or a hold may grapple, and an
    ATTACK on a foe no grapple may be begun on strikes nobody.

    The engine's own rules throughout, played on a copy of the game (its
    snapshot contract, ``to_dict``/``from_dict``) so the live one is
    untouched: the plan the engine enacts for this charge
    (``classic.policy.plan_for``), applied through its own verbs
    (``classic.ai.apply``); the attack the combat phase would declare from
    where it ends (``classic.ai.attack_blow``, tarmar-engine #54: a weapon's
    front hexes and a pole's jab, any hex of a multi-hex foe, a grapple with
    bare hands); and, for a weapon's blow, the forecast from there
    (``GameState.attack_forecast``, tarmar-engine #23). This is
    ``classic.ai.planned_blow``'s rehearsal, made here rather than through it
    because the forecast must be asked of the same rehearsed board, which
    ``planned_blow`` keeps to itself. A charge may strike a foe other than the
    one it closes on, or nobody (issue #56).

    Every option the engine's menu offers plays (tarmar-engine 0.9.25, #68,
    #69, #72, #73), so the copy carries it out; an engine that refused one
    would be the engine's bug, and its refusal is raised, not worded.

    Args:
        game: The live game the menu was built from.
        figure: The figure choosing.
        candidate: The option, any but a PASS (which defers rather than
            moves, so has nothing to rehearse).
        plan: The engine's plan for it (``classic.policy.plan_for``), which
            the caller has already asked for.

    Returns:
        The option's path, the foe it attacks, whether it grapples, and the
        blow's forecast.

    Raises:
        LookupError: if the copy of the game has lost the figure, or the live
            game the foe it strikes, which the snapshot contract rules out
            (as ``classic.ai.planned_blow`` raises).
        tarmar_engine.classic.state.IllegalAction: if the engine refuses an
            option its own menu offered.
    """
    rehearsal = GameState.from_dict(game.to_dict())
    charger = classic_figure_by_id(rehearsal, figure.uid)
    if charger is None:
        raise LookupError(f"{figure.name} is missing from a copy of the game")
    classic_ai.apply(rehearsal, charger, plan)
    blow = classic_ai.attack_blow(rehearsal, charger)
    if blow is None:
        return _ClassicBlow(list(plan.path), None, False, None)
    grapples = blow.kind is BlowKind.HAND_TO_HAND
    option = ClassicOption(candidate.letter)
    forecast = (
        _classic_forecast(rehearsal, charger, option, blow.target)
        if option in _CLASSIC_STRIKES and not grapples
        else None
    )
    struck = classic_figure_by_id(game, blow.target.uid)
    if struck is None:
        raise LookupError(f"{blow.target.name} is missing from the game")
    return _ClassicBlow(
        list(plan.path),
        struck,
        grapples,
        forecast,
        stop_shares=(
            [] if forecast is None else classic_stop_shares(blow.target, forecast)
        ),
        only_a_special_roll_hurts=forecast is not None
        and _only_a_special_roll_hurts(rehearsal, blow.target, forecast),
    )


def _classic_roll(dice_count: int) -> str:
    """ "3d6": a classic roll of ``dice_count`` plain dice."""
    return dice_expression(dice_count, CLASSIC_DIE_FACES)


def _classic_dice(damage: DamageDice) -> str:
    """ "2d6", "1d6+2", "1d6-1": a classic damage expression in the page's words."""
    return dice_expression(damage.count, CLASSIC_DIE_FACES, damage.modifier)


def _classic_forecast(
    game: GameState, figure: Figure, option: ClassicOption, target: Figure
) -> AttackForecast | None:
    """The classic engine's forecast of ``figure``'s weapon blow at ``target``
    under ``option`` from where both stand (``GameState.attack_forecast``,
    tarmar-engine #23), or None where there is no to-hit roll to forecast:
    no ready weapon (bare hands grapple, settled by the defender's roll) or a
    figure off the field, the two cases the engine refuses.
    """
    if (
        figure.ready_weapon is None
        or figure.position is None
        or target.position is None
    ):
        return None
    return game.attack_forecast(figure, target, option)


def _only_a_special_roll_hurts(
    game: GameState, target: Figure, forecast: AttackForecast
) -> bool:
    """Does every point of a classic forecast's average come from a roll that
    doubles or triples the damage?

    It does when the armour stops a plain hit entirely: the engine's own
    expectation of the blow (``Ruleset.expected_hit_damage``, which the
    forecast's average is), asked of a hit that is always plain, is nothing.
    The dice the line names then cannot make the average beside them, so
    the line says where the average comes from, as a Tarmar blow's does
    (:func:`_only_a_natural_twenty_hurts`, issue #307). A blow nothing gets
    through has no average to account for, and with no armour there is
    nothing to stop a plain hit: a double or a triple multiplies what the
    plain hit deals, so they are worth nothing whenever it is.

    Args:
        game: The game the forecast was asked of.
        target: The figure the blow strikes, in that game.
        forecast: The blow's forecast.
    """
    if not forecast.armour_stops or not forecast.expected_damage:
        return False
    return not game.rules.expected_hit_damage(
        target,
        forecast.weapon,
        zone=forecast.zone,
        hit_multipliers={CLASSIC_PLAIN_HIT: 1.0},
        extra_dice=forecast.extra_dice,
        blunted=game.practice,
    )


def _classic_strike(
    forecast: AttackForecast | None,
    stop_shares: StopShares,
    *,
    only_a_special_roll_hurts: bool = False,
) -> str:
    """ "10 or less on 3d6 to hit (about 50%), 2d6 less 2 armour (about 5 a
    hit)", or "" with no forecast.

    Every figure is the engine's (``AttackForecast``): the adjDX the blow
    would be declared at, with the situation, range and facing; the dice (4
    against a defender or a dodger); the chance through the engine's own
    table of special totals; the weapon's dice and a pole's extra charge
    dice; the stops of armour, shield, protection and a ready main-gauche's
    parry (#131); and what a hit takes off on average. With
    ``only_a_special_roll_hurts`` the line says that average comes only from
    a roll that doubles or triples the damage (issue #307). What stops the
    blow is named from ``stop_shares`` (:func:`classic_stop_shares`, issue
    #361): "2d6 less 3 armour and shield".
    """
    if forecast is None:
        return ""
    classic = _classic()
    odds = classic.odds.format(
        needed=forecast.needed,
        dice=_classic_roll(forecast.dice_count),
        chance=round(100 * forecast.hit_chance),
    )
    damage = _classic_dice(forecast.weapon.damage)
    if forecast.extra_dice:
        # A pole's charge die is its own clause, so the armour after it reads
        # as coming off the whole: "1d6+1, and 1d6 more for the charge, less 2
        # armour".
        charge_dice = (
            classic.charge_dice_armoured
            if forecast.armour_stops
            else classic.charge_dice
        )
        damage = charge_dice.format(
            damage=damage, extra=_classic_roll(forecast.extra_dice)
        )
    average = _average_hit(forecast.expected_damage)
    if forecast.armour_stops:
        sentence = (
            classic.odds_damage_armoured_special_only
            if only_a_special_roll_hurts
            else classic.odds_damage_armoured
        )
        return _with_stops(
            sentence,
            stop_shares,
            forecast.armour_stops,
            odds=odds,
            damage=damage,
            stops=forecast.armour_stops,
            average=average,
        )
    return classic.odds_damage.format(odds=odds, damage=damage, average=average)


def _classic_plain_line(
    game: GameState, figure: Figure, candidate: Candidate, target: Figure | None
) -> tuple[str, str]:
    """The sentence a player reads for one classic option, and what it costs.

    The classic counterpart of :func:`_plain_line` (issue #890). Only a spell
    costs anything in a classic turn: the ST it invests, which is also the
    caster's hit points.
    """
    shared, classic = _shared(), _classic()
    option = ClassicOption(candidate.letter)
    aimed = target.name if target is not None else ""
    weapon = figure.ready_weapon
    wielding = _weapon_words(weapon.name if weapon is not None else None)
    budget = game.rules.movement_budget(
        figure.movement_allowance, classic_spec(option).movement_cap
    )
    cost = ""
    # The engine's plan for the option, asked once (review of #146): a PASS
    # defers rather than moves, so has none.
    plan = (
        classic_policy.plan_for(game, figure, candidate)
        if option != ClassicOption.PASS
        else None
    )
    # A move the engine would not make is read as standing (issue #57): the
    # classic engine enacts exactly the plan ``plan_for`` derives, and an
    # empty path is no move ("boxed in", ``classic.ai._closing_move``).
    stands = (
        option in _CLASSIC_STANDING_MOVERS
        and target is not None
        and plan is not None
        and not plan.path
    )
    move = shared.reach.format(move=classic.move_word, hexes=budget)
    no_nearer = _no_nearer(move, aimed)
    # The attack the combat phase declares after the option, whom it strikes
    # and how, is the engine's (issues #56, #146).
    # Every option but a pass, aimed or not: bare hands grapple after a hold
    # with no foe named too (review of #146).
    rehearsed = (
        _classic_rehearsed_blow(game, figure, candidate, plan)
        if plan is not None
        else None
    )
    struck = rehearsed.struck if rehearsed is not None else None
    # A grapple is settled by the defender's roll, not a to-hit roll, so it
    # carries no odds (Melee p.17).
    grapple = classic.grapple_words
    if option in _CLASSIC_STRIKES and target is not None and rehearsed is not None:
        plain = _classic_strike_line(
            option, target, rehearsed, budget=budget, wielding=wielding
        )
        if struck is None and option == ClassicOption.CHARGE_ATTACK:
            if target.position is not None:
                reason = (
                    _ends_from(
                        move,
                        game.arena.layout.distance(rehearsed.path[-1], target.position),
                        aimed,
                    )
                    if rehearsed.path
                    else no_nearer
                )
                plain = _no_attack_charge_line(
                    aimed,
                    classic.no_foe_in_reach.format(reason=reason, weapon=wielding),
                )
        elif struck is None:
            reason = (
                classic.no_grapple
                if weapon is None
                else classic.no_foe_struck.format(weapon=wielding)
            )
            plain = classic.no_attack.format(line=plain, reason=reason)
    elif option == ClassicOption.MOVE:
        plain = (
            classic.move_toward.format(hexes=budget, aimed=aimed)
            if aimed
            else classic.move.format(hexes=budget)
        )
    elif option == ClassicOption.HALF_MOVE:
        # A grapple after it is an attack, so the move is not read as one
        # made without attacking (issue #146).
        grappling = rehearsed is not None and rehearsed.grapples
        toward, alone = (
            (classic.move_toward, classic.move)
            if grappling
            else (classic.half_move_toward, classic.half_move)
        )
        plain = (
            toward.format(hexes=budget, aimed=aimed)
            if aimed
            else alone.format(hexes=budget)
        )
    elif option == ClassicOption.DODGE:
        dice = game.rules.resolution.attack_dice_count(
            dodging=True, defending=False, ranged=True
        )
        if stands:
            how = _standing(no_nearer)
        elif aimed:
            how = classic.dodge_moving_toward.format(hexes=budget, aimed=aimed)
        else:
            how = classic.dodge_moving.format(hexes=budget)
        plain = classic.dodge.format(
            how=how,
            dice=_classic_roll(dice),
            plain_dice=_classic_roll(THREE_DICE),
        )
    elif option == ClassicOption.SHIFT_DEFEND:
        dice = game.rules.resolution.attack_dice_count(
            dodging=False, defending=True, ranged=False
        )
        plain = classic.shift_defend.format(
            dice=_classic_roll(dice), plain_dice=_classic_roll(THREE_DICE)
        )
    elif option in (ClassicOption.READY_WEAPON, ClassicOption.CHANGE_WEAPONS):
        # The weapon the engine takes up for this option, as it will enact it:
        # one of ``GameState.switch_choices``, which ``plan_for`` chooses from
        # (tarmar-engine #68, #69).
        taken = plan.ready if plan is not None else ""
        if taken == BARE_HANDS_CHOICE and weapon is not None:
            # Nothing else to take up: the weapon in hand is slung, still
            # carried, and the figure fights bare-handed.
            plain = classic.sling_weapon.format(weapon=weapon.name)
        elif option == ClassicOption.READY_WEAPON:
            plain = _ready_line(taken)
        else:
            plain = _change_line(taken)
            if weapon is not None:
                # The classic switch keeps the weapon put away carried (#170).
                cost = classic.slung.format(weapon=weapon.name)
    elif option == ClassicOption.PICK_UP:
        taken = plan.ready if plan is not None else ""
        plain = shared.pick_up.format(weapon=taken) if taken else classic.pick_up_any
        if weapon is not None:
            # Picking up drops the weapon in hand to the ground
            # (``GameState.pick_up_weapon``), as a Tarmar pick-up does.
            cost = _dropped(weapon.name)
    elif option == ClassicOption.STAND_UP:
        plain = shared.stand_up
    elif option == ClassicOption.CRAWL:
        plain = classic.crawl.format(hexes=budget)
    elif option == ClassicOption.DISENGAGE:
        plain = classic.disengage
    elif option == ClassicOption.HTH_ATTACK:
        # The foe the engine grapples, the weakest one a grapple may be begun
        # on (``classic.ai.attack_blow``).
        plain = classic.hth_attack.format(
            aimed=struck.name if struck is not None else aimed, grapple=grapple
        )
    elif option == ClassicOption.CAST and candidate.spell_key:
        offers = {
            (spell.id, subject.uid): invested
            for spell, subject, invested in classic_ai.castable_spells(game, figure)
        }
        spell_name = candidate.name.removeprefix(f"{classic_spec(option).name} ")
        plain = _cast_line(spell_name, aimed)
        invested = offers.get((candidate.spell_key, target.uid if target else ""))
        if invested is not None:
            cost = classic.cast_cost.format(strength=invested)
    elif option == ClassicOption.GO_PRONE:
        plain = classic.go_prone
    elif option == ClassicOption.KNEEL:
        plain = classic.kneel
    elif option == ClassicOption.DO_NOTHING:
        plain = classic.do_nothing
    elif option == ClassicOption.PASS:
        plain = classic.pass_turn
    else:
        plain = candidate.name.capitalize()
    if (
        rehearsed is not None
        and rehearsed.grapples
        and struck is not None
        and option not in _CLASSIC_STRIKES
        and option != ClassicOption.HTH_ATTACK
    ):
        # Bare hands grapple after a move, a hold or a change of weapons too,
        # and the line says so (issue #146).
        plain = classic.then_grapple.format(
            line=plain, struck=struck.name, grapple=grapple
        )
    return plain, cost


def _classic_strike_verbs() -> dict[ClassicOption, str]:
    """Each striking option's own sentence, in the menu's words."""
    shared, classic = _shared(), _classic()
    return {
        ClassicOption.ATTACK: shared.attack,
        ClassicOption.SHIFT_ATTACK: classic.shift_attack,
        ClassicOption.CHARGE_ATTACK: classic.charge,
        ClassicOption.MISSILE_ATTACK: shared.shoot,
        ClassicOption.ONE_LAST_SHOT: shared.last_shot,
    }


def _classic_strike_line(
    option: ClassicOption,
    target: Figure,
    rehearsed: _ClassicBlow,
    *,
    budget: int,
    wielding: str,
) -> str:
    """The line of a classic option that strikes, read off the attack the
    engine would declare after it (issues #56, #146).

    A weapon's blow names the foe it strikes and its odds; a grapple says it
    grapples, with no odds; an option that strikes nobody is the option's
    own sentence, which the caller says the reason for.

    Args:
        option: One of :data:`_CLASSIC_STRIKES`.
        target: The foe the option is aimed at.
        rehearsed: The option as the engine would carry it out.
        budget: The hexes the option may move.
        wielding: The weapon's words, or bare hands.
    """
    classic = _classic()
    aimed, struck, grapple = target.name, rehearsed.struck, classic.grapple_words
    charging = option == ClassicOption.CHARGE_ATTACK
    if struck is not None and rehearsed.grapples:
        if charging and struck is target:
            return classic.charge_grapple.format(
                aimed=aimed, hexes=budget, grapple=grapple
            )
        if charging:
            return classic.charge_grapple_another.format(
                aimed=aimed, hexes=budget, struck=struck.name, grapple=grapple
            )
        if option == ClassicOption.SHIFT_ATTACK:
            return classic.shift_grapple.format(struck=struck.name, grapple=grapple)
        return classic.hth_attack.format(aimed=struck.name, grapple=grapple)
    odds = _classic_strike(
        rehearsed.forecast,
        rehearsed.stop_shares,
        only_a_special_roll_hurts=rehearsed.only_a_special_roll_hurts,
    )
    if charging and struck is not None and struck is not target:
        return _joined_odds(
            classic.charge_another.format(
                aimed=aimed, hexes=budget, struck=struck.name, weapon=wielding
            ),
            odds,
        )
    verbs = _classic_strike_verbs()
    # A blow other than a charge names the foe it strikes, which may not be
    # the one it is aimed at; a charge's aim is where it goes, so it keeps it.
    named = struck.name if struck is not None and not charging else aimed
    return _joined_odds(
        verbs[option].format(aimed=named, hexes=budget, weapon=wielding), odds
    )


def describe_classic(
    game: GameState, figure: Figure, candidate: Candidate, *, ai_choice: bool
) -> DescribedCandidate:
    """One classic option as the turn panel draws it (issue #890)."""
    target = classic_figure_by_id(game, candidate.target_id)
    plain, cost = _classic_plain_line(game, figure, candidate, target)
    return DescribedCandidate(
        **_base_fields(candidate),
        ai_choice=ai_choice,
        plain=plain,
        cost=cost,
        target_name=target.name if target is not None else "",
        described=True,
    )


def player_menu(profile_name: str, state, actor) -> list[Candidate]:
    """The menu a seated player chooses from, every option described.

    Built here, from the live state, through the profile's own AI with every
    target (:func:`battle.profiles.decider_for` with ``every_target``), the
    one place a policy is paired with its magic rules: for a Tarmar figure
    the engine's every-target menu (tarmar-engine #21), each option given its
    plain line (:func:`describe`); for a classic figure, the engine's own
    menu with each option described from the classic state
    (:func:`describe_classic`, issue #890). Either way the AI's own pick, the
    decision's ``chosen``, is marked, since the menu may hold an option aimed
    elsewhere that scores above it. Every entry is a
    :class:`DescribedCandidate`; the list is typed as the engine's
    ``Candidate`` because it becomes a ``Decision``'s.

    Args:
        profile_name: The battle's rules profile.
        state: The live state the menu was built from.
        actor: The figure choosing.
    """
    advice = profiles.decider_for(profile_name, every_target=True)(state, actor)
    described = describe if profile_name == TARMAR_PROFILE else describe_classic
    return [
        described(state, actor, candidate, ai_choice=candidate is advice.chosen)
        for candidate in advice.candidates
    ]
