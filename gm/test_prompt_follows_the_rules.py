"""The Games Master's prompt states the loaded canon's rules numbers (issue #68).

Every sentence of the prompt that states a number a canon rules file holds is
built from the loaded rules. Under the default canon the sections hash to
pinned values, so a change to their text is a deliberate one; seated under
invented rules (every number unlike the pages'), each sentence follows them,
so a number left typed into the prompt fails here rather than agreeing with
the default canon by coincidence.
"""

import hashlib
import re
from collections.abc import Callable
from dataclasses import replace
from unittest.mock import patch

from django.test import SimpleTestCase
from tarmar_engine.engine import PHASES
from tarmar_engine.magic import (
    BorrowingRules,
    CastingFailureRules,
    CastingSuccessTier,
    ChannelDerivation,
    ChannelRules,
    ControlBand,
    CounterspellRules,
    DebtBand,
    PushRules,
    RollUnderRule,
    RunawayRules,
    SpellEffectKind,
)
from tarmar_engine.policy import INITIATIVE_DIE_SIDES
from tarmar_engine.spells import SPELLS, BurstRules, MissBand
from tarmar_rules.combat import SHORTFALL_PENALTY_PER_POINT

from battle.engine import engine as battle_engine
from battle.magic_rules import SchoolTable, load_magic_schools, magic_schools
from battle.tests.magic_fixtures import (
    COUNTER_RULES,
    DEFAULT_MAGIC_RULES,
    INVENTED_RULES,
    TRUE_MAGIC_RULES,
    TRUE_SKILL,
    seated_rules,
)
from battle.tests.magic_fixtures import TRUE_MAGIC as INVENTED_TRUE_MAGIC
from battle.tests.test_engine import ScriptedRoller, duel_state, events_of_type
from characters.combat import (
    ATTACK_DIE,
    DIE_FACES,
    FUMBLE_DIE,
    FUMBLE_DIE_SIDES,
    SKILL_BONUS_PER_LEVEL,
    same_class_skill_bonus,
)
from characters.equipment_rules import (
    WEAPON_LENGTHS,
    EncumbranceLevel,
    EncumbranceRules,
    equipment_catalog,
)
from characters.rules import FatigueRollRules, LocationRow, LocationTable
from characters.skill_rules import SkillRules, SkillTrackRules
from characters.skills import MAX_EXPERIENCE_YEARS_PER_RUN
from characters.tests.rules_fixtures import (
    DEFAULT_CHARACTER_RULES,
    seated_character_rules,
    seated_equipment_catalog,
    seated_equipment_rules,
    seated_skill_rules,
)
from characters.tests.test_equipment_rules import (
    INVENTED_EQUIPMENT_CATALOG,
    INVENTED_EQUIPMENT_RULES,
)
from characters.tests.test_rules import INVENTED_CHARACTER_RULES
from characters.tests.test_skill_rules import (
    INVENTED_SKILL_RULES,
    SAILOR_SKILLS,
    SMITH_SKILLS,
)
from common.signed_numbers import signed
from reference.paths import (
    CANON_MAGIC_RULES_FILE_NAME,
    DEFAULT_CANON_DIR,
    DEFAULT_MAGIC_PROMPT_FILE,
    PUBLIC_RULES_DIR,
)
from reference.rules_file import forget_values_derived_from_rules

from . import engine, rules_lookup
from .engine import MODE_PLAY
from .test_magic_prompt import SCHOOLS_OF_MAGIC_HEADING
from .turn_engine.messages import plan_message, planning_rules
from .turn_engine.policy import TurnPolicy

#: Each section built from the rules, by its builder, and the SHA-256 of its
#: text under the default canon's rules. ``section_dm_authority`` is byte for
#: byte what it was before #68, and ``section_core`` was until #150 (it was
#: da9031c648b4d17c88cd8a9cc964febf405f610c7162879660ea90f09033d464): its
#: attributes line no longer gives WIS "Anchor rolls during Runaway" by hand,
#: and ends instead on both Anchor rolls from the canon's ``runaway`` (the
#: caster's 3d6 ≤ WIS, a third-party mage's 2d10 ≤ INT in the default). The
#: other four changed where the data could not reproduce the old prose (each
#: track's XP a year and the label "Hunter/Gatherer", the weapon, armour and
#: shield lists, Heavy encumbrance's "or slow", the plan examples' track).
#: ``section_magic`` is not here: it is the loaded canon's ``magic.md`` around
#: the subsections built from the rules (#48, #127), so its text depends on
#: which canon is loaded. Its built bodies are pinned as text instead, below.
#: ``section_character_creation`` and ``section_plan_schema`` changed in #234
#: by the canon's origin label alone, "Consult GM" to "Consult DM": with the
#: old label put back, they hash to the values pinned before (db4206fb... and
#: 5b1d3595...). ``section_core`` and ``section_combat`` changed in #293 by
#: the shared STR/DEX ladder alone: STR's and DEX's lines in the core, and in
#: the combat section the ladder's bands, the to-hit and dodge lines read off
#: it, and the STR bonus in the damage line (before: ad05e5ac... and
#: b8d941a4...). ``section_combat`` changed again for Spencer's hand-to-hand
#: rulings (tarmar-engine #116): the hand-to-hand bonus is for bare hands or
#: a dagger, and the paragraph on entering hand-to-hand says what a weapon in
#: hand does there, its range-zero penalty read from the engine; with those
#: words taken out it hashes to the value pinned before (b0aeff89...). Then
#: for his rulings 16 and 17 on #116: a slower enemy's strike at a figure
#: disengaging is an ordinary melee attack, hand-to-hand ends when the pair
#: is apart, and a DISENGAGE chosen
#: before an enemy came into hand-to-hand is made as leaving it; with those
#: words taken out it hashes to 55e1e0be..., the rulings 1 to 15 text.
#: ``section_core``, ``section_combat`` and ``section_equipment`` changed for
#: Spencer's rulings of 2026-12-15 (#372; before: 2cea56ec..., 280de57f... and
#: 1a609457...): which rolls being hurt counts against, the free turn to face a
#: target, a fumble with no weapon, a Dodge against an aimed spell,
#: hand-to-hand from one's own hex, a thrown weapon's one class, and what
#: takes both hands and leaves a shield nothing. They changed again for the
#: rules that release brings (before: 48d8e6e7..., fc15dea1... and
#: 8b963598...): a healed figure waking; aiming at any hex, the Ball's burst,
#: Heal and Shield on a friend (#365, #368); weapon lengths and stepping
#: inside (#369); Weapon Parry, a held figure's defences and no forced retreat
#: after a grapple, and what "Mounted only" means (#372). ``section_combat``
#: changed for which spells armour is no help against (#403; before:
#: ba26ddce...). ``section_core`` and ``section_combat`` changed when the
#: site took one rule for a signed number (#342), which signs zero: the
#: ladder's "8-13=0" and "8-11=0" and the missiles' "0-2 megahexes 0" now
#: read "+0"; with each "+0" read as "0" they are the text pinned before
#: (a6344dc3... and 883c434c...).
DEFAULT_SECTION_HASHES: dict[Callable[[], str], str] = {
    engine.section_core: (
        "81407486227b9e7279cd8f114fd30d11a52ba16c596946d10b9de213f89105ca"
    ),
    engine.section_character_creation: (
        "3597341f310fc1eac85daef42bc90064556040b5f41f5fe406155699cb91c5c8"
    ),
    engine.section_combat: (
        "72afc068e0fd42880ce51fac3a329623fa9de9a6e901acc4ce97eb492600abc9"
    ),
    engine.section_equipment: (
        "8ec95105c199985af85f89eaa6c2c79d11a21ee2cf48664c11cddadfb6eda412"
    ),
    engine.section_plan_schema: (
        "07b06160ebbe0931f96d1ed666a89cc6cb8d0a28383750f5747baa9243f9364d"
    ),
    engine.section_dm_authority: (
        "a5db0207d8e5a666d5c34d9b82aaff6993d29539f3a467fefc8f6e6f54d2ce0b"
    ),
}


