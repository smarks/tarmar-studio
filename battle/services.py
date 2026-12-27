"""Service layer: battle creation and the one-turn-per-request step.

``advance_turn`` is the deterministic-resume core: every turn's dice come
from ``Roller(seed=battle.seed + battle.turn_number)``, so re-running a
battle from any persisted state reproduces it exactly, and two battles with
the same seed and generation are identical event for event.
"""

from __future__ import annotations

import functools
import hashlib
import json
import logging
import random
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from types import SimpleNamespace
from typing import Any, Concatenate

from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone
from tarmar_engine.actions import CAST_OPTIONS, CRAFT_OPTION, base_option
from tarmar_engine.magic import (
    ChannelUnclassifiedSpell,
    MagicRules,
    casting_success_ceiling,
)
from tarmar_engine.movement import SHIFT_OPTIONS
from tarmar_engine.policy import Candidate
from tarmar_engine.spells import Spell
from tarmar_engine.weapons import missile_rate_from_note

from accounts.models import User
from bestiary.generation import (
    DIFFICULTY_BANDS,
    band_for_strength,
    catalog_queryset,
    in_band,
    pick_base,
)
from bestiary.models import CATEGORY_CHOICES, Beast
from characters import services as character_services
from characters.equipment import (
    board_can_fight_with,
    get_armour_tier,
    get_item,
    is_mounted_only,
    is_worn_armour,
)
from characters.equipment_rules import equipment_catalog, equipment_rules
from characters.equipment_service import mounted_only_refusal
from characters.magic import battle_loadout, current_mana, spell_mastery
from characters.models import (
    Character,
    board_can_seat_weapon,
    characters_visible_to,
)
from characters.services import FightReport, record_entry_into_play
from characters.skills import glossary_skill_level
from characters.weapon_skill import WEAPON_PARRY_SKILL, resolve_weapon_skill
from common.helpers import column_length
from common.roles import GAME_MASTER

from . import (
    agreement,
    control,
    magic_bounds,
    mounted_only,
    policy,
    profiles,
    push_menu,
    spell_aim,
    turn_menu,
    working_grants,
    workings,
)
from .access import (
    Actor,
    claimed_seat_q,
    decides_for,
    is_dm,
    seat_is_held,
)
from .adaptation import beast_attack, engine_gait_names, snapshot_beast
from .classic_adaptation import classic_state, spell_groups
from .engine import hexes
from .engine.state import (
    BattleState,
    CombatantState,
    WeaponState,
    bare_handed_damage,
)
from .generation import (
    ARCHETYPES,
    GeneratedCombatant,
    generate_character,
    stat_roller_for_slot,
)
from .magic_rules import CASTING_DICE, loaded_spell, magic_rules
from .models import (
    SEED_RANGE,
    SURRENDERED_KEY,
    VITALS_KEY,
    Battle,
    BattleCombatant,
    BattleDraft,
    BattleEvent,
)
from .persistence import (
    CLASSIC_PROFILE,
    PROFILE_CHOICES,
    SEAT_SNAPSHOT_FIELDS,
    TARMAR_PROFILE,
    dump_state,
    lobby_snapshot,
    store_seat,
    tarmar_state,
)
from .profiles import EVENTS_SO_FAR_KEY, PAUSED_BOARD_KEY
from .refusal_words import refusal_words
from .refusals import BattleRefusal, RosterChanged
from .signals import battle_ended
from .spells import get_spell
from .wording import game_master_name, listed, named_in, words

logger = logging.getLogger(__name__)


class DraftFieldError(BattleRefusal):
    """A refusal about one named field of the setup form (issue #711).

    "A battle needs a name" used to arrive as a bare ``ValueError`` and was
    drawn in a banner above the breadcrumb, while the empty field sat roughly
    1,200px below it, past the muster roll and a 239-option select. Carrying
    the field name lets the page put the sentence where the reader has to
    act. It stays a ``ValueError`` so every existing caller and test still
    catches what it always caught.

    Attributes:
        field: The form field the message belongs beside.
    """

    def __init__(self, message: str, *, field: str) -> None:
        super().__init__(message)
        self.field = field


# The §6 armour tiers from worst to best protection, for picking the
# governing tier when several pieces are worn.
_TIER_RANK = {"None": 0, "Light": 1, "Medium": 2, "Heavy": 3}

# The phase the victory line is filed under: the Tarmar turn's last phase,
# which is where a battle can actually end. A classic turn numbers its lines
# differently (battle.profiles.CLASSIC_LINE_PHASE) but the victory line is the
# app's own, not the engine's, so it keeps one home in both.
VICTORY_PHASE = 6

#: The payload keys that mark the battle's verdict line: the winning figure,
#: the winning team, or a stalemate. The Games Master's report finds the
#: verdict by them (``gm.battle_report``), and the log does not let the line
#: keep the last phase's banner on screen (``battle.log_lines``).
WINNER_KEY = "winner"
WINNING_TEAM_KEY = "winner_team"
STALEMATE_KEY = "stalemate"
VERDICT_KEYS = (WINNER_KEY, WINNING_TEAM_KEY, STALEMATE_KEY)

#: The payload key of the line that says a Game Master took figures' pools
#: from their records (:func:`resnapshot_pools`): the figures' row ids.
RESNAPSHOT_KEY = "resnapshot"

#: How many consecutive full turns may pass hurting nobody — no combatant's
#: pools lower at the turn's end than at its start, and no death or collapse —
#: before the battle is declared a stalemate rather than advanced forever
#: (#289: some AI-vs-AI matchups are unwinnable by construction, e.g. armour
#: whose stops exceed the opponent's best possible blow, or combatants that
#: can never reach each other). The width separates *slow* from *stuck*:
#: measured over the QA seeds that do finish, the longest quiet stretch a
#: real battle survives is 33 turns (classic seed 26251; classic seed 7
#: shows 31, most battles single digits), so 50 clears every observed
#: false positive with room to spare while still ending a provably stuck
#: battle within a page or two of log.
STALEMATE_TURNS = 50

MIN_COMBATANTS = 2
MAX_COMBATANTS = 12
DEFAULT_COMBATANTS = 6

# Team names live in ``BattleCombatant.team`` (max_length=50); everything
# that mints one — party imports, the setup page's new-team form — trims to
# fit. The headroom keeps a numbered variant ("... (2)") inside the column.
MAX_TEAM_NAME = 45

# The arena grows with the field so a big battle is not born engaged.
MIN_ARENA_RADIUS = 5


#: The catalog weapon DRAW DAGGER (u) readies (``WeaponState.hth_usable``).
#: The weapons that strike in hand-to-hand are the short ones, the dagger among
#: them, which the catalog's own ``length`` says (#369).
HTH_WEAPON_IDS: frozenset[str] = frozenset({"dagger"})


@dataclass(frozen=True)
class SeatedArms:
    """Every weapon a character brings to the board, as the engine holds them.

    Attributes:
        weapon: The weapon in hand, or bare hands.
        skill_level: The effective Weapon-skill level with ``weapon``.
        spare_weapons: The other usable weapons carried outside the pack, in
            inventory order, one per piece: what READY WEAPON (e), CHANGE
            WEAPON (m) and DRAW DAGGER (u) take up. A packed weapon is slung
            away (``Character._held_index``) and is not among them.
        weapon_skills: The effective Weapon-skill level with every catalog
            weapon the board can seat that the character's skills reach, by
            catalog id: the ones carried, and any one picked up off the field
            mid-fight (PICK UP WEAPON, q), so each is used at the level the
            sheet's resolver gives. A weapon missing from the map is level 0
            to the engine, which is what the resolver gives it too.
    """

    weapon: WeaponState
    skill_level: int
    spare_weapons: tuple[WeaponState, ...]
    weapon_skills: dict[str, int]


def _catalog_weapon(item_id: str) -> WeaponState:
    """The engine's copy of one catalog weapon :func:`board_can_seat_weapon` passed.

    A missile weapon is one of the loaded canon's Missile classes (issue #75).
    Its rate of fire is read off its weapons.md Notes cell by the engine's own
    parser (``tarmar_engine.weapons.missile_rate_from_note``), so the numbers
    are never retyped here (#781).

    Its length is the catalog's (#369). A weapon the catalog gives none, a bow
    or any weapon of a canon that has no lengths, keeps the engine's default.
    """
    item_data = get_item(item_id) or {}
    weapon_class = str(item_data.get("weapon_class"))
    is_missile = weapon_class in equipment_rules().missile_classes
    rate = missile_rate_from_note(item_data.get("notes") if is_missile else None)
    return WeaponState(
        item_id=item_id,
        name=item_data.get("name", item_id),
        weapon_class=weapon_class,
        damage=str(item_data.get("damage")),
        str_req=item_data.get("str_req") or 0,
        is_missile=is_missile,
        is_thrown=bool(item_data.get("throwable")),
        hth_usable=item_id in HTH_WEAPON_IDS,
        two_handed=bool(item_data.get("two_handed")),
        length=item_data.get("length") or WeaponState.length,
        double_shot_dex=rate.double_shot_dex,
        reload_turns=rate.reload_turns,
        quick_reload_dex=rate.quick_reload_dex,
        quick_reload_turns=rate.quick_reload_turns,
    )


def _weapon_skill_levels(character: Character) -> dict[str, int]:
    """The board level with every seatable catalog weapon, where it is above 0.

    Read through :func:`resolve_weapon_skill`, the one answer to "which
    skill, at what bonus" for the board and the sheet's attack panel (issue
    #753); the engine adds a flat bonus per level, so a half transfer is
    seated as the halved level. Every catalog weapon is priced, not only the
    ones carried, because a figure may pick one up off the field (#780).
    Levels of 0 are left out: the engine reads a missing weapon as 0.
    """
    levels: dict[str, int] = {}
    for item_id in equipment_catalog().weapons:
        if not board_can_fight_with(item_id):
            continue
        level = resolve_weapon_skill(character.skills, item_id).effective_level
        if level:
            levels[item_id] = level
    return levels


def _seated_arms(character: Character) -> SeatedArms:
    """The weapon in hand, the weapons carried, and the skill with each.

    The weapon in hand is the sheet's (issue #846) when the board can seat
    it; otherwise the first usable catalog weapon in inventory, as before.
    Every other usable weapon carried outside the pack, and every further
    piece of a stack ("2 daggers"), is a spare. A character with no usable
    weapon fights bare-handed: the rules have no bare-handed skill (#815,
    #867), so bare hands are seated at level 0, and the engine's HTH strike
    ignores the striker's skill.

    Raises:
        ValueError: A character with no weapon and no recorded STR, whose
            bare-handed damage cannot be priced (issue #630).
    """
    equipment = list(character.equipment or [])
    starts_with = character.fight_weapon_index
    if starts_with is not None:
        equipment.insert(0, equipment.pop(starts_with))
    readied: WeaponState | None = None
    spares: list[WeaponState] = []
    weapon_skills = _weapon_skill_levels(character)
    for item in equipment:
        # The same test the sheet's default weapon in hand uses (#846), which
        # leaves out a mounted-only weapon no Game Master has readied (#372).
        if not board_can_seat_weapon(item):
            continue
        item_id = item["item_id"]
        if readied is not None and item.get("in_pack"):
            continue
        pieces = max(1, int(item.get("quantity") or 1))
        if readied is None:
            readied = _catalog_weapon(item_id)
            pieces -= 1
        spares.extend(_catalog_weapon(item_id) for _piece in range(pieces))
    if readied is not None:
        return SeatedArms(
            weapon=readied,
            skill_level=weapon_skills.get(readied.item_id, 0),
            spare_weapons=tuple(spares),
            weapon_skills=weapon_skills,
        )
    # Bare-handed damage is priced from STR, which an incomplete character
    # does not have (issue #630). Only complete characters are ever seated,
    # so this states the contract rather than inventing a value.
    strength = character.effective_strength
    if strength is None:
        raise ValueError(
            f"{character.name} is not complete: {', '.join(character.missing_parts)}"
        )
    return SeatedArms(
        weapon=WeaponState(damage=bare_handed_damage(strength)),
        skill_level=0,
        spare_weapons=(),
        # A figure that starts bare-handed may still pick a weapon up, and
        # swings it at the sheet's level (review of the pin).
        weapon_skills=weapon_skills,
    )


@dataclass(frozen=True)
class SeatedGaits:
    """A character's gait distances as the engine reads them (0 = barred).

    Attributes:
        walk: Walk hexes.
        jog: Jog hexes; a figure barred from jogging charges and dodges at
            its walk (movement.md, "Jog or less").
        run: Run hexes, 0 when armour or load forbids running.
        sprint: Sprint hexes, 0 when armour or load forbids sprinting.
    """

    walk: int
    jog: int
    run: int
    sprint: int


def _seated_gaits(character: Character) -> SeatedGaits:
    """The sheet's gaits, with a barred gait seated as 0 (#778, #818).

    The sheet shows a gait armour or load forbids as n/a (armor-and-shields.md:
    chainmail and heavier "Cannot Run or Sprint", leather "Cannot Sprint";
    movement.md: a Medium load likewise), and the engine bars a gait whose
    distance is 0. The seat used to floor Run at the Jog or Walk distance, so
    a figure in chainmail ran anyway. Walk and Jog keep their floors: Walk at
    1 hex, since movement.md's fixed "Walk (slow)" still moves a figure whose
    formula reaches 0, and Jog at the Walk distance, since the engine's policy
    reads ``move_jog`` for a charge's reach and a figure that may not jog
    charges at its walk (tarmar-engine#17).

    The sheet's gaits are the loaded canon's, each seated as the engine gait
    in its place (:func:`battle.adaptation.engine_gait_names`, issue #75).
    """
    distances = character.gait_distances
    canon_gaits = engine_gait_names()
    walk = distances[canon_gaits["walk"]] or 1
    return SeatedGaits(
        walk=walk,
        jog=distances[canon_gaits["jog"]] or walk,
        run=distances[canon_gaits["run"]] or 0,
        sprint=distances[canon_gaits["sprint"]] or 0,
    )


def _armour_tier(character: Character) -> str:
    """The governing armour tier among the armour pieces worn.

    Worn is equipped and not in the pack, the sheet's reading
    (:func:`characters.equipment.is_worn_armour`, issue #869).
    """
    best = "None"
    for item in character.equipment or []:
        if not is_worn_armour(item):
            continue
        tier = get_armour_tier(item.get("item_id", ""))
        if tier and _TIER_RANK.get(tier, 0) > _TIER_RANK[best]:
            best = tier
    return best


def _channel_skill_levels(character: Character) -> dict[str, int]:
    """The general skills the canon's Channel rules read, at the record's levels.

    A canon's ``channel.derivations`` may name, as a kind of magic's
    ``source_skill``, the general skill whose level that kind's Channel
    derives from (issue #960). Each one named is read off the record by its
    glossary name; the system check (``battle.checks``) holds a canon to
    names the glossary has. A skill held at no level carries no key, and the
    engine reads a missing skill at level 0. Only the record sets the level:
    the sheet's rules govern it, and nothing at the table writes it.

    Args:
        character: The character being seated.

    Returns:
        ``{skill key: level}`` for the Channel skills the character holds;
        empty when the canon bounds no casting by Channel.
    """
    channel = magic_rules().channel
    if channel is None:
        return {}
    levels: dict[str, int] = {}
    for derivation in channel.derivations.values():
        if derivation.source_skill is None:
            continue
        level = glossary_skill_level(character.skills, derivation.source_skill)
        if level:
            levels[derivation.source_skill] = level
    return levels


def snapshot_character(
    character: Character,
    combatant_id: int,
    *,
    display_name: str,
    archetype: str,
    spells: tuple[str, ...],
    mana: int,
    position: tuple[int, int] = (0, 0),
    facing: int = 0,
) -> CombatantState:
    """Freeze one Character row into the engine's combatant state.

    The shared core behind :func:`snapshot_combatant` (generated rosters)
    and lobby seat claims (#250), which snapshot a player's chosen or
    generated character position-free — the lobby's start deals positions.
    """
    arms = _seated_arms(character)
    gaits = _seated_gaits(character)
    fatigue, body = character.pools()
    # A character arrives as hurt as their record says (issue #751): the
    # rules keep damage until it is healed, so a fight begins from the pools
    # the last one left. pools() has refused an incomplete character, so
    # both are known here.
    current_fatigue = fatigue - character.fatigue_damage
    current_body = body - character.body_damage
    # pools() has already refused an incomplete character; this narrows the
    # five attributes it does not cover, which are None for the same row
    # (issue #630) rather than the zeroes they used to read.
    strength = character.effective_strength
    protection = character.board_protection
    dexterity = protection.dexterity
    intelligence = character.effective_intelligence
    wisdom = character.effective_wisdom
    constitution = character.effective_constitution
    # movement.md's modifier, read by the HTH entry condition "has a lower
    # movement modifier than you" (#823).
    movement_modifier = character.movement_modifier
    if (
        strength is None
        or dexterity is None
        or intelligence is None
        or wisdom is None
        or constitution is None
        or movement_modifier is None
    ):  # pragma: no cover - pools() raised
        raise ValueError(
            f"{character.name} is not complete: {', '.join(character.missing_parts)}"
        )
    # A spell's mastery is the character's skill level in it, on the ladder
    # every skill climbs (spell-mastery.md), so the grapple rules' mastery and
    # Channel's spell level are one reading of the record (issue #960). A
    # seated spell the record holds no points in is in neither map, and the
    # engine reads the two differently: mastery 1, Channel's level 0.
    seated_spell_levels = spell_mastery(character, spells)
    return CombatantState(
        combatant_id=combatant_id,
        name=display_name,
        archetype=archetype,
        strength=strength,
        dexterity=dexterity,
        intelligence=intelligence,
        wisdom=wisdom,
        constitution=constitution,
        max_fatigue=fatigue,
        max_body=body,
        fatigue=current_fatigue,
        body=current_body,
        # Either pool at or below 0 fells a combatant, as the engine's
        # reactions judge it once damage lands; a character already down
        # comes onto the board down.
        conscious=current_fatigue > 0 and current_body > 0,
        q=position[0],
        r=position[1],
        facing=facing,
        weapon=arms.weapon,
        weapon_skill_level=arms.skill_level,
        spare_weapons=list(arms.spare_weapons),
        weapon_skills=arms.weapon_skills,
        armour_tier=_armour_tier(character),
        stops=protection.stops,
        # The shield carried ready, whatever is in hand: the engine decides
        # when it counts. A held figure loses its stops, and beside a weapon
        # that takes both hands it gives and costs nothing (Spencer's rulings
        # of 2026-12-15, #372 and #373).
        shield_bonus=protection.shield_bonus,
        shield_stops=protection.shield_stops,
        shield_dex_penalty=protection.shield_dex_penalty,
        # Weapon Parry adds to a Defend (Spencer's ruling of 2026-12-15, #372).
        weapon_parry_level=glossary_skill_level(character.skills, WEAPON_PARRY_SKILL),
        move_walk=gaits.walk,
        move_jog=gaits.jog,
        move_run=gaits.run,
        move_sprint=gaits.sprint,
        movement_modifier=movement_modifier,
        max_mana=mana,
        # Spent mana stays spent between fights, as wounds do (coordinator's
        # ruling; Spencer may overrule): a caster arrives with what is left.
        mana=min(mana, current_mana(character)),
        # So does mana borrowed and not paid back (tarmar-engine #28): the
        # caster's next fight starts owing it.
        debt=character.mana_owed,
        spells=list(spells),
        spell_mastery=seated_spell_levels,
        spell_skill_levels=dict(seated_spell_levels),
        skill_levels=_channel_skill_levels(character),
    )


def snapshot_combatant(
    generated: GeneratedCombatant,
    combatant_id: int,
    position: tuple[int, int],
    facing: int,
) -> CombatantState:
    """Freeze one generated Character into the engine's combatant state."""
    return snapshot_character(
        generated.character,
        combatant_id,
        display_name=generated.display_name,
        archetype=generated.archetype,
        spells=generated.spells,
        mana=generated.mana,
        position=position,
        facing=facing,
    )


def starting_positions(count: int, arena_radius: int) -> list[tuple[int, int]]:
    """Evenly spaced hexes on the arena's outer ring."""
    rim = hexes.ring(arena_radius - 1)
    step = len(rim) / count
    return [rim[int(index * step) % len(rim)] for index in range(count)]


def seatable_characters(user):
    """The saved characters ``user`` may seat as combatants in a battle.

    The characters visibility rule (their own; all of them for a DM/admin)
    narrowed to the living — a dead or soft-deleted character does not
    fight. Both the setup page's picker and ``create_battle``'s validation
    ask here, so what is offered and what is accepted cannot drift apart.

    A guest has none: they cannot choose from saved characters at all
    (issue #305). ``user`` is ``None`` for a guest, and
    ``characters_visible_to`` independently answers "nothing" for anyone
    without an account, so neither side of the pair can drift into
    offering one.
    """
    if user is None:
        return Character.objects.none()
    # Only a complete character can fight (issue #571): the rules need all
    # six attributes and the Fatigue roll.
    return characters_visible_to(user).playable().filter(is_alive=True)


def claimable_characters(user):
    """The characters ``user`` may bring to a lobby seat: their OWN living ones.

    Stricter than :func:`seatable_characters` on purpose — a DM seats any
    character they can see when building a battle, but a seat in someone's
    lobby is claimed with your own character only. A guest has none — the
    same rule as above, reached from the other side.
    """
    if user is None:
        return Character.objects.none()
    return seatable_characters(user).filter(user=user)


def resolve_beasts(
    *,
    slugs: tuple[str, ...] = (),
    random_count: int = 0,
    category: str = "",
    difficulty: str = "",
    random_specs: tuple[tuple[str, str], ...] = (),
    rng: random.Random,
) -> list[Beast]:
    """The Beast rows joining a battle: chosen by slug, then random picks.

    Random picks reuse ``bestiary.generation.pick_base`` with the battle's
    seeded ``rng``, so the same seed drafts the same beasts. Repeats are
    allowed (two wolves are a pack). ``random_count`` draws share one
    ``category``/``difficulty`` filter (the classic form's shape);
    ``random_specs`` carries one ``(category, difficulty)`` pair per draw
    (the setup builder's shape, where each added random beast keeps its own
    filter). Both may be empty; both feed the same picker in order.

    Raises:
        Beast.DoesNotExist: for an unknown slug or an unmatchable filter.
        ValueError: for an unknown difficulty band (from ``pick_base``).
    """
    beasts = [Beast.objects.get(slug=slug) for slug in slugs]
    specs = tuple((category, difficulty) for _ in range(random_count)) + tuple(
        random_specs
    )
    for pick_category, pick_difficulty in specs:
        beasts.append(
            pick_base(
                category=pick_category or None,
                difficulty=pick_difficulty or None,
                rng=rng,
            )
        )
    return beasts


def numbered_name(name: str, occurrence: int) -> str:
    """A repeated figure's display name: the first keeps the bare name.

    The one place the number's shape is written, "Cougar (2)" (issue #187):
    the board's rosters and the adventure dashboard's monsters (tarmar-studio
    #427) both number their repeats with it.

    Args:
        name: The species' name.
        occurrence: Which of that name this is, counted from 1.
    """
    return name if occurrence == 1 else f"{name} ({occurrence})"


def _beast_display_names(beasts: list[Beast]) -> list[str]:
    """Unique display names: a repeated pick gets a parenthesized number.

    Beasts keep their species name — only duplicates are disambiguated, as
    "Cougar (2)" (issue #187).
    """
    counts: dict[str, int] = {}
    names = []
    for beast in beasts:
        counts[beast.name] = counts.get(beast.name, 0) + 1
        names.append(numbered_name(beast.name, counts[beast.name]))
    return names


def _record_crossing(battle: Battle, roster) -> list[BattleEvent]:
    """File what crossing into classic rules cost this roster, as events.

    A studio character does not become a classic figure for free: a weapon
    with no counterpart in the classic table is swapped for the nearest one
    it can wield, and a caster arrives with a classic wizard's spells rather
    than its own (the spell-canon ruling makes melee's suite classic-only,
    so nothing of the studio's magic crosses — the caster is rebuilt, not
    translated). Both are worth knowing and neither should be a banner that
    vanishes — they go in the battle log, where they stay as long as the
    battle does. They are the battle's setup, not turn 1's play, so they
    carry :attr:`BattleEvent.SETUP_TURN` and the log heads them apart
    (tarmar-studio #351). Each note's payload carries ``{"crossing": true}``, and
    :func:`restart_battle` keeps the marked rows when it clears the rest of
    the log (#288). They cannot be *rewritten* at restart because the
    pre-crossing roster they describe is not persisted — a battle created
    without a lobby stores no per-row snapshots, only the post-crossing
    ``initial_state_json`` — so preservation is the whole contract.

    Returns:
        The events written, in order (empty when nothing was lost).
    """
    notes: list[str] = []
    said = words().services
    if roster.disarmed:
        notes.append(said.re_armed.format(names=listed(roster.disarmed)))
    if roster.wizards:
        notes.append(said.no_spell_crosses.format(names=listed(roster.wizards)))
    if roster.unspelled:
        notes.append(said.reach_no_spell.format(names=listed(roster.unspelled)))
    return BattleEvent.objects.bulk_create(
        BattleEvent(
            battle=battle,
            # Filed before any turn is played: the battle's setup (#351),
            # which the log heads apart from turn 1's play.
            turn=BattleEvent.SETUP_TURN,
            phase=profiles.CLASSIC_LINE_PHASE,
            sequence=index,
            event_type=BattleEvent.INFO,
            actor="",
            # The marker restart_battle preserves these rows by (#288). A
            # classic turn's own log lines share every other field's shape,
            # so the payload is the one place the notes can say what they are.
            payload={"crossing": True},
            message=note,
        )
        for index, note in enumerate(notes)
    )


def _playable_state(battle: Battle, state: BattleState):
    """The state this battle actually plays under, and its crossing log.

    A Tarmar battle plays the state it was built with. A classic battle
    crosses that roster into classic figures — so this is where the two
    doors into a playable battle meet: creation with no lobby
    (:func:`create_battle`) and a lobby closing over its settled seats
    (:func:`_start_locked`). Both hand over a Tarmar ``BattleState`` and get
    back whatever the battle's own profile plays, with what the crossing
    cost filed as setup events by :func:`_record_crossing`.

    Written as one function on purpose: a second copy of the crossing in the
    lobby path is how the two would drift apart.
    """
    if battle.rules_profile != CLASSIC_PROFILE:
        return state
    # The roster crosses over as a whole: classic seats figures on its own
    # rectangular arena, so the Tarmar positions dealt above are replaced
    # rather than translated.
    playable, roster = classic_state(state.combatants, seed=battle.seed)
    _record_crossing(battle, roster)
    return playable


def standing_sides(
    profile: profiles.BattleProfile, survivors: list
) -> set[tuple[str, str]]:
    """The sides still standing, for the last-team-standing check (#275).

    A teamless combatant is its own team of one, so a free-for-all battle
    ends exactly where it always did — one survivor left. A team and a
    combatant of one are told apart by the key's kind, not by its text
    (#930): a team's name is free text, so a team named ``"solo:7"`` or
    ``"7"`` must never be the same side as the teamless combatant in row 7.

    Args:
        profile: The battle's rules profile, which reads each actor's team
            and row id.
        survivors: The actors still able to fight.

    Returns:
        One ``("team", name)`` or ``("solo", row id)`` key per side standing.
    """
    sides: set[tuple[str, str]] = set()
    for actor in survivors:
        team = profile.actor_team(actor)
        sides.add(("team", team) if team else ("solo", str(profile.actor_id(actor))))
    return sides


def _team_at(teams: tuple[str, ...], index: int) -> str:
    """The team tag for slot ``index`` — empty (free-for-all) past the end."""
    return teams[index] if index < len(teams) else ""


def _subset_of_roster(
    argument: str, named_ids: tuple[int, ...], character_ids: tuple[int, ...]
) -> frozenset[int]:
    """``named_ids`` as a set, checked to name only characters on the roster.

    Args:
        argument: The :func:`create_battle` argument ``named_ids`` came in, for
            the error.
        named_ids: Character ids the caller singles out.
        character_ids: The characters on the roster.

    Returns:
        ``named_ids`` as a frozenset.

    Raises:
        ValueError: ``named_ids`` names a character not in ``character_ids``,
            a caller's mistake rather than anything a user can do.
    """
    named = frozenset(named_ids)
    strays = named - set(character_ids)
    if strays:
        raise ValueError(
            f"{argument} names characters not in character_ids: {sorted(strays)}"
        )
    return named


def _slots_in_range(argument: str, slots: tuple[int, ...], size: int) -> frozenset[int]:
    """``slots`` as a set, checked to index only figures that exist.

    Args:
        argument: The :func:`create_battle` argument ``slots`` came in, for
            the error.
        slots: Indexes the caller singles out.
        size: How many figures of that kind the roster has.

    Returns:
        ``slots`` as a frozenset.

    Raises:
        ValueError: a slot outside ``range(size)``, a caller's mistake rather
            than anything a user can do.
    """
    named = frozenset(slots)
    strays = sorted(slot for slot in named if not 0 <= slot < size)
    if strays:
        raise ValueError(f"{argument} names no figure at {strays} of {size}")
    return named


def _mode_for(by_hand: bool) -> str:
    """The mode a new figure is created with: a person's, or the AI's."""
    return control.MANUAL if by_hand else control.AUTOMATIC


