# Table inventory: what the battle engine rolls, and where the rules say so

For issue #370: a Game Master with the rules pages and dice, and no computer,
should be able to settle any blow, missile, spell or fumble and get the
engine's numbers. This lists every table, roll and number the battle board
decides with, and the page that states it.

Read on 2026-12-15 from `tarmar_engine` 0.9.31 and `tarmar_rules` 0.4.0, the
studio code that seats a figure (`battle/services.py`, `battle/adaptation.py`)
and the public rules pages. [The dice fidelity audit](dice-fidelity-audit.md)
asks which test holds each roll to its page; this asks which rolls have a page
at all. The classic (*Melee*) profile is outside it, as it is outside the
public rules.

**How to read it**

- Pages are under `reference/content/public-rules/`. Engine places are under
  `tarmar_engine/`, unless they name `tarmar_rules` or a studio file.
- **Agree** is *yes*; *yes, #370* where no page had the row until #370 wrote
  it; *no* with the disagreement's number; or *no page*. *Yes* with any other
  issue's number: that issue changed the rule and the page together.
- **Authority** is *page*; *Spencer* for his own ruling; *marked* for a reading
  still marked for Spencer, with its key in the engine's `house_rulings.py`; or
  *unrecorded* for a reading the engine makes that no page states and no
  ruling records.
- *Game Master's* marks a rule kept for the Game Master, and nothing more is
  said of it here.

## Where page and engine disagree