#: The magic section's built bodies under the default canon's magic rules
#: (#48, #127; True Magic and familiarity since #208), by heading, whichever
#: canon is loaded.
DEFAULT_MAGIC_BODIES: dict[str, str] = dict(
    zip(
        engine.GENERATED_MAGIC_HEADINGS,
        (
            "3: Lucky cast (+1 to the spell's rolled damage or healing). A natural "
            "13 or more fails whatever the attribute: 13: bad fumble (spell fails, "
            "mana lost); 14: catastrophic (spell fails, mana lost) — triggers "
            "Runaway; 15-18: fumble (spell fails, mana kept).",
            "Invest extra mana for greater effect. The push's bonus: +1 to the "
            "spell's rolled damage for each mana pushed. Only a spell that rolls "
            "damage can be pushed. No more than 3 mana may be "
            "pushed. Control Roll: 3d6 ≤ INT − (spell "
            "cost + mana pushed). Fail by 1-4: Slip (spell takes effect without the "
            "push's bonus). Fail by 5+: Surge, a Runaway (spell fails). Natural 18: "
            "always Surge, a Runaway.",
            "Hard cap on mana per casting, the spell's cost and any pushed mana "
            "together. Rote Magic: equals 2 × skill level in that specific spell + "
            "6. Deep Magic: equals 3 × Arcane skill level (costs 2× the skill "
            "points to advance). Channel cannot be exceeded even by Borrowing.",
            "Spend all remaining mana, borrow the rest as Debt, up to 4 owed in all. "
            "Debt Roll after the spell: 2d6 ≤ (WIS − 2 × Debt). Fail by 1-2: "
            "Flicker. Fail by 3-5: Fray (lose 2 × the Debt in Fatigue). Fail by 6-8: "
            "Backlash (lose the Debt in Body). Fail by 9+: Unravel, a Runaway. A "
            "natural 12 always fails: Unravel, a Runaway. "
            "The Debt is all the caster owes at the roll. A failed Debt Roll cannot "
            "undo the spell, which has resolved. Mana handed back pays the Debt "
            "before it refills the pool.",
            "The spell feeds on the caster: each turn it drains mana equal to 1 more "
            "than the original casting cost and its effect grows unpredictably (GM "
            "decides; once anchored, the anchorer's next cast of that spell adds +2 "
            "to its rolled effect for each turn it ran). At 0 mana the "
            "caster falls unconscious and it drains Body instead; death when Body "
            "reaches 0. Anchor: the conscious caster rolls 3d6 ≤ WIS each turn to "
            "regain control. A third-party mage may intervene by investing mana "
            "equal to 2 × the original casting cost and rolling 2d10 ≤ INT — failure "
            "catches both in the Runaway. Survivors often bear marks: white streaks "
            "in the hair, strange scars, a haunted look.",
            "The defender commits 1 to 5 mana and declares a counter (on their "
            "action); opposed 2d10 + INT rolls, each side +1 per 2 mana invested "
            "(the caster's whole casting, the defender's commitment); ties go to the "
            "defender. Defender wins: spell countered. Caster wins: spell goes off. "
            "Only the caster can escalate on later turns by paying again; the "
            "defender gets one shot per casting and may oppose again (paying again) "
            "or let it through. A failed Control Roll during escalation can trigger "
            "Runaway. Familiarity: each side adds +2 per level of familiarity with "
            "the spell cast. The caster's is its level in that spell, or its Arcane "
            "level for a working or for a True cast of a spell it holds no level "
            "in. The defender's is the highest, not the sum, of its level in that "
            "spell, its Arcane level against any spell and its highest Counter "
            "spell's level against a spell of that level or less (a working's "
            "level is its tier).",
            "A caster with a level in the Arcane skill may craft a working of the "
            "Arcane/True Magic school over several turns, and may True cast a spell "
            "they know. Only a GM starts the Arcane skill. A working's tier is at "
            "most 2 × the Arcane level, unless the GM lifts the caster's Channel, "
            "which lifts the cap too; its craft takes 3 turns per tier, and the "
            "caster does nothing else meanwhile. Its mana is its tier plus any mana "
            "pushed, gathered in even shares over the craft turns, and Deep Magic's "
            "Channel caps the whole of it. Workings: Sear, 1d8 damage to Fatigue "
            "per tier, with no DEX roll to hit, ignoring armour; Knit, 1d4+1 "
            "healing to Body per tier, for the caster or a teammate; Figment, "
            "narrated: the GM says what it does; only at a tier the GM has granted "
            "the figure. Damage that lands on a crafting caster forces an "
            "interruption roll: 2d10 ≤ WIS − 4 × mana gathered. A failed roll loses "
            "the working: fail by 1-10, Scatter; fail by 11+, Breakaway, a Runaway. "
            "Natural 20: always Breakaway, a Runaway. A working that completes "
            "rolls 3d6 ≤ WIS + 5 × Arcane level, with the casting roll's special "
            "results. A True cast is an instant cast of a spell the caster knows, "
            "in any element of its rung, with Channel from the Arcane skill (Deep "
            "Magic); mana pushed past the spell's cost casts it deeper. A working "
            "that goes off drains 8 Fatigue for each point of its mana; a True cast "
            "drains 8 Fatigue for each point pushed past the spell's cost. A "
            "casting that ends without going off drains, for each point the "
            "working had gathered or the True cast had pushed, by how it ended: "
            "interrupted 6 Fatigue, countered 7 Fatigue; any other ending drains "
            "nothing.",
        ),
        strict=True,
    )
)

#: Magic rules whose every number is unlike both canons' (#48): tiers out of
#: order, one of two naturals, one that only hands mana back and one that
#: takes from the effect and hands mana back; a casting
#: floor of 10 with a lone plain total, a run of them between the specials
#: and a run up to the dice's highest; and a Debt Roll on two attributes at 3
#: a point, with two automatic failures, a failure that is a Runaway under
#: another name opening on a vowel, and refunds that leave the Debt owed (#48).
#: A Control Roll of 2d8 under WIS at 2 a mana with the spell's cost counted,
#: a band of one margin, one where the push's bonus holds, one that fails
#: short of a Runaway, and two automatic Runaway totals; a Channel that
#: doubles the spell's level and adds 1 beside one read off a general skill
#: that costs 3× to advance, less 1; a Runaway that drains 3 × the cost + 2 into
#: Fatigue, kills at twice its maximum, grows 4 a turn and lets a helper fail
#: alone at 3 × the cost; and a Counterspell of 2d8 + WIS at 4 mana a bonus,
#: ties to the defender, and exactly 2 mana committed (#127).
UNLIKE_EITHER_CANONS_MAGIC_RULES = replace(
    INVENTED_RULES,
    casting_success_tiers=(
        CastingSuccessTier(
            key="spark", label="Spark", natural_totals=frozenset({8}), mana_refund=2
        ),
        CastingSuccessTier(key="steady", label="Steady", natural_totals=frozenset({9})),
        CastingSuccessTier(
            key="glint", label="Glint", natural_totals=frozenset({6, 7}), effect_bonus=3
        ),
        CastingSuccessTier(
            key="flare",
            label="Flare",
            natural_totals=frozenset({5}),
            effect_bonus=-2,
            mana_refund=3,
        ),
    ),
    casting_failure=CastingFailureRules(
        fumble_floor=10, mana_lost_totals=frozenset({11, 15}), runaway_total=15
    ),
    borrowing=BorrowingRules(
        debt_dice="2d8",
        debt_attributes=("WIS", "INT"),
        penalty_per_debt=3,
        failure_bands=(
            DebtBand(
                key="drain",
                label="Drain",
                is_runaway=False,
                lowest_margin=1,
                highest_margin=2,
                cost_pool="fatigue",
                cost_per_debt=3,
            ),
            DebtBand(
                key="mote",
                label="Mote",
                is_runaway=False,
                lowest_margin=3,
                highest_margin=3,
                cost_pool=None,
                cost_per_debt=0,
            ),
            DebtBand(
                key="surge",
                label="Arcane surge",
                is_runaway=True,
                lowest_margin=4,
                highest_margin=None,
                cost_pool="body",
                cost_per_debt=1,
            ),
        ),
        automatic_failure_totals=frozenset({16, 2}),
        max_debt=5,
        refunds_pay_debt_first=False,
    ),
    push=PushRules(
        control_dice="2d8",
        control_attribute="WIS",
        penalty_per_mana=2,
        base_cost_counts_as_invested=True,
        failure_bands=(
            ControlBand(
                key="flicker",
                label="Flicker",
                is_runaway=False,
                lowest_margin=1,
                highest_margin=1,
                spell_takes_effect=True,
                push_bonus_applies=True,
            ),
            ControlBand(
                key="stagger",
                label="Stagger",
                is_runaway=False,
                lowest_margin=2,
                highest_margin=4,
                spell_takes_effect=True,
                push_bonus_applies=False,
            ),
            ControlBand(
                key="fizzle",
                label="Fizzle",
                is_runaway=False,
                lowest_margin=5,
                highest_margin=8,
                spell_takes_effect=False,
                push_bonus_applies=False,
            ),
            ControlBand(
                key="wild",
                label="Wild surge",
                is_runaway=True,
                lowest_margin=9,
                highest_margin=None,
                spell_takes_effect=False,
                push_bonus_applies=False,
            ),
        ),
        automatic_runaway_totals=frozenset({16, 2}),
        effect_bonus_per_mana_by_kind={
            SpellEffectKind.DAMAGE: 2,
            SpellEffectKind.HEALING: 3,
        },
        spell_effect_bonus_per_mana={"fire_missile": 4},
    ),
    channel=ChannelRules(
        derivations={
            "studied": ChannelDerivation(source_skill=None, multiplier=2, offset=1),
            "sorcerous": ChannelDerivation(
                source_skill="sorcery", multiplier=1, offset=-1
            ),
        },
        default_kind="studied",
    ),
    runaway=RunawayRules(
        drain_multiplier_of_cost=3,
        drain_flat=2,
        overflow_pool="fatigue",
        death_multiplier_of_max=2,
        self_anchor=RollUnderRule(dice="2d8", attribute="INT"),
        helper_anchor=RollUnderRule(dice="2d10", attribute="WIS"),
        helper_cost_multiplier_of_cost=3,
        helper_failure_catches_helper=False,
        effect_bonus_per_turn=4,
    ),
    counterspell=CounterspellRules(
        opposed_dice="2d8",
        opposed_attribute="WIS",
        mana_per_bonus=4,
        ties_go_to_caster=False,
        defender_min_mana=2,
        defender_max_mana=2,
    ),
)

#: :data:`UNLIKE_EITHER_CANONS_MAGIC_RULES`' Push, Runaway and Counterspell
#: at the other end of each choice (#127): no penalty, a Runaway band named
#: Runaway and no automatic total; a Runaway that drains the cost alone into
#: Body, kills at its maximum below zero, does not grow and catches a failed
#: helper paying the cost; a Counterspell whose ties go to the caster and
#: whose least commitment is the only bound.
OTHER_END_MAGIC_RULES = replace(
    UNLIKE_EITHER_CANONS_MAGIC_RULES,
    push=PushRules(
        control_dice="3d6",
        control_attribute="INT",
        penalty_per_mana=0,
        base_cost_counts_as_invested=False,
        automatic_runaway_totals=frozenset(),
        effect_bonus_per_mana_by_kind={},
        failure_bands=(
            ControlBand(
                key="runaway",
                label="Runaway",
                is_runaway=True,
                lowest_margin=1,
                highest_margin=None,
                spell_takes_effect=False,
                push_bonus_applies=False,
            ),
        ),
    ),
    runaway=RunawayRules(
        drain_multiplier_of_cost=1,
        drain_flat=0,
        overflow_pool="body",
        death_multiplier_of_max=1,
        self_anchor=RollUnderRule(dice="2d8", attribute="INT"),
        helper_anchor=RollUnderRule(dice="2d10", attribute="WIS"),
        helper_cost_multiplier_of_cost=1,
        helper_failure_catches_helper=True,
        effect_bonus_per_turn=0,
    ),
    counterspell=CounterspellRules(
        opposed_dice="2d8",
        opposed_attribute="WIS",
        mana_per_bonus=4,
        ties_go_to_caster=True,
        defender_min_mana=2,
    ),
)


#: The magic section's generated headings, in the section's order.
(
    SPECIAL_CASTING_RESULTS,
    PUSH,
    CHANNEL,
    BORROWING,
    RUNAWAY,
    COUNTERSPELL,
    TRUE_MAGIC,
) = engine.GENERATED_MAGIC_HEADINGS