@transaction.atomic
def create_battle(
    user,
    *,
    guest_key: str = "",
    name: str,
    count: int = DEFAULT_COMBATANTS,
    seed: int | None = None,
    archetypes: tuple[str, ...] = ARCHETYPES,
    beast_slugs: tuple[str, ...] = (),
    beast_count: int = 0,
    beast_category: str = "",
    beast_difficulty: str = "",
    random_beast_specs: tuple[tuple[str, str], ...] = (),
    character_ids: tuple[int, ...] = (),
    seated_character_ids: tuple[int, ...] = (),
    manual_character_ids: tuple[int, ...] = (),
    manual_fighter_slots: tuple[int, ...] = (),
    manual_beast_slots: tuple[int, ...] = (),
    player_seats: int = 0,
    auto_start: bool = False,
    rules_profile: str = TARMAR_PROFILE,
    fighter_teams: tuple[str, ...] = (),
    character_teams: tuple[str, ...] = (),
    beast_teams: tuple[str, ...] = (),
    seat_teams: tuple[str, ...] = (),
    writes_to_records: bool | None = None,
    keep_generated: bool = True,
) -> Battle:
    """Create a battle: generate combatants and beasts, snapshot the state.

    ``count`` characters are generated; ``beast_slugs`` name specific catalog
    beasts and ``beast_count`` (optionally filtered by ``beast_category`` /
    ``beast_difficulty``) drafts random ones, drawn deterministically from
    the battle seed (``random_beast_specs`` is the per-draw-filter spelling
    of the same thing — see :func:`resolve_beasts`). Character display names
    draw from the same seeded roster RNG — after the beast picks, so those
    keep their historical stream — and each generated character rolls its
    attributes through its own seed, derived per roster slot by
    :func:`~battle.generation.stat_roller_for_slot`. The whole roster is
    therefore a function of the seed: the same names, the same beasts, and
    the same characters down to their rolled ST/DX/IQ and the weapons those
    decide (#261). Names are unique across the battle's characters and
    beasts.

    ``character_ids`` seat saved characters (#270): each must be one ``user``
    may seat (:func:`seatable_characters` — their own, or any living
    undeleted character for a DM), and each is snapshotted here, at seat
    time, exactly as a lobby claim snapshots (#252) — the battle plays the
    copy. Whether the fight's wounds and deaths are written back to those
    rows is ``writes_to_records`` (issues #750, #751): given explicitly by a
    Games Master session's fight, and otherwise true only for a battle a
    Game Master makes. A player's own battle writes nothing to any record;
    and another player's public character, seated by someone who is not a
    Game Master, fights only as a copy (``is_saved_character`` false) so no
    path can write to a record that is not theirs.

    ``seated_character_ids``, a subset of ``character_ids``, are the saved
    characters whose owners sit in them from the start, as a lobby claim
    seats a player (:func:`claim_seat`): the seat is the owner's account. A
    held seat is what the seat rules read (:func:`battle.access.plays`,
    :func:`battle.access.decides_for`): the card names the owner, the awaited
    menu is theirs, and a Game Master keeps the override (#237). Three
    callers pass it: the full setup, for the maker's own characters
    (:func:`draft_create_kwargs`, #252), and so the quick start, which builds
    through it (#202); and a Games Master session's fight, for its party's
    characters (#853).

    A seat says who plays a figure, not how: ``manual_character_ids``, also a
    subset of ``character_ids``, are the figures played by hand (#308);
    ``manual_fighter_slots`` (indexes into the generated fighters) and
    ``manual_beast_slots`` (indexes into the combined beast order, slugs then
    random specs, as :func:`resolve_beasts` draws them) say the same of the
    other kinds. Every other figure is the AI's. Each row's mode is written
    at its creation, so the log opens with no change of control (#202
    review), and there is no battle-wide mode to follow (#337). Seat and
    mode are separate on Spencer's ruling of 2026-12-08 (#252): a held seat
    the AI plays is still its holder's. Nobody but a Game Master may play
    another player's character by hand without its owner in the seat: that
    character is its owner's or the AI's (#337).

    ``keep_generated`` False rolls the generated fighters without saving a
    ``Character`` row for them, as a guest's are (#305): a Games Master
    session's fight builds its foes that way (#787), since they are the Game
    Master's figures, not characters on the player's list.

    ``player_seats`` > 0 creates an *open* battle (#250): that many
    claimable seats join the roster, the battle starts life as a lobby, and
    the engine state is built by :func:`start_battle` once the seats are
    settled — until then combatants carry position-free snapshots on their
    rows instead of a shared ``state_json``. A lobby works under either
    profile (#251): the per-row snapshot is the same dataclass whichever
    rules the battle will be fought under, and the crossing waits for the
    roster to settle rather than running over seats nobody has taken.

    The ``*_teams`` tuples (#275) tag combatants with team names, aligned
    slot by slot with their kind's own argument: ``fighter_teams`` with the
    generated slots, ``character_teams`` with ``character_ids``,
    ``beast_teams`` with the combined beast order (slugs first, then random
    specs — :func:`resolve_beasts`'s order), ``seat_teams`` with the open
    seats. A short (or absent) tuple leaves the remaining slots
    free-for-all, so every pre-team call site is unchanged. The tag lands
    on the ``BattleCombatant`` row and in the engine snapshot; teammates
    are never offered as targets and victory is last team standing (a
    teamless combatant is its own team of one).

    ``rules_profile`` picks which rules the battle is fought under (#251).
    The roster is generated identically either way — the same characters, the
    same beasts, from the same seed — and then either snapshotted as Tarmar
    state or crossed into classic figures by
    :func:`battle.classic_adaptation.classic_state`, whose losses (a weapon
    with no classic twin, a caster's spells) are filed as setup events
    rather than announced and forgotten.

    Raises:
        ValueError: when the combined field size is out of bounds, the
            difficulty band is unknown, a character is not seatable by this
            user (or named twice), a manual slot names no figure, a player
            would seat another account in one of their characters, or the
            profile is one this app cannot persist.
        Beast.DoesNotExist: for an unknown beast slug or unmatchable filter.

    ``user`` is ``None`` for a guest's battle (issue #305), and then
    ``guest_key`` stamps who made it. Two things follow, both of them the
    guest rules rather than incidental: ``character_ids`` must be empty
    (a guest cannot seat saved characters), and the generated fighters are
    rolled without being persisted as ``Character`` rows (a guest cannot
    save characters) — so their combatants carry an engine snapshot and no
    provenance FK. See ``battle.generation.generate_character``.
    """
    if user is None and character_ids:
        raise BattleRefusal(refusal_words().services.guest_saved_characters)
    if rules_profile not in dict(PROFILE_CHOICES):
        raise ValueError(
            f"unknown rules profile {rules_profile!r}: this app can run "
            f"{', '.join(sorted(dict(PROFILE_CHOICES)))}"
        )
    if len(set(character_ids)) != len(character_ids):
        raise BattleRefusal(refusal_words().services.character_twice)
    # Read under a row lock, held until the battle commits: a character
    # soft-deleted on its sheet while it is being seated would otherwise
    # leave a seat for a deleted character (#467). Locked, one waits for the
    # other: this finds the character gone and refuses it, or the delete
    # waits for the battle (``CharacterQuerySet.locked``).
    seatable = seatable_characters(user).locked().in_bulk(character_ids)
    missing = [str(pk) for pk in character_ids if pk not in seatable]
    if missing:
        raise BattleRefusal(
            refusal_words().services.not_seatable_characters.format(
                ids=", ".join(missing)
            )
        )
    picked_characters = [seatable[pk] for pk in character_ids]
    seated = _subset_of_roster(
        "seated_character_ids", seated_character_ids, character_ids
    )
    hand_played = _subset_of_roster(
        "manual_character_ids", manual_character_ids, character_ids
    )
    game_master = is_dm(user)
    if not game_master and any(
        character.pk in seated and character.user_id != getattr(user, "pk", None)
        for character in picked_characters
    ):
        # Players are held to the rules (Spencer's #252 ruling 3, kept by
        # #337): a player's battle fights another player's character as a
        # copy and seats nobody else in it. Only a Game Master may seat a
        # character's owner in his battle.
        raise BattleRefusal(refusal_words().services.not_yours_to_seat)
    if seed is None:
        seed = random.randrange(SEED_RANGE)
    roster_rng = random.Random(seed)
    beasts = resolve_beasts(
        slugs=beast_slugs,
        random_count=beast_count,
        category=beast_category,
        difficulty=beast_difficulty,
        random_specs=random_beast_specs,
        rng=roster_rng,
    )
    hand_played_fighters = _slots_in_range(
        "manual_fighter_slots", manual_fighter_slots, count
    )
    hand_played_beasts = _slots_in_range(
        "manual_beast_slots", manual_beast_slots, len(beasts)
    )
    total = count + len(picked_characters) + len(beasts) + player_seats
    if not MIN_COMBATANTS <= total <= MAX_COMBATANTS:
        raise BattleRefusal(
            refusal_words().services.combatant_count.format(
                fewest=MIN_COMBATANTS, most=MAX_COMBATANTS, total=total
            )
        )
    is_lobby = player_seats > 0
    arena_radius = max(MIN_ARENA_RADIUS, total)
    battle = Battle.objects.create(
        name=name,
        seed=seed,
        created_by=user,
        guest_key=guest_key if user is None else "",
        status=Battle.STATUS_LOBBY if is_lobby else Battle.STATUS_SETUP,
        auto_start=auto_start and is_lobby,
        rules_profile=rules_profile,
        # Coordinator's ruling under the standing rule (#750/#751); Spencer
        # may overrule. See the docstring.
        writes_to_records=(
            game_master if writes_to_records is None else writes_to_records
        ),
    )
    positions = starting_positions(total, arena_radius)
    state = BattleState(arena_radius=arena_radius)
    display_names = _beast_display_names(beasts)
    used_names = set(display_names)
    # Reserve the picked characters' names before any generation, so a
    # generated fighter redraws around "Aldwin" rather than the player's
    # actual character arriving as "Aldwin (2)".
    picked_names = []
    for character in picked_characters:
        picked_name = _numbered_variant(character.name, used_names)
        used_names.add(picked_name)
        picked_names.append(picked_name)
    for index in range(count):
        generated = generate_character(
            user if keep_generated else None,
            name,
            index,
            archetypes,
            rng=roster_rng,
            used_names=used_names,
            stats_roller=stat_roller_for_slot(seed, index),
            # Gear a figure's STR can bear is a Tarmar rule (#883); a classic
            # figure's move comes from its armour alone.
            within_load=rules_profile != CLASSIC_PROFILE,
        )
        combatant = BattleCombatant.objects.create(
            battle=battle,
            # A guest's fighter was never saved, so there is no row to
            # point at — the snapshot below is the whole figure (#305).
            character=generated.character if generated.character.pk else None,
            display_name=generated.display_name,
            team=_team_at(fighter_teams, index),
            control_mode=_mode_for(index in hand_played_fighters),
        )
        position = positions[index]
        facing = hexes.direction_towards(position, (0, 0))
        snapshot = snapshot_combatant(generated, combatant.id, position, facing)
        snapshot.team = combatant.team
        if is_lobby:
            store_seat(combatant, snapshot)
            combatant.save(update_fields=SEAT_SNAPSHOT_FIELDS)
        state.combatants.append(snapshot)
    for picked_index, character in enumerate(picked_characters):
        display_name = picked_names[picked_index]
        combatant = BattleCombatant.objects.create(
            battle=battle,
            character=character,
            display_name=display_name,
            # Someone else's public character is fought as a copy unless a
            # Game Master seats it: the record is its owner's.
            is_saved_character=game_master
            or (user is not None and character.user_id == user.pk),
            team=_team_at(character_teams, picked_index),
            player_id=character.user_id if character.pk in seated else None,
            control_mode=_mode_for(character.pk in hand_played),
        )
        position = positions[count + picked_index]
        facing = hexes.direction_towards(position, (0, 0))
        # The character's own spells and Mana Pool (issue #755), so a
        # player's caster casts on the board and in /fight.
        loadout = battle_loadout(character)
        snapshot = snapshot_character(
            character,
            combatant.id,
            display_name=display_name,
            archetype="adventurer",
            spells=loadout.spells,
            mana=loadout.mana,
            position=position,
            facing=facing,
        )
        snapshot.team = combatant.team
        if is_lobby:
            store_seat(combatant, snapshot)
            combatant.save(update_fields=SEAT_SNAPSHOT_FIELDS)
        state.combatants.append(snapshot)
    for beast_index, (beast, display_name) in enumerate(
        zip(beasts, display_names, strict=True)
    ):
        combatant = BattleCombatant.objects.create(
            battle=battle,
            beast=beast,
            display_name=display_name,
            team=_team_at(beast_teams, beast_index),
            control_mode=_mode_for(beast_index in hand_played_beasts),
        )
        position = positions[count + len(picked_characters) + beast_index]
        facing = hexes.direction_towards(position, (0, 0))
        snapshot = snapshot_beast(beast, combatant.id, display_name, position, facing)
        snapshot.team = combatant.team
        if is_lobby:
            store_seat(combatant, snapshot)
            combatant.save(update_fields=SEAT_SNAPSHOT_FIELDS)
        state.combatants.append(snapshot)
    for seat_index in range(player_seats):
        BattleCombatant.objects.create(
            battle=battle,
            is_open_seat=True,
            display_name=words().services.open_seat.format(number=seat_index + 1),
            team=_team_at(seat_teams, seat_index),
            # The AI's until somebody claims it, which writes manual.
            control_mode=control.AUTOMATIC,
        )
    if is_lobby:
        # No engine state yet: seats are unsettled. start_battle assembles
        # state_json (and the frozen initial_state_json) from the per-row
        # snapshots once the lobby closes.
        return battle
    playable = _playable_state(battle, state)
    # The same dict for both: state_json advances, initial_state_json is the
    # frozen turn-0 copy restart_battle rewinds to.
    battle.state_json = dump_state(playable)
    battle.initial_state_json = dump_state(playable)
    battle.save()
    # A fight puts its seated characters in play (issue #803).
    record_entry_into_play(battle_id=battle.pk)
    return battle


# -------------------------------------------------------------------- drafts


def holds_draft[**Params, Result](
    change: Callable[Concatenate[BattleDraft, Params], Result],
) -> Callable[Concatenate[BattleDraft, Params], Result]:
    """Run a draft change on the row as it stands, holding it (issue #832).

    Every change to a draft reads its JSON, alters it and writes it back.
    Two overlapping requests used to each load the draft, so the second
    write dropped the first one's entry, and two presses of "Begin the
    battle" each built a battle before either deleted the draft. The change
    now runs in one transaction that first reloads the draft from its locked
    row, so it starts from whatever the last change committed. On this
    project's SQLite every transaction begins IMMEDIATE (``settings``), which
    is what serialises the writers; ``select_for_update`` says the same to a
    database that locks rows.

    Raises:
        BattleDraft.DoesNotExist: The draft was started or discarded since
            the caller loaded it.
    """

    @functools.wraps(change)
    def held(draft: BattleDraft, *args: Params.args, **kwargs: Params.kwargs) -> Result:
        with transaction.atomic():
            draft.refresh_from_db(from_queryset=BattleDraft.objects.select_for_update())
            return change(draft, *args, **kwargs)

    return held


def _hold_to_roster_version(draft: BattleDraft, roster_version: int) -> None:
    """Refuse a write naming a line by position from a page drawn before the
    roster's lines last moved (issue #349).

    Called inside :func:`holds_draft`, so ``draft`` is the locked row as the
    last change left it, not the caller's copy.

    Args:
        draft: The locked draft.
        roster_version: The :attr:`BattleDraft.roster_version` the writer's
            page was drawn at.

    Raises:
        RosterChanged: The roster's lines have moved since.
    """
    if roster_version != draft.roster_version:
        raise RosterChanged(refusal_words().services.roster_changed)


def _save_moved_roster(draft: BattleDraft, roster: list[dict]) -> None:
    """Save a roster whose lines moved (an entry added or removed), counting
    the move so pages drawn before it are refused (issue #349)."""
    draft.roster_json = roster
    draft.roster_version += 1
    draft.save(update_fields=["roster_json", "roster_version", "updated_at"])


#: A draft roster entry that is a fighter generated from an archetype.
FIGHTER_ENTRY = "fighter"
#: A draft roster entry that is a beast picked from the bestiary.
BEAST_ENTRY = "beast"
#: A draft roster entry that is a beast drawn when the battle starts.
RANDOM_BEAST_ENTRY = "random_beast"
#: A draft roster entry that is a saved character.
CHARACTER_ENTRY = "character"
#: A draft roster entry that is a place a player takes in the lobby.
OPEN_SEAT_ENTRY = "open_seat"
#: Every kind of draft roster entry, by name, for the setup's templates.
ENTRY_KINDS = SimpleNamespace(
    fighter=FIGHTER_ENTRY,
    beast=BEAST_ENTRY,
    random_beast=RANDOM_BEAST_ENTRY,
    character=CHARACTER_ENTRY,
    open_seat=OPEN_SEAT_ENTRY,
)


def offered_plays(
    kind: str, *, owner_id: int | None, maker_id: int | None, maker_is_dm: bool
) -> tuple[str, ...]:
    """Who the draft's maker may name to play an entry of ``kind`` (#337).

    Players are held to the rules and a Game Master may override. Anyone may
    give a generated fighter or a beast to the AI or play it by hand. The
    maker's own character goes to the maker or the AI. In a Game Master's
    battle his player's character goes to its owner, to him, or to the AI,
    its owner by default, which seats the owner when the battle starts:
    Spencer's choice of 2026-12-15 (#252). In a player's battle another
    player's character fights only as a copy and seats nobody (Spencer's
    #252 ruling 3): the AI plays it, or the maker does, since a copy writes
    to no record. Whoever takes an open place plays it, so an open place
    offers nothing.

    Args:
        kind: The entry's ``kind``.
        owner_id: The saved character's owner, for a character entry.
        maker_id: The draft's maker; ``None`` for a guest.
        maker_is_dm: Whether the maker is a Game Master account.

    Returns:
        The choices, the entry's default (:func:`default_plays`) first.
    """
    if kind == OPEN_SEAT_ENTRY:
        return ()
    if kind != CHARACTER_ENTRY:
        return (control.PLAYS_AI, control.PLAYS_RUNNER)
    if maker_id is not None and owner_id == maker_id:
        return (control.PLAYS_OWNER, control.PLAYS_AI)
    if maker_is_dm:
        return (control.PLAYS_OWNER, control.PLAYS_RUNNER, control.PLAYS_AI)
    return (control.PLAYS_AI, control.PLAYS_RUNNER)


def default_plays(
    kind: str, *, owner_id: int | None, maker_id: int | None, maker_is_dm: bool
) -> str:
    """Who plays an entry of ``kind`` until its maker says otherwise.

    The first of :func:`offered_plays`: a saved character arrives with its
    owner when the maker owns it or is a Game Master, and otherwise with
    the AI, as do a fighter and a beast. An open place names nobody (``""``).
    """
    offered = offered_plays(
        kind, owner_id=owner_id, maker_id=maker_id, maker_is_dm=maker_is_dm
    )
    return offered[0] if offered else ""


@dataclass(frozen=True)
class DraftPlayers:
    """What a draft's maker may name to play each of its entries (#337).

    One read of the facts :func:`offered_plays` turns on: who made the
    draft, whether that account is a Game Master's, and who owns each
    character on the roster.
    """

    maker_id: int | None
    maker_is_dm: bool
    #: Each roster character's owner, by the character's id; an entry that
    #: names no character looks up ``None`` and finds no owner.
    owners: dict[int | None, int]

    @classmethod
    def of(cls, draft: BattleDraft, entries: list[dict]) -> DraftPlayers:
        """The rules for ``draft``, its maker read from the draft itself.

        Args:
            draft: The draft.
            entries: The roster entries whose characters' owners to read.

        Returns:
            The draft's players.
        """
        character_ids = [
            entry.get("character_id")
            for entry in entries
            if entry.get("kind") == CHARACTER_ENTRY
        ]
        return cls(
            maker_id=draft.created_by_id,
            maker_is_dm=is_dm(draft.created_by),
            owners=dict(
                Character.objects.filter(pk__in=character_ids).values_list(
                    "pk", "user_id"
                )
            ),
        )

    def offered(self, entry: dict) -> tuple[str, ...]:
        """:func:`offered_plays` for ``entry``."""
        return offered_plays(
            entry.get("kind", ""),
            owner_id=self.owners.get(entry.get("character_id")),
            maker_id=self.maker_id,
            maker_is_dm=self.maker_is_dm,
        )

    def plays(self, entry: dict) -> str:
        """Who plays ``entry``: the maker's choice, else its default.

        An entry stored before #337, or added without a choice (a party's
        import among them), holds no :data:`battle.control.PLAYS_KEY` and
        reads as the first it is offered.
        """
        offered = self.offered(entry)
        return entry.get(control.PLAYS_KEY) or (offered[0] if offered else "")

    def with_plays(self, entry: dict, plays: str) -> dict:
        """``entry`` with ``plays`` recorded, once it is one offered.

        Raises:
            BattleRefusal: ``plays`` is not among :meth:`offered`.
        """
        if plays not in self.offered(entry):
            raise BattleRefusal(refusal_words().services.not_a_player_choice)
        return {**entry, control.PLAYS_KEY: plays}


@holds_draft
def set_draft_entry_player(
    draft: BattleDraft, index: int, plays: str, *, roster_version: int
) -> None:
    """Name who plays one roster entry, by roster position (#337, #338).

    The setup page's only write of a line's player, made by the draft's
    maker (the view lets nobody else at the draft). What may be chosen is
    read from that maker (:class:`DraftPlayers`, :func:`offered_plays`): a
    player gives another player's character, a copy in their battle, to the
    AI or plays it themselves; a Game Master gives his player's to its
    owner, himself, or the AI.

    Args:
        draft: The draft.
        index: The entry's roster position.
        plays: One of :data:`battle.control.PLAYS_CHOICES`.
        roster_version: The roster version the writer's page was drawn at.

    Raises:
        BattleRefusal: for a page drawn before the roster's lines moved, a
            position the roster does not have, or a choice not offered for
            that entry.
    """
    _hold_to_roster_version(draft, roster_version)
    roster = list(draft.roster_json or [])
    if not 0 <= index < len(roster):
        raise BattleRefusal(refusal_words().services.no_such_muster_entry)
    entry = dict(roster[index])
    roster[index] = DraftPlayers.of(draft, [entry]).with_plays(entry, plays)
    draft.roster_json = roster
    draft.save(update_fields=["roster_json", "updated_at"])


@holds_draft
def add_draft_team(draft: BattleDraft, name) -> str:
    """Name a new team on the draft; returns the name actually recorded.

    Whitespace collapses, over-long names trim to :data:`MAX_TEAM_NAME`,
    and a name the draft already has comes back numbered ("Red (2)") —
    the same disambiguation the roster's display names use.

    Raises:
        ValueError: for a blank name.
    """
    cleaned = " ".join(str(name or "").split())[:MAX_TEAM_NAME].strip()
    if not cleaned:
        raise BattleRefusal(refusal_words().services.team_needs_name)
    teams = list(draft.teams_json or [])
    unique = _numbered_variant(cleaned, set(teams))
    teams.append(unique)
    draft.teams_json = teams
    draft.save(update_fields=["teams_json", "updated_at"])
    return unique


@holds_draft
def remove_draft_team(draft: BattleDraft, name: str) -> None:
    """Disband one team: its entries stay mustered, back in the free pool.

    Raises:
        ValueError: for a team the draft does not have.
    """
    teams = list(draft.teams_json or [])
    if name not in teams:
        raise BattleRefusal(refusal_words().services.no_such_team)
    teams.remove(name)
    roster = []
    for entry in draft.roster_json or []:
        entry = dict(entry)
        if entry.get("team") == name:
            entry.pop("team")
        roster.append(entry)
    draft.teams_json = teams
    draft.roster_json = roster
    draft.save(update_fields=["teams_json", "roster_json", "updated_at"])


@holds_draft
def set_entry_team(
    draft: BattleDraft, index: int, team: str, *, roster_version: int
) -> None:
    """Move one muster entry (by roster position) onto a team, or off all
    of them (``team=""`` returns it to the free-for-all pool).

    ``roster_version`` is the roster version the writer's page was drawn at
    (issue #349).

    Raises:
        BattleRefusal: for a page drawn before the roster's lines moved, a
            position the roster does not have, or a team the draft does not
            have.
    """
    _hold_to_roster_version(draft, roster_version)
    roster = list(draft.roster_json or [])
    if not 0 <= index < len(roster):
        raise BattleRefusal(refusal_words().services.no_such_muster_entry)
    if team and team not in (draft.teams_json or []):
        raise BattleRefusal(refusal_words().services.no_such_team)
    entry = dict(roster[index])
    if team:
        entry["team"] = team
    else:
        entry.pop("team", None)
    roster[index] = entry
    draft.roster_json = roster
    draft.save(update_fields=["roster_json", "updated_at"])


@holds_draft
def import_party_into_draft(draft: BattleDraft, user, party_id: int) -> dict:
    """Import a party as a NEW team seeded with its members (#275).

    The team is named for the party (numbered if the draft already has that
    name) and one character entry joins it per member ``user`` may seat.
    The rest are counted, not smuggled in: members hidden from this user
    (``characters_visible_to`` — a non-DM never imports another player's
    private character), members visible but dead, and members already on
    the muster are all skipped, and the returned counts let the page say so
    in a notice that stays. Snapshot semantics are unchanged — entries hold
    ids, and the copy is taken when the battle starts.

    Returns:
        ``{"team", "imported", "hidden", "fallen", "already_mustered"}``.

    Raises:
        ValueError: for an unknown party, a disbanded one (#971), a party
            with no members, a party
            with no importable members (nothing would join, so no team is
            created), or more importable members than the muster has room
            for.
    """
    from parties.models import Party, disbanded_refusal

    party = Party.objects.filter(pk=party_id).first()
    if party is None:
        raise BattleRefusal(refusal_words().services.no_such_party)
    if party.is_deleted:
        # The picker offers no disbanded party; one named by hand is refused
        # and says why (#971).
        raise BattleRefusal(disbanded_refusal(party))
    member_ids = list(
        party.memberships.order_by("added_at").values_list("character_id", flat=True)
    )
    if not member_ids:
        raise BattleRefusal(
            refusal_words().services.party_has_no_members.format(party=party.name)
        )
    visible = set(
        characters_visible_to(user)
        .filter(pk__in=member_ids)
        .values_list("pk", flat=True)
    )
    seatable = set(
        seatable_characters(user).filter(pk__in=member_ids).values_list("pk", flat=True)
    )
    mustered = {
        entry.get("character_id")
        for entry in draft.roster_json or []
        if entry.get("kind") == CHARACTER_ENTRY
    }
    importable = [pk for pk in member_ids if pk in seatable and pk not in mustered]
    hidden = sum(1 for pk in member_ids if pk not in visible)
    fallen = sum(1 for pk in member_ids if pk in visible and pk not in seatable)
    already = sum(1 for pk in member_ids if pk in seatable and pk in mustered)
    if not importable:
        raise BattleRefusal(
            refusal_words().services.nobody_in_party_can_join.format(
                party=party.name, hidden=hidden, fallen=fallen, already=already
            )
        )
    roster = list(draft.roster_json or [])
    if len(roster) + len(importable) > MAX_COMBATANTS:
        raise BattleRefusal(
            refusal_words().services.no_room_for_party.format(
                party=party.name,
                joining=len(importable),
                on_roster=len(roster),
                most=MAX_COMBATANTS,
            )
        )
    team = add_draft_team(draft, party.name)
    roster.extend(
        {"kind": CHARACTER_ENTRY, "character_id": pk, "team": team} for pk in importable
    )
    _save_moved_roster(draft, roster)
    return {
        "team": team,
        "imported": len(importable),
        "hidden": hidden,
        "fallen": fallen,
        "already_mustered": already,
    }