Spencer ruled on D1 to D19 on 2026-12-15 (#368 and #372). Line numbers are
those of main at `3be8b8c5`.

**Settled.** Page and engine say the same. For D1, D3, D5, D10, D13 and
D14 the engine changed, for D18 the studio, and for the others the page.

| # | Subject | The ruling | Page and heading | Authority |
| - | ------- | ---------- | ---------------- | --------- |
| D1 | Ball's area | A Ball does all its damage where it lands and half in the six hexes around, to everyone there; one that misses lands 1 to 3 hexes off and bursts there | `spell-descriptions.md`, The Ball | Spencer, #368, 2026-12-15 |
| D2 | Bolt in a line | Bolt strikes one target (#368) | `spell-descriptions.md`, Elemental | Spencer, #368, 2026-12-15 |
| D3 | Whom Heal heals, and what | Yourself or a friend beside you: 1d6 Fatigue, and 1 Body on a strong casting roll | `spell-descriptions.md`, Spells in a Fight; Heal and Shield on a Friend | Spencer's ruling, #372, 2026-12-15 |
| D4 | Wound against Fatigue | Keep the game: 1d6 straight to Body, which is the harder hit | `spell-descriptions.md`, Control and Spells in a Fight | Spencer's ruling, #372, 2026-12-15 |
| D5 | Shield (Protection) | Yourself or a friend beside you: +1 to the Target Number, and 1 off an aimed spell's chance to hit | `spell-descriptions.md`, Spells in a Fight; Heal and Shield on a Friend; `casting-spells.md`, Aiming a Spell | Spencer's ruling, #372, 2026-12-15 |
| D6 | Dodging an aimed spell | Dodge works against aimed spells: 4 off the caster's aim | `casting-spells.md`, Aiming a Spell; `special-combat-situations.md`, Defending and Dodging; `action-options.md`, row c | Spencer's ruling, #372, 2026-12-15 |
| D7 | Spell Mastery 4 and 5 | No discount at levels 4 and 5 until there are numbers | `spell-mastery.md` | Spencer's ruling, #372, 2026-12-15 |
| D8 | The matrix row of a thrown weapon | A thrown weapon keeps its own class | `attack-rolls.md`, Weapon Classes | Spencer's ruling, #372, 2026-12-15 |
| D9 | A shield's stops: an ambiguity | A shield adds to the Target Number and stops damage | `attack-rolls.md`, Damage and Armour; `dex-adjustments.md`, Armour and Shields | Spencer's ruling, #372, 2026-12-15 |
| D10 | A held figure's shield | No benefit at all: nothing on the Target Number and no stops | `hand-to-hand-and-grappling.md`, Being Grappled | Spencer's ruling, #372, 2026-12-15 |
| D11 | Which rolls being hurt counts against | List the rolls being hurt counts against | `injury-thresholds-death.md` | Spencer's ruling, #372, 2026-12-15 |
| D12 | A bare-handed fumble of 4 to 6 | A bare-handed fumble of any number is off-balance | `hand-to-hand-and-grappling.md`, Unarmed Strikes | Spencer's ruling, #372, 2026-12-15 |
| D13 | Forced retreat after a grapple | Not until the turn after the hold ends | `hand-to-hand-and-grappling.md`, The Six-Phase Turn; `special-combat-situations.md`, Forced Retreat | Spencer's ruling, #372, 2026-12-15 |
| D14 | Weapon Parry | Each level adds +1 to the Target Number of a Defend with a melee weapon in hand, up to +3 | `special-combat-situations.md`, Weapon Parry; `skills-glossary.md`, Combat skills | Spencer's ruling, #372, 2026-12-15 |
| D15 | Facing when you attack or cast | Turning to face your target is free | `movement.md`, Facing | Spencer's ruling, #372, 2026-12-15 |
| D16 | Where hand-to-hand happens | Side by side, each in its own hex | `hand-to-hand-and-grappling.md`; `special-combat-situations.md`, Hand-to-Hand Combat; `action-options.md`, row o | Spencer's ruling, #372, 2026-12-15 |
| D17 | What Squeeze ignores | A squeeze ignores every defence the held figure has against being hit | `hand-to-hand-and-grappling.md`, Being Grappled | Spencer's ruling, #372, 2026-12-15 |
| D18 | The Cavalry Lance on foot | It can't be used on foot. The board has no mounts, so only a Game Master can put one in a fighter's hand there | `weapons.md`, Pole Weapons | Spencer's ruling, #372, 2026-12-15 |
| D19 | The Anchor Roll as a Runaway goes on | The roll to regain control is the same every round | `runaway.md`, Runaway | Spencer's ruling, #372, 2026-12-15 |

**Open.** Waiting for a ruling.

| # | Subject | The page | The engine | Page and heading | Authority |
| - | ------- | -------- | ---------- | ---------------- | --------- |
| D20 | A Shift with DISENGAGE (`n`) | Shift 1 hex or stand still during movement, then move 1 hex in any direction instead of attacking: up to 2 hexes | Only the 1 hex instead of attacking; `n` is not in `movement.SHIFT_OPTIONS` | `action-options.md`, row n; `special-combat-situations.md`, Disengaging | unrecorded |

## The attack roll

Every page here is in `combat/action-options/`.

| # | Table, roll or number | What the engine uses | Where in the engine | Page and heading | Agree | Authority |
| - | --------------------- | -------------------- | ------------------- | ---------------- | ----- | --------- |
| A1 | To hit | 1d20 + bonus ≥ Target Number | `engine.resolve_attack`, `tarmar_rules` `resolve_attack` | `attack-rolls.md`, Attack Rolls | yes | page |
| A2 | Attribute ladder | 8–11 +0; +1 each 2 points from 12 up; −1 each 2 points below 8 | `tarmar_rules` `attribute_bonus` | `attack-rolls.md`, The Attribute Ladder | yes | page |
| A3 | Weapon skill | +1 a level; half, rounded down, with another weapon of the class; none to or from an Unusual weapon | `tarmar_rules` `weapon_skill_bonus`; `characters/weapon_skill.py` | `attack-rolls.md`, Weapon Skill | yes | page |
| A3a | Archery skill | +1 a level, in full, with every weapon of the two Missile classes that is not Unusual | `characters/weapon_skill.py` `resolve_weapon_skill` | `skills-glossary.md`, Combat skills; Weapon Classes | yes | page |
| A3b | Two skills that both fit the weapon | The one worth most counts, never both: Archery and a Weapon skill, or two Weapon skills | `characters/weapon_skill.py` `resolve_weapon_skill` | `attack-rolls.md`, Weapon Skill | yes, #370 | unrecorded |
| A4 | Too weak for the weapon | −1 for each point of STR short | `tarmar_rules` `strength_fit_penalty` | `attack-rolls.md`, Wielding a Weapon You're Too Weak For | yes | page |
| A5 | Base Target Number | 8 weapon classes by 4 armour tiers | `tarmar_rules` `MATRIX` | `attack-rolls.md`, Base Target Number Matrix | yes | page |
| A6 | Which class a weapon is | Each weapon's class in the catalog | `battle/services.py` `_catalog_weapon` | `skills-glossary.md`, Weapon Classes | yes | page |
| A7 | Which row a thrown weapon uses | Its own class | `combat_math.attack_numbers` | `attack-rolls.md`, Weapon Classes | yes | Spencer's ruling, #372, 2026-12-15 |
| A8 | Defender's DEX dodge | DEX on the ladder, never below 0 | `tarmar_rules` `dodge_modifier` | `attack-rolls.md`, Target Number | yes | page |
| A9 | Shield on the Target Number | Small, spike and main-gauche +1, large +2, tower +3 | `combat_math.attack_numbers`; the catalog | `attack-rolls.md`, Target Number; `dex-adjustments.md`, Armour and Shields | yes | page |
| A9a | A shield beside a weapon that takes both hands | Gives nothing and costs nothing: no Target Number, no stops, no DEX penalty. All three are back, for no action, with a one-handed weapon or nothing in hand. Bows, the sling and crossbows take both hands | release that brings #373; until then `battle/services.py` `_shield_bonus` and `characters/models.py` `shield_in_use_index` | `armor-and-shields.md`, below the shields | yes, #373 | Spencer's ruling, #373, 2026-12-15; empty hands, no action and the main-gauche are marked, weapon-reach interface |
| A9b | Two shields | One counts | `characters/models.py` `shield_in_use_index` | `armor-and-shields.md`, below the shields | yes, #370 | unrecorded |
| A10 | Defend | +4 to the Target Number against melee, from the defender's action to the turn's end | `hexes.DEFEND_DODGE_TN_BONUS` | `special-combat-situations.md`, Defending and Dodging | yes | page |
| A10a | Weapon Parry on a Defend | +1 a level, +3 at most, with a melee weapon in hand when the blow comes; nothing while held | `combat_math.weapon_parry_bonus` | `special-combat-situations.md`, Weapon Parry | yes, #372 | Spencer's ruling, #372, 2026-12-15; its reach is marked, `weapon_parry_reach` |
| A11 | Dodge against missiles and throws | +4, the same way | `hexes.DEFEND_DODGE_TN_BONUS` | `special-combat-situations.md`, Defending and Dodging | yes | page |
| A12 | Side and rear | +2, +4 | `hexes.SIDE_HEX_BONUS`, `REAR_HEX_BONUS` | `dex-adjustments.md`, Positional Advantage | yes | page |
| A13 | Side and rear for a shot or throw | The same +2 and +4, at any range | `combat_math.attack_numbers` | `dex-adjustments.md`, Positional Advantage | yes, #370 | unrecorded |
| A14 | Target down | +4 from every side: all its hexes are rear | `hexes.arc_to_hit_bonus` | `movement.md`, Facing; `dex-adjustments.md`, Positional Advantage | yes | page |
| A14a | Distance and side of a figure of several hexes | Distance is between the two nearest hexes; front, side or rear is judged from the one hex its position is kept by | `combat_math.figure_distance`, `hexes.arc_of` | `dex-adjustments.md`, Positional Advantage | yes, #370 | unrecorded |
| A15 | Hand-to-hand, bare hands or a short weapon | +4, both figures | `hexes.HTH_TO_HIT_BONUS` | `dex-adjustments.md`, Positional Advantage | yes | page |
| A15a | A beast in hand-to-hand | Its own attack has neither the +4 nor the −4. A figure striking it with bare hands or a short weapon has the +4 | `movement.in_hand_to_hand`, `engine.hth_strike` | `dex-adjustments.md`, Positional Advantage | yes, #370 | unrecorded |
| A16 | A medium weapon in hand-to-hand | −4, and no +4 | `hexes.RANGE_ZERO_TO_HIT` | `dex-adjustments.md`, Your Conditions | yes | page |
| A17 | Thrown range | −1 a hex | `hexes.thrown_range_penalty` | `dex-adjustments.md`, Range (Thrown Weapons) | yes | page |
| A18 | Missile range | 0 to 2 megahexes, then −1 for each 2 more | `hexes.missile_range_penalty` | `dex-adjustments.md`, Range (Missile Weapons) | yes | page |
| A19 | How many hexes a megahex of range is | 3, rounded up: hexes 1–6 are 0, 7–12 −1, 13–18 −2, 19–24 −3 | `hexes.HEXES_PER_MEGAHEX_STEP` | `dex-adjustments.md`, Range (Missile Weapons) | yes, #370 | marked, `megahex_step` |
| A20 | Off-balance | −2 to the next action's rolls | `combat_math.OFF_BALANCE_PENALTY` | `attack-rolls.md`, Natural Rolls | yes | page |
| A21 | A slower enemy striking one who disengages | −(difference in adjDEX), no hand-to-hand modifier | `engine._strike_at_disengager` | `special-combat-situations.md`, Disengaging | yes | page; who qualifies is marked, `slower_enemy_strikes_disengager` |
| A22 | Being hurt | −1 or −2 (H2) | `reactions.injury_penalty` | `injury-thresholds-death.md` | yes | Spencer's ruling, #372, 2026-12-15 |
| A23 | Blur on the target | −2 to hit | `spells.SPELLS` | `spell-descriptions.md`, Spells in a Fight | yes, #370 | marked, `spell_magnitudes` |
| A24 | Shield (Protection) on the target | +1 to the Target Number | `spells.SPELLS` | `spell-descriptions.md`, Spells in a Fight | yes, #370 | marked, `spell_magnitudes` |
| A25 | Each weapon's length | Long, medium or short for a melee weapon, bare hands short, and none for a missile weapon or a beast | the catalog's `length` | `weapons.md`, every table; `special-combat-situations.md`, Weapon Length | yes, #369 | marked, weapon-reach interface |
| A25a | What each length does | At weapon's length nothing changes. In hand-to-hand a long weapon strikes nobody, a medium one is A16 and a short one A15 | release that brings #369 | `special-combat-situations.md`, Weapon Length | yes, #369 | Spencer, #369, 2026-12-15 |
| A25b | A blow chosen with a long weapon before the enemy came in | Lost | release that brings #369 | `action-options.md`, When Your Action Comes; `hand-to-hand-and-grappling.md`, Hands Free or a Dagger | yes, #369 | marked, weapon-reach interface |
| A25c | A blow chosen by a figure whose free attack's fumble took its weapon | Lost | release that brings #369 | `action-options.md`, When Your Action Comes; `special-combat-situations.md`, Stepping Inside | yes, #369 | marked, weapon-reach interface |
| A25d | Where an engaged figure may shift | 1 clear hex that keeps every engagement; with ATTACK, ATTEMPT HTH or STEP INSIDE, beside the enemy chosen, and with a spell for a friend, beside the friend | `movement.legal_destinations`; beside the enemy in the release that brings #369 | `action-options.md`, Engaged Figures | yes, #369 | beside the enemy is Spencer's, 2026-12-15 (tarmar-engine #132); keeping every engagement is marked, and so is beside the friend, `shift_ends_beside_its_target`. DISENGAGE is D20 |
| A26 | Rate of fire and reloading | A second shot at the bow's adjDEX; a crossbow every 2nd or 3rd turn, quicker at its adjDEX | `weapons.missile_rate_from_note` | `weapons.md`, Missile Weapons | yes | page; that it reloads during other options is marked, `reload_alongside_other_options` |
| A27 | One Last Shot | One shot, with any bow at any DEX; another only after starting a turn with no enemy engaging you | `engine.missile_attack` | `action-options.md`, When Your Action Comes | yes, #370 | marked, `one_last_shot_per_engagement`; one arrow whatever the DEX is unrecorded |
| A28 | Engaged before shooting | Takes One Last Shot with a loaded bow, sling or crossbow not yet used for it. Otherwise Defends: always so for a figure about to throw, or with an unloaded crossbow | `engine.missile_attack`, `weapons.has_last_shot` | `action-options.md`, When Your Action Comes | yes, #370 | unrecorded |
| A28a | In hand-to-hand before shooting | The turn is lost, for a throw too | `engine._shot_refused_in_hand_to_hand` | `action-options.md`, When Your Action Comes | yes, #370 | unrecorded |
| A29 | Target down, another enemy near | The attack or spell goes at the nearest enemy still conscious. Adjacent, the blow lands on that one; a shot or spell goes at it wherever it is | `engine._living_target` | `action-options.md`, When Your Action Comes | yes, #370 | unrecorded |
| A29a | Target down, nobody else in reach | A blow is lost | `engine._attack_out_of_reach` | `action-options.md`, When Your Action Comes | yes, #370 | unrecorded |
| A29b | Target standing, and out of reach by your action | A blow is lost, even with another enemy beside you; at an enemy that disengaged it is struck, less the difference in adjDEX | `engine.melee_attack` | `action-options.md`, When Your Action Comes | yes, #370 | unrecorded |
| A29c | Target of a hand-to-hand strike down | The strike is lost | `engine.hth_strike` | `action-options.md`, When Your Action Comes | yes, #370 | unrecorded |
| A30 | A shot, Missile or Bolt that misses | Strikes nobody else | `engine.resolve_attack`, `_resolve_cast` | `attack-rolls.md`, Natural Rolls; `casting-spells.md`, Aiming a Spell | yes, #370 | unrecorded |
| A31 | Where a thrown weapon lands | In the target's hex, hit or miss | `engine.missile_attack` | `attack-rolls.md`, Natural Rolls | yes, #370 | marked, `thrown_weapon_lands` |

## Criticals and fumbles

| # | Table, roll or number | What the engine uses | Where in the engine | Page and heading | Agree | Authority |
| - | --------------------- | -------------------- | ------------------- | ---------------- | ----- | --------- |
| C1 | Natural 20 | Hits; damage dice twice | `tarmar_rules` `CRIT_DAMAGE_ROLLS` | `attack-rolls.md`, Natural Rolls | yes | page |
| C2 | Confirm | A second d20, same bonus and Target Number; 1 fails, 20 confirms | `tarmar_rules` `resolve_attack` | `attack-rolls.md`, Natural Rolls | yes | page |
| C3 | Confirmed | Dice three times; off Fatigue and Body both | `tarmar_rules` `SEVERE_CRIT_DAMAGE_ROLLS` | `attack-rolls.md`, Natural Rolls | yes | page |
| C4 | Weapon's own modifier on a critical | Once | `engine.resolve_attack` | `attack-rolls.md`, STR and Damage: "like `damage_mod`, is added once" | yes | marked, `critical_modifier_once` |
| C5 | Bleeding | Named in the log; costs nothing | `engine.BLEEDING_ADJUDICATION` | `attack-rolls.md`, Natural Rolls: left to the Game Master | yes, #370 | unrecorded: left to the Game Master |
| C6 | Natural 1 and the fumble table | 1d6: 1–3 off-balance, 4–5 drop, 6 stress | `tarmar_rules` `FUMBLE_TABLE` | `attack-rolls.md`, Natural Rolls | yes | page |
| C7 | Second fumble with a stressed weapon | Breaks whatever the 1d6 shows; 1–3 is off-balance too | `engine.apply_fumble` | `attack-rolls.md`, Natural Rolls: "breaks on a second fumble" | yes | marked, `stressed_weapon_second_fumble` |
| C8 | Bare-handed fumble | Off-balance on every result | `engine.apply_fumble` | `hand-to-hand-and-grappling.md`, Unarmed Strikes | yes | Spencer's ruling, #372, 2026-12-15 |
| C9 | A beast's fumble | Off-balance on every result | `engine.apply_fumble` | `attack-rolls.md`, Natural Rolls | yes, #370 | unrecorded |
| C10 | Grapple fumble | 1d6: 4–5 down, the rest off-balance | `engine.apply_grapple_fumble` | `hand-to-hand-and-grappling.md`, Initiating a Grapple | yes | page |

## Damage and armour

| # | Table, roll or number | What the engine uses | Where in the engine | Page and heading | Agree | Authority |
| - | --------------------- | -------------------- | ------------------- | ---------------- | ----- | --------- |
| W1 | Weapon damage | Each weapon's dice in the catalog | the catalog | `weapons.md`, every table | yes | page |
| W2 | Weapons the board cannot seat (club, cestus, lasso, bola, torch) | Nothing: each is passed over. The torch's dice are on its page, but the board cannot read "1d6 fire" | `characters/models.py` `board_can_seat_weapon` | `weapons.md`: "Varies", "By STR", no dice for the bola, and "1d6 fire" | yes: left to the Game Master, and the torch is 1d6 | page |
| W2a | The Cavalry Lance | On foot, nothing: it is passed over, and the board has no mounts. Only a Game Master can put one in a fighter's hand there | `characters/models.py` `board_can_seat_weapon` | `weapons.md`, Pole Weapons | yes, #372 | Spencer's ruling, #372, 2026-12-15 |
| W3 | STR on damage | Ladder bonus, once; the better of STR and DEX for Piercing; none for crossbows, bare hands or beasts | `combat_math.blow_damage_bonus` | `attack-rolls.md`, STR and Damage | yes | page |
| W4 | Bare-handed damage, STR to 50 | The ten bands | `state.BARE_HANDED_DAMAGE_TABLE` | `special-combat-situations.md`, Bare-Handed Damage by STR | yes | page |
| W5 | Bare-handed damage, STR 51 and up | 3d6+1, the last band | `state.bare_handed_damage` | `special-combat-situations.md`, Bare-Handed Damage by STR | yes, #370 | unrecorded |
| W6 | Armour stops | Off the damage, never below 0 | `tarmar_rules` `damage_after_armour` | `attack-rolls.md`, Damage and Armour; `armor-and-shields.md` | yes | page |
| W7 | A shield's stops | Added to the armour's | `characters/models.py` `board_protection` | `attack-rolls.md`, Damage and Armour; `dex-adjustments.md`, Armour and Shields | yes; for a held figure, R7a | Spencer's ruling, #372, 2026-12-15 |
| W8 | Plate-cracking | Heavy classes against Heavy armour: half the stops | `resolution.applied_armour_stops` | `attack-rolls.md`, Damage and Armour | yes | page |
| W9 | Plate-cracking an odd number of stops | Those still counting round down: 5 stops leave 2 | `resolution.applied_armour_stops` | `attack-rolls.md`, Damage and Armour | yes, #370 | marked, `plate_cracking_rounding` |
| W10 | Which pool loses it | Fatigue; Body as well on a confirmed critical | `engine.apply_damage` | `attack-rolls.md`, Damage and Armour; `derived-pools.md` | yes | page |

## Casting and aiming

The special results of a casting roll are in the Game Master's rows below.

| # | Table, roll or number | What the engine uses | Where in the engine | Page and heading | Agree | Authority |
| - | --------------------- | -------------------- | ------------------- | ---------------- | ----- | --------- |
| S1 | Casting roll | 3d6 ≤ INT or WIS, less being hurt and off-balance | `engine._roll_and_resolve` | `casting-spells.md`, Casting Spells | yes | page |
| S2 | INT or WIS | Each spell's own | `spells.SPELLS` | `spell-descriptions.md`, Affinity columns | yes | page |
| S3 | Mana cost | The spell's level | `magic.casting_mana` | `casting-spells.md`, Casting Spells; `spell-mastery.md` | yes | Spencer's ruling, #372, 2026-12-15 |
| S4 | Renewing | The level again each turn, or it ends | `engine.phase_renew_spells` | `casting-spells.md`, Renewing Spells | yes | page |
| S5 | A caster out cold | Its continuing spells end | `engine.phase_renew_spells` | `casting-spells.md`, Renewing Spells | yes, #370 | marked, `unconscious_caster_spells_end` |
| S6 | Aim roll | 3d6 ≤ DEX (armour's penalty in it), less being hurt and off-balance | `engine._resolve_cast` | `casting-spells.md`, Casting Spells: "an additional DEX roll" | yes | page |
| S7 | Which spells need the aim roll | Missile, Ball, Bolt. Not Fatigue or Wound | `spells.SPELLS` | `casting-spells.md`, Aiming a Spell | yes, #370 | unrecorded |
| S8 | Aiming at a dodging figure | −4 to the DEX rolled against | `spells.DODGE_DEX_CHECK_PENALTY` | `casting-spells.md`, Aiming a Spell; `special-combat-situations.md`, Defending and Dodging | yes | Spencer's ruling, #372, 2026-12-15 |
| S9 | What else changes the aim roll | Nothing but S8 and S9b: not range, side or rear, a shield in hand, the target's DEX or Blur | `engine._resolve_cast` | `casting-spells.md`, Aiming a Spell | yes, #370 | unrecorded |
| S9b | Aiming at a figure with a Shield spell | −1 to the DEX rolled against, at the figure or its hex; with a dodge, both. Nothing off a burst or a spell that needs no aim | `combat_math.spell_aim_penalty` | `casting-spells.md`, Aiming a Spell; `spell-descriptions.md`, Heal and Shield on a Friend | yes, #372 | Spencer's ruling, #372, 2026-12-15; the hex and the burst are marked, spell-aim interface |
| S9a | An aimed spell that misses | Has still cost its mana | `engine._resolve_cast` | `casting-spells.md`, Aiming a Spell | yes, #370 | Spencer, 2026-12-15 |
| S10 | Aiming a spell at a hex | Any hex on the board, at any range, for Missile, Ball and Bolt; the same cost and rolls | `policy.aim_refusal`, `engine.cast_spell` | `casting-spells.md`, Aiming a Spell | yes, #365 | Spencer, 2026-12-15 |
| S10a | Whom a Missile or Bolt aimed at a hex strikes | The living figure in the hex when it lands, whoever it is, or nobody. No other target is taken in its place | `engine._land_spell` | `casting-spells.md`, Aiming a Spell; `action-options.md`, When Your Action Comes | yes, #365 | marked, `spell_aimed_at_a_hex` |
| S10b | A dodge in the hex aimed at | Counts as if the figure had been named; one fallen unconscious dodges nothing | `combat_math.dodge_against_spell` | `casting-spells.md`, Aiming a Spell | yes, #365 | marked, `spell_aimed_at_a_hex` |
| S11 | Missile | 1d6, off Fatigue | `spells.SPELLS` | `spell-descriptions.md`, Spells in a Fight | yes, #370 | marked, `spell_magnitudes` |
| S12 | Ball's damage | 2d6, off Fatigue | `spells.SPELLS` | `spell-descriptions.md`, Spells in a Fight | yes, #368 | marked, `spell_magnitudes` |
| S12a | Whom a Ball strikes | Every living figure in the hex it lands in, for all of it, and in the six around, for half: the caster and friends too | `spells.BurstRules`, `burst.burst_at` | `spell-descriptions.md`, The Ball | yes, #368 | Spencer, #368, 2026-12-15 |
| S12b | A Ball's shares | One roll for everyone; half rounds down. No stops come off either share (S15) | `engine._land_spell` | `spell-descriptions.md`, The Ball | yes, #368 | marked, `ball_damage_shares` |
| S12c | A figure of several hexes | Struck once, for all of it if any part is in the hex the Ball lands in. Aimed at, its hex nearest the caster is the one | `burst.burst_at`, `center_on` | `spell-descriptions.md`, The Ball | yes, #368 | marked, `ball_strikes_at_once`, `ball_centered_on_a_figure` |
| S13 | How far a missed Ball goes | Missed by 1–3, 1 hex; 4–6, 2; 7 or more, 3 | `spells.BurstRules.scatter_distance` | `spell-descriptions.md`, The Ball | yes, #368 | Spencer, #368, 2026-12-15; "missed by" is marked, `ball_missed_by` |
| S13a | Which way it goes | 1d6: 1 east, then counter-clockwise. It may land off the board | `engine._burst_strikes`, `hexes.DIRECTION_NAMES` | `spell-descriptions.md`, The Ball | yes, #368 | Spencer, #368, 2026-12-15; the numbering is marked, `ball_scatter_directions` |
| S14 | Bolt | 3d6 to one target, off Fatigue | `spells.SPELLS` | `spell-descriptions.md`, Spells in a Fight | yes, #370 | marked, `spell_magnitudes` |
| S15 | Armour against Missile, Bolt and Ball | Missile and Bolt: stops come off, as from a weapon, a shield's too. Ball: ignored, a shield's too | `combat_math.stops_against_spell` | `spell-descriptions.md`, Spells in a Fight; The Ball | yes, #403 | Spencer, #403, 2026-12-16 |
| S16 | Fatigue | 1d6+1, off Fatigue | `spells.SPELLS` | `spell-descriptions.md`, Spells in a Fight | yes, #370 | marked, `spell_magnitudes` |
| S17 | Wound | 1d6, off Body alone | `spells.SPELLS` | `spell-descriptions.md`, Spells in a Fight | yes | Spencer's ruling, #372, 2026-12-15 |
| S18 | Armour against Fatigue and Wound | Ignored, a shield's stops too | `combat_math.stops_against_spell` | `spell-descriptions.md`, Spells in a Fight | yes, #370 | Spencer, #403, 2026-12-16 |
| S19 | Heal | 1d6 Fatigue, and 1 Body on a strong casting roll, each to its maximum. The Game Master settles which rolls are strong | `engine._resolve_cast` | `spell-descriptions.md`, Spells in a Fight; Heal and Shield on a Friend | yes, #372 | Spencer's ruling, #372, 2026-12-15; the 1d6 is marked, `spell_magnitudes` |
| S19a | On whom Heal and Shield may be cast | The caster, or a friend in a hex next to the caster when it is cast, conscious or not. If the friend has died or moved away by then, the action is lost, with no mana spent | `policy.recipient_refusal`, `engine._recipient_refused` | `spell-descriptions.md`, Heal and Shield on a Friend; `action-options.md`, When Your Action Comes | yes, #372 | Spencer's ruling, #372, 2026-12-15; "conscious or not" is marked, spell-aim interface |
| S19b | How long a Shield on a friend lasts | The caster pays its renewal; it ends with the caster's renewals, and at once when the friend dies, the caster falls or the two are no longer on one side. Two on one figure count once | `engine._put_spell`, `engine._end_cut_off_spells` | `spell-descriptions.md`, Heal and Shield on a Friend; `casting-spells.md`, Renewing Spells | yes, #372 | marked, spell-aim interface |
| S19c | When a Heal wakes an unconscious friend | Once Fatigue and Body are both above 0 and no Runaway has emptied their mana. They lie where they fell and act from the next turn. The Game Master may keep them down | release that brings it: `reactions.keeps_down`, `engine._wake` | `injury-thresholds-death.md`, Coming Round; `spell-descriptions.md`, Heal and Shield on a Friend | yes, #372 | Spencer's ruling, #372, 2026-12-15, that it wakes them; what else keeps them down, and the rest, are marked, spell-aim interface |
| S20 | Casting in a grapple | Spell Mastery 3 to cast, 2 to renew, for both figures | `policy.GRAPPLE_CAST_MASTERY`, `HTH_NO_GESTURE_MASTERY` | `hand-to-hand-and-grappling.md`, Being Grappled | yes | marked, `grappled_casting_mastery` |

## Magic the Game Master settles

The public pages name these and leave the rest to the Game Master. What each
public page states is given; everything else is *Game Master's*.

| # | Table, roll or number | What the public page states | Public page and heading | The rest |
| - | --------------------- | --------------------------- | ----------------------- | -------- |
| G1 | Special casting results | Very low and very high rolls have special effects | `casting-spells.md`, Casting Spells | Game Master's |
| G2 | Push | Control Roll, 3d6 ≤ INT; an 18 is a Runaway | `push-boosting.md`, Push (Boosting) | Game Master's |
| G4 | Borrowing | A failed roll can cost Fatigue, Body or a Runaway | `push-boosting.md`, Borrowing | Game Master's |
| G5 | Runaway | Anchor Roll, 3d6 ≤ WIS, the same every round, less 1 or 2 for being hurt and 2 for being off-balance (Spencer's ruling, #372, 2026-12-15); a helper's attempt loses the same | `runaway.md`, Runaway and Intervention | Game Master's |
| G6 | Counterspell | Opposed INT checks | `counterspell.md`, Counterspell | Game Master's |
| G7 | True Magic | Crafted over several turns; a hit can break it; it drains | `true-magic.md`, True Magic | Game Master's |

## Turn order

| # | Table, roll or number | What the engine uses | Where in the engine | Page and heading | Agree | Authority |
| - | --------------------- | -------------------- | ------------------- | ---------------- | ----- | --------- |
| T1 | Initiative | 1d6 + adjDEX on the ladder, less being hurt; ties to the higher adjDEX | `engine.phase_initiative` | `turn-sequence.md`, row 1 | yes | page |
| T2 | Renewal order | DEX + INT + WIS, high to low | `engine._in_renewal_order` | `turn-sequence.md`, row 2 | yes | page |
| T3 | Action order | adjDEX, high to low; no roll | `engine._in_action_order` | `turn-sequence.md`, row 5 | yes | page |
| T4 | Ties in T2 and T3 | The order the figures joined the battle | `engine._in_renewal_order`, `_in_action_order` | `turn-sequence.md`, below the table | yes, #370 | unrecorded |
| T5 | adjDEX | DEX after aging, less the DEX penalty of the armour worn and the shield in use, never below 0. Being hurt does not change it | `characters/models.py` `combat_dexterity_without_modifiers` | `turn-sequence.md`, below the table; `attack-rolls.md`, To-Hit Bonus, calls it effective DEX | yes, #370 | page |
| T6 | Order of forced retreats and survival saves | The order the figures joined the battle | `engine.phase_forced_retreat`, `engine.survival_saves` | `turn-sequence.md`, below the table | yes, #370 | unrecorded |
| T7 | A fight that goes nowhere | The board calls a stalemate after 50 turns in a row that hurt nobody | `battle/services.py` `STALEMATE_TURNS` | `turn-sequence.md`, below the table | yes, #370 | unrecorded |

## Hand-to-hand, grappling and retreat

| # | Table, roll or number | What the engine uses | Where in the engine | Page and heading | Agree | Authority |
| - | --------------------- | -------------------- | ------------------- | ---------------- | ----- | --------- |
| R1 | Way into hand-to-hand | Enemy down, from its rear, its back to a wall, slower by movement modifier, or agreed | `combat_math.hth_entry_reason` | `special-combat-situations.md`, Hand-to-Hand Combat | yes | page; side by side is Spencer's ruling, #372, 2026-12-15 |
| R2 | What counts as a wall | The edge of the board | `combat_math.hth_entry_reason` | `special-combat-situations.md`, Hand-to-Hand Combat | yes, #370 | marked, `arena_edge_is_a_wall` |
| R3 | What counts as agreeing | Both closing, both bare-handed, or the Game Master says so | `combat_math.hth_entry_reason` | `special-combat-situations.md`, Hand-to-Hand Combat | yes, #370 | marked, `hth_by_agreement`; the Game Master's part is Spencer's |
| R1a | Stepping inside a longer weapon | The turn's action, with none of R1's conditions and no attack. The enemy has one free melee attack; damage stops the step, and otherwise the two are in hand-to-hand | release that brings #369 | `special-combat-situations.md`, Stepping Inside | yes, #369 | Spencer, #369, 2026-12-15: the longer weapon strikes first; the rest is marked, weapon-reach interface |
| R1b | Who gets that free attack | An enemy that is standing, conscious, not held and not already in hand-to-hand with someone else, with the figure in one of its front hexes, once a turn | release that brings #369 | `special-combat-situations.md`, Stepping Inside | yes, #369 | marked, weapon-reach interface |
| R4 | Bare-handed strike | Striking row, no weapon skill, +4 | `engine.hth_strike` | `hand-to-hand-and-grappling.md`, Unarmed Strikes | yes | page |
| R5 | Grapple | Attack roll on the Flexible / Snare row, no skill, +4; a hit holds | `engine.attempt_grapple` | `hand-to-hand-and-grappling.md`, Initiating a Grapple | yes | page |
| R6 | Natural 20 to grapple | Holds, and the target is off-balance; no confirm | `engine.attempt_grapple` | `hand-to-hand-and-grappling.md`, Initiating a Grapple | yes | page |
| R7 | Squeeze | A bare-handed strike against armour alone: the DEX dodge, shield, Shield spell, Blur, Dodge and Defend all count for nothing | `engine.grapple_squeeze` | `hand-to-hand-and-grappling.md`, Being Grappled | yes | Spencer's ruling, #372, 2026-12-15 |
| R7a | A held figure's shield | Adds nothing to the Target Number and stops nothing, whoever strikes. What it wears still stops damage | `combat_math.stops_counted` | `hand-to-hand-and-grappling.md`, Being Grappled | yes, #372 | Spencer's ruling, #372, 2026-12-15; a main-gauche as a shield, and the shield's stops going before a halving, are marked, `held_figure_shield_stops` |
| R7b | A held figure's Dodge or Defend | Counts for nothing, against a weapon or an aimed spell | `combat_math.dodge_counts`, `defend_bonus` | `hand-to-hand-and-grappling.md`, Being Grappled; `casting-spells.md`, Aiming a Spell | yes, #372 | Spencer's ruling, tarmar-engine #127, 2026-12-15 |
| R8 | Strike Back | A bare-handed or dagger strike, +4 | `engine.grapple_strike_back` | `hand-to-hand-and-grappling.md`, Being Grappled | yes | page |
| R8a | What a held figure keeps, and its holder | Held: against everyone but the holder's Squeeze, its DEX dodge and its spells. The holder keeps every defence | `combat_math.attack_numbers` | `hand-to-hand-and-grappling.md`, Being Grappled | yes, #370 | marked, `squeeze_defences`, for the held figure; the holder is unrecorded |
| R9 | Struggle Free, and hand-to-hand Disengage | 4d6 ≤ DEX, less being hurt and off-balance | `engine._escape_roll` | `hand-to-hand-and-grappling.md`, Escaping; `special-combat-situations.md`, Disengaging | yes | page |
| R9a | Whom a hand-to-hand Disengage leaves | Every partner at once, even with no clear hex to step to. A slower one gets no parting strike | `engine.hth_disengage` | `special-combat-situations.md`, Disengaging | yes, #370 | marked, `hth_disengage_leaves_every_partner` |
| R10 | Draw Dagger | 3d6 ≤ DEX, less the same | `engine.draw_dagger` | `action-options.md`, row u | yes | page |
| R11 | Who may force a retreat | Landed a weapon or bare-handed blow past armour on anyone this turn, and took none from anyone; spells do not count | `retreat.pusher_eligible` | `special-combat-situations.md`, Forced Retreat; `turn-sequence.md`, row 6 | yes | marked, `forced_retreat_physical_hits` |
| R11b | A retreat in the turn a hold ends | Neither figure of the grapple forces one or is forced into one, whichever way it ended | `retreat.fresh_from_a_hold` | `special-combat-situations.md`, Forced Retreat; `hand-to-hand-and-grappling.md`, The Six-Phase Turn | yes, #372 | Spencer's ruling, #372, 2026-12-15 |
| R11a | Who is pushed | The enemy the pusher chose this turn, if it is adjacent, whether or not it took the blow; one lying unconscious too | `retreat.victim_of` | `special-combat-situations.md`, Forced Retreat | yes, #370 | unrecorded |
| R12 | Where the enemy goes | Any clear hex beside it, the pusher's choice | `retreat.retreat_hexes` | `special-combat-situations.md`, Forced Retreat | yes | page |
| R12a | Whether to push, and whether to follow | The pusher's choice, asked of whoever plays it as the turn ends. It may follow only into the hex the enemy stood in, when the push leaves that clear | `retreat.hexes_to_follow`, `battle/push_menu.py` | `special-combat-situations.md`, Forced Retreat | yes, #385 | page |
| R12b | A push from hand-to-hand | Ends it between the two, though the pusher follows. An enemy with nowhere to go is not moved and stays in it | `engine.push_back` | `special-combat-situations.md`, Forced Retreat | yes, #385 | Spencer's ruling, #385, 2026-12-16; the enemy with nowhere to go is marked, `a_push_ends_hand_to_hand` |
| R13 | No hex to retreat to | 3d6 ≤ DEX, less being hurt, or fall | `engine.push_back` | `special-combat-situations.md`, Forced Retreat | yes | page |
| R14 | Engagement | One enemy's front hex for a one-hex figure, 2 for 3–6 hexes, 3 for 7, or one multi-hex enemy. Only an enemy armed and standing engages; a beast is armed | `hexes.engagement_threshold`, `combat_math.engaging_fronts` | `combat/action-options/movement.md`, Engagement | yes | page; marked, `engagers_are_armed_standing`, for beasts |
| R15 | Engaging a two-hex figure | As for 3–6 hexes | `hexes.engagement_threshold` | `movement.md`, Engagement | yes, #370 | unrecorded |

## Being hurt, and death

| # | Table, roll or number | What the engine uses | Where in the engine | Page and heading | Agree | Authority |
| - | --------------------- | -------------------- | ------------------- | ---------------- | ----- | --------- |
| H1 | Unconscious | Fatigue or Body at 0 or less | `reactions.unconscious` | `injury-thresholds-death.md` | yes | page |
| H2 | Hurt | 5 or less in a pool −2; half or less −1; the worse pool counts | `reactions.injury_penalty` | `injury-thresholds-death.md` | yes | page; which rolls is Spencer's ruling, #372, 2026-12-15 |
| H3 | Half of an odd pool | −1 from half rounded down (31: at 15); survival saves from minus half rounded up (31: at −16) | `reactions.injury_penalty`, `survival_save_penalty` | `injury-thresholds-death.md` | yes, #370 | unrecorded |
| H4 | Which way a minus works on a roll made under a number | It makes the roll harder. The engine takes it off the number; adding it to the dice gives the same result | `engine._action_roll_penalty` | `injury-thresholds-death.md` | yes, #370 | unrecorded |
| H5 | Survival save | 3d6 ≤ CON each turn from minus half; each point past minus the full pool is −1; a failure is death | `engine.survival_saves` | `injury-thresholds-death.md` | yes | page |
| H6 | When in the turn it is rolled | Last, after Forced Retreat, starting the turn the figure falls that far | `engine.phase_forced_retreat` | `injury-thresholds-death.md` | yes, #370 | unrecorded |
| H7 | Fatigue spent on moving | Run 1, Sprint 6, and it can knock you out | `movement.GAIT_FATIGUE` | `combat/action-options/movement.md`, Movement | yes | page |
| H8 | A figure that is down | Outside hand-to-hand it can only stand up, which takes the turn | `actions.legal_actions` | `action-options.md`, When Your Action Comes | yes, #370 | unrecorded |

## Movement

| # | Table, roll or number | What the engine uses | Where in the engine | Page and heading | Agree | Authority |
| - | --------------------- | -------------------- | ------------------- | ---------------- | ----- | --------- |
| M1 | Distances | Base for each gait + movement modifier | `characters/movement.py`, seated by `battle/services.py` `_seated_gaits` | `combat/action-options/movement.md`, Movement | yes | page |
| M2 | Encumbrance | The five load levels | `characters/movement.py` | `combat/action-options/movement.md`, Encumbrance | yes | page |
| M3 | Armour's limits | No Sprint in leather; no Run or Sprint in anything heavier | `characters/movement.py` | `armor-and-shields.md` | yes | page |

## Beasts

A beast's dice, class, armour and stops are its stat block's, in the Game
Masters' bestiary. These are the readings made when it is seated.

| # | Table, roll or number | What the board uses | Where | Page | Agree | Authority |
| - | --------------------- | ------------------- | ----- | ---- | ----- | --------- |
| B1 | Which attack it makes | The first melee attack whose damage starts with dice; never its breath or other missile | `battle/adaptation.py` `beast_attack` | `special-combat-situations.md`, Beasts | yes, #370 | unrecorded |
| B2 | A beast with no attack whose damage starts with dice | The one set of dice inside its first melee attack's damage; with none, or several, bare-handed damage at its STR, on its own class's row, or the Striking row if it has no melee attack | `battle/adaptation.py` `beast_attack` | `special-combat-situations.md`, Beasts | yes, #370 | unrecorded |
| B3 | Movement modifier, which decides R1's "slower" | Its full move less the base Run | `battle/adaptation.py` `beast_movement_modifier` | `special-combat-situations.md`, Beasts | yes, #370 | marked, in the module's notes |

## On a page, and not on the board

A Game Master at a table can use these from the page alone. The board never
applies them.

- `dex-adjustments.md`: pole-weapon against a charge +2, crossbow from prone
  +1, waiting for an opening +1 or +2, every Target Condition (invisible,
  shadow, flight, giant snake), and of Your Conditions shadow, two-weapon
  fighting, sweeping blow, fire, standing on a body and broken ground.
- `attack-rolls.md`, Damage and Armour: an item's own modifiers (`damage_mod`,
  and those a Game Master grants to hit, to stops or to DEX). The character
  sheet counts them; the board reads none.
- A custom weapon, one a player writes in: the board seats only weapons from
  the catalog. A custom piece of armour counts for its stops.
- `action-options.md`: Crawl, and kneeling under Drop.
- `action-options.md`, rows i and s: Disbelieve. The page gives no roll for
  it, so it cannot be settled at a table either.
- `skills-glossary.md`: Luck, which adds its level to a roll once a session.
- `spell-descriptions.md`: every spell but Missile, Ball, Bolt, Shield
  (Protection), Counter, Blur, Heal, Fatigue and Wound.

**Morale:** there is none. The engine has no morale roll, and the pages have
only the Morale skill.