def magic_body(heading: str) -> str:
    """The body the magic section carries under ``heading``, as built now.

    Args:
        heading: One of :data:`gm.engine.GENERATED_MAGIC_HEADINGS`.
    """
    section = engine.section_magic()
    start = section.index(f"{heading}\n") + len(heading) + 1
    return section[start:].split("\n", 1)[0]


def with_track_skills(sailor: list[str], smith: list[str]) -> SkillRules:
    """The invented skill rules with the sailor's and smith's tables replaced.

    Args:
        sailor: The sailor track's twenty entries.
        smith: The smith track's twenty entries.
    """
    tracks = INVENTED_SKILL_RULES.tracks.tracks
    return replace(
        INVENTED_SKILL_RULES,
        tracks=SkillTrackRules(
            tracks={
                "sailor": replace(tracks["sailor"], skills=tuple(sailor)),
                "smith": replace(tracks["smith"], skills=tuple(smith)),
            }
        ),
    )


#: The invented catalog with armour and a shield whose every number, and
#: whose tier, no default canon item has; Silk has no DEX penalty at all.
_QUILT = replace(
    INVENTED_EQUIPMENT_CATALOG.armour["quilt"],
    stops=7,
    dex_penalty=-6,
    armour_tier="None",
)
UNLIKE_THE_DEFAULT_CATALOG = replace(
    INVENTED_EQUIPMENT_CATALOG,
    armour={
        "quilt": _QUILT,
        "silk": replace(
            _QUILT,
            identifier="silk",
            name="Silk",
            stops=8,
            dex_penalty=0,
            movement_restriction=None,
        ),
    },
    shields={
        "buckler": replace(
            INVENTED_EQUIPMENT_CATALOG.shields["buckler"],
            stops=4,
            dex_penalty=-3,
            shield_bonus=5,
        )
    },
)


class DefaultCanonTextTest(SimpleTestCase):
    """The default canon's rules give the pinned text, whichever canon is
    loaded."""

    def setUp(self) -> None:
        self.enterContext(seated_character_rules())
        self.enterContext(seated_skill_rules())
        self.enterContext(seated_equipment_catalog())
        self.enterContext(seated_equipment_rules())
        self.enterContext(seated_rules(DEFAULT_MAGIC_RULES))

    def test_each_section_is_the_pinned_text(self) -> None:
        for builder, expected in DEFAULT_SECTION_HASHES.items():
            with self.subTest(section=builder.__name__):
                built = hashlib.sha256(builder().encode()).hexdigest()
                self.assertEqual(built, expected)

    def test_the_magic_sections_built_bodies_are_the_pinned_text(self) -> None:
        for heading, body in DEFAULT_MAGIC_BODIES.items():
            with self.subTest(heading=heading):
                self.assertEqual(magic_body(heading), body)

    def test_the_anchor_rolls_are_said_once_where_the_runaway_is(self) -> None:
        """#150: the caster's Anchor roll is WIS and a helper's INT, not WIS. The
        core section said them too until #372; the Runaway's own section does."""
        runaway = magic_body(RUNAWAY)
        self.assertIn("the conscious caster rolls 3d6 ≤ WIS", runaway)
        self.assertIn("rolling 2d10 ≤ INT", runaway)
        self.assertNotIn("During a Runaway", engine.section_core())

    def test_the_rulings_of_372_are_said_as_the_pages_say_them(self) -> None:
        """What the prompt said otherwise, or not at all, until #372."""
        combat = engine.section_combat()
        for sentence in (
            "turning to face your target is free.",
            "with no weapon in hand, or for a beast, off-balance on any number (a "
            "grapple attempt: prone on 4-5).\n",
            "spells you don't aim reach your own hex, adjacent hexes or any hex in "
            "front",
            "Hand-to-hand is with an enemy beside you, each in its own hex, until "
            "anything moves you apart.",
            "A figure may enter it if the enemy has a back to the wall",
            "such as a bow), as its action and with no attack, keeping its weapon: "
            "the enemy makes a free attack first",
            "the enemy makes a free attack first (one a turn), unless down, held, in "
            "hand-to-hand already or not facing it; if that attack does any "
            "damage, the figure stays outside.\nIn hand-to-hand a weapon's length decides. ",
            "Short, or bare hands: +4 to hit. Medium: −4 to hit, and the figure "
            "keeps it. Long: it can't strike anyone or parry. A figure holding a "
            "medium or long weapon drops it, free, the same turn, to enter or "
            "grapple (ATTEMPT HTH), to CHARGE ATTACK (HTH), which is a strike and "
            "not a grapple, or to strike bare-handed at +4 once inside.",
            "That attack is an ordinary melee attack (no −4, no +4) even from an "
            "enemy in hand-to-hand with another figure",
            "The spells Missile 1d6, Ball 2d6, Bolt 3d6: to Fatigue. Each target's stops "
            "come off Missile and Bolt; armour and shields are no help against Ball, "
            "Fatigue or Wound. "
            "Aimed, ",
            "everyone in that hex takes it, friends and the caster too, and "
            "everyone in the hexes around it takes 1/2, rounded down. If the aim "
            "roll misses, it lands off its mark:\n"
            "- Missed by 1 to 3: 1 hex away\n"
            "- Missed by 4 to 6: 2 hexes away\n"
            "- Missed by 7 or more: 3 hexes away\n"
            "Then roll 1d6 for the direction: 1 east, 2 north-east, 3 "
            "north-west, 4 west, 5 south-west, 6 south-east.",
            "The spells Fatigue 1d6+1 to Fatigue, Wound 1d6 to Body: no aim roll. "
            "These and True Magic workings go at a figure, never at a hex.",
            "A Missile or Bolt that misses strikes nobody.",
            "if the friend has died or moved away by then, the action is lost but no "
            "mana is spent. If the caster falls unconscious or dies, "
            "a Shield on a friend ends at once, "
            "even in the middle of a turn. Heal: 1d6 Fatigue, and 1 Body too on a casting roll that "
            "is strong or better.",
            "Casting in hand-to-hand drops a weapon too",
            "a DISENGAGE becomes leaving hand-to-hand, and a weapon you chose to "
            "ready, change or pick up is still readied.",
            "A figure held in a grapple may only struggle free (4d6 ≤ DEX), strike "
            "back (with a short weapon, or dropping another, free, and bare-handed), "
            "hold still, or cast a spell that needs no gestures and no words.",
            "Raising it to level N costs N skill points, N(N+1)/2 in total.",
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, combat)
        core = engine.section_core()
        for sentence in (
            "breaking free of a hold, drawing a dagger in hand-to-hand or "
            "disengaging from it, casting",
            "- 0: unconscious. Healing wakes the figure once Fatigue and Body are "
            "both above 0, unless a Runaway emptied its mana and it is still at 0. "
            "It wakes prone and acts from the next turn\n",
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, core)

    def test_every_weapon_with_a_length_says_it(self) -> None:
        """#369: in the word the hand-to-hand sentences use, and a missile
        weapon, which has none, says none."""
        equipment = engine.section_equipment()
        self.assertIn("Dagger 1d6−1 (—, Piercing, short, may be thrown)", equipment)
        self.assertIn("Javelin 1d6−1 (9, Thrusting, medium, may be thrown;", equipment)
        self.assertNotIn("No length given", equipment)
        for weapon in equipment_catalog().weapons.values():
            if weapon.weapon_class is None:
                continue
            with self.subTest(weapon=weapon.name):
                given = engine._render_weapon(weapon).split("; ")[0].split(", ")
                said = [word.rstrip(")") for word in given]
                self.assertEqual(
                    [length for length in WEAPON_LENGTHS if length in said],
                    [weapon.length] if weapon.length else [],
                )

    def test_the_mounted_only_note_is_explained_as_the_weapons_page_does(self) -> None:
        """#372: the list prints the note beside the Cavalry Lance, and the
        Games Master took it for a weapon a strong fighter could use on foot."""
        on_foot = (
            "n foot you can carry one, but you can't fight with it or Defend with it"
        )
        page = (PUBLIC_RULES_DIR / "equipment" / "weapons.md").read_text("utf-8")
        self.assertIn(f"O{on_foot}.", " ".join(page.split()))
        equipment = engine.section_equipment()
        self.assertIn("long; Mounted only)", equipment)
        self.assertIn(
            f" Mounted only (Cavalry Lance): o{on_foot}, whatever your STR.\n\n",
            equipment,
        )

    def test_the_plan_calls_rules_line_is_the_pinned_text(self) -> None:
        self.assertEqual(
            planning_rules(),
            "Rules: attributes are 3d6 each; Fatigue needs all six attributes and "
            "the 2d6 Fatigue roll, which is rolled when a character is made; years "
            "of experience are played 1 to 20 at a time on a track, after the "
            "attributes are recorded, and each year can kill.",
        )

    def test_the_movement_sentences_read_as_the_pages(self) -> None:
        self.assertIn(
            "Unencumbered: up to STR (no penalty). Light: to STR×1.5 (−1 "
            "movement). Medium: to STR×2 (−2, no Run or Sprint). Heavy: to "
            "STR×2.5 (−4, Walk only). Overloaded: over STR×2.5 (Walk only, 1 hex "
            "max).",
            engine.section_combat(),
        )
        self.assertIn(
            "Leather Armor stops 2 (−2 DEX, cannot Sprint). Medium: Chainmail "
            "stops 3 (−3 DEX, cannot Run or Sprint).",
            engine.section_equipment(),
        )

    def test_a_single_best_of_attribute_is_added_plainly(self) -> None:
        one_best = replace(
            DEFAULT_CHARACTER_RULES,
            fatigue_roll=FatigueRollRules(
                dice="2d6", attributes=("CON",), best_of=("DEX",)
            ),
        )
        with seated_character_rules(one_best):
            self.assertIn("- Fatigue = CON + DEX + 2d6.", engine.section_core())