@holds_draft
def add_draft_entry(
    draft: BattleDraft,
    user,
    *,
    kind: str,
    archetype: str = "",
    slug: str = "",
    category: str = "",
    difficulty: str = "",
    character_id: int | None = None,
    team: str = "",
    plays: str = "",
) -> None:
    """Validate one muster entry and append it to the draft's roster.

    The single gate onto ``roster_json`` — everything the setup page can
    add comes through here, so a draft only ever holds entries
    :func:`draft_create_kwargs` knows how to compile. ``user`` is the DM
    doing the adding; character entries are checked against what *they* may
    seat (:func:`seatable_characters`), the same check ``create_battle``
    repeats at start. ``plays`` names who plays the entry (#337), one of
    :func:`offered_plays`; empty leaves the entry's default
    (:func:`default_plays`).

    Raises:
        ValueError: for a full muster, an unknown kind, or invalid entry
            parameters (bad archetype, beast, filter, character, or player).
    """
    roster = list(draft.roster_json or [])
    if len(roster) >= MAX_COMBATANTS:
        raise BattleRefusal(
            refusal_words().services.muster_full.format(most=MAX_COMBATANTS)
        )
    if team and team not in (draft.teams_json or []):
        raise BattleRefusal(refusal_words().services.no_such_team)
    if kind == FIGHTER_ENTRY:
        if archetype not in ARCHETYPES:
            raise BattleRefusal(refusal_words().services.unknown_archetype)
        entry = {"kind": FIGHTER_ENTRY, "archetype": archetype}
    elif kind == BEAST_ENTRY:
        if not Beast.objects.filter(slug=slug).exists():
            raise BattleRefusal(refusal_words().services.no_such_beast)
        entry = {"kind": BEAST_ENTRY, "slug": slug}
    elif kind == RANDOM_BEAST_ENTRY:
        if category and category not in dict(CATEGORY_CHOICES):
            raise BattleRefusal(refusal_words().services.unknown_beast_category)
        if difficulty and difficulty not in DIFFICULTY_BANDS:
            raise BattleRefusal(refusal_words().services.unknown_difficulty_band)
        entry = {
            "kind": RANDOM_BEAST_ENTRY,
            "category": category,
            "difficulty": difficulty,
        }
    elif kind == CHARACTER_ENTRY:
        character = seatable_characters(user).filter(pk=character_id).first()
        if character is None:
            raise BattleRefusal(refusal_words().services.not_a_seatable_character)
        already = any(
            existing.get("kind") == CHARACTER_ENTRY
            and existing.get("character_id") == character.pk
            for existing in roster
        )
        if already:
            raise BattleRefusal(
                refusal_words().services.already_on_muster.format(name=character.name)
            )
        entry = {"kind": CHARACTER_ENTRY, "character_id": character.pk}
    elif kind == OPEN_SEAT_ENTRY:
        entry = {"kind": OPEN_SEAT_ENTRY}
    else:
        raise BattleRefusal(refusal_words().services.unknown_roster_entry_kind)
    if team:
        entry["team"] = team
    if plays:
        entry = DraftPlayers.of(draft, [entry]).with_plays(entry, plays)
    roster.append(entry)
    _save_moved_roster(draft, roster)


@holds_draft
def remove_draft_entry(draft: BattleDraft, index: int, *, roster_version: int) -> None:
    """Strike one entry (by roster position) off the draft's muster.

    ``roster_version`` is the roster version the writer's page was drawn at
    (issue #349).

    Raises:
        BattleRefusal: for a page drawn before the roster's lines moved, or a
            position the roster does not have.
    """
    _hold_to_roster_version(draft, roster_version)
    roster = list(draft.roster_json or [])
    if not 0 <= index < len(roster):
        raise BattleRefusal(refusal_words().services.no_such_muster_entry)
    roster.pop(index)
    _save_moved_roster(draft, roster)


def makers_own_character_ids(
    draft: BattleDraft, character_ids: list[int]
) -> tuple[int, ...]:
    """The draft's characters that belong to its maker, in roster order (#252).

    Spencer's ruling of 2026-12-08: a battle's maker sits in their own
    characters from the start, so a Game Master who opens it reads the
    maker's name on those cards rather than "played by you". Anyone else's
    character on the roster -- a Game Master's player's, or a copy of a
    public one -- is seated to its owner only when its entry names the owner
    to play it (:func:`draft_create_kwargs`, #337). A guest's draft holds no
    saved characters (#305) and has no account to seat.

    Args:
        draft: The draft being started.
        character_ids: The characters on its roster.

    Returns:
        The ids of those owned by the draft's maker.
    """
    if draft.created_by_id is None:
        return ()
    own = set(
        Character.objects.filter(
            pk__in=character_ids, user_id=draft.created_by_id
        ).values_list("pk", flat=True)
    )
    return tuple(pk for pk in character_ids if pk in own)


def draft_create_kwargs(draft: BattleDraft) -> dict:
    """Compile a draft into :func:`create_battle` keyword arguments.

    The muster's entries fold into the creation shapes: fighter entries
    become ``count`` + a per-slot ``archetypes`` tuple (generation draws
    archetypes round-robin, so a tuple exactly as long as ``count`` assigns
    them slot by slot), beast entries keep their order within
    ``resolve_beasts``'s slug/spec split, and character entries pass as
    ``character_ids`` for seat-time snapshotting.

    Who plays each entry (:meth:`DraftPlayers.plays`, #337) compiles into the
    figures' seats and modes: a character its owner plays is seated to the
    owner and played by hand; a figure its runner plays is played by hand
    with nobody seated in it; the AI plays the rest. The maker's own
    characters are seated to the maker whoever plays them
    (:func:`makers_own_character_ids`, Spencer's ruling of 2026-12-08,
    #252), so one the maker gives the AI is still theirs on the card.
    """
    fighters: list[str] = []
    fighter_teams: list[str] = []
    manual_fighters: list[int] = []
    slugs: list[str] = []
    slug_teams: list[str] = []
    manual_slugs: list[int] = []
    specs: list[tuple[str, str]] = []
    spec_teams: list[str] = []
    manual_specs: list[int] = []
    character_ids: list[int] = []
    character_teams: list[str] = []
    owners_play: set[int] = set()
    manual_characters: list[int] = []
    seat_teams: list[str] = []
    roster = draft.roster_json or []
    players = DraftPlayers.of(draft, roster)
    for entry in roster:
        kind = entry.get("kind")
        team = entry.get("team", "")
        plays = players.plays(entry)
        by_hand = plays in (control.PLAYS_RUNNER, control.PLAYS_OWNER)
        if kind == FIGHTER_ENTRY:
            if by_hand:
                manual_fighters.append(len(fighters))
            fighters.append(entry["archetype"])
            fighter_teams.append(team)
        elif kind == BEAST_ENTRY:
            if by_hand:
                manual_slugs.append(len(slugs))
            slugs.append(entry["slug"])
            slug_teams.append(team)
        elif kind == RANDOM_BEAST_ENTRY:
            if by_hand:
                manual_specs.append(len(specs))
            specs.append((entry.get("category", ""), entry.get("difficulty", "")))
            spec_teams.append(team)
        elif kind == CHARACTER_ENTRY:
            if plays == control.PLAYS_OWNER:
                owners_play.add(entry["character_id"])
            if by_hand:
                manual_characters.append(entry["character_id"])
            character_ids.append(entry["character_id"])
            character_teams.append(team)
        elif kind == OPEN_SEAT_ENTRY:
            seat_teams.append(team)
    makers_own = set(makers_own_character_ids(draft, character_ids))
    return {
        "name": draft.name.strip(),
        "seed": draft.seed,
        "rules_profile": draft.rules_profile,
        "auto_start": draft.auto_start,
        "count": len(fighters),
        "archetypes": tuple(fighters) or ARCHETYPES,
        "beast_slugs": tuple(slugs),
        "random_beast_specs": tuple(specs),
        "character_ids": tuple(character_ids),
        "seated_character_ids": tuple(
            pk for pk in character_ids if pk in makers_own or pk in owners_play
        ),
        "manual_character_ids": tuple(manual_characters),
        "manual_fighter_slots": tuple(manual_fighters),
        # resolve_beasts drafts slugs first, then the random specs, so a
        # spec's slot counts on from the last slug.
        "manual_beast_slots": tuple(
            manual_slugs + [len(slugs) + slot for slot in manual_specs]
        ),
        "player_seats": len(seat_teams),
        "fighter_teams": tuple(fighter_teams),
        "character_teams": tuple(character_teams),
        # resolve_beasts drafts slugs first, then the random specs — the
        # combined tuple keeps that order so each beast lands on its team.
        "beast_teams": tuple(slug_teams + spec_teams),
        "seat_teams": tuple(seat_teams),
        # Whether the battle counts (#750, #751): a Game Master's choice on
        # the setup page, never a player's -- a player's battle writes
        # nothing to any record whatever the draft row holds.
        "writes_to_records": draft.writes_to_records and is_dm(draft.created_by),
    }


@holds_draft
def start_draft(draft: BattleDraft) -> Battle:
    """Create the battle a draft describes, then retire the draft.

    Who sits in and plays each figure is the draft's entries' to say
    (:func:`draft_create_kwargs`, #252, #337).

    Held (:func:`holds_draft`): a second press of "Begin the battle" waits
    for the first, then finds the draft gone and builds nothing (#832).

    Raises:
        BattleDraft.DoesNotExist: The draft was started or discarded since
            the caller loaded it.
        ValueError: for a nameless draft, or anything
            :func:`create_battle` refuses (size bounds, unseatable
            characters, unknown beasts).
        Beast.DoesNotExist: for a beast filter nothing in the catalog
            matches.
    """
    if not draft.name.strip():
        raise DraftFieldError(refusal_words().services.battle_needs_name, field="name")
    battle = create_battle(
        draft.created_by, guest_key=draft.guest_key, **draft_create_kwargs(draft)
    )
    draft.delete()
    return battle


# --------------------------------------------------------------- quick start


def quick_start_beast(character: Character, rng: random.Random) -> Beast:
    """A catalog beast of about ``character``'s strength (tarmar-studio #202).

    A first fight's foe: a beast that fights on its own -- it moves, and its
    catalog attack is modelled rather than stood in for (:func:`battle.
    adaptation.beast_attack`) -- from the difficulty band the character's
    effective strength (after aging) falls in (:func:`bestiary.generation.band_for_strength`), no
    stronger than the character and at least half as strong. When that
    leaves nobody, any such beast in the band.

    Args:
        character: The player's character.
        rng: The draw, from the battle's seed.

    Returns:
        The beast.

    Raises:
        BattleRefusal: no beast in the character's band fights on its own.
    """
    # The strength the character fights with: aging takes its toll first.
    strength = character.effective_strength or 0
    band = in_band(catalog_queryset(), band_for_strength(strength)).order_by("pk")
    fighters = [
        beast
        for beast in band
        if beast.movement > 0 and not beast_attack(beast).substituted
    ]
    matched = [
        beast for beast in fighters if strength // 2 <= beast.strength <= strength
    ]
    choices = matched or fighters
    if not choices:
        raise BattleRefusal(
            refusal_words().services.quick_start_no_beast.format(name=character.name)
        )
    return rng.choice(choices)


def quick_start_missing_character(user, character_id: int | None = None) -> str:
    """Why ``user`` has no character a quick start can bring (#202 review).

    A player whose own characters are all unfinished or dead is told to
    finish one, not to create one they already have; a player with none is
    told to create one. With ``character_id``, the question is about that
    one character: the player's own but not able to fight, or not theirs.

    Args:
        user: The signed-in player.
        character_id: The character a start asked for, if any.

    Returns:
        The refusal's sentence.
    """
    own = characters_visible_to(user).filter(user=user)
    if character_id is not None:
        own = own.filter(pk=character_id)
    sentences = refusal_words().services
    if own.exists():
        return sentences.quick_start_unfinished_character
    return sentences.quick_start_no_character


def quick_start(user, *, character_id: int, rules_profile: str) -> Battle:
    """One of ``user``'s characters against one beast, begun (#202).

    The quick start builds the draft the full setup would (the character and
    a beast on the roster, the default rules, a rolled seed) through the
    setup's own gate (:func:`add_draft_entry`, :func:`start_draft`), so it
    makes nothing the setup would refuse the player. The character must be
    the player's own and finished (:func:`claimable_characters`); the beast
    is :func:`quick_start_beast`'s. The battle counts for no record, as a
    practice fight; the beast is the AI's to play, and the character the
    player's: they sit in it, as the setup seats its maker in their own
    characters, so the card names them to anyone else, a Game Master
    included (#237, #252). The quick start also asks for the character to be
    played by hand, so the move it waits on is theirs; the mode is theirs to
    change on their own figure (#308).

    Args:
        user: The signed-in player; ``None`` for a guest, who is refused.
        character_id: The character to bring.
        rules_profile: The rules the door proposes for a new battle.

    Returns:
        The battle, its fight ready to advance.

    Raises:
        BattleRefusal: a guest, a character that is not the player's own
            and finished, or no beast to match it.
    """
    if user is None:
        raise BattleRefusal(refusal_words().services.quick_start_guest)
    character = claimable_characters(user).filter(pk=character_id).first()
    if character is None:
        raise BattleRefusal(quick_start_missing_character(user, character_id))
    seed = random.randrange(SEED_RANGE)
    beast = quick_start_beast(character, random.Random(seed))
    name = words().quick_start.battle_name.format(
        character=character.name, beast=beast.name
    )
    with transaction.atomic():
        draft = BattleDraft.objects.create(
            created_by=user,
            name=name[: column_length(Battle, "name")],
            seed=seed,
            rules_profile=rules_profile,
            writes_to_records=False,
        )
        # The character arrives with its owner, who plays it by hand
        # (#202, #237); the beast with the AI (default_plays, #337).
        add_draft_entry(draft, user, kind=CHARACTER_ENTRY, character_id=character.pk)
        add_draft_entry(draft, user, kind=BEAST_ENTRY, slug=beast.slug)
        battle = start_draft(draft)
    return battle


# --------------------------------------------------------------------- lobby


def _numbered_variant(wanted: str, taken: set[str]) -> str:
    """``wanted`` if not taken, else the first free "wanted (N)" variant."""
    if wanted not in taken:
        return wanted
    suffix = 2
    while f"{wanted} ({suffix})" in taken:
        suffix += 1
    return f"{wanted} ({suffix})"


def _display_name_for(battle: Battle, wanted: str) -> str:
    """``wanted`` if free in this battle, else the first numbered variant."""
    taken = set(battle.combatants.values_list("display_name", flat=True))
    return _numbered_variant(wanted, taken)


#: Every ruling a Game Master may record on a battle that names single
#: figures (tarmar-studio #211): each record type has ``of``,
#: ``without_figure``, ``to_json`` and ``battle_field``. A new per-figure
#: ruling joins here, and every path that empties a seat drops it with the
#: rest (:func:`_drop_seat_rulings`). ``test_released_seat_rulings`` files
#: every ``Battle`` field and every seat field as one of these, the
#: seat's ``control_mode``, or holding no ruling, so a new field fails there
#: until someone decides which.
SEAT_RULINGS = (
    agreement.Agreement,
    magic_bounds.LiftedBounds,
    working_grants.WorkingGrants,
)


def _drop_seat_rulings(battle: Battle, seat: BattleCombatant) -> list[str]:
    """Take off the battle every ruling made for the figure in ``seat``.

    A Game Master's ruling names a figure: a pair marked "HTH by agreement"
    (#867), a lifted magic bound (#37), a granted working (#208), the seat's
    own player, set back to the AI (#308, #337). A seat that is emptied, claimed or
    taken off the roster before the fight holds another figure next, or
    none, so the rulings go with the figure they were made for rather than
    passing to whoever sits there next (tarmar-studio #211). Rulings on the
    whole battle and on other seats stay.

    Args:
        battle: The battle, locked by the caller.
        seat: The seat; its ``control_mode`` is reset here, and the caller
            saves it.

    Returns:
        The ``Battle`` fields changed, for the caller's save.
    """
    seat.control_mode = control.AUTOMATIC
    changed = []
    for ruling in SEAT_RULINGS:
        record = ruling.of(battle)
        kept = record.without_figure(seat.pk)
        if kept != record:
            setattr(battle, ruling.battle_field, kept.to_json())
            changed.append(ruling.battle_field)
    return changed


def claim_seat(
    battle_id: int,
    seat_id: int,
    user,
    *,
    guest_key: str = "",
    character_id: int | None = None,
    archetype: str = "",
) -> BattleCombatant:
    """Claim one open seat, with a chosen or generated character.

    Exactly one of ``character_id`` (one of the player's own characters) or
    ``archetype`` (generate a fresh one, the battle-generation flow) picks
    the combatant. Concurrent claims are safe: the seat is taken with a
    single conditional UPDATE against an unclaimed seat, so on every
    backend exactly one of two racing claims wins and the loser sees
    "already taken".

    ``user`` is ``None`` for a guest (issue #305), whose claim is stamped
    with ``guest_key`` instead. A guest may only generate: ``character_id``
    is refused outright rather than silently ignored, and the fighter the
    archetype rolls is not saved as a ``Character`` row.

    Raises:
        ValueError: battle not in its lobby, seat unknown or taken, actor
            already seated, bad character or archetype choice.
    """
    if bool(character_id) == bool(archetype):
        raise BattleRefusal(refusal_words().services.choose_character_or_archetype)
    if user is None and not guest_key:
        raise BattleRefusal(refusal_words().services.no_guest_session)
    if user is None and character_id:
        raise BattleRefusal(refusal_words().services.guest_own_character)
    actor = Actor.for_user_or_guest(user, guest_key)
    with transaction.atomic():
        battle = Battle.objects.select_for_update().get(pk=battle_id)
        if battle.status != Battle.STATUS_LOBBY:
            raise BattleRefusal(refusal_words().services.not_open_for_joining)
        # One open seat each. A maker who also sits in their own character
        # from the setup (#252) still claims one, as before that seat
        # existed: the character is theirs on the roster either way.
        if battle.combatants.filter(actor.seat_filter(), is_open_seat=True).exists():
            raise BattleRefusal(refusal_words().services.already_hold_a_seat)
        won = (
            BattleCombatant.objects.filter(pk=seat_id, battle=battle, is_open_seat=True)
            .exclude(claimed_seat_q())
            .update(player=user, guest_key="" if user is not None else guest_key)
        )
        if not won:
            raise BattleRefusal(refusal_words().services.seat_already_taken)
        seat = battle.combatants.get(pk=seat_id)
        if character_id:
            # Own, living, undeleted (#270) — the same chokepoint the lobby's
            # character menu renders from.
            # Locked, as :func:`create_battle` locks the characters it seats
            # (#467): a delete on the character's sheet waits for this claim.
            character = (
                claimable_characters(user).locked().filter(pk=character_id).first()
            )
            if character is None:
                raise BattleRefusal(refusal_words().services.not_your_living_character)
            display_name = _display_name_for(battle, character.name)
            loadout = battle_loadout(character)
            snapshot = snapshot_character(
                character,
                seat.pk,
                display_name=display_name,
                archetype="adventurer",
                spells=loadout.spells,
                mana=loadout.mana,
            )
        else:
            if archetype not in ARCHETYPES:
                raise BattleRefusal(refusal_words().services.unknown_archetype)
            used_names = set(battle.combatants.values_list("display_name", flat=True))
            generated = generate_character(
                user,
                battle.name,
                0,
                (archetype,),
                rng=random.Random(),
                used_names=used_names,
                within_load=battle.rules_profile != CLASSIC_PROFILE,
            )
            character = generated.character
            display_name = generated.display_name
            snapshot = snapshot_character(
                character,
                seat.pk,
                display_name=display_name,
                archetype=generated.archetype,
                spells=generated.spells,
                mana=generated.mana,
            )
        # The seat's team survives the claim (#275): the combatant a player
        # brings fights on whatever side the DM put the seat on.
        snapshot.team = seat.team
        # A guest's generated fighter was never saved (#305): no row to
        # point at, and the snapshot below is the whole figure.
        seat.character = character if character.pk else None
        seat.display_name = display_name
        store_seat(seat, snapshot)
        seat.is_saved_character = bool(character_id)
        seat.is_ready = False
        # A ruling made on the seat while it stood empty named no figure,
        # and is not this one's (#211).
        changed = _drop_seat_rulings(battle, seat)
        if changed:
            battle.save(update_fields=changed)
        # Claiming a seat *is* the statement "I will play this one" (#308),
        # so it writes the mode down instead of leaving it to be inferred
        # from ``player`` later. That keeps #250/#305 seated play working,
        # and -- because the mode is separate from the seat -- lets the
        # player hand the figure to the AI afterwards without giving it up.
        seat.control_mode = control.MANUAL
        seat.save()
    return seat


def release_seat(
    battle_id: int, seat_id: int, user, *, guest_key: str = ""
) -> BattleCombatant:
    """Give an occupied seat back to the lobby (its holder, or any DM).

    The character row the player brought or generated survives — only the
    seat's claim, snapshot, and ready flag clear. Every ruling a Game Master
    made for the figure in the seat goes with it (:func:`_drop_seat_rulings`;
    tarmar-studio #208, #211): a ruling names a figure, and whoever claims
    the seat next is another.

    Raises:
        ValueError: battle not in its lobby, seat unknown, or not yours.
    """
    with transaction.atomic():
        battle = Battle.objects.select_for_update().get(pk=battle_id)
        if battle.status != Battle.STATUS_LOBBY:
            raise BattleRefusal(refusal_words().services.not_open_for_joining)
        seat = battle.combatants.filter(pk=seat_id, is_open_seat=True).first()
        if seat is None or not seat_is_held(seat):
            raise BattleRefusal(refusal_words().services.not_an_occupied_seat)
        actor = Actor.for_user_or_guest(user, guest_key)
        if not actor.holds_seat(seat) and not actor.is_dm:
            raise BattleRefusal(refusal_words().services.release_seat_player_or_dm)
        rank = list(
            battle.combatants.filter(is_open_seat=True).values_list("pk", flat=True)
        ).index(seat.pk)
        seat.player = None
        seat.guest_key = ""
        seat.character = None
        seat.is_ready = False
        seat.is_saved_character = False
        # The claim's player goes with the claim, with every other ruling
        # for the figure: an empty seat has nobody to play it, and goes back
        # to the AI until somebody claims it (#308, #211, #337).
        changed = _drop_seat_rulings(battle, seat)
        store_seat(seat, None)
        seat.display_name = _display_name_for(
            battle, words().services.open_seat.format(number=rank + 1)
        )
        seat.save()
        if changed:
            battle.save(update_fields=changed)
    return seat


def set_seat_ready(
    battle_id: int, seat_id: int, user, *, guest_key: str = "", ready: bool
) -> tuple[Battle, BattleCombatant]:
    """Set a claimed seat's ready flag (only its own player may).

    With the battle's ``auto_start`` rule on, the last seat turning ready —
    every seat claimed, every player ready — starts the battle in the same
    transaction; callers see the returned battle already in ``setup``.

    Raises:
        ValueError: battle not in its lobby, seat unknown or not yours.
    """
    with transaction.atomic():
        battle = Battle.objects.select_for_update().get(pk=battle_id)
        if battle.status != Battle.STATUS_LOBBY:
            raise BattleRefusal(refusal_words().services.not_open_for_joining)
        actor = Actor.for_user_or_guest(user, guest_key)
        # A lobby seat only: a maker's own roster figure (#252) is not in the
        # queue to start, as claim_seat and release_seat hold too.
        seat = battle.combatants.filter(
            actor.seat_filter(), pk=seat_id, is_open_seat=True
        ).first()
        if seat is None:
            raise BattleRefusal(refusal_words().services.not_your_seat)
        seat.is_ready = ready
        seat.save(update_fields=["is_ready"])
        if battle.auto_start and ready:
            seats = battle.combatants.filter(is_open_seat=True)
            all_settled = not seats.exclude(claimed_seat_q()).exists() and not (
                seats.filter(claimed_seat_q(), is_ready=False).exists()
            )
            # A seat whose character has died holds the start: the ready
            # still saves, and the lobby says which seat is in the way.
            if all_settled and not dead_seats(battle):
                _start_locked(battle)
    return battle, seat


def _with_current_pools(combatant: BattleCombatant, entry: dict) -> dict:
    """A claimed seat's snapshot, its pools re-read from the record at the start.

    A lobby seat is snapshotted when it is claimed, and the battle may start
    long after: a character hurt, healed or killed in between would otherwise
    come onto the board as the claim found them (issue #751). A saved
    character who has died since claiming the seat cannot fight at all.

    Raises:
        ValueError: The seat's character has died.
    """
    character = combatant.character if combatant.is_saved_character else None
    if character is None:
        return entry
    if not character.is_alive:
        raise BattleRefusal(
            refusal_words().services.died_since_claiming.format(
                name=combatant.display_name
            )
        )
    fatigue, body = character.pools()
    entry["max_fatigue"], entry["max_body"] = fatigue, body
    entry["fatigue"] = fatigue - character.fatigue_damage
    entry["body"] = body - character.body_damage
    entry["conscious"] = entry["fatigue"] > 0 and entry["body"] > 0
    entry["mana"] = min(int(entry.get("max_mana", 0)), current_mana(character))
    # The mana owed (tarmar-engine #28), written only when owed, as the
    # engine's own snapshot writes it.
    entry.pop("debt", None)
    if character.mana_owed:
        entry["debt"] = character.mana_owed
    return entry


def _readied_a_mounted_only_weapon(combatant: BattleCombatant) -> bool:
    """Whether the sheet behind a seat has a mounted-only weapon in hand.

    Only a Game Master readies one (#372), so the sheet says whether the one
    in a seat's snapshot is his ruling. A figure with no character has no sheet
    he could have ruled on.
    """
    character = combatant.character
    if character is None:
        return False
    index = character.weapon_in_hand_index
    return index is not None and is_mounted_only(
        (character.equipment or [])[index].get("item_id", "")
    )


def _put_lances_down(state: BattleState, rows: Collection[BattleCombatant]) -> None:
    """Start every figure without a mounted-only weapon, but for one whose
    sheet a Game Master has readied it on (#372)."""
    mounted_only.put_down(
        state, {row.pk for row in rows if _readied_a_mounted_only_weapon(row)}
    )


def dead_seats(battle: Battle) -> list[BattleCombatant]:
    """Claimed seats whose saved character has died since the claim.

    Such a seat holds the start (:func:`_with_current_pools` refuses it), so
    the lobby names it rather than letting the last player's ready fail on
    someone else's seat.
    """
    return [
        seat
        for seat in battle.combatants.filter(
            claimed_seat_q(), is_open_seat=True, is_saved_character=True
        ).select_related("character")
        if seat.character is not None and not seat.character.is_alive
    ]


def _open_places(battle: Battle) -> QuerySet[BattleCombatant]:
    """The places nobody has taken, which the start removes."""
    return battle.combatants.filter(is_open_seat=True).exclude(claimed_seat_q())


def _start_locked(battle: Battle) -> Battle:
    """Close the lobby and build the engine state. Caller holds the row lock.

    Unclaimed seats leave the roster (their figures never existed); claimed
    seats must all be ready. Positions are dealt fresh over the settled
    roster, then every per-row snapshot assembles into ``state_json`` and
    the frozen ``initial_state_json`` — from here the battle behaves exactly
    like one that never had a lobby. ("Classic" now names a rules profile,
    so the old wording for "ordinary" would read as the wrong thing.)

    A classic battle crosses here rather than at creation (#251), and this
    is the only place it could: the crossing rebuilds every figure by the
    destination's rules, so running it before the seats settled would cross
    a roster that still held open seats and characters nobody had brought
    yet. What the crossing costs a *player's* own character therefore lands
    in the log at the start, which is why the muster names the rules being
    joined before anyone claims a seat.
    """
    if battle.status != Battle.STATUS_LOBBY:
        raise BattleRefusal(refusal_words().services.already_started)
    if battle.combatants.filter(
        claimed_seat_q(), is_open_seat=True, is_ready=False
    ).exists():
        raise BattleRefusal(refusal_words().services.every_player_ready)
    unclaimed = _open_places(battle)
    # A ruling made on a seat nobody claimed names no figure that will fight
    # (#211); the battle saves below.
    for seat in unclaimed:
        _drop_seat_rulings(battle, seat)
    unclaimed.delete()
    combatants = list(battle.combatants.select_related("character"))
    if len(combatants) < MIN_COMBATANTS:
        raise BattleRefusal(
            refusal_words().services.too_few_combatants.format(fewest=MIN_COMBATANTS)
        )
    arena_radius = max(MIN_ARENA_RADIUS, len(combatants))
    positions = starting_positions(len(combatants), arena_radius)
    entries = []
    for combatant, position in zip(combatants, positions, strict=True):
        entry = _with_current_pools(combatant, dict(combatant.snapshot_json))
        entry["q"], entry["r"] = position
        entry["facing"] = hexes.direction_towards(position, (0, 0))
        entries.append(entry)
    state = tarmar_state(
        {"arena_radius": arena_radius, **lobby_snapshot(combatants, entries)}
    )
    _put_lances_down(state, combatants)
    playable = _playable_state(battle, state)
    battle.status = Battle.STATUS_SETUP
    battle.state_json = dump_state(playable)
    battle.initial_state_json = dump_state(playable)
    battle.save()
    # A fight puts its seated characters in play (issue #803).
    record_entry_into_play(battle_id=battle.pk)
    return battle


def start_battle(battle_id: int, *, open_places_seen: int | None = None) -> Battle:
    """The DM's start: close the lobby and deal the arena (see _start_locked).

    Args:
        battle_id: The battle.
        open_places_seen: How many open places whoever starts it was shown,
            since the start removes them (#398); None to start whatever is
            open.

    Raises:
        BattleRefusal: not a lobby, more places open than were shown, unready
            players, or too few combatants.
    """
    with transaction.atomic():
        battle = Battle.objects.select_for_update().get(pk=battle_id)
        if (
            open_places_seen is not None
            and battle.status == Battle.STATUS_LOBBY
            and _open_places(battle).count() > open_places_seen
        ):
            raise BattleRefusal(refusal_words().services.place_opened)
        return _start_locked(battle)


class StalePools(BattleRefusal):
    """A record-writing fight whose figures no longer match their records.

    A refusal in the player's words (#842). The advance and a player's
    choice (which resumes the turn) both reach it, and both views answer it
    with the readout beside it (#112).
    """


class BattleInLobby(BattleRefusal):
    """A battle asked to advance before it has started.

    Its own type since issue #13, so the advance view could answer this
    refusal in its words while every other exception the engine raises stays
    behind a fixed message; a :class:`BattleRefusal` since #39, as every
    refusal the battle views show is.
    """


def _figure_pools(combatant_state) -> tuple[int, int, int, int]:
    """A figure's Fatigue, Body, Mana and debt, as :func:`_record_pools`
    gives the record's."""
    return (
        combatant_state.fatigue,
        combatant_state.body,
        combatant_state.mana,
        combatant_state.debt,
    )


def _record_pools(combatant_state, character: Character) -> tuple[int, int, int, int]:
    """What the record holds now, as the board would have taken it.

    Fatigue and Body as the record's current pools; Mana capped at the
    figure's own pool, as :func:`snapshot_character` caps it. A character
    with no Mana Pool on the record has no mana to compare, so the figure's
    own stands. The mana owed (tarmar-engine #28) as the record owes it,
    as :func:`snapshot_character` seats it: a debt a Game Master settled
    mid-fight must not go on being rolled against or paid back on the board.
    """
    fatigue, body = character.pools()
    mana = (
        min(int(combatant_state.max_mana), current_mana(character))
        if character.free_spell_points
        else combatant_state.mana
    )
    return (
        fatigue - character.fatigue_damage,
        body - character.body_damage,
        mana,
        character.mana_owed,
    )


def withheld_characters(battle: Battle) -> dict[int, str]:
    """Characters this record-writing fight may no longer write, and why.

    A fight writes to records because of who made it: a Games Master
    session's fight for its owner's characters, and any character a Game
    Master may change; a battle a Game Master runs because he runs it
    (``Battle.writes_to_records``, fixed at creation). The maker's role is
    read again here, on every write-back, so a demoted account stops writing
    to what the role let it write (review of #837, the executor's rule on the
    board). Coordinator's finding; the kinds are split as the standing rule
    splits them, and Spencer may overrule.

    Returns:
        ``{character_id: reason}``, the reason in the words of
        ``[services] withheld_other_players`` or ``withheld_not_game_master``
        (config/battle-rulings.toml); empty when the fight writes to no record
        or its maker still holds whatever let it write.
    """
    if not battle.writes_to_records or battle.created_by_id is None:
        return {}
    maker = type(battle.created_by).objects.get(pk=battle.created_by_id)
    session_fight = battle.gm_sessions.exists()
    if not session_fight and is_dm(maker):
        return {}
    seated = battle.combatants.filter(
        is_saved_character=True, character__isnull=False, character__is_deleted=False
    ).values_list("character_id", "character__user_id")
    if session_fight:
        if is_dm(maker):
            return {}
        return {
            character_id: words().services.withheld_other_players
            for character_id, owner_id in seated
            if owner_id != maker.pk
        }
    reason = words().services.withheld_not_game_master
    return {character_id: reason for character_id, _owner in seated}


def _note_withheld(battle: Battle) -> None:
    """Say in the battle log, once each, which records the fight stopped writing.

    The log is kept with the battle and read on every load, so this is the
    persistent notice the change owes the table; nothing transient.
    """
    withheld = withheld_characters(battle)
    if not withheld:
        return
    names = dict(
        battle.combatants.filter(character_id__in=withheld).values_list(
            "character_id", "display_name"
        )
    )
    for character_id, reason in withheld.items():
        if battle.events.filter(payload__records_withheld=character_id).exists():
            continue
        _control_event(
            battle,
            words().services.records_withheld.format(
                name=names.get(character_id, words().services.a_character),
                reason=reason,
            ),
            {"records_withheld": character_id},
        )
    battle.save(update_fields=["state_json", "updated_at"])


def _pools_answer_to_records(battle: Battle) -> bool:
    """Whether the fight's pools must match its characters' records (#842).

    Only a fight that writes to records holds its figures to them. Classic
    rules carry no Fatigue or Body the record holds (their ST track is the
    figure's own, FigureVitals says so), so a classic fight writes only a
    death, and has no pools that could go stale. Intended; noted on #842.
    """
    return battle.writes_to_records and battle.rules_profile != CLASSIC_PROFILE


def _moved_figures(battle: Battle, state) -> list[tuple[BattleCombatant, object]]:
    """Seated characters whose record moved since the board last wrote it (#842).

    A fight that writes to records writes each turn's losses as it commits
    them (#750, #751), so between turns every living figure's pools equal
    its character's record. When they do not, something outside this fight
    moved the record: a Game Master's healing while the fight sat unfinished,
    a turn of another unfinished fight the character also sits in, or a
    restart whose hand-back was floored at unhurt. Advancing then would
    fight on with pools the character no longer has. A dead figure, or a
    character dead on the record, takes nothing more, so is not compared.

    Returns:
        ``(combatant, figure state)`` for each that moved, in roster order.
    """
    if not _pools_answer_to_records(battle):
        return []
    figures = {figure.combatant_id: figure for figure in state.combatants}
    moved = []
    # A record the fight no longer writes is not one its pools answer to.
    withheld = withheld_characters(battle)
    rows = battle.combatants.filter(
        is_saved_character=True, character__isnull=False, character__is_deleted=False
    ).select_related("character")
    for combatant in rows.order_by("pk"):
        figure = figures.get(combatant.pk)
        character = combatant.character
        if figure is None or character is None or character.pk in withheld:
            continue
        if not figure.alive or not character.is_alive or not character.is_complete:
            continue
        if _figure_pools(figure) != _record_pools(figure, character):
            moved.append((combatant, figure))
    return moved


def stale_pools_refusal(names: Sequence[str]) -> str:
    """The stale-pools refusal naming ``names`` (#842): the one place it is
    worded, for the refusal and for the page's readout alike."""
    return refusal_words().services.stale_pools.format(names=listed(names))


def _refuse_moved_figures(battle: Battle, state) -> None:
    """Refuse to go on from pools the records no longer hold (#842).

    A fight that writes to records goes on only from what the records hold
    (coordinator's ruling under the standing rule). The advance asks before
    it runs a turn, and a player's choice asks before it is stored (#133),
    so a refused choice leaves nothing to replay.

    Raises:
        StalePools: naming every figure :func:`_moved_figures` finds.
    """
    moved = _moved_figures(battle, state)
    if moved:
        raise StalePools(
            stale_pools_refusal([combatant.display_name for combatant, _ in moved])
        )


def stale_pools(battle: Battle) -> list[str]:
    """The names of the figures :func:`_moved_figures` finds, for the page."""
    if not battle.writes_to_records or not battle.state_json:
        return []
    if battle.status in (Battle.STATUS_FINISHED, Battle.STATUS_STALEMATE):
        return []
    state = profiles.for_battle(battle).load(battle.state_json)
    return [
        combatant.display_name for combatant, _figure in _moved_figures(battle, state)
    ]


def resnapshot_pools(battle_id: int, *, is_game_master: bool) -> Battle:
    """Take each moved figure's pools from its character record (issue #842).

    The Game Master's answer to the stale-pools refusal (``stale_pools`` in
    ``config/battle-refusals.toml``): the board takes the record's current
    Fatigue, Body and Mana and the mana owed
    (tarmar-engine #28), a figure at 0 or below
    comes down, and the log says so. Nothing is written to the record, which
    is what the board now agrees with. Coordinator's ruling under the
    standing rule; Spencer may overrule.

    Every seated choice stored this turn is cleared with the take, and the
    log says so (issue #154): each was made against the old pools. A person
    whose move was awaited is asked again at once
    (:func:`_clear_seated_choices`). That holds for a turn stopped at a push
    too, whose dice are on the page (#385): it was rolled on pools the Game
    Master is replacing, so it is played again on the new ones.

    A battle that is over takes nothing: its board is how the fight came out
    (tarmar-studio #366), and a record healed since would rewrite that.

    Raises:
        ValueError: A player asking, a battle that is over, or nothing to take.
    """
    if not is_game_master:
        raise BattleRefusal(refusal_words().services.resnapshot_game_master_only)
    with transaction.atomic():
        battle = Battle.objects.select_for_update().get(pk=battle_id)
        if not battle.state_json:
            raise BattleRefusal(refusal_words().services.not_started)
        if battle.is_over:
            raise BattleRefusal(refusal_words().services.battle_over)
        profile = profiles.for_battle(battle)
        state = profile.load(battle.state_json)
        moved = _moved_figures(battle, state)
        if not moved:
            raise BattleRefusal(refusal_words().services.pools_already_held)
        lines = []
        said = words().services
        for combatant, figure in moved:
            fatigue, body, mana, debt = _record_pools(figure, combatant.character)
            lines.append(
                said.figure_pools.format(
                    name=combatant.display_name,
                    fatigue_was=figure.fatigue,
                    fatigue=fatigue,
                    body_was=figure.body,
                    body=body,
                    mana_pool=words().cast_stage.mana_pool,
                    mana_was=figure.mana,
                    mana=mana,
                )
                # The debt (tarmar-engine #28) only where either side owes.
                + (
                    said.figure_owed.format(owed_was=figure.debt, owed=debt)
                    if figure.debt or debt
                    else ""
                )
            )
            figure.fatigue, figure.body, figure.mana = fatigue, body, mana
            figure.debt = debt
            figure.conscious = fatigue > 0 and body > 0
        battle.state_json = dump_state(state)
        # Every seat's stored choice was made against the old pools (#154).
        _clear_seated_choices(
            battle,
            said.pools_taken.format(pools="; ".join(lines)),
            {RESNAPSHOT_KEY: [combatant.pk for combatant, _figure in moved]},
        )
        battle.save(update_fields=SEATED_CHOICE_FIELDS)
    return battle


def _lost(start: int | None, end: int | None) -> int:
    """How much a pool fell from ``start`` to ``end``; 0 when it has no pool."""
    if start is None or end is None:
        return 0
    return start - end


def fight_reports(
    battle: Battle,
    before: dict[int, profiles.FigureVitals],
    after: dict[int, profiles.FigureVitals],
    *,
    turn: int,
    closes: str = "",
    started: dict[int, profiles.FigureVitals] | None = None,
    survival_savers: Mapping[int, tuple[int, int]] | None = None,
) -> list[FightReport]:
    """What the board did to each saved character between two snapshots.

    The battle side of :class:`characters.services.FightReport`, the write-back
    contract (issues #750, #751): one report per saved character whose figure
    lost or regained pools, or died, between ``before`` and ``after`` -- and,
    when ``closes`` says the fight's history line is due, one for every saved
    character, so the line is written even for a turn that did nothing to them.

    Nothing at all for a battle that does not write to records
    (``Battle.writes_to_records``): a player's own battle, lobby or classic
    crossing leaves every record as it was.

    Only a *saved* character (``is_saved_character``, one brought from the
    character list or a Games Master session) has a record beyond this
    fight. A fighter generated for a battle is saved as a ``Character`` row
    too, but the battle is its whole life; and another player's public
    character seated by someone who is not a Game Master fights as a copy
    (:func:`create_battle`).

    Args:
        battle: The battle.
        before: The figures' vitals at the start of what is being reported.
        after: Their vitals at its end.
        turn: The turn the reports name.
        closes: ``characters.services.FIGHT_ENDED`` or ``FIGHT_RESTARTED``
            when the fight's history line is due, else ``""``.
        started: The figures' vitals when the fight began, the history
            line's old value when the fight ends.
        survival_savers: The figures whose survival save the reported turn
            rolled, each with the Fatigue and Body the save was rolled at
            (:meth:`~battle.profiles.BattleProfile.survival_savers`, #248).

    Returns:
        The reports that change anything, in roster order.
    """
    if not battle.writes_to_records:
        return []
    withheld = withheld_characters(battle)
    rows = [
        (combatant_id, character_id)
        for combatant_id, character_id in battle.combatants.filter(
            is_saved_character=True,
            character__isnull=False,
            character__is_deleted=False,
        )
        .order_by("pk")
        .values_list("pk", "character_id")
        # Not a record this fight may still write (review of #837).
        if character_id not in withheld
    ]
    # Who the history names (second review): the AI-Game Master for a fight
    # from its session, whose foes are its own -- the player who started it
    # did not mark their own wounds -- and otherwise the Game Master who made
    # the battle count, by role when that account is gone.
    if battle.foes_belong_to_game_master:
        author = character_services.GAMES_MASTER_AUTHOR
    elif battle.created_by is None:
        author = GAME_MASTER
    else:
        author = battle.created_by.username
    reports = []
    for combatant_id, character_id in rows:
        start, end = before.get(combatant_id), after.get(combatant_id)
        # A figure missing from one side (a lobby seat that never reached the
        # board) has nothing to compare.
        if start is None or end is None:
            continue
        began = (started or {}).get(combatant_id)
        saved_against = (survival_savers or {}).get(combatant_id)
        report = FightReport(
            character_id=character_id,
            fight=battle.name,
            turn=turn,
            fatigue_lost=_lost(start.fatigue, end.fatigue),
            body_lost=_lost(start.body, end.body),
            mana_spent=_lost(start.mana, end.mana),
            # What the debt rose by: the fall from the end back to the start.
            debt_incurred=_lost(end.debt, start.debt),
            died=start.alive and not end.alive,
            closes=closes,
            started_fatigue=began.fatigue if began is not None else None,
            started_body=began.body if began is not None else None,
            started_mana=began.mana if began is not None else None,
            started_debt=began.debt if began is not None else None,
            author=author,
            survival_save_pools=saved_against,
        )
        if report.changes_anything:
            reports.append(report)
    return reports


def surrendered(battle: Battle) -> dict[int, profiles.FigureVitals]:
    """Who has surrendered in this battle, and as they were when they did.

    A figure that surrenders leaves the board (:func:`surrender`), so the log
    line that says so is the only record of it: a restart clears the log, and
    the replay has everybody back.

    Args:
        battle: The battle.

    Returns:
        Each surrendered figure's vitals by its row id, in the order they
        surrendered.
    """
    lines = battle.events.filter(payload__has_key=SURRENDERED_KEY).order_by(
        BattleEvent.SEQUENCE
    )
    return {
        payload[SURRENDERED_KEY]: profiles.FigureVitals(**payload[VITALS_KEY])
        for payload in lines.values_list("payload", flat=True)
    }


def _vitals_reached(
    battle: Battle, profile: profiles.BattleProfile
) -> dict[int, profiles.FigureVitals]:
    """Every figure's vitals as the fight has left it: the board's, and those
    a figure that surrendered left it with."""
    return surrendered(battle) | profile.figure_vitals(profile.load(battle.state_json))


def results_recorded(battle: Battle) -> bool:
    """Whether this fight has already hurt or killed a character on the record.

    Asked before a restart: once it has, only a Game Master may restart it
    (:func:`restart_battle`), and the page offers the control accordingly.
    Always false for a battle that writes to no record.
    """
    if not (
        battle.writes_to_records and battle.initial_state_json and battle.state_json
    ):
        return False
    profile = profiles.for_battle(battle)
    starting = profile.figure_vitals(profile.load(battle.initial_state_json))
    reached = _vitals_reached(battle, profile)
    return bool(fight_reports(battle, starting, reached, turn=battle.turn_number))


def _write_back(reports: list[FightReport]) -> None:
    """Hand each report to the character record, in the caller's transaction."""
    character_services.lock_characters([report.character_id for report in reports])
    for report in reports:
        character_services.record_fight(report)


def restart_battle(battle_id: int, *, is_game_master: bool = False) -> Battle:
    """Replay this battle from turn 0 with the same roster and seed.

    The turn-0 snapshot taken at creation goes back into ``state_json``, the
    event log is cleared, and the turn counter and status reset — so the next
    advance is turn 1 again, event for event, because the Roller is seeded
    ``battle.seed + battle.turn_number``. Combatants keep the names they
    carry now: a rename made mid-battle survives the restart.

    A classic battle's crossing notes survive too (#288): they describe the
    roster the restart puts back — deterministic from it, and irrecoverable
    once deleted, since the pre-crossing roster is not persisted — so
    clearing the log keeps the rows :func:`_record_crossing` marked with
    ``payload["crossing"]``.

    In a fight that writes to records (``Battle.writes_to_records``), what
    the abandoned run did to saved characters' pools is handed back to their
    records, because the replay takes it again; a death stays recorded
    (issue #750), and the dead go back on the board dead, which the log
    says (issue #854). A character no longer in the fight's session stays off
    the replay (:func:`withdrawn_seats`), so its record keeps what the fight
    did to it (tarmar-studio #413). Once such a fight has marked a record at
    all, only a Game Master may restart it (:func:`results_recorded`). A
    player's own battle writes nothing and restarts as it always has (#188).

    Args:
        battle_id: The battle.
        is_game_master: Whether a Game Master asked.

    Raises:
        ValueError: for a battle created before the starting snapshot
            existed, or a player restarting a fight that has marked a record.
    """
    with transaction.atomic():
        battle = Battle.objects.select_for_update().get(pk=battle_id)
        if not battle.initial_state_json:
            raise BattleRefusal(refusal_words().services.no_starting_snapshot)
        if not is_game_master and results_recorded(battle):
            raise BattleRefusal(refusal_words().services.results_recorded)
        profile = profiles.for_battle(battle)
        state = profile.load(battle.initial_state_json)
        starting = profile.figure_vitals(state)
        reached = _vitals_reached(battle, profile) if battle.state_json else starting
        for seat in withdrawn_seats(battle):
            # On the finished board or in the log of who surrendered, and not
            # this restart's to undo (#413).
            reached.pop(seat.pk, None)
        abandoned_turn = battle.turn_number
        combatants = list(battle.combatants.select_related("character"))
        for combatant in combatants:
            profile.rename(state, combatant.pk, combatant.display_name)
        if isinstance(state, BattleState):
            # A restart is a start, so it follows the lobby's rule
            # (coordinator's ruling on #372).
            _put_lances_down(state, combatants)
        laid_dead = _lay_recorded_dead(battle, profile, state)
        kept_off = _leave_withdrawn_off(battle, state)
        # Two steps because a JSON key lookup is NULL (not false) for rows
        # whose payload lacks the key, and NOT NULL matches nothing — a
        # one-shot ``exclude(payload__crossing=True)`` would delete no rows.
        crossing_notes = list(
            battle.events.filter(payload__crossing=True).values_list("pk", flat=True)
        )
        battle.events.exclude(pk__in=crossing_notes).delete()
        battle.state_json = dump_state(state)
        battle.turn_number = 0
        battle.status = Battle.STATUS_SETUP
        battle.turns_without_progress = 0
        # A restart abandons any mid-turn player input along with the turn.
        battle.turn_inputs_json = {}
        battle.pending_input_json = {}
        said = words().services
        if laid_dead:
            _control_event(
                battle,
                named_in(laid_dead, said.stays_dead, said.stay_dead),
                {"laid_dead": laid_dead},
            )
        if kept_off:
            _control_event(
                battle,
                named_in(kept_off, said.stays_off, said.stay_off),
                {"withdrawn_kept_off": kept_off},
            )
        battle.save()
        _write_back(
            fight_reports(
                battle,
                reached,
                starting,
                turn=abandoned_turn,
                closes=character_services.FIGHT_RESTARTED,
            )
        )
        _note_withheld(battle)
    return battle


def _lay_recorded_dead(battle: Battle, profile, state) -> list[str]:
    """Put back dead every figure whose character is dead on the record (#854).

    Spencer's ruling: death on the board is a record, and only a Game Master
    reverses it, by an explicit action the ledger names (``revive``), never
    by a restart. A restart puts the turn-0 snapshot back, where every
    figure stood; without this the dead stood up and fought on in the replay
    while the record, which takes nothing more from the dead
    (``apply_fight_report``), said they were dead. Only a fight that writes
    to records answers to them.

    Returns:
        The names laid dead, in roster order.
    """
    if not battle.writes_to_records:
        return []
    rows = battle.combatants.filter(
        is_saved_character=True,
        character__isnull=False,
        character__is_deleted=False,
        character__is_alive=False,
    ).order_by("pk")
    names = []
    for combatant in rows:
        profile.lay_dead(state, combatant.pk)
        names.append(combatant.display_name)
    return names


class PlayerInputNeeded(profiles.TurnPaused):
    """The turn reached a player-controlled combatant with no recorded choice.

    Raised inside :func:`advance_turn`'s transaction (aborting it — nothing
    of the partial turn persists); the caller records which combatant the
    battle now waits on, and the candidate menu computed at the pause. The
    profile's ``run_turn`` fills in the board and the events as they stood
    at the pause (:class:`~battle.profiles.TurnPaused`, tarmar-studio #330),
    which the rolled-back turn does not otherwise keep.
    """

    def __init__(
        self,
        combatant_id: int,
        candidates: list,
        *,
        stale: bool = False,
        choice_key: str | None = None,
    ):
        super().__init__(f"Combatant {combatant_id} awaits a player choice")
        self.combatant_id = combatant_id
        # Where the answer is stored among the turn's choices: the figure's
        # action, or its push (#385).
        self.choice_key = choice_key or str(combatant_id)
        self.candidates = candidates
        # A recorded choice no longer matching the replayed menu (by
        # tampering, a bug, or an update that stopped offering the option)
        # is dropped and re-asked.
        self.stale = stale


class TurnOvertaken(Exception):
    """The turn a choice was stored for was finished before it resumed, by a
    change that could not leave it waiting (:func:`_finish_turn_at_a_push`)."""

    def __init__(self, battle: Battle):
        super().__init__(f"Battle {battle.pk}: the turn was finished already")
        self.battle = battle


def same_target(one, other) -> bool:
    """Do these two target ids name the same combatant?

    Compared as text, because the two sides rarely arrive as the same type:
    a Tarmar combatant is an ``int`` that JSON may deliver as a string, and a
    classic figure is a string ``uid`` that must not be coerced to a number.
    ``None`` (no target) matches only ``None``.
    """
    if one is None or other is None:
        return one is None and other is None
    return str(one) == str(other)


#: The hex a choice aims its spell at in place of a figure (#365): a pair of
#: whole numbers in the act endpoint's body and in ``Battle.turn_inputs_json``,
#: and the engine's own name for it in a decision's payload. A choice stored
#: before it has no such key, and aims at the figure it names.
TARGET_HEX_KEY = "target_hex"


def option_variant(fields: dict) -> dict:
    """What sets one menu option apart from another of the same letter,
    target and spell, from a menu option or a recorded choice.

    How a cast is paid: the mana it pushes into its spell (issue #960) and
    whether it borrows the mana its caster lacks (tarmar-engine #28). And
    whose Runaway an anchor takes back (tarmar-engine #30): the combatant id
    the engine's ``anchor_target`` names, the actor's own for its own. And
    the mana a counter commits against the caster its target names
    (tarmar-engine #31, the engine's ``counter_mana``). And whether a cast
    is a True cast (tarmar-engine #77, the engine's ``true_cast``), which the
    engine offers under the same letter, target and spell as the recipe cast
    of that spell. A missing ``push_mana`` is 0, a missing ``borrow`` or
    ``true_cast`` false and a missing ``anchor_target`` or ``counter_mana``
    ``None``, the plain option, as a menu or a choice stored before Push,
    Borrowing, Runaway, Counterspell or True Magic reads; the engine's
    payload carries each key only when set. An escalation (the engine's
    ``escalate``) is not a variant: every cast of a countered spell at its
    target escalates, so the letter, target and spell already name it. Nor
    does a craft (tarmar-engine #77) need one of its own: it is the engine's
    craft letter with the working's key as its spell, its push, its
    borrowing and its target.

    Args:
        fields: A menu option's payload, a recorded choice, or the act
            endpoint's parsed body.

    Returns:
        ``{"push_mana": int, "borrow": bool, "anchor_target": int | None,
        "counter_mana": int | None, "true_cast": bool}``.
    """
    anchor_target = fields.get("anchor_target")
    counter_mana = fields.get("counter_mana")
    return {
        "push_mana": fields.get("push_mana") or 0,
        "borrow": bool(fields.get("borrow")),
        "anchor_target": int(anchor_target) if anchor_target is not None else None,
        "counter_mana": int(counter_mana) if counter_mana is not None else None,
        "true_cast": bool(fields.get("true_cast")),
    }


def names_option(option: dict, recorded: dict) -> bool:
    """Does a recorded choice name this menu option?

    The one comparison both sides of a player's choice make: the submission
    against the stored pending menu, and the recorded choice against the
    replayed one. An option is its letter, its target, its spell and its
    variant (:func:`option_variant`): the mana it pushes into that spell
    (issue #960), whether it borrows (tarmar-engine #28), whose Runaway it
    anchors (tarmar-engine #30), the mana a counter commits (tarmar-engine
    #31), and whether it is a True cast (tarmar-engine #77). So a pushed or
    borrowing cast is a different option from the plain cast of the same
    spell, and so is the True cast of it; an anchor names the one Runaway it
    takes back, a counter names its caster and its commitment, a craft names
    its working, its push and its borrowing; and a player may record only a
    push, a borrowing, an anchor, a counter, a True cast or a craft the
    engine offered.

    A cast aimed at a hex (#365) is the menu's cast of that spell, paid for
    the same way, aimed elsewhere; the menu offers it at figures alone, so
    whom the option names does not matter.

    Args:
        option: A menu option's fields, as :meth:`~tarmar_engine.policy.
            Candidate.to_payload` writes them.
        recorded: The choice: ``letter``, ``target_id``, ``spell_key``,
            ``push_mana``, ``borrow``, ``anchor_target``, ``counter_mana``,
            ``true_cast`` and ``target_hex``.
    """
    return (
        option.get("letter") == recorded.get("letter")
        and (
            recorded.get(TARGET_HEX_KEY) is not None
            or same_target(option.get("target_id"), recorded.get("target_id"))
        )
        and (option.get("spell_key") or "") == (recorded.get("spell_key") or "")
        and option_variant(option) == option_variant(recorded)
    )


def _match_candidate(candidates: list, recorded: dict):
    """The replayed candidate a recorded player choice names, or None."""
    for candidate in candidates:
        if names_option(candidate.to_payload(), recorded):
            return candidate
    return None


def _cast_at_hex(state, actor, cast: Candidate, target_hex) -> Candidate | None:
    """A cast off the menu aimed at the hex the player named (#365), described
    as the menu's options are, or ``None`` when the engine would refuse it.

    The engine makes it (``policy.aimed_at_hex``). The hex was checked when
    it was recorded, so ``None`` means the board changed under the choice,
    and its player is asked again. A Shift chosen with the cast is made first,
    so the engine is asked of the board after it (``spell_aim.cast_from``),
    and its words count from the hex the spell is cast from.
    """
    board, caster = spell_aim.cast_from(state, actor, cast)
    if _hex_refusal(board, caster, cast.letter, cast.spell_key, target_hex):
        return None
    return turn_menu.describe(
        state,
        actor,
        policy.aimed_at_hex(board, caster, cast, target_hex),
        ai_choice=False,
    )


#: Advises a figure on a board: the profile's AI with every target, or the
#: same with its answers kept for each board it has seen (:func:`_advised_once`).
Advise = Callable[[Any, Any], tuple[Any, Any, policy.Decision]]


def _advised_once(profile_name: str) -> Advise:
    """The profile's every-target AI, asked once for each place a figure
    stands in and way it faces after a Shift: the boards
    ``spell_aim.after_the_shift`` gives differ in nothing else. Returns each
    answer with the board and figure it was asked of."""
    decide = profiles.decider_for(profile_name, every_target=True)
    asked: dict = {}

    def advise(board, figure) -> tuple[Any, Any, policy.Decision]:
        where = (figure.position, figure.facing)
        if where not in asked:
            asked[where] = (board, figure, decide(board, figure))
        return asked[where]

    return advise


def _read_after_the_shift(
    state, actor, option: Candidate, named: dict, advise: Advise
) -> tuple[Any, Any, Candidate] | None:
    """The engine's own pricing of an option on the board after the Shift
    chosen with it (#365, #382).

    The menu prices its options where the figure stands, but the Shift comes
    first: whom a burst strikes turns on where its caster then stands, and a
    blow's odds on which side of its enemy it lands.

    Args:
        state: The board as the choice is made.
        actor: The figure choosing.
        option: The option, its Shift's hex as its ``destination``.
        named: The option as :func:`names_option` reads one.
        advise: Asks the AI of a board (:func:`_advised_once`).

    Returns:
        The board after the Shift, the figure on it, and the engine's same
        option priced there; ``None`` for an option that takes no Shift, with
        none chosen, and where the menu after it has no such option, as for a
        cast on a friend it leaves behind, which the engine refuses in the log.
    """
    board, figure = spell_aim.after_the_shift(state, actor, option)
    if figure is actor:
        return None
    board, figure, advice = advise(board, figure)
    after = _match_candidate(advice.candidates, named)
    return None if after is None else (board, figure, after)


def _forecast_after_the_shift(
    profile_name: str, state, actor, option: Candidate, named: dict
) -> Candidate:
    """A chosen option with the forecast the log gives of it read from the
    hex of the Shift made before it (#365, #382), by
    :func:`_read_after_the_shift`.

    Args:
        profile_name: The battle's rules profile.
        state: The board as the choice is made.
        actor: The figure choosing.
        option: The chosen option, its Shift on it.
        named: The recorded choice, as :func:`names_option` reads one.

    Returns:
        The option priced after the Shift, or ``option`` itself where
        :func:`_read_after_the_shift` has nothing.
    """
    read = _read_after_the_shift(
        state, actor, option, named, _advised_once(profile_name)
    )
    if read is None:
        return option
    _board, _figure, after = read
    return replace(
        option, score=after.score, forecast=after.forecast, rationale=after.rationale
    )