class InventedRulesTest(SimpleTestCase):
    """Each sentence follows invented rules seated in every rules file."""

    def setUp(self) -> None:
        self.enterContext(seated_character_rules(INVENTED_CHARACTER_RULES))
        self.enterContext(seated_skill_rules(INVENTED_SKILL_RULES))
        self.enterContext(seated_equipment_catalog(INVENTED_EQUIPMENT_CATALOG))
        self.enterContext(seated_equipment_rules(INVENTED_EQUIPMENT_RULES))

    def test_the_core_section_states_the_checks_and_attributes(self) -> None:
        core = engine.section_core()
        for sentence in (
            "An attribute check with no skill rolls 2d8 ≤ the attribute (or "
            "adjusted attribute). A skill check rolls 3d4 + the governing "
            "attribute's modifier + the skill level against a difficulty the GM "
            "sets; a natural 11 always succeeds and a natural 3 always fails",
            "STR, DEX, INT, WIS, CON, CHR — each 4d4, or divide 50 points between "
            "them with every attribute ending between 4 and 15.\n",
            "Height (1d6: 4'2\" to 5'10\"), Weight (7-12 stones base + STR/3 "
            "stones; a stone is 10 lbs).",
            "- Fatigue = CON + 1d8+1. Normal hits",
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, core)

    def test_the_creation_section_states_the_dice_age_and_tracks(self) -> None:
        creation = engine.section_character_creation()
        for sentence in (
            "1. Core Attributes. Rolled attributes are rolled for the player",
            "2. The 1d8+1 Fatigue roll is made as the character is made",
            "Provenance (Nobility 1-20%, Merchant 21-50%, Commoner 51-100%)",
            "rolled once on 2d10 for the player",
            "bought a year at a time from age 14: each year",
            "### Experience Tracks\nSailor (300 XP/year), Smith (400 XP/year). "
            "Each has its own survival target, pay (a rate times skill level) and "
            "20-entry skill list. Rolling a skill you already have",
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, creation)
        self.assertNotIn("Merchant (750", creation)
        # Neither invented table opens with a Weapon skill or Weapon Parry, so
        # the yields sentence stands alone.
        self.assertIn(
            "+1 toward its next level. Magic yields Spell Points (mana)", creation
        )

    def test_the_weapon_lead_is_stated_only_when_most_tracks_open_so(
        self,
    ) -> None:
        both_lead = with_track_skills(
            ["Weapon", *SAILOR_SKILLS[1:]], ["Weapon Parry", *SMITH_SKILLS[1:]]
        )
        with seated_skill_rules(both_lead):
            self.assertIn(
                "Weapon skills and Weapon Parry lead most tracks; Magic yields ",
                engine.section_character_creation(),
            )
        one_leads = with_track_skills(["Weapon", *SAILOR_SKILLS[1:]], SMITH_SKILLS)
        with seated_skill_rules(one_leads):
            self.assertNotIn("lead most tracks", engine.section_character_creation())

    def test_the_combat_section_states_the_loads(self) -> None:
        combat = engine.section_combat()
        for sentence in (
            "Free: up to STR (no penalty). Laden: to STR×3.5 (−2, no Dash). "
            "Crushed: over STR×3.5 (−1, Amble only, 2 hex max).\n",
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, combat)

    def test_the_equipment_section_lists_the_catalog(self) -> None:
        with seated_equipment_catalog(UNLIKE_THE_DEFAULT_CATALOG):
            equipment = engine.section_equipment()
        for sentence in (
            "### Weapons (damage; minimum STR; class; length; notes)\n"
            "Glaive 2d4+1 (9, Flexible / Snare, both hands; Reach.). In a "
            "missile weapon's notes, a number with no attribute named is adjDEX.\n",
            "### Armor and Shields (stops; DEX penalty)\n"
            "None: Quilt stops 7 (−6 DEX, cannot Dash); Silk stops 8 (+0 DEX). "
            "Buckler stops 4 (−3 DEX, +5 TN). Beside a weapon that takes both "
            "hands a shield gives no TN and no stops, and costs no DEX.\n",
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, equipment)
        # Ammunition has no class, so it is no weapon to list.
        self.assertNotIn("Pebbles", equipment)
        # Nor does a canon with no such weapon explain the note (#372).
        self.assertNotIn("ounted only", equipment)

    def test_a_walk_cap_alone_and_a_level_for_any_load(self) -> None:
        one_level = replace(
            INVENTED_EQUIPMENT_RULES,
            encumbrance=EncumbranceRules(
                levels=(
                    EncumbranceLevel(
                        key="burdened",
                        max_multiplier=None,
                        penalty=0,
                        forbidden_gaits=(),
                        walk_limit=3,
                    ),
                )
            ),
        )
        with seated_equipment_rules(one_level):
            self.assertIn(
                "Burdened: any load (Amble 3 hex max).\n", engine.section_combat()
            )

    def test_the_origin_left_to_the_game_master_is_named_as_the_canon_names_it(
        self,
    ) -> None:
        """#128: the row with no literacy check is "Ask the GM" here, and the
        set_background example takes the canon's rows."""
        creation = engine.section_character_creation()
        plan_format = engine.section_plan_schema()
        self.assertIn(
            "An Origin of Ask the GM has no check: the Game Master decides. That "
            "check decides whether a character can read",
            creation,
        )
        self.assertIn(
            "records the Game Master's ruling on whether a character whose Origin "
            "is Ask the GM can read (false for cannot).",
            plan_format,
        )
        self.assertIn(
            '"provenance": "merchant", "location": "Port", "wealth": "Poor"}: any of '
            "the three.",
            plan_format,
        )
        for prompt in (engine.system_prompt(), engine.dm_system_prompt()):
            with self.subTest(prompt=prompt[:40]):
                self.assertNotIn("Consult DM", prompt)

    def test_origins_left_to_the_game_master_are_named_together(self) -> None:
        two = replace(
            INVENTED_CHARACTER_RULES,
            location=LocationTable(
                rows=(
                    LocationRow(40, "Wanderer", (), None),
                    LocationRow(80, "Port", ("Sailing",), 1),
                    LocationRow(100, "Ask the GM", (), None),
                ),
                skill_points=2,
            ),
        )
        with seated_character_rules(two):
            creation = engine.section_character_creation()
            plan_format = engine.section_plan_schema()
        self.assertIn("An Origin of Wanderer or Ask the GM has no check", creation)
        self.assertIn("whose Origin is Wanderer or Ask the GM can read", plan_format)
        self.assertIn('"location": "Port", "wealth": "Poor"', plan_format)

    def test_a_canon_that_leaves_no_origin_to_the_game_master(self) -> None:
        """No sentence about such an origin, and no rule_literacy line: a ruling
        could never be recorded."""
        none_left = replace(
            INVENTED_CHARACTER_RULES,
            location=LocationTable(
                rows=(LocationRow(100, "Port", ("Sailing",), 1),), skill_points=2
            ),
        )
        with seated_character_rules(none_left):
            creation = engine.section_character_creation()
            plan_format = engine.section_plan_schema()
        self.assertIn(
            "is fixed once it is rolled or ruled. That check decides", creation
        )
        self.assertNotIn("has no check", creation)
        self.assertNotIn('"action": "rule_literacy"', plan_format)

    def test_with_no_origin_a_message_may_state_the_example_is_the_default(
        self,
    ) -> None:
        all_left = replace(
            INVENTED_CHARACTER_RULES,
            location=LocationTable(
                rows=(
                    LocationRow(50, "Ask the GM", (), None),
                    LocationRow(100, "Port", (), None),
                ),
                skill_points=2,
            ),
        )
        with seated_character_rules(all_left):
            plan_format = engine.section_plan_schema()
        self.assertIn('"location": "Port", "wealth": "Poor"', plan_format)

    def test_the_plan_format_names_the_dice_and_a_loaded_track(self) -> None:
        schema = engine.section_plan_schema()
        for sentence in (
            "rolls 4d4 for each of the six attributes",
            "rolls the 1d8+1 Fatigue roll again",
            '"constitution"} rolls 2d8 against an attribute with no skill',
            "rolls the 2d10 literacy check",
            '"track": "sailor", "years": 5} plays',
            '"subject": "survival", "track": "sailor"} reads',
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, schema)
        self.assertNotIn("campaigner", schema)

    def test_the_plan_calls_rules_line_names_the_dice(self) -> None:
        line = planning_rules()
        self.assertTrue(line.startswith("Rules: attributes are 4d4 each; "))
        self.assertIn("all six attributes and the 1d8+1 Fatigue roll,", line)
        self.assertIn(f"played 1 to {MAX_EXPERIENCE_YEARS_PER_RUN} at a time", line)
        self.assertIn(
            f"\n{line}\n",
            plan_message(
                "STATE", "LATEST", TurnPolicy.for_turn(MODE_PLAY, is_game_master=False)
            )["content"],
        )

    def test_the_game_masters_authority_names_the_point_buy(self) -> None:
        authority = engine.section_dm_authority()
        for sentence in (
            "including above 15 and above anything 4d4 or the 50-point buy could "
            "produce",
            '"that is 13 over the 50-point budget"',
            "whether 4d4 or the point buy could have reached it",
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, authority)
        self.assertNotIn("65", authority)

    def test_the_magic_section_states_the_casting_table(self) -> None:
        with seated_rules(UNLIKE_EITHER_CANONS_MAGIC_RULES):
            body = magic_body(SPECIAL_CASTING_RESULTS)
        self.assertEqual(
            body,
            "5: Flare (−2 to the spell's rolled damage or healing, 3 mana handed "
            "back); 6 or 7: Glint (+3 to the spell's rolled damage or healing); 8: "
            "Spark "
            "(2 mana handed back); 9: Steady (no bonus). A natural 10 or more fails "
            "whatever the attribute: 10: fumble (spell fails, mana kept); 11: bad "
            "fumble (spell fails, mana lost); 12-14: fumble (spell fails, mana "
            "kept); 15: catastrophic (spell fails, mana lost) — triggers Runaway; "
            "16-18: fumble (spell fails, mana kept).",
        )

    def test_the_magic_section_states_the_borrowing(self) -> None:
        with seated_rules(UNLIKE_EITHER_CANONS_MAGIC_RULES):
            body = magic_body(BORROWING)
        self.assertEqual(
            body,
            "Spend all remaining mana, borrow the rest as Debt, up to 5 owed in all. "
            "Debt Roll after the spell: 2d8 ≤ (WIS + INT − 3 × Debt). Fail by 1-2: "
            "Drain (lose 3 × the Debt in Fatigue). Fail by 3: Mote. Fail by 4+: "
            "Arcane surge, a Runaway (lose the Debt in Body). A natural 2 or 16 "
            "always fails: Arcane surge, a Runaway. The Debt is all the caster "
            "owes at the roll. A failed Debt Roll cannot undo the spell, which has "
            "resolved. Mana handed back refills the pool; the Debt stays owed.",
        )

    def test_a_runaway_named_runaway_is_named_once(self) -> None:
        rules = UNLIKE_EITHER_CANONS_MAGIC_RULES
        assert rules.borrowing is not None
        named_runaway = replace(
            rules,
            borrowing=replace(
                rules.borrowing,
                failure_bands=(
                    DebtBand(
                        key="runaway",
                        label="runaway",
                        is_runaway=True,
                        lowest_margin=1,
                        highest_margin=None,
                        cost_pool=None,
                        cost_per_debt=0,
                    ),
                ),
                automatic_failure_totals=frozenset(),
                max_debt=None,
                penalty_per_debt=1,
            ),
        )
        with seated_rules(named_runaway):
            body = magic_body(BORROWING)
        self.assertEqual(
            body,
            "Spend all remaining mana, borrow the rest as Debt. Debt Roll after the "
            "spell: 2d8 ≤ (WIS + INT − Debt). Fail by 1+: runaway. The Debt is all "
            "the caster owes at the roll. A failed Debt Roll cannot undo the spell, "
            "which has resolved. Mana handed back refills the pool; the Debt stays "
            "owed.",
        )

    def test_a_debt_roll_with_no_penalty_names_the_attributes_alone(self) -> None:
        rules = UNLIKE_EITHER_CANONS_MAGIC_RULES
        assert rules.borrowing is not None
        no_penalty = replace(
            rules, borrowing=replace(rules.borrowing, penalty_per_debt=0)
        )
        with seated_rules(no_penalty):
            body = magic_body(BORROWING)
        self.assertIn(" Debt Roll after the spell: 2d8 ≤ (WIS + INT). ", body)

    def test_no_tiers_no_failing_totals_no_borrowing_runaway_or_counter(self) -> None:
        with seated_rules(INVENTED_RULES):
            bodies = [
                magic_body(heading) for heading in engine.GENERATED_MAGIC_HEADINGS
            ]
        self.assertEqual(
            bodies,
            [
                "The attribute alone judges a casting roll: no natural total fails on "
                "its own, a failed cast keeps its mana, and no cast starts a Runaway.",
                "Invest extra mana for greater effect. The push's bonus: +1 to the "
                "spell's rolled damage for each mana pushed. Only a spell that "
                "rolls damage can be pushed. No more than 2 mana may be "
                "pushed. Control Roll: 3d6 ≤ INT − (mana "
                "pushed). Fail by 1-2: Waver (spell takes effect without the push's "
                "bonus). Fail by 3+: Bolt, a Runaway (spell fails).",
                "Hard cap on mana per casting, the spell's cost and any pushed mana "
                "together. Studied Magic: equals 2 × skill level in that specific "
                "spell.",
                "A caster without the mana for a spell cannot cast it; there is no "
                "Borrowing.",
                "A Runaway is narrated when it starts; the rules give it no later "
                "turns, no drain and no anchor roll.",
                "No mage may commit mana to counter another's casting; there is no "
                "Counterspell.",
                "There is no True Magic: no caster crafts a working or makes a True "
                "cast.",
            ],
        )

    def test_the_magic_section_states_the_push(self) -> None:
        with seated_rules(UNLIKE_EITHER_CANONS_MAGIC_RULES):
            body = magic_body(PUSH)
        self.assertEqual(
            body,
            "Invest extra mana for greater effect. The push's bonus, for each mana "
            "pushed: +2 to its rolled damage, +3 to its rolled healing. Fire "
            "Missile: +4 for each mana pushed, whatever its kind's bonus. Only a "
            "spell that rolls damage or healing can be pushed. Control Roll: 2d8 ≤ "
            "WIS − 2 × (spell cost + mana pushed). Fail by 1: Flicker (spell takes effect with "
            "the push's bonus). Fail by 2-4: Stagger (spell takes effect without the "
            "push's bonus). Fail by 5-8: Fizzle (spell fails). Fail by 9+: Wild "
            "surge, a Runaway (spell fails). Natural 2 or 16: always Wild surge, a "
            "Runaway.",
        )

    def test_no_runaway_rules_no_anchor_roll_in_the_core(self) -> None:
        with seated_rules(replace(UNLIKE_EITHER_CANONS_MAGIC_RULES, runaway=None)):
            core = engine.section_core()
        self.assertNotIn("Anchor", core)
        self.assertIn("survival saves.\nSecondary: ", core)

    def test_a_named_spell_whose_kind_takes_no_bonus_may_be_pushed(self) -> None:
        rules = UNLIKE_EITHER_CANONS_MAGIC_RULES
        assert rules.push is not None
        for by_kind, closing in (
            (
                {SpellEffectKind.DAMAGE: 1},
                "Only a spell that rolls damage, or one named above, can be pushed.",
            ),
            ({}, "Only a spell named above can be pushed."),
        ):
            healing_named = replace(
                rules,
                push=replace(
                    rules.push,
                    effect_bonus_per_mana_by_kind=by_kind,
                    spell_effect_bonus_per_mana={"heal": 2},
                ),
            )
            with self.subTest(by_kind=by_kind), seated_rules(healing_named):
                body = magic_body(PUSH)
                self.assertIn(
                    f"Heal: +2 for each mana pushed, whatever its kind's bonus. "
                    f"{closing} Control Roll: ",
                    body,
                )

    def test_a_push_with_no_cap_states_none(self) -> None:
        with seated_rules(UNLIKE_EITHER_CANONS_MAGIC_RULES):
            body = magic_body(PUSH)
        self.assertNotIn("No more than", body)
        self.assertIn(" can be pushed. Control Roll: ", body)

    def test_a_push_with_no_runaway_band_starts_no_runaway_in_escalation(
        self,
    ) -> None:
        tame = replace(
            UNLIKE_EITHER_CANONS_MAGIC_RULES,
            push=PushRules(
                control_dice="3d6",
                control_attribute="INT",
                penalty_per_mana=1,
                base_cost_counts_as_invested=False,
                failure_bands=(
                    ControlBand(
                        key="wobble",
                        label="Wobble",
                        is_runaway=False,
                        lowest_margin=1,
                        highest_margin=None,
                        spell_takes_effect=True,
                        push_bonus_applies=False,
                    ),
                ),
                automatic_runaway_totals=frozenset(),
                effect_bonus_per_mana_by_kind={SpellEffectKind.DAMAGE: 1},
            ),
        )
        with seated_rules(tame):
            push = magic_body(PUSH)
            counterspell = magic_body(COUNTERSPELL)
        self.assertTrue(
            push.endswith(
                "Fail by 1+: Wobble (spell takes effect without the push's bonus)."
            )
        )
        self.assertNotIn("Control Roll", counterspell)
        self.assertTrue(counterspell.endswith("or let it through."))

    def test_the_magic_section_states_the_true_magic(self) -> None:
        """#208: the invented block, every number unlike the default canon's."""
        with seated_rules(TRUE_MAGIC_RULES):
            body = magic_body(TRUE_MAGIC)
        self.assertEqual(
            body,
            "A caster with a level in the Lorecraft skill may craft a working of "
            "the Lorecraft school over several turns, and may True cast a spell "
            "they know. A working's tier is at most 3 × the Lorecraft level, unless "
            "the GM lifts the caster's Channel, which lifts the cap too; its craft "
            "takes 2 turns per tier, and the caster does nothing else meanwhile. "
            "Its mana is its tier plus any mana pushed, gathered in even shares "
            "over the craft turns, and Fathomed Magic's Channel caps the whole of "
            "it. Workings: Rending, 1d4 damage to Fatigue per tier, needing the DEX "
            "roll to hit, stopped by armour; Salving, 1d6+1 healing to Body per "
            "tier, for the caster or a teammate; Wonder, narrated: the GM says what "
            "it does; only at a tier the GM has granted the figure. Damage that "
            "lands on a crafting caster forces an interruption roll: 2d8 ≤ WIS − 5 "
            "× mana gathered. A failed roll loses the working: fail by 1-8, Lapse; "
            "fail by 9+, Rupture, a Runaway. Natural 16: always Rupture, a "
            "Runaway. A working that completes rolls 3d6 ≤ WIS + 4 × Lorecraft "
            "level, with the casting roll's special results. A True cast is an "
            "instant cast of a spell the caster knows, in any element of its rung, "
            "with Channel from the Lorecraft skill (Fathomed Magic); mana pushed "
            "past the spell's cost casts it deeper. A working that goes off drains "
            "6 Body for each point of its mana; a True cast drains 6 Body for each "
            "point pushed past the spell's cost. A casting that ends without going "
            "off drains, for each point the working had gathered or the True cast "
            "had pushed, by how it ended: interrupted 7 Body; any other ending "
            "drains nothing.",
        )

    def test_a_working_that_rolls_a_narrated_total_one_per_level_and_no_lost_drain(
        self,
    ) -> None:
        """#208: the other end of each True Magic choice: a narrated effect
        with dice, one tier and one craft turn a level, no roll bonus, an
        interruption with no penalty, no automatic total and no Runaway band,
        and nothing drained by a casting that does not go off."""
        assert INVENTED_TRUE_MAGIC.interruption.failure_bands
        lapse = INVENTED_TRUE_MAGIC.interruption.failure_bands[0]
        true_magic = replace(
            INVENTED_TRUE_MAGIC,
            effects=(
                replace(
                    INVENTED_TRUE_MAGIC.effects[0], targeted=False, ignores_armour=True
                ),
                replace(
                    INVENTED_TRUE_MAGIC.effects[2],
                    dice_per_tier="3d4",
                    needs_grant=False,
                ),
            ),
            tiers_per_level=1,
            turns_per_tier=1,
            roll_bonus_per_level=0,
            interruption=replace(
                INVENTED_TRUE_MAGIC.interruption,
                penalty_per_mana=0,
                failure_bands=(replace(lapse, highest_margin=None),),
                automatic_runaway_totals=frozenset(),
            ),
            lost_drain_per_mana={},
        )
        with seated_rules(replace(TRUE_MAGIC_RULES, true_magic=true_magic)):
            body = magic_body(TRUE_MAGIC)
        for sentence in (
            "A working's tier is at most the Lorecraft level, unless",
            "its craft takes 1 turn per tier, and",
            "Workings: Rending, 1d4 damage to Fatigue per tier, with no DEX roll to "
            "hit, ignoring armour; Wonder, narrated: the board rolls 3d4 per tier "
            "and applies nothing, and the GM says what the total does. ",
            "forces an interruption roll: 2d8 ≤ WIS. A failed roll loses the "
            "working: fail by 1+, Lapse. A working that completes rolls 3d6 ≤ WIS, "
            "with",
            "A casting that ends without going off drains nothing.",
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, body)
        self.assertNotIn("Natural", body)
        self.assertNotIn("granted", body)

    def test_a_runaway_band_with_no_automatic_total_states_no_natural(
        self,
    ) -> None:
        true_magic = replace(
            INVENTED_TRUE_MAGIC,
            interruption=replace(
                INVENTED_TRUE_MAGIC.interruption,
                automatic_runaway_totals=frozenset(),
            ),
        )
        with seated_rules(replace(TRUE_MAGIC_RULES, true_magic=true_magic)):
            body = magic_body(TRUE_MAGIC)
        self.assertIn("fail by 9+, Rupture, a Runaway. A working that completes", body)
        self.assertNotIn("Natural", body)

    def test_a_true_skill_only_a_game_master_starts_is_said_so(self) -> None:
        """#208: the sentence reads the skill rules, not the magic rules."""
        with (
            seated_rules(TRUE_MAGIC_RULES),
            patch.object(
                SkillRules, "only_a_game_master_starts", return_value=True
            ) as only_a_game_master,
        ):
            body = magic_body(TRUE_MAGIC)
        only_a_game_master.assert_called_with(TRUE_SKILL)
        self.assertIn(" Only a GM starts the Lorecraft skill. ", body)

    def test_no_familiarity_no_familiarity_sentence(self) -> None:
        with seated_rules(
            replace(TRUE_MAGIC_RULES, counterspell=COUNTER_RULES.counterspell)
        ):
            body = magic_body(COUNTERSPELL)
        self.assertNotIn("amiliarity", body)
        self.assertTrue(body.endswith("can trigger Runaway."))

    def test_familiarity_with_no_true_magic_names_no_true_skill(self) -> None:
        assert COUNTER_RULES.counterspell is not None
        rules = replace(
            COUNTER_RULES,
            counterspell=replace(COUNTER_RULES.counterspell, familiarity_per_level=3),
        )
        with seated_rules(rules):
            body = magic_body(COUNTERSPELL)
        self.assertTrue(
            body.endswith(
                "can trigger Runaway. Familiarity: each side adds +3 per level of "
                "familiarity with the spell cast. The caster's is its level in that "
                "spell. The defender's is the highest, not the sum, of its level in "
                "that spell and its highest Counter spell's level against a spell "
                "of that level or less."
            )
        )

    def test_familiarity_with_true_magic_names_the_true_skill(self) -> None:
        assert COUNTER_RULES.counterspell is not None
        rules = replace(
            TRUE_MAGIC_RULES,
            counterspell=replace(COUNTER_RULES.counterspell, familiarity_per_level=3),
        )
        with seated_rules(rules):
            body = magic_body(COUNTERSPELL)
        self.assertTrue(
            body.endswith(
                "can trigger Runaway. Familiarity: each side adds +3 per level of "
                "familiarity with the spell cast. The caster's is its level in that "
                "spell, or its Lorecraft level for a working or for a True cast of a "
                "spell it holds no level in. The defender's is the highest, not the "
                "sum, of its level in that spell, its Lorecraft level against any "
                "spell and its highest Counter spell's level against a spell of "
                "that level or less (a working's level is its tier)."
            )
        )

    def test_a_kind_of_magic_named_in_two_words_from_an_ordinary_skill(
        self,
    ) -> None:
        """A key's underscore is a space, and a source skill that costs the
        ordinary price to advance carries no cost note."""
        rules = replace(
            UNLIKE_EITHER_CANONS_MAGIC_RULES,
            borrowing=None,
            channel=ChannelRules(
                derivations={
                    "high_elven": ChannelDerivation(
                        source_skill="lore", multiplier=1, offset=0
                    )
                },
                default_kind="high_elven",
            ),
        )
        with seated_rules(rules):
            body = magic_body(CHANNEL)
        self.assertEqual(
            body,
            "Hard cap on mana per casting, the spell's cost and any pushed mana "
            "together. High Elven Magic: equals Lore skill level.",
        )

    def test_the_magic_section_states_the_channel(self) -> None:
        with seated_rules(UNLIKE_EITHER_CANONS_MAGIC_RULES):
            body = magic_body(CHANNEL)
        self.assertEqual(
            body,
            "Hard cap on mana per casting, the spell's cost and any pushed mana "
            "together. Studied Magic: equals 2 × skill level in that specific spell "
            "+ 1. Sorcerous Magic: equals Sorcery skill level − 1, never below 0 "
            "(costs 3× the skill points to advance). Channel cannot be exceeded even "
            "by Borrowing.",
        )

    def test_kinds_capping_different_mana_each_say_what_they_cap(self) -> None:
        """tarmar-studio #196: a kind whose Channel leaves the spell's cost out
        beside one that counts it, so each says what its Channel caps."""
        channel = UNLIKE_EITHER_CANONS_MAGIC_RULES.channel
        assert channel is not None
        studied = channel.derivations["studied"]
        rules = replace(
            UNLIKE_EITHER_CANONS_MAGIC_RULES,
            channel=replace(
                channel,
                derivations={
                    **channel.derivations,
                    "studied": replace(studied, counts_cost=False),
                },
            ),
        )
        with seated_rules(rules):
            body = magic_body(CHANNEL)
        self.assertEqual(
            body,
            "Hard cap on mana per casting. Studied Magic: equals 2 × skill level in "
            "that specific spell + 1; it caps only the mana pushed or borrowed past "
            "the spell's cost, which always fits. Sorcerous Magic: equals Sorcery "
            "skill level − 1, never below 0 (costs 3× the skill points to advance); "
            "it caps the spell's cost and any pushed mana together. Channel cannot "
            "be exceeded even by Borrowing.",
        )

    def test_every_kind_leaving_the_cost_out_says_so_once(self) -> None:
        rules = replace(
            UNLIKE_EITHER_CANONS_MAGIC_RULES,
            borrowing=None,
            channel=ChannelRules(
                derivations={
                    "hedge": ChannelDerivation(
                        source_skill=None, multiplier=3, offset=0, counts_cost=False
                    )
                },
                default_kind="hedge",
            ),
        )
        with seated_rules(rules):
            body = magic_body(CHANNEL)
        self.assertEqual(
            body,
            "Hard cap on mana per casting, only the mana pushed or borrowed past the "
            "spell's cost, which always fits. Hedge Magic: equals 3 × skill level in "
            "that specific spell.",
        )

    def test_a_channel_that_reads_no_level_states_its_number(self) -> None:
        rules = replace(
            UNLIKE_EITHER_CANONS_MAGIC_RULES,
            borrowing=None,
            channel=ChannelRules(
                derivations={
                    "fixed": ChannelDerivation(
                        source_skill=None, multiplier=0, offset=6
                    )
                },
                default_kind="fixed",
            ),
        )
        with seated_rules(rules):
            body = magic_body(CHANNEL)
        self.assertEqual(
            body,
            "Hard cap on mana per casting, the spell's cost and any pushed mana "
            "together. Fixed Magic: is 6.",
        )

    def test_a_canon_with_no_channel_says_so(self) -> None:
        """Neither shipped canon is without Channel since the default canon
        gained one (#208), so a canon that sets none is seated here."""
        rules = replace(UNLIKE_EITHER_CANONS_MAGIC_RULES, borrowing=None, channel=None)
        with seated_rules(rules):
            body = magic_body(CHANNEL)
        self.assertEqual(
            body,
            "There is no Channel: only the caster's mana, and the push and debt caps "
            "where the rules set them, bound a casting.",
        )

    def test_the_magic_section_states_the_runaway(self) -> None:
        with seated_rules(UNLIKE_EITHER_CANONS_MAGIC_RULES):
            body = magic_body(RUNAWAY)
        self.assertEqual(
            body,
            "The spell feeds on the caster: each turn it drains mana equal to 3 × "
            "the original casting cost + 2 and its effect grows unpredictably (GM "
            "decides; once anchored, the anchorer's next cast of that spell adds +4 "
            "to its rolled effect for each turn it ran). At 0 mana the "
            "caster falls unconscious and it drains Fatigue instead; death when "
            "Fatigue reaches negative 2 × full starting value. Anchor: the conscious "
            "caster rolls 2d8 ≤ INT each turn to regain control. A third-party mage "
            "may intervene by investing mana equal to 3 × the original casting cost "
            "and rolling 2d10 ≤ WIS — failure costs the helper only that mana. "
            "Survivors often bear marks: white streaks in the hair, strange scars, a "
            "haunted look.",
        )

    def test_the_magic_section_states_the_counterspell(self) -> None:
        with seated_rules(UNLIKE_EITHER_CANONS_MAGIC_RULES):
            body = magic_body(COUNTERSPELL)
        self.assertEqual(
            body,
            "The defender commits exactly 2 mana and declares a counter (on their "
            "action); opposed 2d8 + WIS rolls, each side +1 per 4 mana invested (the "
            "caster's whole casting, the defender's commitment); ties go to the "
            "defender. Defender wins: spell countered. Caster wins: spell goes off. "
            "Only the caster can escalate on later turns by paying again; the "
            "defender gets one shot per casting and may oppose again (paying again) "
            "or let it through. A failed Control Roll during escalation can trigger "
            "Runaway.",
        )

    def test_the_other_end_of_each_push_runaway_and_counter_choice(self) -> None:
        with seated_rules(OTHER_END_MAGIC_RULES):
            bodies = {heading: magic_body(heading) for heading in (PUSH, RUNAWAY)}
            counterspell = magic_body(COUNTERSPELL)
        self.assertEqual(
            bodies,
            {
                # Nothing takes a push bonus, so no Control Roll follows one.
                PUSH: engine.NOTHING_PUSHABLE_SENTENCE,
                RUNAWAY: "The spell feeds on the caster: each turn it drains mana "
                "equal to the original casting cost and its effect grows "
                "unpredictably (GM decides). At 0 mana the caster falls unconscious "
                "and it drains Body instead; death when Body reaches negative full "
                "starting value. Anchor: the conscious caster rolls 2d8 ≤ INT each "
                "turn to regain control. A third-party mage may intervene by "
                "investing mana equal to the original casting cost and rolling 2d10 "
                "≤ WIS — failure catches both in the Runaway. Survivors often bear "
                "marks: white streaks in the hair, strange scars, a haunted look.",
            },
        )
        self.assertTrue(
            counterspell.startswith(
                "The defender commits at least 2 mana and declares a counter (on "
                "their action); opposed 2d8 + WIS rolls, each side +1 per 4 mana "
                "invested (the caster's whole casting, the defender's commitment); "
                "ties go to the caster. "
            )
        )

    def test_a_drain_with_no_death_line_or_cost_and_an_unbounded_counter(
        self,
    ) -> None:
        rules = UNLIKE_EITHER_CANONS_MAGIC_RULES
        assert rules.runaway is not None and rules.counterspell is not None
        flat = replace(
            rules,
            runaway=replace(
                rules.runaway,
                drain_multiplier_of_cost=0,
                drain_flat=3,
                death_multiplier_of_max=None,
                helper_cost_multiplier_of_cost=0,
            ),
            counterspell=replace(
                rules.counterspell, defender_min_mana=0, defender_max_mana=None
            ),
        )
        with seated_rules(flat):
            runaway = magic_body(RUNAWAY)
            counterspell = magic_body(COUNTERSPELL)
        for sentence in (
            "each turn it drains 3 mana and its effect",
            "drains Fatigue instead; it sets no death line of its own. ",
            "may intervene by investing no mana and rolling 2d10",
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, runaway)
        self.assertTrue(
            counterspell.startswith("The defender commits mana and declares a counter")
        )

    def test_no_push_no_control_roll_and_no_escalation_runaway(self) -> None:
        with seated_rules(replace(UNLIKE_EITHER_CANONS_MAGIC_RULES, push=None)):
            push = magic_body(PUSH)
            counterspell = magic_body(COUNTERSPELL)
        self.assertEqual(
            push, "A spell is cast at its cost; there is no Push and no Control Roll."
        )
        self.assertNotIn("Control Roll", counterspell)
        self.assertTrue(counterspell.endswith("or let it through."))