def _with_shift_readings(profile_name: str, state, actor, menu: list) -> list:
    """A player's menu with how each option that Shifts first reads from
    each hex it may Shift to (#382), for the page to show once a hex is
    picked. A cast's is the cast stage's own (:func:`caster_magic`, #365); a
    classic menu has no Shifts to read.

    Args:
        profile_name: The battle's rules profile.
        state: The board the menu was built on.
        actor: The figure choosing.
        menu: Its menu (``turn_menu.player_menu``).

    Returns:
        The menu, each such option with its ``shift_readings``, empty where
        no hex has one.
    """
    if profile_name != TARMAR_PROFILE:
        return menu
    advise = _advised_once(profile_name)
    read = []
    for option in menu:
        if not _read_from_its_hexes(option.letter) or not option.destinations:
            read.append(option)
            continue
        named = option.to_payload()
        readings = tuple(
            (cell, turn_menu.shift_reading(*after))
            for cell in option.destinations
            if (
                after := _read_after_the_shift(
                    state, actor, replace(option, destination=cell), named, advise
                )
            )
            is not None
        )
        read.append(replace(option, shift_readings=readings))
    return read


def _read_from_its_hexes(letter: str) -> bool:
    """Does the page read an option with this letter from each hex of its
    Shift (:func:`_with_shift_readings`)? A cast's are the cast stage's."""
    base = base_option(letter)
    return base in SHIFT_OPTIONS and base not in CAST_OPTIONS


def with_stored_shift_readings(
    profile_name: str, state, figure_id: int | str, candidates: list[dict]
) -> list[dict]:
    """A pending menu as stored, each option that Shifts first with how it
    reads from each of its hexes (#382).

    A pause stored before the readings has none, and the page would then
    read a Shift's hex differently from the log, which prices the choice
    from there. They are read here as the pause reads them
    (:func:`_with_shift_readings`), from the board the menu was built on, into
    copies: the stored menu and its token are left as they are.

    Args:
        profile_name: The battle's rules profile.
        state: The board the menu was built on (``profiles.shown_state``).
        figure_id: The awaited figure.
        candidates: The menu as the page reads it (``turn_menu.stored_menu``).

    Returns:
        ``candidates``, with readings filled into each such option that has
        none.
    """
    unread = [
        index
        for index, entry in enumerate(candidates)
        if _read_from_its_hexes(entry["letter"])
        and entry.get(turn_menu.DESTINATIONS_KEY)
        and turn_menu.SHIFT_READINGS_KEY not in entry
    ]
    if profile_name != TARMAR_PROFILE or not unread:
        return candidates
    actor = state.by_id(int(figure_id))
    read = _with_shift_readings(
        profile_name, state, actor, turn_menu.player_menu(profile_name, state, actor)
    )
    filled = list(candidates)
    for index in unread:
        entry = candidates[index]
        option = _match_candidate(read, turn_menu.naming_the_caster(entry, figure_id))
        readings = (
            None
            if option is None
            else turn_menu.menu_payload(option).get(turn_menu.SHIFT_READINGS_KEY)
        )
        if readings is not None:
            filled[index] = {**entry, turn_menu.SHIFT_READINGS_KEY: readings}
    return filled


def _hex_refusal(
    state, actor, letter: str, spell_key: str | None, target_hex
) -> str | None:
    """Why a Tarmar option may not be aimed at a hex, in the engine's words,
    or ``None`` for a cast that may."""
    if base_option(letter) not in policy.AIMING_OPTIONS or not spell_key:
        return policy.ONLY_SPELLS_AIM
    return policy.aim_refusal(state, actor, spell_key, target_hex)


def manual_controllers(battle: Battle) -> dict:
    """Every combatant the turn must stop for, mapped to who decides it.

    The one place "is this combatant played by a person?" is answered
    (#308). It is a *mode* now, not a shape: a row is manual because it was
    created or set manual, and each row has its own (#337). Before this, the answer was
    ``player_id is not None``, which had two faults — it could not express
    "the AI runs my seat for a while", and it silently missed a guest's
    seat (#305 put the guest's key on ``guest_key``, not on ``player``), so
    a guest who claimed a seat was played by the AI.

    Values are the *label* the decision event credits, not an identity;
    who may actually submit is :func:`battle.access.decides_for`.
    """
    return {
        combatant.pk: control.owner_label(battle, combatant)
        for combatant in battle.combatants.select_related("player")
        if control.is_manual(battle, combatant)
    }


def _control_event(battle: Battle, message: str, payload: dict) -> BattleEvent | None:
    """File a control change in the battle log, or nothing if there is no log.

    Numbering runs through the profile so the line takes the next sequence
    the engine itself would have taken — and, for Tarmar, the bumped
    counter is written back into ``state_json``, because that is where a
    Tarmar battle keeps it. A battle still in its lobby has no state and no
    log yet: nothing has been decided, so there is nothing to explain, and
    inventing a sequence there would collide with the engine's own
    numbering once the lobby closes.

    A pause's stored board takes the bumped counter too (tarmar-studio
    #330), so it never names a next number the log has passed.
    """
    if not battle.state_json:
        return None
    profile = profiles.for_battle(battle)
    state = profile.load(battle.state_json)
    minted = profile.mint_event(
        state,
        phase=0,
        event_type=BattleEvent.STATUS,
        actor="",
        payload=payload,
        message=message,
    )
    event = BattleEvent.objects.create(battle=battle, **minted)
    battle.state_json = dump_state(state)
    _number_paused_board(battle, profile, state)
    return event


def _settle_control_change(
    battle: Battle, manual_before: Collection[int], message: str, payload: dict
) -> BattleEvent | None:
    """Log a control change, and ask again the seats it can affect.

    A figure handed to the AI or to a person mid-turn changes who decides
    it, and so what the turn does before the seats after it choose: the
    AI's move is not the dropped choice, and a person's is not the AI's. A
    stored choice made on the board its chooser saw would play on another
    one, unconfirmed: the same case as a ruling's (#154, #169). So where any
    figure's effective mode changed, the stored choices from the earliest
    such figure on, in this turn's order, are dropped; the seats that act
    before it chose on a board the change does not touch, and keep theirs.
    The awaited seat, or the first one the turn now stops for, is asked at
    once (:func:`_clear_seated_choices`); an awaited figure the AI now
    speaks for is no longer waited on. A change that leaves every figure deciding as it
    did only files its line.

    Args:
        battle: The battle, locked by the caller, the change already made.
        manual_before: The figures the turn stopped for before the change
            (:func:`manual_controllers`' keys).
        message: The change's log line.
        payload: The log line's payload.

    Returns:
        The log line (None when the battle has no log yet).
    """
    changed = set(manual_controllers(battle)) ^ set(manual_before)
    if not changed:
        return _control_event(battle, message, payload)
    return _clear_seated_choices(battle, message, payload, changed=changed)


def set_hth_agreement(
    battle_id: int,
    actor: Actor,
    *,
    agreed: bool,
    whole_battle: bool = False,
    pair: tuple[int, int] | None = None,
) -> tuple[Battle, BattleEvent | None]:
    """Mark, or unmark, the whole battle or one pair "HTH by agreement" (#867).

    Spencer's ruling of 2026-10-09: "a Game Master marks a battle, or a
    pair, as 'HTH by agreement'; players alone still need the engine's
    entry condition." The Game Master is the fight's runner
    (:func:`runs_the_seats`: a session fight's owner, any other battle's
    maker, while a Game Master account), as for a seat hand-off; another Game
    Master is a spectator here, and a player's own practice battle has no
    Game Master to mark it (coordinator's ruling under the standing rule;
    Spencer may overrule). This path is the only one that changes the record
    (the admin shows the field read-only). The
    ruling is the battle's (``Battle.hth_agreement_json``); the Tarmar
    profile writes it onto the engine state every turn
    (:func:`battle.agreement.fill`). Each change files one line in the log.

    A change mid-turn changes the seats' menus, so every stored choice is
    dropped and a person whose move was awaited gets a fresh menu under the
    new ruling at once (:func:`_clear_seated_choices`, #169, #215).

    Args:
        battle_id: The battle.
        actor: Who is asking; must be the fight's runner, a Game Master.
        agreed: Mark (True) or unmark (False).
        whole_battle: The change is to the whole battle.
        pair: Otherwise, the two ``BattleCombatant`` pks the change is to.

    Returns:
        The battle, and the log line (None when nothing changed or the
        battle has no log yet).

    Raises:
        ValueError: not the fight's Game Master, a classic battle, neither or both of
            ``whole_battle`` and ``pair``, or a pair that is not two enemies
            in this battle.
    """
    hth_words = words().hth_agreement
    if whole_battle == (pair is not None):
        raise BattleRefusal(hth_words.refuse_scope)

    def change(
        battle: Battle, game_master: User, figures: dict[int, BattleCombatant]
    ) -> _RulingChange | None:
        names = {pk: row.display_name for pk, row in figures.items()}
        current = agreement.Agreement.of(battle)
        key = None
        if pair is not None:
            first, second = pair
            if first == second:
                raise BattleRefusal(hth_words.refuse_pair)
            if figures[first].team and figures[first].team == figures[second].team:
                raise BattleRefusal(
                    hth_words.refuse_same_side.format(
                        first=names[first], second=names[second]
                    )
                )
            key = agreement.pair_key(first, second)
            pairs = set(current.pairs)
            if agreed:
                pairs.add(key)
            else:
                pairs.discard(key)
            updated = agreement.Agreement(current.whole_battle, frozenset(pairs))
        else:
            updated = agreement.Agreement(agreed, current.pairs)
        if updated == current:
            return None
        return _RulingChange(
            battle_field=updated.battle_field,
            stored=updated.to_json(),
            message=agreement.change_message(
                whole_battle=agreed if whole_battle else None,
                pair=key,
                agreed=agreed,
                names=names,
                by=game_master_name(game_master.username),
            ),
            payload={
                "hth_agreement": updated.to_json(),
                "scope": "battle" if whole_battle else "pair",
                "pair": list(key) if key is not None else None,
                "agreed": agreed,
            },
        )

    return _record_ruling(
        battle_id,
        actor,
        game_master_only=hth_words.game_master_only,
        refuse_classic=hth_words.refuse_classic,
        combatant_ids=pair or (),
        refuse_combatant=hth_words.refuse_pair,
        takes_back=not agreed,
        change=change,
    )


#: The fields :func:`_clear_seated_choices` may change, for a save that
#: names its fields.
SEATED_CHOICE_FIELDS = (
    "turn_inputs_json",
    "pending_input_json",
    "status",
    "state_json",
    "updated_at",
)


def _awaits_a_push(battle: Battle) -> bool:
    """Whether the turn has stopped to ask about a push (#385): every action
    is played by then, and its dice are on the page."""
    pending = battle.pending_input_json or {}
    return battle.status == Battle.STATUS_AWAITING and push_menu.asks_about_a_push(
        pending.get("candidates", [])
    )


def _finish_turn_at_a_push(battle: Battle) -> tuple[Battle, list[BattleEvent]]:
    """Finish a turn that waits only on a push, before the battle changes.

    The pause for a push comes after every blow (#385), and the changes that
    ask the seats again (:func:`_clear_seated_choices`) take the turn back to
    its start and the same seed. There a player would choose again having
    seen the dice, or leave the fight without the wounds. So the turn is
    played out first, to the records too, and the change falls between two
    turns. A push nobody had chosen is not made, and the log says whose. A
    figure that leaves the fight gains nothing by that, and nobody is kept in
    it by a question another player has not answered.

    Args:
        battle: The battle, locked by the caller, the change not yet made.

    Returns:
        The battle, which the turn may have ended, and the turn's log lines;
        the battle as given and no lines where it waits on no push, or where
        a stored choice is no longer offered (an update dropped the option)
        and the turn cannot be finished.

    Raises:
        StalePools: The records moved under a record-writing fight, so the
            turn cannot be finished until the Game Master settles them.
    """
    if not _awaits_a_push(battle):
        return battle, []
    unanswered: list[str] = []
    try:
        battle, events = _advance_turn_once(battle.pk, unanswered=unanswered)
    except PlayerInputNeeded:
        logger.warning("Battle %s: its turn could not be finished", battle.pk)
        return battle, []
    line = None
    if unanswered:
        line = _control_event(
            battle,
            words().services.push_not_chosen.format(
                names=_seat_names(battle, unanswered)
            ),
            {"push_not_chosen": [push_menu.figure_of(key) for key in unanswered]},
        )
        battle.save()
    if battle.is_over:
        transaction.on_commit(lambda: battle_ended.send(sender=Battle, battle=battle))
    return battle, [*events, line] if line is not None else events


def _clear_seated_choices(
    battle: Battle,
    message: str,
    payload: dict,
    *,
    changed: Collection[int] | None = None,
) -> BattleEvent | None:
    """Ask the seats again after a change mid-turn, and log the change.

    A stored choice was made against a menu whose rows, odds and costs came
    from the board and the rulings as they stood. A path that changes either
    between the choice and its replay (the Game Master taking the pools from
    the records, issue #154; a figure taken off the board; a Game Master's
    ruling, #169) would leave a choice that is still legal to play
    unconfirmed with odds nobody saw, so every stored choice is dropped. A
    change of who decides some figures (``changed``) alters only the turn
    from the earliest of them on, so the choices of the seats that act
    before it stand (:func:`_dry_run_turn`).

    A person whose move was awaited gets a fresh menu at once (#215),
    without the Game Master pressing Advance again: the same run of the turn
    that settles which choices stand finds who it now stops for. The log
    line, ``message``, names what was cleared and why: every choice in the
    configured ``choices_cleared``, those the change reaches in
    ``later_choices_cleared``, one whose replayed menu no longer offers it in
    ``stale_choice_dropped``, and nothing when nothing was. The caller saves the battle
    (:data:`SEATED_CHOICE_FIELDS`).

    Args:
        battle: The battle, locked by the caller, the change already made.
        message: The change's log line.
        payload: The log line's payload.
        changed: The figures a control change changed the controller of;
            None for a change that alters every seat's turn.

    Returns:
        The log line (None when the battle has no log yet).
    """
    stored = dict(battle.turn_inputs_json or {})
    was_awaiting = battle.status == Battle.STATUS_AWAITING
    run = None
    if was_awaiting or (changed is not None and stored):
        run = _dry_run_turn(
            battle, stored if changed is not None else {}, changed=changed or ()
        )
    kept = dict(run.kept) if run is not None else {}
    battle.turn_inputs_json = kept
    if was_awaiting:
        battle.pending_input_json = {}
        battle.status = Battle.STATUS_PAUSED
        if run is not None and run.needed is not None:
            _park_on_awaited_seat(battle, run.needed)
    # Two reasons a choice goes, said apart: the change alters the turn it
    # was made on, or the battle parked on a seat whose stored choice its
    # replayed menu no longer offers (by tampering, a bug, or an update
    # that stopped offering the option).
    by_the_change = [seat for seat in stored if seat not in kept]
    # Only the seat the battle parks on can be dropped for a stale menu.
    stale = [seat for seat in kept if seat not in battle.turn_inputs_json]
    said = ""
    if by_the_change and len(by_the_change) == len(stored):
        said = words().services.choices_cleared
    elif by_the_change:
        said = words().services.later_choices_cleared.format(
            names=_seat_names(battle, by_the_change)
        )
    if stale:
        said += words().services.stale_choice_dropped.format(
            name=_seat_names(battle, stale)
        )
    # The run read the board before this line was filed: the line moves
    # only the log's numbering, which no decision or menu reads.
    return _control_event(battle, message + said, payload)


def _seat_names(battle: Battle, seats: list[str]) -> str:
    """The figures ``seats`` (stored-choice keys) name, in prose, in order,
    each once though its action and its push (#385) are both among them."""
    figures = list(dict.fromkeys(push_menu.figure_of(seat) for seat in seats))
    names = dict(
        battle.combatants.filter(pk__in=figures).values_list("pk", "display_name")
    )
    return listed([names[figure] for figure in figures if figure in names])


@dataclass(frozen=True)
class _DryRun:
    """What a run of the turn on a copy of the board found (#215).

    Attributes:
        kept: The stored actions that stand, by seat. An answered push (#385)
            is not among them: a change that clears choices finds the turn
            finished (:func:`_finish_turn_at_a_push`).
        needed: Where the run stopped for a person; None when nobody
            stopped it.
    """

    kept: Mapping[str, Any]
    needed: PlayerInputNeeded | None


def _dry_run_turn(
    battle: Battle, inputs: Mapping[str, Any], *, changed: Collection[int] = ()
) -> _DryRun | None:
    """Run the turn on a copy of the board, as the next advance would.

    The same seed and decider :func:`advance_turn` uses, so the seat and
    menu found are the ones the next advance would find; nothing of the run
    is kept, and a change mid-turn never commits a turn of its own. The
    stored choices in ``inputs`` stand for the seats the turn decides before
    the first figure in ``changed``; from that figure on, a stored choice was
    made on a turn the change alters, so it is set aside and its seat asked
    again.

    Args:
        battle: The battle, locked by the caller.
        inputs: The stored choices to replay, by seat.
        changed: The figures whose controller changed; none, and every
            choice in ``inputs`` stands.

    Returns:
        What the run found; None when the turn cannot be run, because the
        battle has no board yet or the records moved under a record-writing
        fight (the advance would refuse), and then no choice stands.
    """
    if not battle.state_json:
        return None
    profile = profiles.for_battle(battle)
    state = profile.load(battle.state_json)
    if _pools_answer_to_records(battle) and _moved_figures(battle, state):
        return None
    # The decider reads this as each seat decides, so a choice set aside here
    # is asked again when its seat's turn comes.
    standing = dict(inputs)
    controllers = manual_controllers(battle)
    decide = _human_decider(profile, controllers, standing)
    choose_retreat = _human_retreat(profile, controllers, standing)
    kept: dict[str, Any] = {}
    reached_the_change = False

    def deciding(state, actor):
        nonlocal reached_the_change
        combatant_id = profile.actor_id(actor)
        if not reached_the_change and combatant_id in changed:
            reached_the_change = True
            for seat in set(standing) - set(kept):
                del standing[seat]
        seat = str(combatant_id)
        if not reached_the_change and seat in standing:
            kept[seat] = standing[seat]
        return decide(state, actor)

    try:
        profile.run_turn(state, profile.roller(), deciding, choose_retreat)
    except PlayerInputNeeded as needed:
        return _DryRun(kept=kept, needed=needed)
    return _DryRun(kept=kept, needed=None)


#: ``pending_input_json``'s key for the token naming the menu a pause offers
#: (#215 review), which the page sends back with its choice.
MENU_TOKEN_KEY = "menu"
#: The menu a choice sent with no token names (#215 review): the act
#: endpoint's, for a body without one. Only a page from before the token
#: sends that, so a pause that carries a token asks for a reload rather than
#: a new choice. No token is empty, so this never names a real menu.
NO_MENU_SENT = ""