#: One row of the school table as a magic section's Schools line writes it:
#: "Less Common (71-100%): Weather, Control."
SCHOOL_ROW_SENTENCE = re.compile(
    r"(?P<label>\w[^().:]*) \((?P<lowest>\d+)-(?P<up_to>\d+)%\): (?P<schools>[^.]+)\."
)


class SchoolsLineFollowsTheTableTest(SimpleTestCase):
    """The magic section's Schools line is hand-written in the canon's
    ``gm-prompt/magic.md``, and states the table the canon's
    ``magic-rules.json`` rolls a school on (tarmar-studio #208, when Counter
    and Arcane/True Magic left the table and nothing held the line to it).

    The line is each row of ``schools`` as a sentence, in order, and nothing
    else: the row's label, its reach on the d100 and its schools, so a school
    the table does not name is on the line nowhere.
    """

    def assert_the_line_states_the_table(
        self, section_file: str, table: SchoolTable
    ) -> None:
        """Hold a magic section's Schools line to a school table.

        Args:
            section_file: A canon's ``gm-prompt/magic.md``.
            table: That canon's school table.
        """
        subsection = section_file.split(f"{SCHOOLS_OF_MAGIC_HEADING}\n", 1)[1]
        line = subsection.split("\n", 1)[0]
        stated = list(SCHOOL_ROW_SENTENCE.finditer(line))
        # The rows are the whole line: no school is named outside one.
        self.assertEqual(" ".join(match.group() for match in stated), line)
        self.assertEqual(
            [
                (
                    int(match["up_to"]),
                    match["label"],
                    tuple(
                        # A school's flavours, "Elemental (water/fire/...)",
                        # are the line's own and not the table's.
                        re.sub(r"\s*\(.*\)$", "", school)
                        for school in match["schools"].split(", ")
                    ),
                )
                for match in stated
            ],
            [(row.up_to, row.label, row.schools) for row in table.rows],
        )
        # Each row after the first starts one past the reach of the row
        # before it.
        self.assertEqual(
            [int(match["lowest"]) for match in stated[1:]],
            [row.up_to + 1 for row in table.rows[:-1]],
        )

    def test_the_loaded_canons_line_states_its_school_table(self) -> None:
        table = magic_schools()
        if table is None:
            self.skipTest("the loaded canon rolls no school")
        self.assert_the_line_states_the_table(engine.load_magic_section(), table)

    def test_the_default_canons_line_states_its_school_table(self) -> None:
        # Whichever canon is loaded, as the default canon's pages are held.
        table = load_magic_schools(DEFAULT_CANON_DIR / CANON_MAGIC_RULES_FILE_NAME)
        assert table is not None, "the default canon rolls a caster's school"
        self.assert_the_line_states_the_table(
            engine.load_magic_section(DEFAULT_MAGIC_PROMPT_FILE), table
        )