def menu_token(candidates: list[dict]) -> str:
    """A short token naming one menu, the same for the same options.

    A ruling can rebuild the awaited figure's menu in place, on the same
    figure and turn (#215), so the figure and turn alone (#644) no longer
    name the menu a choice was made on; this does. The options as stored,
    hashed, so a re-ask that leaves the menu as it was keeps its token.

    Args:
        candidates: The pause's menu, as ``pending_input_json`` stores it.

    Returns:
        Sixteen hex digits.
    """
    canonical = json.dumps(candidates, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def _park_on_awaited_seat(battle: Battle, needed: PlayerInputNeeded) -> None:
    """Park the battle on the person a run of the turn stopped for.

    The awaited seat, the turn and the menu built at the pause, and the
    moment the menu was built in (tarmar-studio #330): the board as it
    stood, numbered as the saved state is, and the turn's events before
    the pause, unnumbered, since the figures that acted earlier in the turn
    have moved and the rolled-back turn keeps none of it. Every pause is
    parked here, so a re-ask after a control change or a ruling replaces
    the board and events with its own run's. A stored choice the replayed
    menu no longer offers is dropped, so it is asked again. The caller
    saves the battle.

    Args:
        battle: The battle, locked by the caller.
        needed: Where the run stopped, and the menu it built there.
    """
    battle.status = Battle.STATUS_AWAITING
    # The menu keeps the hexes each option may take (#819, #866).
    candidates = [turn_menu.menu_payload(candidate) for candidate in needed.candidates]
    battle.pending_input_json = {
        "combatant_id": needed.combatant_id,
        "turn": battle.turn_number + 1,
        "candidates": candidates,
        # The token names the menu alone, not the board or the events beside
        # it: it says which options a choice was made on, and a re-ask that
        # leaves those as they were must keep it (#215), or a page holding
        # that same menu is refused. The board's event counter moves with
        # every line filed while the battle waits, with no change to the
        # menu.
        MENU_TOKEN_KEY: menu_token(candidates),
        PAUSED_BOARD_KEY: needed.board,
        EVENTS_SO_FAR_KEY: needed.events_so_far,
    }
    profile = profiles.for_battle(battle)
    _number_paused_board(battle, profile, profile.load(battle.state_json))
    if needed.stale:
        inputs = dict(battle.turn_inputs_json or {})
        inputs.pop(needed.choice_key, None)
        battle.turn_inputs_json = inputs


def _number_paused_board(
    battle: Battle, profile: profiles.BattleProfile, saved: Any
) -> None:
    """Number a pause's stored board as the saved state is (tarmar-studio #330).

    The turn that paused counted events it never saved, so its board would
    name a next number the log has not reached; and a line filed while the
    battle waits (a control change's, a ruling's) moves the saved count on
    after the board was stored. Called wherever either is written, so the
    two always agree. Nothing happens for a battle with no board stored.

    Args:
        battle: The battle, locked by the caller, which saves it.
        profile: The battle's profile.
        saved: ``battle.state_json``, loaded.
    """
    _rewrite_paused_board(
        battle, profile, lambda paused: profile.carry_numbering(paused, saved)
    )


def _rewrite_paused_board(
    battle: Battle, profile: profiles.BattleProfile, rewrite: Callable[[Any], None]
) -> None:
    """Change a pause's stored board in place (tarmar-studio #330).

    The one way the stored board is rewritten after the pause stored it:
    loaded, changed by ``rewrite``, and dumped back into
    ``pending_input_json``, so a change made to the saved state while the
    battle waits (its numbering, a rename) reaches the board the page
    draws. Nothing happens for a battle with no board stored.

    Args:
        battle: The battle, locked by the caller, which saves it.
        profile: The battle's profile.
        rewrite: Changes the loaded board in place.
    """
    pending = battle.pending_input_json or {}
    board = pending.get(PAUSED_BOARD_KEY)
    if not board:
        return
    paused = profile.load(board)
    rewrite(paused)
    battle.pending_input_json = {**pending, PAUSED_BOARD_KEY: dump_state(paused)}


def _explain_stale_choice(
    battle: Battle, needed: PlayerInputNeeded
) -> BattleEvent | None:
    """Log why a seat whose stored choice went stale is asked again.

    A turn that resumes, with no change of control or ruling to say so, can
    find a seat's stored choice no longer on the menu the turn now builds
    for it: a choice stored before an update that stopped offering the
    option (a classic move that cannot get nearer, tarmar-engine #73).
    :func:`_park_on_awaited_seat` has dropped it; this says so, in the words
    a control change uses for the same case (``stale_choice_dropped``). The
    caller saves the battle.

    Args:
        battle: The battle, locked by the caller and parked on the seat.
        needed: Where the run stopped.

    Returns:
        The log line, or None when no stored choice went stale.
    """
    if not needed.stale:
        return None
    said = words().services
    return _control_event(
        battle,
        said.play_resumed
        + said.stale_choice_dropped.format(
            name=_seat_names(battle, [str(needed.combatant_id)])
        ),
        {"stale_choice": needed.combatant_id},
    )


def _ruling_game_master(battle: Battle, actor: Actor, refusal: str) -> User:
    """The fight's Game Master making a ruling on it, or refuse.

    The runner of the fight, while a Game Master (:func:`runs_the_seats`),
    is the one account that records a ruling on it.

    Raises:
        BattleRefusal: ``refusal``, for anyone else.
    """
    game_master = actor.user
    if not isinstance(game_master, User) or not runs_the_seats(battle, game_master):
        raise BattleRefusal(refusal)
    return game_master


@dataclass(frozen=True)
class _RulingChange:
    """What one ruling changes on a battle.

    Attributes:
        battle_field: The ``Battle`` field that holds the ruling's record.
        stored: The record as it now stands, in its stored shape.
        message: The battle-log line for the change.
        payload: The log line's payload.
    """

    battle_field: str
    stored: dict | list
    message: str
    payload: dict


def _refuse_off_the_board(battle: Battle, rows: Iterable[BattleCombatant]) -> None:
    """Refuse a change to any of ``rows`` whose figure has left the board.

    A battle still in its lobby has no board yet, so every seat may be
    changed there. Once it has one, a figure that surrendered or was
    withdrawn keeps its row, and nothing done to the row would reach the
    fight (tarmar-studio #412).

    Raises:
        BattleRefusal: naming the first such figure.
    """
    on_the_board = profiles.figures_on_the_board(battle)
    if on_the_board is None:
        return
    for row in rows:
        if not profiles.stands_on_the_board(on_the_board, row.pk):
            raise BattleRefusal(
                refusal_words().services.left_the_board.format(name=row.display_name)
            )


def _record_ruling(
    battle_id: int,
    actor: Actor,
    *,
    game_master_only: str,
    refuse_classic: str,
    combatant_ids: Collection[int],
    refuse_combatant: str,
    takes_back: bool,
    change: Callable[[Battle, User, dict[int, BattleCombatant]], _RulingChange | None],
) -> tuple[Battle, BattleEvent | None]:
    """Record a Game Master's ruling on a battle: the steps every one takes.

    Written once for the HTH-by-agreement ruling (:func:`set_hth_agreement`),
    the lifted magic bounds (:func:`set_magic_bounds_lifted`) and the granted
    workings (:func:`set_working_granted`, tarmar-studio #208): lock the
    battle, hold the ruling to the fight's Game Master
    (:func:`_ruling_game_master`), refuse a classic battle, find the figures
    it names, let the ruling say what it changes, write the record, ask
    every seat again under the ruling and file the log line
    (:func:`_clear_seated_choices`, #169, #215), and save. Each ruling keeps
    only its own refusals and its own record, in ``change``.

    Args:
        battle_id: The battle.
        actor: Who is asking; must be the fight's runner, a Game Master.
        game_master_only: The ruling's refusal for anyone else.
        refuse_classic: The ruling's refusal for a classic battle.
        combatant_ids: The ``BattleCombatant`` pks the ruling names; none for
            a ruling on the whole battle.
        refuse_combatant: The ruling's refusal for a pk not in this battle.
        takes_back: The ruling takes one back rather than making it. A figure
            that has left the board may still have one taken back, which
            changes nothing on the board, but none made for it
            (tarmar-studio #412).
        change: Given the locked battle, the Game Master and the named
            figures by pk, the change to make, or ``None`` when the ruling
            already stands as asked. Raises ``BattleRefusal`` for the
            ruling's own refusals.

    Returns:
        The battle, and the log line (None when nothing changed or the
        battle has no log yet).

    Raises:
        BattleRefusal: not the fight's Game Master, a classic battle, a
            figure not in this battle, a ruling made for a figure that has
            left the board, or a refusal ``change`` raises.
    """
    with transaction.atomic():
        battle = Battle.objects.select_for_update().get(pk=battle_id)
        game_master = _ruling_game_master(battle, actor, game_master_only)
        if battle.rules_profile != TARMAR_PROFILE:
            raise BattleRefusal(refuse_classic)
        figures = {
            row.pk: row for row in battle.combatants.filter(pk__in=combatant_ids)
        }
        if any(combatant_id not in figures for combatant_id in combatant_ids):
            raise BattleRefusal(refuse_combatant)
        if not takes_back:
            _refuse_off_the_board(battle, figures.values())
        ruled = change(battle, game_master, figures)
        if ruled is None:
            return battle, None
        battle, _events = _finish_turn_at_a_push(battle)
        setattr(battle, ruled.battle_field, ruled.stored)
        event = _clear_seated_choices(battle, ruled.message, ruled.payload)
        battle.save()
    return battle, event


def set_magic_bounds_lifted(
    battle_id: int,
    actor: Actor,
    *,
    combatant_id: int,
    bounds: Collection[str],
    lifted: bool,
) -> tuple[Battle, BattleEvent | None]:
    """Lift, or hold again, magic bounds for one figure (issue #37).

    Spencer's ruling of 2026-10-14: a Game Master records "Channel lifted
    for <figure>", and likewise the push cap and the counter's commitment
    bounds, each separately or together, as a ruling on the battle; players'
    menus for other figures are unchanged. Who may record it is the
    HTH-by-agreement ruling's answer (:func:`set_hth_agreement`): the fight's
    runner, while a Game Master (:func:`runs_the_seats`). This path is the
    only one that changes the record (the admin shows the field read-only);
    the record keeps who lifted each bound and when, and each change files
    one line in the log. Lifting a bound already lifted keeps its first
    record. A change mid-turn asks every seat again under it
    (:func:`_clear_seated_choices`).

    Args:
        battle_id: The battle.
        actor: Who is asking; must be the fight's runner, a Game Master.
        combatant_id: The ``BattleCombatant`` pk of the figure.
        bounds: Which of :data:`battle.magic_bounds.LIFTABLE_BOUNDS` to change.
        lifted: Lift (True) or hold the figure to them again (False).

    Returns:
        The battle, and the log line (None when nothing changed or the
        battle has no log yet).

    Raises:
        BattleRefusal: not the fight's Game Master, a classic battle, no bound
            named, a bound to lift that the loaded canon does not impose
            (:func:`battle.magic_bounds.offered_bounds`) or an unknown one to
            hold again, or a figure not in this battle.
    """
    bounds_words = words().magic_bounds
    offered = magic_bounds.offered_bounds()
    # Any known bound may be held again, even one a changed canon no longer
    # imposes; only a bound the canon imposes may be lifted.
    allowed = offered if lifted else magic_bounds.LIFTABLE_BOUNDS
    if not bounds or any(bound not in allowed for bound in bounds):
        raise BattleRefusal(
            bounds_words.refuse_bounds.format(bounds=magic_bounds.bound_words(offered))
        )

    def change(
        battle: Battle, game_master: User, figures: dict[int, BattleCombatant]
    ) -> _RulingChange | None:
        figure = figures[combatant_id]
        current = magic_bounds.LiftedBounds.of(battle)
        already = current.for_figure(figure.pk)
        requested = frozenset(bounds)
        changing = [
            bound
            for bound in magic_bounds.LIFTABLE_BOUNDS
            if bound in requested and (bound in already) != lifted
        ]
        if not changing:
            return None
        if lifted:
            updated = current.lifted(
                figure.pk,
                changing,
                by=game_master.username,
                by_id=game_master.pk,
                at=timezone.now().isoformat(),
            )
        else:
            updated = current.restored(figure.pk, changing)
        return _RulingChange(
            battle_field=updated.battle_field,
            stored=updated.to_json(),
            message=magic_bounds.change_message(
                bounds=changing,
                lifted=lifted,
                name=figure.display_name,
                by=game_master_name(game_master.username),
            ),
            payload={
                "magic_bounds_lifted": updated.to_json(),
                "combatant_id": figure.pk,
                "bounds": changing,
                "lifted": lifted,
            },
        )

    return _record_ruling(
        battle_id,
        actor,
        game_master_only=bounds_words.game_master_only,
        refuse_classic=bounds_words.refuse_classic,
        combatant_ids=(combatant_id,),
        refuse_combatant=bounds_words.refuse_combatant,
        takes_back=not lifted,
        change=change,
    )


def set_working_granted(
    battle_id: int,
    actor: Actor,
    *,
    combatant_id: int,
    working_key: str,
    granted: bool,
) -> tuple[Battle, BattleEvent | None]:
    """Grant a figure a working, or withdraw the grant (tarmar-studio #208).

    A canon's True Magic may give a working an effect that needs a grant:
    only a figure a Game Master has named the working for may craft it. The
    grant is a ruling on the battle, recorded as a lifted bound is
    (:func:`set_magic_bounds_lifted`) and by the same account: the fight's
    runner, while a Game Master (:func:`runs_the_seats`). No player records
    one. This path is the only one that changes the record (the admin shows
    the field read-only); the record keeps who granted each working and
    when, and each change files one line in the log. A working already
    granted keeps its first record. A change mid-turn asks every seat again
    under it (:func:`_clear_seated_choices`).

    A grant is of one working, an effect at a tier. One past the figure's
    tier cap is recorded all the same, and the log line's payload says so
    (:func:`battle.working_grants.change_payload`): it waits on Channel
    being lifted for the figure, by the engine's own answer
    (:func:`battle.working_grants.waits_on_channel`).
    A grant is not spent by a craft; it stands until it is withdrawn.

    A grant on the record may always be withdrawn, whatever the canon has
    become since; only a new grant is held to the loaded canon.

    Args:
        battle_id: The battle.
        actor: Who is asking; must be the fight's runner, a Game Master.
        combatant_id: The ``BattleCombatant`` pk of the figure.
        working_key: The working's key, as the engine writes it
            (``TrueMagicRules.working_key``).
        granted: Grant (True) or withdraw (False).

    Returns:
        The battle, and the log line (None when nothing changed or the
        battle has no log yet).

    Raises:
        BattleRefusal: not the fight's Game Master, a classic battle, or a
            figure not in this battle; and, for a grant, a canon with no
            True Magic, a key its rules do not build, an effect that needs
            no grant, or a figure with no level in the True skill
            (:func:`battle.working_grants.grant_refusal`).
    """
    grant_words = words().working_grants

    def change(
        battle: Battle, game_master: User, figures: dict[int, BattleCombatant]
    ) -> _RulingChange | None:
        figure = figures[combatant_id]
        current = working_grants.WorkingGrants.of(battle)
        engine_figure = None
        if granted:
            engine_figure = working_grants.engine_figures(battle).get(figure.pk)
            refusal = working_grants.grant_refusal(
                working_key, engine_figure, figure.display_name
            )
            if refusal is not None:
                raise BattleRefusal(refusal)
            updated = current.with_ruled(
                figure.pk,
                [working_key],
                by=game_master.username,
                by_id=game_master.pk,
                at=timezone.now().isoformat(),
            )
        else:
            updated = current.without(figure.pk, [working_key])
        if updated == current:
            return None
        return _RulingChange(
            battle_field=updated.battle_field,
            stored=updated.to_json(),
            message=working_grants.change_message(
                working_key=working_key,
                granted=granted,
                name=figure.display_name,
                by=game_master_name(game_master.username),
            ),
            payload=working_grants.change_payload(
                updated,
                combatant_id=figure.pk,
                working_key=working_key,
                granted=granted,
                figure=engine_figure,
            ),
        )

    return _record_ruling(
        battle_id,
        actor,
        game_master_only=grant_words.game_master_only,
        refuse_classic=grant_words.refuse_classic,
        combatant_ids=(combatant_id,),
        refuse_combatant=grant_words.refuse_combatant,
        takes_back=not granted,
        change=change,
    )


def set_combatant_control_mode(
    battle_id: int, combatant_id: int, mode: str, *, by: Actor | None = None
) -> tuple[Battle, BattleCombatant, BattleEvent | None]:
    """Name who plays one combatant: its person, or the AI (#308, #337).

    The one write of a started battle's combatant mode, apart from claiming
    and releasing a lobby seat. Who may call it is
    :func:`battle.access.decides_for`, which the view asks first: a held
    seat's holder or a Game Master, an unseated figure's runner. ``manual``
    hands the figure to the person :func:`battle.control.owner_label` names
    (the seat's holder, or whoever runs the battle); ``automatic`` to the
    AI, a held seat keeping its holder.

    A turn waiting only on a push is finished first, and the push not made
    (:func:`_finish_turn_at_a_push`). So only someone who may answer for the
    pusher may make the change then: anyone else could take the push away, the
    enemy about to be pushed among them.

    Args:
        battle_id: The battle.
        combatant_id: The figure's row id.
        mode: ``control.MANUAL`` or ``control.AUTOMATIC``.
        by: Who asks; None for a caller that is no player.

    Raises:
        BattleRefusal: for a mode that is not automatic or manual, a
            combatant not in this battle or no longer on its board
            (tarmar-studio #412), or a push that another player has still to
            choose.
    """
    mode = control.clean_combatant_mode(mode)
    with transaction.atomic():
        battle = Battle.objects.select_for_update().get(pk=battle_id)
        combatant = (
            battle.combatants.select_related("player").filter(pk=combatant_id).first()
        )
        if combatant is None:
            raise BattleRefusal(refusal_words().services.no_such_combatant)
        _refuse_off_the_board(battle, (combatant,))
        was_manual = control.is_manual(battle, combatant)
        combatant.control_mode = mode
        if control.is_manual(battle, combatant) != was_manual:
            if by is not None and _awaits_a_push(battle):
                pusher = battle.combatants.get(
                    pk=battle.pending_input_json["combatant_id"]
                )
                if not decides_for(by, battle, pusher):
                    raise BattleRefusal(
                        refusal_words().services.push_comes_first.format(
                            pusher=pusher.display_name, name=combatant.display_name
                        )
                    )
            battle, _events = _finish_turn_at_a_push(battle)
        manual_before = set(manual_controllers(battle))
        combatant.save(update_fields=["control_mode"])
        event = _settle_control_change(
            battle,
            manual_before,
            control.combatant_change_message(battle, combatant, mode),
            {
                "control_mode": mode,
                "scope": "combatant",
                "combatant_id": combatant.pk,
            },
        )
        battle.save()
    return battle, combatant, event


#: Where :func:`_session_of` keeps its answer on the battle it was asked
#: about, so a page that asks once per seat reads the session once (the #316
#: review).
_SESSION_KEPT = "_gm_session_kept"
#: What :data:`_SESSION_KEPT` reads before the session was asked for: no
#: session is ``None``, which is an answer.
_SESSION_UNREAD = object()


def _session_of(battle: Battle):
    """The Games Master session whose fight this is now, or None.

    A session holds one fight, so once it has started another, or is deleted,
    this one has no session. Read through the reverse relation, so the battle
    app needs no import of the Games Master app. Its owner comes with it,
    for :func:`battle_runner`.

    Read once for each battle instance and kept on it: an instance lives for
    one request or one transaction, and every seat a page summarises asks
    who runs the fight.
    """
    session = getattr(battle, _SESSION_KEPT, _SESSION_UNREAD)
    if session is _SESSION_UNREAD:
        session = battle.gm_sessions.select_related("user").order_by("pk").first()
        setattr(battle, _SESSION_KEPT, session)
    return session


def battle_runner(battle: Battle) -> User | None:
    """Whose fight this is, for standing in at a seat (issue #853 review).

    A Games Master session's fight is its session owner's; any other battle
    is its maker's (``created_by``). The one place that says so, for
    :func:`battle_runner_id` and :func:`take_up_refusal` alike (the #316
    review).
    """
    session = _session_of(battle)
    if session is not None:
        return session.user
    return battle.created_by


def battle_runner_id(battle: Battle) -> int | None:
    """The pk of :func:`battle_runner`'s account, or None without one."""
    runner = battle_runner(battle)
    return runner.pk if runner is not None else None


def runs_the_seats(battle: Battle, user) -> bool:
    """Whether ``user`` is the Game Master who may stand in at a seat.

    The review's ruling: take and return are the battle's runner's -- the
    session owner for a session fight, the maker otherwise -- and only while
    that account is a Game Master. Any other Game Master is a spectator here.
    """
    return (
        user is not None
        and is_dm(user)
        and user.pk is not None
        and user.pk == battle_runner_id(battle)
    )


def withdrawn_from_session(battle: Battle, character: Character) -> bool:
    """Whether ``character`` sits in a session fight whose session no longer
    holds it: its owner withdrew it (#871 review)."""
    session = _session_of(battle)
    return (
        session is not None and not session.characters.filter(pk=character.pk).exists()
    )


def withdrawn_seats(battle: Battle) -> QuerySet[BattleCombatant]:
    """The seats of the saved characters :func:`withdrawn_from_session` is true
    of, in roster order: the same question asked of the whole fight at once.

    Nobody, for a fight that no longer has its session (:func:`_session_of`).
    """
    session = _session_of(battle)
    if session is None:
        return battle.combatants.none()
    return (
        battle.combatants.filter(is_saved_character=True, character__isnull=False)
        .exclude(character__in=session.characters.all())
        .order_by("pk")
    )


def held_by_another(seat: BattleCombatant) -> bool:
    """Whether someone other than the character's owner sits in ``seat`` (#60).

    The one test of whether there is a seat to give back. ``player_id !=
    owner`` alone is wrong in a way that misleads: an unseated character has
    ``player_id`` ``None``, which differs from every owner, so the owner of a
    character nobody holds was offered their own seat back.

    Args:
        seat: A saved character's seat (``seat.character`` is set).

    Returns:
        True when an account other than the owner, or a guest, holds it.
    """
    return seat_is_held(seat) and seat.player_id != seat.character.user_id


def _owned_seat(battle: Battle, combatant_id: int) -> BattleCombatant:
    """The saved character's seat ``combatant_id`` names, for a live battle.

    Raises:
        ValueError: The battle is over, or the combatant is not a saved
            character with an owner.
    """
    if battle.is_over:
        raise BattleRefusal(refusal_words().services.battle_over)
    seat = (
        battle.combatants.select_related("character", "character__user", "player")
        .filter(pk=combatant_id)
        .first()
    )
    if seat is None or seat.character is None or seat.character.user_id is None:
        raise BattleRefusal(refusal_words().services.no_owner_to_stand_in_for)
    return seat


def take_seat(
    battle_id: int, combatant_id: int, *, game_master
) -> tuple[BattleCombatant, BattleEvent | None]:
    """The fight's Game Master plays a character whose owner is absent (#853).

    Spencer's ruling: a seated character is played by its owner, unless the
    owner is absent and the Game Master takes it, and the ledger says so. So
    the seat moves to the Game Master's account and the battle log -- the
    fight's ledger -- names who took it from whom. The owner, or the same
    Game Master, hands it back with :func:`return_seat`. Nothing else about
    the figure changes: its control mode, its team, a choice already
    recorded for this turn.

    Only the battle's runner (:func:`runs_the_seats`) may, and never for a
    character its owner withdrew from the fight's session (#871 review).

    Args:
        battle_id: The battle.
        combatant_id: The character's combatant.
        game_master: The account taking the seat.

    Returns:
        The seat, and the battle log's line (``None`` before the board has a
        log, which a session fight always has).

    Raises:
        ValueError: Not this fight's Game Master, the battle is over, not a
            saved character, withdrawn, off the board (tarmar-studio #412),
            nobody holds the seat (#60), or the seat is already his.
    """
    with transaction.atomic():
        battle = Battle.objects.select_for_update().get(pk=battle_id)
        if not runs_the_seats(battle, game_master):
            raise BattleRefusal(refusal_words().services.take_seat_game_master_only)
        seat = _owned_seat(battle, combatant_id)
        if withdrawn_from_session(battle, seat.character):
            raise BattleRefusal(
                refusal_words().services.withdrawn_seat.format(name=seat.display_name)
            )
        _refuse_off_the_board(battle, (seat,))
        if not seat_is_held(seat):
            raise BattleRefusal(
                refusal_words().services.no_seat_to_take.format(name=seat.display_name)
            )
        if seat.player_id == game_master.pk:
            raise BattleRefusal(
                refusal_words().services.already_play_seat.format(
                    name=seat.display_name
                )
            )
        owner = seat.character.user
        seat.player = game_master
        seat.guest_key = ""
        seat.save(update_fields=["player", "guest_key"])
        event = _control_event(
            battle,
            words().services.seat_taken.format(
                taker=game_master.username,
                name=seat.display_name,
                owner=owner.username,
            ),
            {
                "seat": "taken",
                "combatant_id": seat.pk,
                "owner": owner.username,
                "by": game_master.username,
            },
        )
        battle.save()
    return seat, event


def return_seat(
    battle_id: int, combatant_id: int, *, user
) -> tuple[BattleCombatant, BattleEvent | None]:
    """Give a taken seat back to the character's owner (issue #853).

    The owner may take their character back whenever they return, and the
    fight's Game Master (:func:`runs_the_seats`) may hand it back; the battle
    log says so, as it said the seat was taken.

    Raises:
        ValueError: Neither the owner nor this fight's Game Master, the
            battle is over, not a saved character, the owner already holds
            the seat, or nobody holds it (:func:`held_by_another`, #60).
    """
    with transaction.atomic():
        battle = Battle.objects.select_for_update().get(pk=battle_id)
        seat = _owned_seat(battle, combatant_id)
        owner = seat.character.user
        if user is None or not (user.pk == owner.pk or runs_the_seats(battle, user)):
            raise BattleRefusal(
                refusal_words().services.return_seat_owner_or_game_master
            )
        if seat.player_id == owner.pk:
            raise BattleRefusal(
                refusal_words().services.owner_already_plays.format(
                    owner=owner.username, name=seat.display_name
                )
            )
        if not held_by_another(seat):
            raise BattleRefusal(
                refusal_words().services.no_seat_to_return.format(
                    name=seat.display_name
                )
            )
        seat.player = owner
        seat.guest_key = ""
        seat.save(update_fields=["player", "guest_key"])
        event = _control_event(
            battle,
            words().services.seat_returned.format(
                name=seat.display_name, owner=owner.username
            ),
            {
                "seat": "returned",
                "combatant_id": seat.pk,
                "owner": owner.username,
                "by": user.username,
            },
        )
        battle.save()
    return seat, event


def take_up_refusal(
    battle: Battle, seat: BattleCombatant, user, *, on_the_board: bool
) -> str | None:
    """Why ``user`` may not hand ``seat`` to its owner now, or None (#316).

    Spencer's #252 ruling 3 keeps another player's character in a player's
    battle unplayed by anyone "until their owner joins": the owner takes it
    up when they come. Players are held to the rules and a Game Master may
    override: in a Game Master's battle he chose who plays each of his
    players' characters (2026-12-15), so the owner waits for him, and the
    battle's runner, if a Game Master, may hand any such figure to its owner.
    Nobody else may, and there is nothing to take up in the runner's own
    figures, which he plays unseated. The battle keeps its control mode
    either way (ruling 2).

    The one rule for :func:`take_up_seat` and the page's button
    (:func:`battle.views.seat_hand_offs`), which reads nothing else. What the
    seat needs before it is asked -- a live battle, a saved character with an
    owner -- is :func:`_owned_seat`'s.

    Args:
        battle: The battle.
        seat: A saved character's seat (``seat.character`` is set).
        user: Who asks; None for a guest.
        on_the_board: Whether the figure stands on the board: nobody takes
            up one that has left it (tarmar-studio #412). The caller reads
            the board once, for every seat it asks about.

    Returns:
        The refusal, in its configured words, or None when ``user`` may.
    """
    said = refusal_words().services
    if battle.status == Battle.STATUS_LOBBY:
        return said.still_in_lobby
    if not on_the_board:
        return said.left_the_board.format(name=seat.display_name)
    owner_id = seat.character.user_id
    runner = runs_the_seats(battle, user)
    if user is None or not (runner or user.pk == owner_id):
        return said.take_up_owner_only.format(name=seat.display_name)
    account = battle_runner(battle)
    # The runner's own figures -- a fighter generated for the fight, a Game
    # Master's foes -- are his to play unseated already (#308).
    if account is not None and owner_id == account.pk:
        return said.own_fight_figure.format(name=seat.display_name)
    # In a Game Master's battle he chose who plays each of his players'
    # characters (Spencer's ruling of 2026-12-15, #252).
    if not runner and account is not None and is_dm(account):
        return said.game_master_chose_player.format(name=seat.display_name)
    if seat.player_id == owner_id:
        if user.pk == owner_id:
            return said.already_play_seat.format(name=seat.display_name)
        return said.owner_already_plays.format(
            owner=seat.character.user.username, name=seat.display_name
        )
    if seat_is_held(seat):
        return said.taken_over_give_back.format(name=seat.display_name)
    return None


def take_up_seat(
    battle_id: int, combatant_id: int, *, user
) -> tuple[BattleCombatant, BattleEvent | None]:
    """A character nobody plays goes to its owner (tarmar-studio #316).

    The owner takes it up when they open the battle, or the Game Master
    running it hands it to them (:func:`take_up_refusal`). Only the seat
    moves: the figure keeps its control mode, its team and a choice already
    recorded this turn, and the battle log says who plays it now. The seat's
    row is locked with the battle's, so two presses at once seat the owner
    once and the second is told they already play it.

    Raises:
        BattleRefusal: The battle is over or in its lobby, not a saved
            character, off the board (tarmar-studio #412), someone else
            asked, a Game Master chose who plays it, or someone plays it.
    """
    with transaction.atomic():
        battle = Battle.objects.select_for_update().get(pk=battle_id)
        # The row itself, before it is read: nothing else writes its seat
        # meanwhile.
        battle.combatants.select_for_update().filter(pk=combatant_id).first()
        seat = _owned_seat(battle, combatant_id)
        on_the_board = profiles.figures_on_the_board(battle)
        refusal = take_up_refusal(
            battle,
            seat,
            user,
            on_the_board=on_the_board is None or seat.pk in on_the_board,
        )
        if refusal is not None:
            raise BattleRefusal(refusal)
        owner = seat.character.user
        seat.player = owner
        seat.guest_key = ""
        seat.save(update_fields=["player", "guest_key"])
        event = _control_event(
            battle,
            words().services.seat_taken_up.format(
                name=seat.display_name, owner=owner.username
            ),
            {
                "seat": "taken_up",
                "combatant_id": seat.pk,
                "owner": owner.username,
                "by": user.username,
            },
        )
        battle.save()
    return seat, event


def withdraw_from_fight(battle_id: int, character: Character, *, by) -> bool:
    """Take a withdrawn character's figure off a live fight (#871 review).

    The coordinator's ruling under the standing rule (Spencer may overrule):
    the owner's withdrawal wins. The figure leaves the board as a figure that
    left the field does, the log says so, any Game Master's hold on its seat
    goes back to the owner, and the fight writes nothing more to the record
    (:func:`fight_reports` passes over a figure missing from the board). What
    the fight had already written stays, as the ruling keeps records intact.
    Every seat's choice stored this turn is cleared, and the log says so where
    another seat had chosen (issue #154): each was made against the board the
    figure stood on. A person whose move was awaited is asked again at once
    (:func:`_clear_seated_choices`).

    One that had already surrendered (:func:`surrender`) has no figure to take
    off, so no seat is asked again: the seat goes back and the log says so.

    A turn waiting only on a push is finished first, so the figure leaves with
    the wounds that turn gave it (:func:`_finish_turn_at_a_push`).

    Args:
        battle_id: The session's battle.
        character: The withdrawn character.
        by: The owner who withdrew it.

    Returns:
        Whether the fight let the character go; False when the battle is over,
        not Tarmar, or the character is neither on the board nor gone from it
        by surrender.
    """
    with transaction.atomic():
        battle = Battle.objects.select_for_update().get(pk=battle_id)
        if (
            battle.is_over
            or battle.rules_profile != TARMAR_PROFILE
            or not battle.state_json
        ):
            return False
        seat = battle.combatants.filter(character=character).first()
        if seat is None:
            return False
        profile = profiles.for_battle(battle)
        on_the_board = profile.holds(profile.load(battle.state_json), seat.pk)
        if not on_the_board and not seat.has_surrendered():
            return False
        seat.player = character.user
        seat.guest_key = ""
        seat.save(update_fields=["player", "guest_key"])
        said = words().services
        names = {"name": seat.display_name, "owner": by.username}
        payload = {"withdrawn": seat.pk, "by": by.username}
        if not on_the_board:
            _control_event(
                battle, said.withdrawn_after_surrender.format(**names), payload
            )
            battle.save()
            return True
        try:
            battle, _events = _finish_turn_at_a_push(battle)
        except StalePools:
            # The owner's withdrawal wins; every seat is asked again once the
            # Game Master takes the pools from the records.
            logger.warning("Battle %s: withdrawn from with stale pools", battle.pk)
        if battle.is_over:
            return False
        state = profile.load(battle.state_json)
        profile.take_off_board(state, seat.pk)
        battle.state_json = dump_state(state)
        # The withdrawn figure's own choice goes with it unremarked; the other
        # seats' were made against a board it stood on, so they go too, and
        # the line says so (#154).
        battle.turn_inputs_json = push_menu.without_figure(
            battle.turn_inputs_json or {}, seat.pk
        )
        _clear_seated_choices(battle, said.leaves_fight.format(**names), payload)
        battle.save()
    return True


def may_surrender(battle: Battle) -> frozenset[int]:
    """The figures that could surrender now, by row id.

    Those still standing on the board the page shows, in a battle under way,
    that a person plays: the AI never surrenders, and whoever may act for its
    figure can take the figure over first. Who may act for each is the
    view's question (:func:`battle.access.decides_for`).
    """
    if battle.is_over or not battle.state_json:
        return frozenset()
    profile = profiles.for_battle(battle)
    standing = {
        profile.actor_id(figure)
        for figure in profile.survivors(profiles.shown_state(battle))
    }
    return frozenset(
        row.pk
        for row in battle.combatants.all()
        if row.pk in standing and control.is_manual(battle, row)
    )


def surrender_ends_battle(battle: Battle, combatant_id: int) -> bool:
    """Whether the figure's surrender would leave one side or nobody standing.

    Args:
        battle: The battle, under way.
        combatant_id: A figure :func:`may_surrender` names.
    """
    profile = profiles.for_battle(battle)
    others = [
        figure
        for figure in profile.survivors(profiles.shown_state(battle))
        if profile.actor_id(figure) != combatant_id
    ]
    return len(standing_sides(profile, others)) <= 1


def surrender(battle_id: int, combatant_id: int) -> tuple[Battle, list[BattleEvent]]:
    """A figure gives up the fight and leaves the board (tarmar-studio #411).

    Nobody can strike it again, and no turn waits for it. It leaves as it
    stands on the board the page shows: where the battle waits on a person
    mid-turn, what the turn has done so far has happened to it, so its record
    takes those wounds.

    With one side left standing the battle ends there and that side wins, the
    turn so far kept as the page shows it. With more, the fight goes on: a
    turn stopped for a person is asked again without the figure, as when one
    is withdrawn (:func:`_clear_seated_choices`). A turn waiting only on a push
    is finished first (:func:`_finish_turn_at_a_push`); where that ends the
    battle, or drops the figure, there is nothing left to surrender.

    Who may give up for a figure is the view's question
    (:func:`battle.access.decides_for`).

    Args:
        battle_id: The battle.
        combatant_id: The figure's row id.

    Returns:
        The battle, and the log lines the surrender wrote.

    Raises:
        BattleRefusal: The battle has not started or is over, the figure is
            out of the fight already, or the AI plays it.
    """
    with transaction.atomic():
        battle = Battle.objects.select_for_update().get(pk=battle_id)
        refused = refusal_words().services
        if battle.is_over:
            raise BattleRefusal(refused.battle_over)
        if not battle.state_json:
            raise BattleRefusal(refused.not_started)
        row = battle.combatants.filter(pk=combatant_id).first()
        if row is None:
            raise BattleRefusal(refused.no_such_combatant)
        profile = profiles.for_battle(battle)
        shown = profiles.shown_state(battle)
        if combatant_id not in map(profile.actor_id, profile.survivors(shown)):
            raise BattleRefusal(refused.out_of_the_fight.format(name=row.display_name))
        if not control.is_manual(battle, row):
            raise BattleRefusal(
                refused.ai_never_surrenders.format(name=row.display_name)
            )
        ends = surrender_ends_battle(battle, combatant_id)
        turn_events: list[BattleEvent] = []
        if not ends:
            battle, turn_events = _finish_turn_at_a_push(battle)
            shown = profiles.shown_state(battle)
            standing = map(profile.actor_id, profile.survivors(shown))
            if battle.is_over or combatant_id not in standing:
                return battle, turn_events
        before = profile.figure_vitals(profile.load(battle.state_json))
        after = profile.figure_vitals(shown)
        message = words().surrender.log_line.format(name=row.display_name)
        payload = {
            SURRENDERED_KEY: combatant_id,
            VITALS_KEY: asdict(after[combatant_id]),
        }
        if ends:
            events = _end_by_surrender(battle, profile, shown, message, payload)
            leaving = after
        else:
            state = profile.load(battle.state_json)
            profile.take_off_board(state, combatant_id)
            battle.state_json = dump_state(state)
            # A fight that has lost a figure is not going nowhere.
            battle.turns_without_progress = 0
            # Its own choice goes with it unremarked, as a withdrawn one's.
            battle.turn_inputs_json = push_menu.without_figure(
                battle.turn_inputs_json or {}, combatant_id
            )
            line = _clear_seated_choices(battle, message, payload)
            events = [*turn_events, *([line] if line is not None else [])]
            # The fight goes on for everyone else, so their turn is not over.
            leaving = {combatant_id: after[combatant_id]}
        battle.save()
        _write_back(
            fight_reports(
                battle,
                before,
                leaving,
                turn=battle.turn_number,
                # Either way this figure's fight is over, so its one history
                # line is due now.
                closes=character_services.FIGHT_ENDED,
                started=_vitals_at_start(battle, profile),
            )
        )
        _note_withheld(battle)
    if ends:
        battle_ended.send(sender=Battle, battle=battle)
    return battle, events


def _end_by_surrender(
    battle: Battle,
    profile: profiles.BattleProfile,
    state: Any,
    message: str,
    payload: dict,
) -> list[BattleEvent]:
    """End a battle on the board the page shows, one figure having given up.

    A turn stopped for a person has no rest to play, so what it did before
    the stop goes into the log as the page showed it.

    Args:
        battle: The battle, locked by the caller, which saves it.
        profile: The battle's profile.
        state: The board shown, which becomes the battle's last.
        message: The surrender's log line.
        payload: That line's payload, naming the figure.

    Returns:
        The lines written: the turn so far, the surrender and the victory.
    """
    pending = battle.pending_input_json or {}
    turn = pending.get("turn", battle.turn_number)
    raw_events = [
        profile.mint_event(state, **event)
        for event in pending.get(EVENTS_SO_FAR_KEY, [])
    ]
    raw_events.append(
        profile.mint_event(
            state,
            turn=turn,
            phase=VICTORY_PHASE,
            event_type=BattleEvent.STATUS,
            actor="",
            payload=payload,
            message=message,
        )
    )
    profile.take_off_board(state, payload[SURRENDERED_KEY])
    raw_events.extend(
        _victory_lines(profile, state, profile.survivors(state), turn=turn)
    )
    events = BattleEvent.objects.bulk_create(
        BattleEvent(battle=battle, **event) for event in raw_events
    )
    battle.status = Battle.STATUS_FINISHED
    battle.state_json = dump_state(state)
    battle.turn_number = turn
    battle.turn_inputs_json = {}
    battle.pending_input_json = {}
    return events


def _leave_withdrawn_off(battle: Battle, state) -> list[str]:
    """On a restart, keep withdrawn characters off the board (#871 review).

    The turn-0 snapshot has every figure the fight began with; one no longer
    in the fight's session (:func:`withdrawn_seats`) stays off, as it left.

    Returns:
        The names kept off, in roster order.
    """
    if battle.rules_profile != TARMAR_PROFILE:
        return []
    profile = profiles.for_battle(battle)
    names = []
    for seat in withdrawn_seats(battle):
        if profile.holds(state, seat.pk):
            profile.take_off_board(state, seat.pk)
            names.append(seat.display_name)
    return names


def bare_handed_figures(battle: Battle) -> list[str]:
    """Living saved characters on the board with no weapon in hand or carried.

    Issue #844: the board seats a character with no usable weapon
    bare-handed. A figure that picks one up since the fight began drops off
    the list, which is why this is read from the board and not the sheet.
    """
    if (
        battle.rules_profile != TARMAR_PROFILE
        or not battle.state_json
        or battle.is_over
    ):
        return []
    state = profiles.for_battle(battle).load(battle.state_json)
    seated = set(
        battle.combatants.filter(character__isnull=False).values_list("pk", flat=True)
    )
    return [
        figure.name
        for figure in state.combatants
        if figure.combatant_id in seated
        and figure.alive
        and not figure.weapon.item_id
        and not figure.spare_weapons
    ]


def unarmed_attached_line(session) -> str:
    """Who in a Games Master session would fight bare-handed, or ``""``.

    Before a fight (issue #844): the attached characters who could fight and
    carry no weapon the board can seat. ``session`` is a ``gm.GMSession``,
    read through its own methods so this app needs no import of that one.
    """
    if session is None or session.pk is None:
        return ""
    names = [
        character.name
        for character in session.attached_characters().playable()
        if character.is_alive and not character.carries_weapon
    ]
    if not names:
        return ""
    return words().services.unarmed_attached.format(unarmed=unarmed_line(names))


def unarmed_line(names: list[str]) -> str:
    """That these characters carry no weapon and would fight bare-handed.

    The sentence the session's Battle tab opens its warning with, and the
    sheet's gear step says of its own character (issues #844, #136).

    Args:
        names: The characters' names, at least one.
    """
    said = words().services
    return named_in(names, said.unarmed_one, said.unarmed)


#: The key the bare-handed line travels under: in the board's payload, and in
#: the Games Master's attach and detach answers (issues #844, #15). The pages
#: reading either repaint the Battle tab's line from it.
BARE_HANDED_KEY = "bare_handed"


def bare_handed_line(battle: Battle) -> str:
    """The Battle tab's line on who fights, or would fight, bare-handed.

    While the fight is on, the figures :func:`bare_handed_figures` names;
    once it is over, what the next fight would face -- the attached
    characters of the session it belongs to (:func:`unarmed_attached_line`,
    the second review of #844), so the warning is back before the next Fight
    without a reload. Worked out here, so the page that renders it at load
    and the payload that repaints it say the same thing.
    """
    if battle.is_over:
        return unarmed_attached_line(_session_of(battle))
    names = bare_handed_figures(battle)
    if not names:
        return ""
    said = words().services
    return named_in(names, said.bare_handed_one, said.bare_handed)


def _human_decider(profile, controllers: dict, inputs: dict):
    """Wrap the AI policy: manual combatants take their recorded choices.

    ``controllers`` maps combatant id -> the owner's label (see
    :func:`manual_controllers`); ``inputs`` holds the recorded choices for
    the in-progress turn. The AI policy still runs first for a manual
    combatant — its candidates ARE the legal menu (and the scores shown as
    advice) — but the *chosen* one is the owner's, its rationale rewritten
    to credit them. A manual combatant with no recorded choice pauses the
    turn via :class:`PlayerInputNeeded`, which is what makes a mixed battle
    work: the automatic combatants run, and the turn stops at the first
    manual one that has not spoken.

    ``profile`` supplies both the AI to consult and the identifier a
    combatant is known by, so a manual combatant works the same whichever
    rules the battle runs under.
    """
    choose = profiles.decider(profile.battle)

    def decide(state, actor):
        combatant_id = profile.actor_id(actor)
        owner = controllers.get(combatant_id)
        if owner is None:
            return choose(state, actor)
        # A person aims their own attacks (#775), and reads each option as a
        # choice rather than as the AI's scoring (#788): the engine's menu at
        # every target, its AI pick marked, described, built here from the
        # live state because the rolled-back turn does not keep it.
        menu = turn_menu.player_menu(profile.name, state, actor)

        def ask(*, stale: bool = False) -> PlayerInputNeeded:
            # The menu a pause stores reads each Shift's hex (#382); a choice
            # replayed against it needs none of that, so only a pause pays.
            return PlayerInputNeeded(
                combatant_id,
                _with_shift_readings(profile.name, state, actor, menu),
                stale=stale,
            )

        recorded = inputs.get(str(combatant_id))
        if recorded is None:
            raise ask()
        named = turn_menu.naming_the_caster(recorded, combatant_id)
        chosen = _match_candidate(menu, named)
        # A choice of another weapon that would now take up a mounted-only one
        # (the other is gone, or the menu was stored before #372) is asked
        # again: nobody who may choose that did.
        if chosen is None or (
            chosen.mounted_only_weapon and not recorded.get(turn_menu.MOUNTED_ONLY_KEY)
        ):
            raise ask(stale=True)
        # The hex the person picked (#819, #866), checked against the menu
        # when it was recorded; the engine checks it again on the board as
        # it stands when the move is made, and logs a refusal. With no hex
        # picked the option makes its own move, and where the engine carries
        # that move as the option's own hex, the hex stays: a figure with no
        # weapon in hand runs or jogs to a weapon lying on the ground
        # (tarmar-engine #115), an option that names no enemy to close on,
        # so without its hex the figure stood where it was.
        destination = recorded.get("destination")
        if destination is not None:
            chosen = replace(chosen, destination=tuple(destination))
        target_hex = recorded.get(TARGET_HEX_KEY)
        if target_hex is not None:
            chosen = _cast_at_hex(state, actor, chosen, target_hex)
            if chosen is None:
                raise ask(stale=True)
        else:
            chosen = _forecast_after_the_shift(
                profile.name, state, actor, chosen, named
            )
        said = words().services
        if destination is not None and base_option(chosen.letter) not in SHIFT_OPTIONS:
            # A move to a hex the person picked (#367): the engine prices
            # the option by the move it would make itself, so its working
            # would tell of another move; the line says whose the score is.
            rationale = said.chosen_hex.format(
                owner=owner,
                picked=profiles.tarmar_hex_bearing(actor.position, tuple(destination)),
            )
        else:
            rationale = said.chosen_by.format(owner=owner, rationale=chosen.rationale)
        picked = replace(chosen, rationale=rationale)
        return policy.Decision(chosen=picked, candidates=menu)

    return decide


def _human_retreat(
    profile, controllers: dict, inputs: dict, unanswered: list[str] | None = None
):
    """Wrap the AI's forced retreats: a manual figure's push is its owner's.

    The engine asks as the turn ends, once for each figure that hurt an enemy
    and came through unhurt (#385). ``controllers`` and ``inputs`` are
    :func:`_human_decider`'s, and an answer not yet given pauses the turn the
    same way; the resumed turn replays every choice and asks again. A push is
    not asked about once the fight is decided: nobody chose one, so none is
    made, and the log says nothing of it.

    Args:
        profile: The battle's profile.
        controllers: Combatant id to the owner's label.
        inputs: The choices recorded for the turn in progress.
        unanswered: Given a list, the turn does not pause: a push with no
            answer is not made, and its key is added to the list.
    """

    def choose_retreat(state, pusher, victim, hexes, may_follow):
        combatant_id = profile.actor_id(pusher)
        if combatant_id not in controllers:
            return policy.choose_retreat(state, pusher, victim, hexes, may_follow)
        if len(standing_sides(profile, profile.survivors(state))) <= 1:
            return None
        menu = push_menu.push_menu(state, pusher, victim, hexes, may_follow)
        key = push_menu.push_key(combatant_id)
        recorded = inputs.get(key)
        chosen = _match_candidate(menu, recorded) if recorded is not None else None
        answer = (
            push_menu.retreat_choice(chosen, recorded.get("destination"))
            if recorded is not None and chosen is not None
            else None
        )
        if answer is None and unanswered is None:
            raise PlayerInputNeeded(
                combatant_id, menu, stale=recorded is not None, choice_key=key
            )
        if answer is None and unanswered is not None:
            unanswered.append(key)
        return answer

    return choose_retreat


def advance_turn(
    battle_id: int, *, resuming: int | None = None
) -> tuple[Battle, list[BattleEvent]]:
    """Run one full turn in a transaction; returns (battle, new events).

    The Roller is seeded ``battle.seed + battle.turn_number`` so a battle can
    be resumed — or replayed from scratch — deterministically. A finished
    battle advances no further and returns no events; a lobby refuses.

    Combatants seated by players (#250) take their decisions from the
    battle's recorded ``turn_inputs_json`` instead of the AI. When the turn
    reaches a seated combatant with no recorded choice, the whole partial
    turn rolls back and the battle parks in ``awaiting`` with the pending
    menu stored; once the player's choice is recorded the turn re-runs from
    the same persisted state and seed, reproducing every roll and every
    earlier decision identically until it either completes or pauses on the
    next seated combatant.

    Args:
        battle_id: The battle.
        resuming: The turn a choice was just stored for. Where something else
            finished that turn first (:func:`_finish_turn_at_a_push`), no
            turn is played, and its log lines are returned.
    """
    try:
        battle, events = _advance_turn_once(battle_id, resuming=resuming)
    except TurnOvertaken as overtaken:
        # Whoever finished it has said so if it ended the battle.
        battle = overtaken.battle
        return battle, list(battle.events.filter(turn=resuming).order_by("sequence"))
    except PlayerInputNeeded as needed:
        with transaction.atomic():
            battle = Battle.objects.select_for_update().get(pk=battle_id)
            _park_on_awaited_seat(battle, needed)
            explained = _explain_stale_choice(battle, needed)
            battle.save()
        return battle, [explained] if explained is not None else []
    # A battle that has already ended advances no further and returns no
    # events, so this is the turn that ended it, committed (issue #785).
    if events and battle.status in (Battle.STATUS_FINISHED, Battle.STATUS_STALEMATE):
        battle_ended.send(sender=Battle, battle=battle)
    return battle, events


def _turn_hurt_somebody(before: dict, after: dict) -> bool:
    """Did the turn leave anyone worse off than it found them?

    ``before`` and ``after`` are one profile's :meth:`~battle.profiles
    .BattleProfile.vitals` snapshots bracketing the turn: per combatant, a
    tuple whose elements only fall when that combatant is worse off. Any
    element lower at the turn's end — pools drained, consciousness or life
    lost — is hurt; so is a combatant gone from the state entirely.
    Recovery is deliberately not progress: a hit that heals back within the
    turn leaves the fight exactly where it stood, which is the shape of the
    unwinnable matchups #289 is about.
    """
    for key, opening in before.items():
        closing = after.get(key)
        if closing is None:
            return True
        if any(end < start for end, start in zip(closing, opening, strict=True)):
            return True
    return False


def _victory_lines(
    profile: profiles.BattleProfile, state: Any, survivors: list, *, turn: int
) -> list[dict]:
    """The log line that names who won, once one side or nobody is standing.

    Args:
        profile: The battle's profile.
        state: The board, whose numbering the line takes.
        survivors: Who is still standing, all of one side.
        turn: The turn the line belongs to.

    Returns:
        The line as an event dict, alone in a list; empty when nobody is
        standing, for a fight nobody won has no such line.
    """
    if not survivors:
        return []
    said = words().services
    winner = survivors[0]
    team = profile.actor_team(winner)
    if team:
        actor = team
        payload = {
            WINNING_TEAM_KEY: team,
            "winners": [profile.actor_id(figure) for figure in survivors],
        }
        message = said.team_victorious.format(
            team=team,
            names=listed([profile.actor_name(figure) for figure in survivors]),
        )
    else:
        actor = profile.actor_name(winner)
        payload = {WINNER_KEY: profile.actor_id(winner)}
        message = said.victorious.format(name=actor)
    return [
        profile.mint_event(
            state,
            turn=turn,
            phase=VICTORY_PHASE,
            event_type=BattleEvent.INFO,
            actor=actor,
            payload=payload,
            message=message,
        )
    ]


def _vitals_at_start(
    battle: Battle, profile: profiles.BattleProfile
) -> dict[int, profiles.FigureVitals] | None:
    """The figures' vitals as the fight began, for the history line its end
    writes; None for a fight that writes to no record."""
    if not (battle.writes_to_records and battle.initial_state_json):
        return None
    return profile.figure_vitals(profile.load(battle.initial_state_json))


def _advance_turn_once(
    battle_id: int,
    *,
    unanswered: list[str] | None = None,
    resuming: int | None = None,
) -> tuple[Battle, list[BattleEvent]]:
    """One attempt at running the turn; raises PlayerInputNeeded to pause.

    Given a list as ``unanswered``, it pauses for no push (#385): one nobody
    has answered is not made, and is named there (:func:`_human_retreat`).
    ``resuming`` is :func:`advance_turn`'s.
    """
    with transaction.atomic():
        battle = Battle.objects.select_for_update().get(pk=battle_id)
        if resuming is not None and battle.turn_number >= resuming:
            raise TurnOvertaken(battle)
        if battle.status in (Battle.STATUS_FINISHED, Battle.STATUS_STALEMATE):
            return battle, []
        if battle.status == Battle.STATUS_LOBBY:
            raise BattleInLobby(refusal_words().services.still_in_lobby)
        profile = profiles.for_battle(battle)
        controllers = manual_controllers(battle)
        decide = (
            _human_decider(profile, controllers, battle.turn_inputs_json or {})
            if controllers
            else profiles.decider(battle)
        )
        state = profile.load(battle.state_json)
        _refuse_moved_figures(battle, state)
        vitals_before = profile.vitals(state)
        figures_before = profile.figure_vitals(state)
        choose_retreat = _human_retreat(
            profile, controllers, battle.turn_inputs_json or {}, unanswered
        )
        raw_events = profile.run_turn(state, profile.roller(), decide, choose_retreat)

        survivors = profile.survivors(state)
        if len(standing_sides(profile, survivors)) <= 1:
            battle.status = Battle.STATUS_FINISHED
            raw_events.extend(
                _victory_lines(
                    profile, state, survivors, turn=profile.turn_number(state)
                )
            )
        else:
            # No winner yet: count how long the fight has been going nowhere.
            # A turn "hurt somebody" when anyone's vitals ended it lower than
            # they began it, or somebody died or dropped — judged from the
            # state, deterministically, so a replay stalls at the same turn.
            if _turn_hurt_somebody(vitals_before, profile.vitals(state)):
                battle.turns_without_progress = 0
            else:
                battle.turns_without_progress += 1
            if battle.turns_without_progress >= STALEMATE_TURNS:
                battle.status = Battle.STATUS_STALEMATE
                names = listed([profile.actor_name(actor) for actor in survivors])
                raw_events.append(
                    profile.mint_event(
                        state,
                        phase=VICTORY_PHASE,
                        event_type=BattleEvent.INFO,
                        actor="",
                        payload={
                            STALEMATE_KEY: True,
                            "standing": [
                                profile.actor_id(actor) for actor in survivors
                            ],
                        },
                        message=words().services.stalemate.format(
                            turns=STALEMATE_TURNS, names=names
                        ),
                    )
                )
            else:
                battle.status = Battle.STATUS_PAUSED

        events = BattleEvent.objects.bulk_create(
            BattleEvent(battle=battle, **event) for event in raw_events
        )
        battle.state_json = dump_state(state)
        battle.turn_number = profile.turn_number(state)
        # The turn committed: its recorded player choices are consumed and
        # nobody is awaited any more.
        battle.turn_inputs_json = {}
        battle.pending_input_json = {}
        battle.save()
        # The moment the engine records a wound or a death is the moment the
        # character's record takes it, in this same transaction (issues #750,
        # #751). It used to wait for the player's next chat message, and a
        # restart or a detach in between left a character dead on the board
        # alive on their sheet.
        # The pools go on the record every turn; the turn that ends the fight
        # also writes each character's one history line for it.
        ended = battle.status in (Battle.STATUS_FINISHED, Battle.STATUS_STALEMATE)
        _write_back(
            fight_reports(
                battle,
                figures_before,
                profile.figure_vitals(state),
                turn=battle.turn_number,
                closes=character_services.FIGHT_ENDED if ended else "",
                # The history line (at the end, or at a death) carries the
                # pools the fight found each character at.
                started=_vitals_at_start(battle, profile),
                # A save the board rolled holds a player to it off the board
                # too (Spencer's ruling on #248).
                survival_savers=profile.survival_savers(raw_events),
            )
        )
        _note_withheld(battle)
    return battle, events


def _shown_channel(
    rules: MagicRules, actor: CombatantState, spell: Spell, kind: str | None = None
) -> int | None:
    """The caster's Channel for a casting of ``spell``, as the cast stage shows it.

    The engine's :meth:`~tarmar_engine.magic.MagicRules.channel_for`, not its
    :meth:`~tarmar_engine.magic.MagicRules.channel_bound`: for a kind of magic
    that leaves the spell's cost out of Channel the bound is the Channel plus
    the cost (tarmar-engine #83, tarmar-studio #196), and the stage names the
    Channel. ``None`` where the bound is: with no Channel rules, or for a
    caster a Game Master has lifted Channel for (#37).

    Args:
        rules: The canon's magic rules.
        actor: The caster.
        spell: The spell cast, or the working crafted.
        kind: The kind of magic the casting names
            (:meth:`~tarmar_engine.magic.MagicRules.cast_kind`), or ``None``
            for the spell's own.

    Raises:
        ChannelUnclassifiedSpell: for a spell the rules give no kind.
    """
    if rules.channel_bound(actor, spell, kind=kind) is None:
        return None
    return rules.channel_for(actor, spell, kind)


def _channel_reading(
    rules: MagicRules, actor: CombatantState, spell: Spell
) -> tuple[int | None, str]:
    """The caster's Channel for ``spell``, and why the menu withholds it, if it does.

    The engine's own test, the one the menu withholds by and ``cast_spell``
    refuses by (:meth:`~tarmar_engine.magic.MagicRules.cast_within_channel`,
    tarmar-engine #41), and the caster's Channel the stage shows
    (:func:`_shown_channel`): ``None`` with no Channel rules, or for a caster
    a Game Master has lifted Channel for (#37), whose cast is not withheld. A
    spell the Channel rules give no kind of magic raises in both, and is
    withheld. Only the words are the cast stage's.

    Args:
        rules: The canon's magic rules.
        actor: The caster.
        spell: The spell offered.

    Returns:
        ``(channel, reason)``: the Channel bounding the cast, or ``None`` when
        no rules give the spell one or it is lifted for the caster; and the
        reason in the player's words, or ``""`` when the Channel allows the
        cast.
    """
    try:
        within = rules.cast_within_channel(actor, spell)
        channel = _shown_channel(rules, actor, spell)
    except ChannelUnclassifiedSpell:
        return None, words().cast_stage.no_kind_of_magic
    if within:
        return channel, ""
    # Only a kind that counts the cost refuses an unpushed cast, so the Channel
    # shown is the very bound the cast passes.
    return channel, words().cast_stage.past_channel.format(
        level=spell.level, limit=channel
    )


def _cast_chance_note(rules: MagicRules, actor: CombatantState, spell: Spell) -> str:
    """The chance a cast of ``spell`` succeeds, in the cast stage's words.

    The casting roll is made under the spell's attribute, less the injury
    band and any owed off-balance penalty, the engine's one reading of them
    (``policy.action_roll_penalties``, tarmar-engine #56), as its menu prices
    the cast and the board rolls it (#153). The chance is the one the engine
    prices the cast by, the casting fumble floor included (#46,
    tarmar-engine #47), and the floor is named where it lowers the highest
    total that succeeds, as the engine's own cast working names it
    (``tarmar_engine.policy._cast_candidates``), which keeps its phrase
    inside the candidate's rationale rather than as data (#145). A True cast
    makes the spell's own casting roll (tarmar-engine #77), so its row reads
    the same.

    Args:
        rules: The canon's magic rules.
        actor: The caster.
        spell: The catalog spell cast.
    """
    stage = words().cast_stage
    injury, off_balance = policy.action_roll_penalties(actor)
    attribute = (actor.intelligence if spell.attribute == "INT" else actor.wisdom) - (
        injury + off_balance
    )
    chance = policy.cast_success_chance(attribute, rules.casting_failure)
    floor = (
        stage.under_fumble_floor.format(floor=rules.casting_failure.fumble_floor)
        if rules.casting_failure is not None
        and casting_success_ceiling(attribute, rules.casting_failure) < attribute
        else ""
    )
    aim = stage.dex_to_land if spell.targeted else ""
    # The attribute named with what came off it, in the words the engine's
    # own cast note uses, so a lower chance says why (#153).
    if injury and off_balance:
        rolled_under = stage.less_both.format(
            attribute=spell.attribute, injury=injury, off_balance=off_balance
        )
    elif injury:
        rolled_under = stage.less_injury.format(
            attribute=spell.attribute, injury=injury
        )
    elif off_balance:
        rolled_under = stage.less_off_balance.format(
            attribute=spell.attribute, off_balance=off_balance
        )
    else:
        rolled_under = spell.attribute
    return stage.mana_chance.format(
        chance=f"{chance:.0%}",
        dice=CASTING_DICE,
        attribute=rolled_under,
        floor=floor,
        aim=aim,
    )


def _stage_row(
    actor: CombatantState,
    spell: Spell,
    *,
    target: CombatantState | None,
    note: str,
    castable: bool,
    withheld: str,
    borrowed: int,
    channel: int | None,
) -> dict:
    """One row of the cast stage: a casting of ``spell``, by its recipe, as a
    True cast or as a working's craft, at one figure or at none.

    The stage's one row, so every kind of casting reads alike: the row says
    whom it names, what the spell costs, and for a casting only borrowing pays
    for what it would borrow. Nothing here decides what may be cast; the
    caller says.

    Args:
        actor: The caster.
        spell: The spell cast, or the working crafted.
        target: The figure the casting names, or ``None``.
        note: The row's note, already worded.
        castable: Whether it may be cast now, paid from the pool.
        withheld: Why not, in the player's words, for a casting that may
            not be cast even by borrowing; "" for any other.
        borrowed: The mana it borrows, for a casting only borrowing pays
            for; 0 for any other.
        channel: The caster's Channel for it (issue #960,
            :func:`_shown_channel`); ``None`` when the canon bounds no casting
            by it, or a Game Master has lifted Channel for the caster (#37).
    """
    stage = words().cast_stage
    borrowable = bool(borrowed)
    target_name = ""
    if target is not None:
        target_name = (
            turn_menu.recipient_name(actor, target)
            if spell.friend_beside
            else target.name
        )
    return {
        "key": spell.key,
        "name": spell.name,
        "target_id": target.combatant_id if target is not None else None,
        "target_name": target_name,
        "cost": stage.mana_cost.format(school=spell.school, level=spell.level),
        "note": note,
        "castable": castable,
        "reason": (
            stage.mana_borrowable.format(
                level=spell.level, mana=actor.mana, shortfall=borrowed
            )
            if borrowable
            else withheld
        ),
        # Cast only by borrowing the shortfall (tarmar-engine #28).
        "borrowable": borrowable,
        "shortfall": borrowed,
        "channel": channel,
    }


@dataclass
class _OfferedCasting:
    """One casting the pending menu offers, by its spell and its target, and
    how the menu lets it be paid.

    Attributes:
        spell_key: The spell cast, or the working crafted.
        target_id: The figure the option names, or ``None``.
        plain: Whether the menu holds it paid from the pool with nothing
            pushed.
        borrowed: The mana its unpushed borrowing copy borrows, as the menu
            says (``DescribedCandidate.borrowed``); 0 with no such copy.
    """

    spell_key: str
    target_id: int | str | None
    plain: bool = False
    borrowed: int = 0


def _offered_castings(
    candidates: Collection[dict], offers: Callable[[dict], bool]
) -> list[_OfferedCasting]:
    """The castings among a menu's options, one per spell and target, in the
    menu's order.

    A pushed copy is the same casting with more mana in it, not another
    casting, as the stage's rows have always read the menu (issue #960).

    Args:
        candidates: The pending menu's options, as stored.
        offers: Whether an option is one of the castings wanted.
    """
    castings: dict[tuple[str, str], _OfferedCasting] = {}
    for option in candidates:
        if not offers(option):
            continue
        casting = castings.setdefault(
            (option["spell_key"], str(option.get("target_id"))),
            _OfferedCasting(option["spell_key"], option.get("target_id")),
        )
        if option.get("push_mana"):
            continue
        if option.get("borrow"):
            casting.borrowed = option.get("borrowed") or 0
        else:
            casting.plain = True
    return list(castings.values())


def _offered_rows(
    state: BattleState,
    actor: CombatantState,
    castings: list[_OfferedCasting],
    details_of: Callable[[Spell], tuple[str, dict]],
) -> list[dict]:
    """The cast stage's rows for castings read off the menu, each the
    stage's one row (:func:`_stage_row`) and what its kind of casting adds.

    Nothing here decides what may be cast: a row is castable because the
    menu holds its casting paid from the pool, and borrowable because the
    menu holds only a borrowing copy of it, whose borrowed mana is the
    menu's. A casting the menu withholds has no row. Each row shows the
    caster's Channel (:func:`_shown_channel`) for a True cast or a working,
    by the True skill's kind of magic (``MagicRules.cast_kind``).

    Args:
        state: The board, for the names of the figures the castings name.
        actor: The caster.
        castings: The castings, as :func:`_offered_castings` reads them.
        details_of: For the spell cast or the working crafted, the row's
            note and the fields its kind of casting adds to the row.
    """
    rules = magic_rules()
    figures = {str(figure.combatant_id): figure for figure in state.combatants}
    rows = []
    for casting in castings:
        spell = loaded_spell(casting.spell_key)
        note, added = details_of(spell)
        row = _stage_row(
            actor,
            spell,
            target=figures.get(str(casting.target_id)),
            note=note,
            castable=casting.plain,
            withheld="",
            borrowed=0 if casting.plain else casting.borrowed,
            channel=_shown_channel(
                rules, actor, spell, rules.cast_kind(spell, true_cast=True)
            ),
        )
        row.update(added)
        rows.append(row)
    return rows


def _true_cast_rows(
    state: BattleState, actor: CombatantState, candidates: Collection[dict]
) -> list[dict]:
    """The cast stage's row for each True cast the menu offers
    (tarmar-engine #77), marked ``true_cast``.

    Args:
        state: The board.
        actor: The caster.
        candidates: The pending menu's options, as stored.
    """
    rules = magic_rules()
    return _offered_rows(
        state,
        actor,
        _offered_castings(candidates, lambda option: bool(option.get("true_cast"))),
        lambda spell: (_cast_chance_note(rules, actor, spell), {"true_cast": True}),
    )


def _is_craft(option: dict) -> bool:
    """Is this menu option a craft action (tarmar-engine #77)?"""
    return option.get("letter") == CRAFT_OPTION


def _craft_rows(
    state: BattleState, actor: CombatantState, candidates: Collection[dict]
) -> list[dict]:
    """The cast stage's row for each working the menu offers to begin, at
    each figure it may name (tarmar-engine #77).

    Beside a recipe row's fields each carries what the craft control prints:
    the working's effect and tier, the turns its craft takes, its mana, and
    what it drains from its caster when it goes off, each the engine's count
    (:mod:`battle.workings`).

    Args:
        state: The board.
        actor: The caster, with no craft standing.
        candidates: The pending menu's options, as stored.
    """
    said = words().true_magic

    def details_of(working: Spell) -> tuple[str, dict]:
        craft = workings.reading(workings.not_yet_begun(working.key))
        drain = workings.casting_drain(actor, working, 0)
        return (
            turn_menu.with_drain(
                said.stage_craft.format(turns=craft.turns), actor, working, 0
            ),
            {
                "effect": craft.effect.key,
                "effect_label": craft.effect.label,
                "tier": working.level,
                "turns": craft.turns,
                "mana": craft.mana,
                "drain": drain.amount,
                "drain_pool": drain.pool,
            },
        )

    return _offered_rows(
        state, actor, _offered_castings(candidates, _is_craft), details_of
    )


def _standing_craft(actor: CombatantState, candidates: Collection[dict]) -> dict | None:
    """The craft that stands on the caster, for the turn panel's one
    continuation option, or ``None`` when none stands.

    Read off the engine's ``CraftState`` (:mod:`battle.workings`): the
    working, which of its turns the next craft action is, and the mana
    gathered so far. ``line`` is the option's name, the working and "turn k
    of n". ``target_id`` is the figure the craft's latest action named,
    ``None`` when it named none: each craft action names the working's
    target anew, and the page offers the same figure first. ``offered`` is
    whether the menu holds the continuation: the engine withholds it where
    no cast may be made, and any other choice then loses the working.

    Args:
        actor: The caster.
        candidates: The pending menu's options, as stored.
    """
    standing = actor.crafting
    if standing is None:
        return None
    craft = workings.reading(standing)
    return {
        "key": standing.spell_key,
        "name": craft.working.name,
        "turn": craft.next_turn,
        "turns": craft.turns,
        "gathered": craft.gathered,
        "mana": craft.mana,
        "push_mana": standing.push_mana,
        "borrow": standing.borrow,
        "target_id": standing.target_id,
        "line": turn_menu.craft_continuation_line(craft),
        "offered": any(_is_craft(option) for option in candidates),
    }


def _granted_workings(actor: CombatantState) -> list[dict]:
    """The workings a Game Master has granted this figure, and no other's.

    Read off the figure's own ``granted_workings``, which the profile fills
    from the battle's record for that figure alone
    (:func:`battle.working_grants.fill`). A grant past the figure's tier cap
    says it waits on Channel being lifted
    (:func:`battle.working_grants.waits_on_channel`, the engine's answer),
    since the menu offers no craft of it until then. A key the loaded canon
    no longer builds is left out, as the engine is never shown one.

    Args:
        actor: The caster, the battle's lifted bounds and grants on it.
    """
    rules = magic_rules()
    granted = []
    for key in actor.granted_workings:
        if not working_grants.builds(key, rules):
            continue
        waits = working_grants.waits_on_channel(actor, key)
        granted.append(
            {
                "key": key,
                "name": working_grants.working_label(key),
                "waits_on_channel": waits,
                "note": (working_grants.waiting_note(key, actor.name) if waits else ""),
            }
        )
    return granted


def _craft_stage(
    state: BattleState, actor: CombatantState, candidates: Collection[dict]
) -> dict:
    """What the cast stage's craft control draws for a True mage
    (tarmar-engine #77).

    While a craft stands the menu offers its continuation and no new craft,
    so ``standing`` carries it and ``workings`` is empty; otherwise
    ``workings`` holds a row for each craft the menu offers to begin. The
    tier cap is the engine's for the figure (``MagicRules.tier_cap``),
    ``None`` when a Game Master has lifted it.

    Args:
        state: The board.
        actor: A caster with a level in the True skill.
        candidates: The pending menu's options, as stored.
    """
    standing = _standing_craft(actor, candidates)
    return {
        "skill": workings.true_magic().skill_label,
        "tier_cap": magic_rules().tier_cap(actor),
        "standing": standing,
        "workings": []
        if standing is not None
        else _craft_rows(state, actor, candidates),
        "granted": _granted_workings(actor),
    }


def _casts_shift_to(candidates: Collection[dict]) -> list[hexes.Hex]:
    """The hexes a menu's casts may Shift to before the spell, as the menu
    lists them; none for a caster no enemy holds."""
    return sorted(
        {
            tuple(cell)
            for option in candidates
            if base_option(option["letter"]) in CAST_OPTIONS
            for cell in option.get(turn_menu.DESTINATIONS_KEY, ())
        }
    )


def caster_magic(
    state: BattleState, combatant_id: int, candidates: Collection[dict] = ()
) -> dict | None:
    """One Tarmar caster's magical situation, in the cast stage's own shape.

    ``None`` for a combatant who knows no spell that can be cast and has no
    level in the True skill (or is not in the state at all): there is no
    cast stage to draw. Otherwise the named pool plus a row per offered
    cast: what it costs, what it needs to land, whether it can be cast right
    now, and, when it cannot, why not in the player's words. A spell that is
    learned and never cast (a generic counter, tarmar-engine #77) has no row,
    as the engine's menu offers no cast of it, so a figure who knows only
    such spells and is no True mage has no stage. A True mage has one
    whatever it knows (tarmar-studio #208): the engine's one question,
    ``MagicRules.true_level``, asked no other way.

    The shape is profile-neutral (#263): the pool carries its own label and
    every row carries its cost and note already worded, because a classic
    wizard pays ST out of the pool that is also its hit points and rolls
    against a different attribute — numbers the page cannot dress in
    Tarmar's vocabulary without printing something false. The page renders
    rows; each profile decides what a row says. ``ClassicProfile`` builds
    the same shape in :func:`battle.classic_adaptation.classic_caster_magic`.

    A row is keyed by *(spell, target)* rather than by spell alone, because
    that pair is what a candidate names — a seated figure's menu offers a
    damaging spell at every active enemy, nearest first (tarmar-engine #21),
    as classic offers the same spell at several targets, and keying by spell
    would collapse them to one. ``casts`` holds the rows a spell at a time,
    each with its targets under it
    (:func:`battle.classic_adaptation.spell_groups`), and ``aim`` where one
    may be aimed besides (:func:`battle.spell_aim.aim_payload`).

    An engaged caster may Shift a hex and then cast. ``shifts`` says, for each
    hex the menu's casts may Shift to (by :func:`battle.spell_aim.hex_key`),
    what reads otherwise from there: ``aim``, and ``left_behind``, the reason
    by id for each friend listed who would no longer be beside the caster.
    Nothing else of a row turns on where the caster stands, a spell having no
    range.

    The recipe rows' castability rules restate ``policy._cast_candidates``'
    filters — the engine drops the casts it will not offer, this says out
    loud why each was dropped — and then the menu's Channel filter (issue
    #960), through :func:`_channel_reading`, on the same magic rules the menu
    is built with. ``battle.tests.test_cast_flow`` pins the two sets equal,
    against a menu built with those rules, so the explanation can never
    contradict the menu.

    A spell the caster cannot afford, and could otherwise cast, is
    ``borrowable`` when the canon's Borrowing rules allow it (tarmar-engine
    #28): within the engine's own
    :meth:`~tarmar_engine.magic.BorrowingRules.borrowing_ceiling`, the debt
    cap and the Channel. Such a row is not castable (the plain cast is not
    on the menu) and not withheld: the menu offers it as a borrowing copy,
    and the row carries the ``shortfall`` that copy borrows.

    Every row, a recipe cast's, a True cast's and a craft's, is built by
    :func:`_stage_row`, so the three read alike.

    A True mage's other castings restate nothing (tarmar-studio #208):
    ``casts`` goes on with a row, marked ``true_cast``, for each True cast
    among ``candidates``, and ``craft``
    what the craft control draws (:func:`_craft_stage`), its rows the crafts
    among ``candidates``. A casting the menu withholds has no row, and the
    filters that withheld it are written nowhere here. For any other figure
    no row is a True cast and ``craft`` is ``None``.

    Args:
        state: The board, a Game Master's rulings on magic written onto it
            (``TarmarProfile.caster_magic`` fills them).
        combatant_id: The caster.
        candidates: The pending menu's options, as stored
            (``Battle.pending_input_json``): what the True cast rows and the
            craft rows are read off, and whom a Heal or a Shield may be
            listed for. With none there are no True cast or craft rows, and
            everyone the engine would allow is listed.
    """
    try:
        actor = state.by_id(combatant_id)
    except KeyError:
        return None
    rules = magic_rules()
    cast_spells = [
        spell for spell in map(get_spell, actor.spells) if not spell.generic_counter
    ]
    true_mage = rules.true_level(actor) > 0
    if not cast_spells and not true_mage:
        return None
    # The enemies a damage spell is offered at, in the order the engine's
    # every-target menu offers them (``policy.enemies_by_distance``, nearest
    # first) — a spell with nobody to aim at is not offered, so the row has
    # to say so rather than claim castable.
    enemies = policy.enemies_by_distance(state, actor)
    # Whom each spell the caster keeps up is on, by the engine's own list: a
    # spell that may go on a friend is withheld for whoever it is already on
    # and offered for the rest (#372).
    kept_up = {
        (spell_key, figure.combatant_id)
        for spell_key, figure in state.spells_kept_by(actor)
    }
    # A pause from before a Heal or a Shield could go on a friend keeps its
    # menu, which has them for the caster alone. The stage lists nobody that
    # menu cannot serve: a friend's row could not be pressed, and would give
    # no reason (#372).
    menu_names = (
        {
            (option.get("spell_key"), str(option.get("target_id")))
            for option in candidates
        }
        if candidates
        else None
    )
    stage = words().cast_stage
    rows = []
    for spell in cast_spells:
        key = spell.key
        aimed = spell.damage is not None and not spell.heals
        spell_channel, channel_refusal = _channel_reading(rules, actor, spell)
        note = _cast_chance_note(rules, actor, spell)
        shortfall = turn_menu.mana_short(actor, spell.level)
        # A borrowing casting's bound is the engine's own
        # (:meth:`~tarmar_engine.magic.MagicRules.channel_bound`), cost
        # included, lifted (#37) or not; nothing here restates it.
        may_borrow = (
            bool(shortfall)
            and rules.borrowing is not None
            and spell.level
            <= rules.borrowing.borrowing_ceiling(
                actor.mana,
                actor.debt,
                rules.channel_bound(actor, spell, borrowing=True),
            )
        )
        targets: list[CombatantState | None] = [None]
        if spell.friend_beside:
            targets = list(policy.spell_recipients(state, actor, spell))
        elif aimed and enemies:
            targets = list(enemies)
        for target in targets:
            other_reason = ""
            if (key, (target or actor).combatant_id) in kept_up:
                other_reason = stage.renews
            elif aimed and not enemies:
                other_reason = stage.nothing_to_aim_at
            elif channel_refusal:
                other_reason = channel_refusal
            borrowable = may_borrow and not other_reason
            if borrowable:
                withheld = ""
            elif shortfall:
                withheld = stage.mana_short.format(level=spell.level, mana=actor.mana)
            else:
                withheld = other_reason
            if (
                menu_names is not None
                and spell.friend_beside
                and not withheld
                and (key, str((target or actor).combatant_id)) not in menu_names
            ):
                continue
            rows.append(
                _stage_row(
                    actor,
                    spell,
                    target=target,
                    note=note,
                    castable=not borrowable and not withheld,
                    withheld=withheld,
                    borrowed=shortfall if borrowable else 0,
                    channel=spell_channel,
                )
            )
    # What a True mage may also do (tarmar-studio #208), read off the menu.
    true_casts = _true_cast_rows(state, actor, candidates) if true_mage else []
    offered = [loaded_spell(row["key"]) for row in (*rows, *true_casts)]
    aim, area_of = spell_aim.aim_payload(state, actor, offered)
    shifts = {}
    for cell in _casts_shift_to(candidates):
        board, caster = spell_aim.standing_in(state, actor, cell)
        shifts[spell_aim.hex_key(cell)] = {
            "aim": spell_aim.aim_payload(
                board, caster, offered, spell_aim.Told.CASTER_WHO_SHIFTS
            )[0],
            "left_behind": {
                str(friend.combatant_id): stage.not_beside_after
                for friend in state.teammates_of(actor)
                if policy.recipient_refusal(state, actor, friend) is None
                and policy.recipient_refusal(board, caster, friend) is not None
            },
        }
    return {
        "pool_label": stage.mana_pool,
        "pool": actor.mana,
        "max_pool": actor.max_mana,
        # Mana borrowed and not yet paid back (tarmar-engine #28).
        "owed": actor.debt,
        "casts": spell_groups((*rows, *true_casts), area_of),
        "aim": aim,
        "shifts": shifts,
        "craft": _craft_stage(state, actor, candidates) if true_mage else None,
    }


def _stale_choice_message(
    battle: Battle,
    awaited_seat: BattleCombatant,
    awaited_turn,
    chosen_combatant_id: int,
    chosen_turn: int,
) -> str:
    """Why a submitted choice was refused for naming the wrong pause (#644).

    Written for the arena's notice region, so it names both ends of the
    disagreement: the figure and turn the menu was composed for, and the
    figure and turn the battle is actually sitting on.

    Args:
        battle: The battle the choice was submitted to.
        awaited_seat: The combatant the pause is actually held for.
        awaited_turn: The turn number recorded in ``pending_input_json``.
        chosen_combatant_id: The combatant the client says it answered for.
        chosen_turn: The turn the client says its menu was composed on.

    Returns:
        A one-sentence refusal naming both the stale and the current pause.
    """
    chosen_seat = battle.combatants.filter(pk=chosen_combatant_id).first()
    said = refusal_words().services
    return said.stale_choice.format(
        chosen_name=(
            chosen_seat.display_name
            if chosen_seat
            else said.stale_choice_unknown_figure
        ),
        chosen_turn=chosen_turn,
        awaited_name=awaited_seat.display_name,
        awaited_turn=awaited_turn,
    )


def _unmarked_destination(
    battle: Battle, seat: BattleCombatant, option: dict, destination: tuple[int, int]
) -> str:
    """The refusal of a hex the chosen option does not offer (#326).

    The hex is named by its bearing from the figure moved on the board the menu
    was built on, never by coordinates (tarmar-engine #97); a hex off that
    board is not named at all, since counting the way to it would cost time
    in its distance under the battle's lock.

    Args:
        battle: The battle, locked by the caller.
        seat: The awaited figure.
        option: The menu entry the choice names.
        destination: The hex the choice asked for, as the page names it.

    Returns:
        The refusal's words.
    """
    said = refusal_words().services
    option_name = option.get("name", said.unnamed_option)
    # A push moves the enemy it names (#385); every other option, the figure.
    moved, moved_name = (
        (option["target_id"], option["target_name"])
        if push_menu.asks_about_a_push([option])
        else (seat.pk, seat.display_name)
    )
    bearing = profiles.for_battle(battle).hex_bearing(
        profiles.shown_state(battle), moved, destination
    )
    if bearing is None:
        return said.destination_off_arena.format(option=option_name, name=moved_name)
    return said.destination_not_marked.format(
        option=option_name, name=moved_name, bearing=bearing
    )


def _refuse_unaimable_hex(
    battle: Battle,
    seat: BattleCombatant,
    option: dict,
    target_hex: tuple[int, int],
    destination: tuple[int, int] | None,
) -> None:
    """Refuse a hex the chosen option may not be aimed at (#365).

    The hex itself is not named, only why it will not do: one off the board
    has no bearing worth counting out (:func:`_unmarked_destination`).

    Args:
        battle: The battle, locked by the caller.
        seat: The awaited figure.
        option: The menu entry the choice names.
        target_hex: The hex the choice aims at.
        destination: The hex the choice moves to first, one of the option's
            own, or ``None``.

    Raises:
        BattleRefusal: the option is no spell that is aimed at a hex, or the
            hex is off the board.
    """
    said = refusal_words().services
    if battle.rules_profile == TARMAR_PROFILE:
        state = profiles.shown_state(battle)
        caster = state.by_id(seat.pk)
        if destination is not None:
            state, caster = spell_aim.standing_in(state, caster, destination)
        reason = _hex_refusal(
            state,
            caster,
            option["letter"],
            option.get("spell_key"),
            target_hex,
        )
    else:
        reason = said.classic_takes_no_hex
    if reason is not None:
        raise BattleRefusal(
            said.cannot_aim_at_hex.format(
                option=option.get("name", said.unnamed_option), reason=reason
            )
        )


def record_player_action(
    battle_id: int,
    user,
    *,
    guest_key: str = "",
    combatant_id: int,
    turn: int,
    letter: str,
    target_id: int | None = None,
    spell_key: str = "",
    push_mana: int = 0,
    borrow: bool = False,
    anchor_target: int | None = None,
    counter_mana: int | None = None,
    true_cast: bool = False,
    destination: tuple[int, int] | None = None,
    target_hex: tuple[int, int] | None = None,
    as_ai: bool = False,
    menu: str | None = None,
) -> tuple[Battle, list[BattleEvent]]:
    """Record the awaited player's choice, then resume the paused turn.

    ``combatant_id`` and ``turn`` name the pause the choice was *composed
    for*, and both must match ``pending_input_json`` (#644). Without them a
    submission is applied to whoever happens to be awaited when it lands, so
    a second tab, a retried request or a poll that has not caught up records
    one figure's decision against another whenever the option is legal for
    both — which the generic options (DODGE, DEFEND, DISENGAGE) nearly
    always are. Binding the submission is what makes that a refusal instead
    of a silent misattribution. ``menu`` binds it to the menu too (#215
    review): a Game Master's ruling rebuilds the awaited figure's menu on the
    same figure and turn, and a choice sent from the old one is refused. The
    page always sends it; a caller that composed no menu (``None``) is held
    to the figure and turn alone. :data:`NO_MENU_SENT` is the act
    endpoint's body with no token, from a page older than the token, which
    a pause with a token refuses, asking for a reload.

    The submitted option must also be one of the pending menu's candidates
    (the deterministic replay re-derives that menu and re-checks — the
    stored copy is display-only). Only the seated player may choose for
    their combatant; a DM may instead pass ``as_ai=True`` to let the AI's
    top-scored candidate stand for an absent player (the ``letter``/
    ``target_id``/``spell_key``/``push_mana``/``borrow``/``anchor_target``/
    ``counter_mana``/``true_cast`` arguments are ignored then, but the
    binding is not: an AI hand-off is a choice for one named figure too).

    ``push_mana`` is the extra mana a cast pushes into its spell (issue
    #960), ``borrow`` whether the cast borrows the mana its caster lacks
    (tarmar-engine #28), ``anchor_target`` the combatant whose Runaway an
    anchor takes back (tarmar-engine #30), ``counter_mana`` the mana a
    counter commits against the caster ``target_id`` names (tarmar-engine
    #31), and ``true_cast`` whether the cast is a True cast (tarmar-engine
    #77). A craft (tarmar-engine #77) takes no argument of its own: it is
    the engine's craft letter, with the working's key as ``spell_key`` and
    its ``push_mana``, ``borrow`` and ``target_id``. A player, or a Game
    Master choosing for a foe or sitting in a seat, may record only a push,
    a borrowing, an anchor, a counter, a True cast or a craft the engine
    offered on the menu; any other is not on the menu, and refused as an
    option that is not. An escalation is the same cast of the countered
    spell at its target, which the menu marks; it needs no argument of its
    own.

    ``destination`` is the hex the player picked for an option that places
    the figure (#819, #866). It must be one of that option's
    ``destinations`` on the pending menu, which the engine's own rule
    produced on the same board; the engine checks it again when the move is
    made.

    ``target_hex`` is the hex the player aims a spell at in place of a figure
    (#365), with ``target_id`` left out: any hex on the board, for a spell
    that makes an aim roll. The menu has the cast at each enemy and lists no
    hexes, so the cast is matched by its spell and how it is paid for, and
    the engine is asked about the hex here and again when the turn is played.

    Returns ``advance_turn``'s shape: the battle plus any events the resumed
    turn committed (empty when it paused again on another player).

    Raises:
        ValueError: nothing pending, a choice composed for a different
            combatant or turn, not your combatant, an option that is not
            on the pending menu, a hex that option cannot move to or aim
            at, a figure and a hex both aimed at, or an option that takes up
            a weapon only a Game Master may put in a hand.
        StalePools: a record-writing fight whose records moved; the choice
            is not left stored, so nothing replays it (#133).
    """
    with transaction.atomic():
        battle = Battle.objects.select_for_update().get(pk=battle_id)
        if battle.status != Battle.STATUS_AWAITING:
            raise BattleRefusal(refusal_words().services.no_input_pending)
        pending = battle.pending_input_json or {}
        awaited_combatant_id = pending.get("combatant_id")
        seat = battle.combatants.filter(pk=awaited_combatant_id).first()
        if seat is None:
            raise BattleRefusal(refusal_words().services.no_input_pending)
        awaited_turn = pending.get("turn")
        if combatant_id != awaited_combatant_id or turn != awaited_turn:
            raise BattleRefusal(
                _stale_choice_message(battle, seat, awaited_turn, combatant_id, turn)
            )
        # A pause stored before the token existed carries none, and is held
        # to the figure and turn alone.
        awaited_menu = pending.get(MENU_TOKEN_KEY)
        if menu == NO_MENU_SENT and awaited_menu is not None:
            raise BattleRefusal(refusal_words().services.page_from_before_update)
        if menu is not None and awaited_menu is not None and menu != awaited_menu:
            raise BattleRefusal(
                refusal_words().services.stale_menu.format(name=seat.display_name)
            )
        candidates = pending.get("candidates", [])
        actor = Actor.for_user_or_guest(user, guest_key)
        if as_ai:
            # Whoever acts for the figure may hand its choice to the AI, and
            # nobody else (#308, #180): for a held seat that is its holder
            # or a Game Master, never the battle's maker; for an unseated
            # figure, whoever runs the battle. One rule, decides_for's.
            if not decides_for(actor, battle, seat):
                raise BattleRefusal(refusal_words().services.hand_choice_to_ai_denied)
            if not candidates:
                raise BattleRefusal(refusal_words().services.no_pending_menu)
            # The option the AI chose, marked at the pause (#775): a player's
            # menu also holds each attack aimed elsewhere, and one of those
            # may score higher than the AI's own target. A menu stored
            # before the mark existed has no such options, so its best
            # score is the AI's pick.
            marked = [
                candidate for candidate in candidates if candidate.get("ai_choice")
            ]
            top = (
                marked[0]
                if marked
                else max(candidates, key=lambda candidate: candidate.get("score", 0))
            )
            letter = top["letter"]
            target_id = top.get("target_id")
            spell_key = top.get("spell_key") or ""
            # The AI never pushes, borrows, counters, escalates or True casts
            # (house readings), but it anchors its own Runaway: read from the
            # option.
            variant = option_variant(top)
            # The AI's own hex, if it named one. It names one for the MOVE
            # and the DODGE of a figure with no weapon in hand, which make
            # for a weapon lying on the ground (tarmar-engine #115); every
            # other option of the AI's names none, and makes its own move.
            destination = top.get("destination")
            # It aims at figures alone.
            target_hex = None
            chosen = top
        else:
            if not decides_for(actor, battle, seat):
                raise BattleRefusal(refusal_words().services.not_your_combatant)
            variant = option_variant(
                {
                    "push_mana": push_mana,
                    "borrow": borrow,
                    "anchor_target": anchor_target,
                    "counter_mana": counter_mana,
                    "true_cast": true_cast,
                }
            )
            if target_id is not None and target_hex is not None:
                raise BattleRefusal(refusal_words().services.figure_or_hex)
            recorded = {
                "letter": letter,
                "target_id": target_id,
                "spell_key": spell_key or "",
                TARGET_HEX_KEY: target_hex,
                **variant,
            }
            named = turn_menu.naming_the_caster(recorded, combatant_id)
            matched = next(
                (
                    candidate
                    for candidate in candidates
                    if names_option(
                        turn_menu.naming_the_caster(candidate, combatant_id), named
                    )
                ),
                None,
            )
            if matched is None:
                raise BattleRefusal(refusal_words().services.option_not_on_menu)
            if destination is not None and list(destination) not in matched.get(
                turn_menu.DESTINATIONS_KEY, []
            ):
                raise BattleRefusal(
                    _unmarked_destination(battle, seat, matched, destination)
                )
            if target_hex is not None:
                _refuse_unaimable_hex(battle, seat, matched, target_hex, destination)
            chosen = matched
        # A weapon used mounted only is a Game Master's to put in a hand
        # (#372), whether the player takes it up or hands the choice over.
        barred_weapon = chosen.get(turn_menu.MOUNTED_ONLY_KEY, "")
        if barred_weapon and not actor.is_dm:
            raise BattleRefusal(mounted_only_refusal(barred_weapon))
        # Asked under the lock, before the choice is stored (#133): the
        # resumed advance would refuse it, and a stored choice outlived the
        # refusal and played once the pools were taken from the records.
        # The state is loaded only for a fight whose pools answer to records.
        if _pools_answer_to_records(battle):
            _refuse_moved_figures(
                battle, profiles.for_battle(battle).load(battle.state_json)
            )
        choice_key = (
            push_menu.push_key(combatant_id)
            if push_menu.asks_about_a_push(candidates)
            else str(combatant_id)
        )
        inputs = dict(battle.turn_inputs_json or {})
        inputs[choice_key] = {
            "letter": letter,
            "target_id": target_id,
            "spell_key": spell_key or "",
            **variant,
            "destination": list(destination) if destination is not None else None,
            TARGET_HEX_KEY: list(target_hex) if target_hex is not None else None,
        }
        if barred_weapon:
            inputs[choice_key][turn_menu.MOUNTED_ONLY_KEY] = barred_weapon
        battle.turn_inputs_json = inputs
        battle.save(update_fields=["turn_inputs_json", "updated_at"])
    try:
        return advance_turn(battle_id, resuming=turn)
    except StalePools:
        # A record moved between the two transactions: the choice was
        # stored, and the refusal must not leave it to replay (#133).
        _drop_refused_choice(battle_id, choice_key, inputs[choice_key])
        raise


def _drop_refused_choice(battle_id: int, choice_key: str, choice: dict) -> None:
    """Take back a stored choice the resumed advance refused (#133).

    Only the choice this submission stored is taken: one a later submission
    wrote in its place is that submission's to keep or lose. A later
    submission of the very same choice cannot be told apart from this one
    (two equal dicts), and is taken with it.

    The advance's refusal and this transaction are two, so a submission can
    land between them; only one transaction around the store and the advance
    would close that window, and the turn's committed-before-``battle_ended``
    contract keeps them apart (accepted in the review of #133).
    """
    with transaction.atomic():
        battle = Battle.objects.select_for_update().get(pk=battle_id)
        inputs = dict(battle.turn_inputs_json or {})
        if inputs.get(choice_key) != choice:
            return
        inputs.pop(choice_key)
        battle.turn_inputs_json = inputs
        battle.save(update_fields=["turn_inputs_json", "updated_at"])


def rename_combatant(
    battle_id: int, combatant_id: int, new_name: str
) -> tuple[Battle, BattleCombatant]:
    """Rename one combatant: its row and the state_json display name.

    A battle waiting on a person is parked again from the renamed state
    (tarmar-studio #340), by :func:`_repark_after_rename`, so the board the
    page draws, the turn so far and the menu's lines all carry the new name;
    the saved log keeps the name its lines were written with.

    Future engine events (the state is the engine's only name source) use
    the new name; already-written ``BattleEvent`` text stays historical.

    A lobby has no state yet: its figures reach ``state_json`` when it
    starts, each from its row's ``snapshot_json`` (``_start_locked``).
    Renaming the state there raised on the missing figure and answered the
    page with a 500 (issue #181), so in a lobby the row -- its display name
    and the name in its snapshot, which the start will read -- is the whole
    rename.

    Who may rename is the view's question (:func:`battle.access.decides_for`
    through ``battle.views.battle_rename``); this writes what it is given.

    Raises:
        ValueError: for a combatant not in this battle, or a name another
            combatant in the battle already carries.
    """
    with transaction.atomic():
        battle = Battle.objects.select_for_update().get(pk=battle_id)
        combatant = battle.combatants.filter(pk=combatant_id).first()
        if combatant is None:
            raise BattleRefusal(refusal_words().services.no_such_combatant)
        name_taken = (
            battle.combatants.exclude(pk=combatant_id)
            .filter(display_name=new_name)
            .exists()
        )
        if name_taken:
            raise BattleRefusal(refusal_words().services.name_taken)
        combatant.display_name = new_name
        changed = ["display_name"]
        if battle.status == Battle.STATUS_LOBBY:
            if combatant.snapshot_json:
                combatant.snapshot_json = {**combatant.snapshot_json, "name": new_name}
                changed.append("snapshot_json")
        combatant.save(update_fields=changed)
        if battle.status != Battle.STATUS_LOBBY:
            profile = profiles.for_battle(battle)
            state = profile.load(battle.state_json)
            _rename_on(profile, state, combatant_id, new_name)
            battle.state_json = dump_state(state)
            if battle.status == Battle.STATUS_AWAITING:
                _repark_after_rename(battle, profile, combatant_id, new_name)
            battle.save()
    return battle, combatant


def _rename_on(
    profile: profiles.BattleProfile, state: Any, combatant_id: int, new_name: str
) -> None:
    """Rename a figure on a board, if the board still holds it."""
    if profile.holds(state, combatant_id):
        profile.rename(state, combatant_id, new_name)


def _repark_after_rename(
    battle: Battle, profile: profiles.BattleProfile, combatant_id: int, new_name: str
) -> None:
    """Park a waiting battle again after a rename (tarmar-studio #340).

    The pause's menu lines, its turn so far and its board were written
    with the old name. They are built again the way a control change
    builds them (:func:`_clear_seated_choices`): the turn run on a copy of
    the renamed board with the same seed and every stored choice standing,
    parked on the seat it stops at. A name decides no roll and no choice,
    so the run stops on the same seat with the same options and odds; only
    their words change, and with them the menu's token, so a page still
    holding the old menu is told it changed (``stale_menu``) and its next
    poll draws the new one.

    Where the turn cannot be run (the records moved under a record-writing
    fight, which the next advance refuses until they are settled), the
    stored board alone takes the new name (#330), as it did before.

    Args:
        battle: The battle, locked by the caller, which saves it; its
            ``state_json`` already renamed.
        profile: The battle's profile.
        combatant_id: The renamed figure.
        new_name: Its new name.
    """
    run = _dry_run_turn(battle, battle.turn_inputs_json or {})
    if run is None or run.needed is None:
        _rewrite_paused_board(
            battle,
            profile,
            lambda paused: _rename_on(profile, paused, combatant_id, new_name),
        )
        return
    _park_on_awaited_seat(battle, run.needed)