#: The engine's constants the prompt states (#167), each unlike the engine's
#: own value, by its name in :mod:`gm.engine`.
INVENTED_ENGINE_NUMBERS: dict[str, int | str] = {
    "SIDE_HEX_BONUS": 3,
    "REAR_HEX_BONUS": 5,
    "HTH_TO_HIT_BONUS": 7,
    "RANGE_ZERO_TO_HIT": -6,
    "DEFEND_DODGE_TN_BONUS": 9,
    "DODGE_DEX_CHECK_PENALTY": 11,
    "WEAPON_PARRY_TN_PER_LEVEL": 2,
    "WEAPON_PARRY_TN_MOST": 12,
    "AIM_DICE": "5d4",
    "MINOR_INJURY_ROLL_PENALTY": -3,
    "SEVERE_INJURY_ROLL_PENALTY": -8,
    "SPRINT_FATIGUE_COST": 8,
    "RUN_FATIGUE_COST": 2,
    "WALK_SLOW_MAX": 1,
    "SEVERE_INJURY_BAND_TOP": 6,
}


class EngineNumbersTest(SimpleTestCase):
    """#167: the numbers the engine holds are the engine's, not typed copies.

    Each constant is swapped for an invented value; a sentence that typed the
    engine's number would still state the old one.
    """

    def setUp(self) -> None:
        self.addCleanup(forget_values_derived_from_rules)
        self.enterContext(seated_character_rules())
        self.enterContext(seated_skill_rules())
        self.enterContext(seated_equipment_catalog())
        self.enterContext(seated_equipment_rules())
        self.enterContext(seated_rules(DEFAULT_MAGIC_RULES))
        for name, value in INVENTED_ENGINE_NUMBERS.items():
            self.enterContext(patch.object(engine, name, value))
        self.enterContext(
            patch.object(
                engine,
                "thrown_range_penalty",
                lambda distance_hexes: -3 * distance_hexes,
            )
        )
        self.enterContext(
            patch.object(engine, "PHASES", ((1, "Initiative"), (2, "Actions")))
        )
        # Four hexes a megahex, and the penalty falls by 1 every 3 megahexes.
        self.enterContext(patch.object(engine, "HEXES_PER_MEGAHEX_STEP", 4))
        self.enterContext(
            patch.object(
                engine,
                "missile_range_penalty",
                lambda distance_hexes: -(distance_hexes // 4 // 3),
            )
        )
        forget_values_derived_from_rules()

    def test_the_combat_section_states_the_engines_numbers(self) -> None:
        combat = engine.section_combat()
        for sentence in (
            "### Turn Sequence (2 phases)\n1. Initiative: 1d6 + adjDEX's "
            "value on the attribute ladder, rerolled every turn, acting in "
            "descending total (ties: higher adjDEX)\n2. Actions: adjusted DEX order (high to low)\n\n"
            "### Attack Rolls",
            "Side hex +3; rear hex +5; pole weapon",
            "Thrown weapons −3 per hex of range.",
            "Missiles: 0-2 megahexes +0, 3-5 −1, 6-8 −2, 9-11 −3, then −1 per "
            "further 3 megahexes.\n",
            "Sprint 18+mod hexes (8 Fatigue/turn, no action); Run 12+mod (2 "
            "Fatigue/turn, no action);",
            "Slow walk up to 1 hex (may cast,",
            "adds +9 to your own TN for the rest of the turn.",
            "A Dodge also takes 11 off the DEX a spell is aimed at you with; a "
            "Defend with a melee weapon in hand adds a further +2 a level of Weapon "
            "Parry, up to +12 more.",
            "Short, or bare hands: +7 to hit. Medium: −6 to hit, and the figure keeps it. Long: it can't strike",
            "Aimed, 5d4 ≤ the caster's DEX, at an enemy or any hex",
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, combat)

    def test_the_spells_numbers_are_the_engines(self) -> None:
        """#368: how a burst spreads, and what Heal and Shield give."""
        ball = replace(
            SPELLS["fire_ball"],
            damage="7d4",
            burst=BurstRules(
                edge_divisor=3,
                edge_radius=2,
                scatter_dice="1d6",
                miss_bands=(MissBand(1, 2), MissBand(5, 4)),
            ),
        )
        invented = {
            "ball": ball,
            "wound": replace(SPELLS["wound"], damage="5d8"),
            "heal": replace(SPELLS["heal"], damage="4d4", body_when_strong=6),
            "shield": replace(SPELLS["shield"], tn_bonus=8, aim_penalty=9),
        }
        with patch.object(engine, "SPELLS", invented):
            forget_values_derived_from_rules()
            combat = engine.section_core() + engine.section_combat()
        for sentence in (
            "The spells Ball 7d4: to Fatigue. Armour and shields are no help against "
            "Ball or Wound. ",
            "The spells Wound 5d8 to Body: no aim roll.",
            "A Ball bursts where it lands, hit or miss.",
            "and everyone in the hexes around it, out to 2 hexes, takes 1/3, "
            "rounded down. If the aim roll misses, it lands off its mark:\n"
            "- Missed by 1 to 4: 2 hexes away\n"
            "- Missed by 5 or more: 4 hexes away\n"
            "Then roll 1d6 for the direction: 1 east,",
            "the 1d6 for which way a missed Ball goes",
            "Heal: 4d4 Fatigue, and 6 Body too on a casting roll that is strong or better.",
            "Shield: +8 TN, and 9 off the DEX a spell is aimed at its wearer with.",
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, combat)

    def test_the_prompt_says_which_spells_armour_stops(self) -> None:
        """#403: each damaging spell by the engine's own flag, so that a spell
        whose flag changes is never told the old way."""
        damaging = {
            key: spell
            for key, spell in SPELLS.items()
            if spell.damage and not spell.heals
        }
        turned_round = {
            key: replace(spell, ignores_armour=not spell.ignores_armour)
            for key, spell in damaging.items()
        }
        for spells in (damaging, turned_round):
            with (
                self.subTest(ball=spells["fire_ball"].ignores_armour),
                patch.object(engine, "SPELLS", {**SPELLS, **spells}),
            ):
                forget_values_derived_from_rules()
                told = re.search(
                    r"Each target's stops come off ([^;.]+); "
                    r"armour and shields are no help against ([^;.]+)\.",
                    engine.section_combat(),
                )
                assert told is not None
                for ignores, kinds in zip((False, True), told.groups(), strict=True):
                    self.assertEqual(
                        sorted(re.split(r", | and | or ", kinds)),
                        sorted(
                            {
                                spell.name.split()[-1]
                                for spell in spells.values()
                                if spell.ignores_armour is ignores
                            }
                        ),
                    )

    def test_one_sentence_tells_every_elements_burst(self) -> None:
        """Every spell that bursts is a Ball, and all of them burst alike."""
        bursting = [spell for spell in SPELLS.values() if spell.burst is not None]
        self.assertEqual({spell.name.split()[-1] for spell in bursting}, {"Ball"})
        self.assertEqual(len({spell.burst for spell in bursting}), 1)
        self.assertEqual(engine.section_combat().count("bursts where it lands"), 1)

    def test_the_core_section_states_the_injury_bands_edge(self) -> None:
        self.assertIn(
            "- Down to 1/2 (but above 6): −3 to most rolls\n"
            "- Between 1 and 6: −8 to most rolls\n"
            "- Being hurt counts against initiative,",
            engine.section_core(),
        )

    def test_missile_bands_with_no_single_slope_stop_the_build(self) -> None:
        def steepening(distance_hexes: int) -> int:
            megahexes = distance_hexes // 4
            return -(megahexes // 2) if megahexes < 10 else -megahexes

        for penalty in (steepening, lambda _distance_hexes: 0):
            with self.subTest(penalty=penalty):
                with patch.object(engine, "missile_range_penalty", penalty):
                    forget_values_derived_from_rules()
                    with self.assertRaises(ValueError):
                        engine.section_combat()

    def test_a_phase_with_no_duty_stops_the_build(self) -> None:
        with patch.object(engine, "PHASES", ((1, "Parley"),)):
            forget_values_derived_from_rules()
            with self.assertRaises(KeyError):
                engine.section_combat()


class PhaseDutiesTest(SimpleTestCase):
    """#167: the turn sequence's duties are the engine's phases, no more."""

    def test_every_engine_phase_and_no_other_has_a_duty(self) -> None:
        """A phase the engine drops must not leave its duty behind here."""
        self.assertEqual(set(engine._PHASE_DUTIES), {name for _number, name in PHASES})


#: The rules' numbers the prompt states (#265), each unlike the rules' own,
#: by its name in :mod:`gm.engine`.
INVENTED_RULES_NUMBERS: dict[str, int | str] = {
    "ATTACK_DIE": "d30",
    "FUMBLE_DIE": "1d8",
    "SKILL_BONUS_PER_LEVEL": 2,
    "SAME_CLASS_LEVEL_DIVISOR": 3,
    "INITIATIVE_DIE_SIDES": 10,
    "TRACK_TABLE_DIE_FACES": 12,
    "D6_DICE": "1d4",
    "APPEARANCE_DICE": "1d8",
    "APPEARANCE_DIE_FACES": 8,
    "DIE_FACES": 30,
}


class RulesNumbersTest(SimpleTestCase):
    """#265: the numbers the rules package holds are its own, not typed copies.

    Each is swapped for an invented value; a sentence that typed the rules'
    number would still state the old one.
    """

    def setUp(self) -> None:
        self.addCleanup(forget_values_derived_from_rules)
        self.enterContext(seated_character_rules())
        self.enterContext(seated_skill_rules())
        self.enterContext(seated_equipment_catalog())
        self.enterContext(seated_equipment_rules())
        self.enterContext(seated_rules(DEFAULT_MAGIC_RULES))
        for name, value in INVENTED_RULES_NUMBERS.items():
            self.enterContext(patch.object(engine, name, value))
        self.enterContext(patch.object(rules_lookup, "ATTACK_DIE", "d30"))
        # Five times the level, unlike any share of it, and three points of
        # penalty a point short.
        self.enterContext(
            patch.object(engine, "same_class_skill_bonus", lambda level: level * 5)
        )
        self.enterContext(
            patch.object(
                engine,
                "strength_fit_penalty",
                lambda strength, required: 3 * (strength - required),
            )
        )
        forget_values_derived_from_rules()

    def test_the_combat_section_states_the_rules_numbers(self) -> None:
        combat = engine.section_combat()
        for sentence in (
            "1. Initiative: 1d10 + adjDEX's value",
            "### Attack Rolls (d30 roll-over)\nRoll d30 + to-hit bonus;",
            "Natural 30 = auto-hit + critical:",
            "Then confirm — a second d30 at the same TN",
            "natural 30 auto-confirms",
            "Natural 1 = auto-miss + fumble — roll 1d8: ",
            "worth +2 per skill level with it",
            "it is worth 1/3 of the level rounded down (level 3 = +15);",
            "but take −3 to hit per point of STR shortfall.",
            "(cumulative; add to the attacker's d30)",
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, combat)

    def test_the_core_section_states_the_rules_numbers(self) -> None:
        core = engine.section_core()
        for sentence in (
            "Only combat attacks use a d30.",
            "the 1d8 on a fumble",
            "Secondary: Appearance (1d8: 1=pretty, 8=ugly), Height (1d4: ",
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, core)

    def test_the_creation_section_states_the_track_table_s_die(self) -> None:
        creation = engine.section_character_creation()
        self.assertIn("track table (roll 1d12 for the position)", creation)
        self.assertIn("and 12-entry skill list.", creation)

    def test_the_rules_lookup_names_the_attack_die(self) -> None:
        self.assertIn("Attack: roll d30, add the to-hit bonus", rules_lookup._combat())

    def test_the_aide_s_example_names_the_attack_die(self) -> None:
        example = "the book confirms crits with a second d30"
        self.assertIn(example, engine.section_dm_aide())
        self.assertIn(
            example,
            engine.system_prompt_for(is_game_master=True, mode=engine.MODE_AIDE),
        )

    def test_the_ladder_climbs_as_attribute_bonus_does(self) -> None:
        with patch.object(engine, "attribute_bonus", lambda score: score // 10 * 3):
            fragment = engine._render_attribute_ladder_fragment()
        self.assertIn("rising 3 every 10 points above that.", fragment)


class TheRulesDiceAreThePackagesTest(SimpleTestCase):
    """#265: the dice the prompt names are the rules package's."""

    def test_the_attack_and_fumble_dice_are_the_package_s(self) -> None:
        self.assertEqual(ATTACK_DIE, f"d{DIE_FACES}")
        self.assertEqual(FUMBLE_DIE, f"1d{FUMBLE_DIE_SIDES}")

    def test_the_stated_penalty_and_example_are_the_package_s(self) -> None:
        combat = engine.section_combat()
        self.assertIn(
            f"take {signed(-SHORTFALL_PENALTY_PER_POINT)} to hit per point", combat
        )
        self.assertIn(f"worth {signed(SKILL_BONUS_PER_LEVEL)} per skill level", combat)
        level = engine._SAME_CLASS_EXAMPLE_LEVEL
        self.assertIn(
            f"(level {level} = {signed(same_class_skill_bonus(level))})", combat
        )

    def test_the_ladder_refuses_a_bonus_that_never_changes(self) -> None:
        with (
            patch.object(engine, "attribute_bonus", lambda score: 1),
            self.assertRaises(ValueError),
        ):
            engine._ladder_rise(20)


class InitiativeDieIsTheEnginesTest(SimpleTestCase):
    """#265: the initiative die the prompt names is the one the engine throws.

    The prompt reads it from the AI policy's constant, and the engine types its
    own roll (tarmar-engine#145), so one initiative phase is run and its roll
    held to that constant.
    """

    def test_the_initiative_roll_throws_the_prompt_s_die(self) -> None:
        state = duel_state()
        events: list[dict] = []
        runner = battle_engine.TurnRunner(state, ScriptedRoller(), events.append)
        runner.phase_initiative()
        rolls = events_of_type(events, "roll")
        self.assertEqual(len(rolls), len(state.combatants))
        for roll in rolls:
            with self.subTest(sequence=roll["sequence"]):
                self.assertEqual(
                    roll["payload"]["specification"], f"1d{INITIATIVE_DIE_SIDES}"
                )
        self.assertIn(
            f"1. Initiative: 1d{INITIATIVE_DIE_SIDES} + adjDEX's value",
            engine.section_combat(),
        )


class AttributeLadderFollowsTheRulesTest(SimpleTestCase):
    """The combat section's attribute ladder is the rules package's (#293)."""

    def test_the_ladder_reads_the_shared_bands(self) -> None:
        self.assertIn(
            "0-1=−4, 2-3=−3, 4-5=−2, 6-7=−1, 8-11=+0, 12-13=+1, 14-15=+2, "
            "16-17=+3, 18-19=+4, 20-21=+5,",
            engine._render_attribute_ladder_fragment(),
        )

    def test_the_ladder_is_built_from_attribute_bonus(self) -> None:
        with patch.object(engine, "attribute_bonus", lambda score: score // 10):
            fragment = engine._render_attribute_ladder_fragment()
        self.assertIn("0-9=+0, 10-19=+1, 20-21=+2,", fragment)
