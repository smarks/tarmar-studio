# Hand-to-Hand & Grappling

Fighting bare-handed and grappling are both **Hand-to-Hand (HTH)** actions —
they only happen once you and an enemy are side by side at the close range HTH
requires. This page covers unarmed strikes, initiating and resisting a
grapple, and how armour changes both. For the conditions that put you in
HTH range in the first place, and the base bare-handed damage table, see
[Special Combat Situations](../special-combat-situations).

## Entering Hand-to-Hand

You may go into hand-to-hand with an enemy beside you — the HTH option `o`
**ATTEMPT HTH** from [Action Options](../../action-options) — only if one of
these holds: the enemy has their back to a wall, is down/prone/kneeling, has
a lower movement modifier than you, you're attacking from their rear, or they
simply agree. If their weapon is longer than yours you may also
[step inside it](../special-combat-situations#stepping-inside), whatever they are
doing. You stay side by side, each in your own hex. Once you are in
hand-to-hand, **both combatants get +4** to their to-hit rolls with bare hands
or a dagger (see [DEX Adjustments](../dex-adjustments)) — grappling range cuts
both ways.

**A cestus** is a short weapon like a dagger. What this page says of a dagger in
your hand goes for a cestus too.

A **CHARGE ATTACK** (option `b`) can end the same way, as **CHARGE ATTACK
(HTH)**: the charge jogs in and its attack is a hand-to-hand **strike** with
bare hands or a dagger, under the same conditions. It is a strike, not a
grapple.

## Hands Free or a Dagger

Hand-to-hand fighting, entering it (`o`, or a CHARGE ATTACK (HTH)) or
striking in it (`t`), takes **hands free or a dagger in hand**. If you hold
any other weapon, you have three choices:

- **Drop it.** Dropping the weapon is **free** and done in the same turn:
  you drop it and fight hand-to-hand straight away. The weapon lies in your
  hex, to be picked up later like any dropped weapon.
- **Sheathe it** with **SHEATHE WEAPON** (`w`, or `x` in hand-to-hand).
  Sheathing keeps the weapon but takes your action for the turn. A figure held in a grapple is not
  offered it.
- **Keep it.** What it can do depends on its
  [length](../special-combat-situations#weapon-length). With a **long** weapon
  you can't strike anyone. With a **medium** one, your attack on an enemy in
  hand-to-hand with you is **a melee attack with the weapon you hold, −4 to
  hit** (see [DEX Adjustments](../dex-adjustments)). The HTH +4 is for bare
  hands and daggers, so it does not offset the −4. With a medium weapon, an
  attack at an enemy no longer beside you, as when you strike at one stepping
  away with DISENGAGE, is an ordinary melee attack: no −4 and no +4.

The choice is yours each time. Held in a grapple, you have no such attack:
your choices are the three under [Being Grappled](#being-grappled).

Casting a spell in hand-to-hand with a weapon in hand drops the weapon,
free, and casts, unless the spell needs no gestures. The drop is part of the
cast, as for a strike.

The same holds when an enemy comes into hand-to-hand with you. You do not
keep your sword and punch beside it: to strike bare-handed you drop the
sword first (free). Keep it and your attack is a melee attack with it at −4,
or nothing at all if it is a long one. What you chose before the enemy came in plays out like this:

- **A melee attack** with a medium weapon is made at −4. With a dagger it is a
  dagger strike, with the HTH +4. With a long weapon it is lost.
- **A missile shot** (MISSILE ATTACK with a bow, sling, crossbow or thrown
  weapon, or ONE LAST SHOT) is refused, and your turn is lost.
- **READY WEAPON, CHANGE WEAPON or PICK UP WEAPON** still readies the
  weapon. On later turns a medium one makes a melee attack at −4 and a dagger
  strikes with the HTH +4. A long one can't strike. You may drop any of them,
  free.
- **DISENGAGE** (`n`) is made as the hand-to-hand DISENGAGE (`v`): roll
  4d6 ≤ DEX. On a success you step to an adjacent empty hex and are out of
  hand-to-hand; on a failure you stay in close.

You are in hand-to-hand with an enemy only while the two of you stand side
by side: whatever moves you apart ends it.

A grapple that takes hold is different: once held, you have only the
choices under [Being Grappled](#being-grappled).

## Unarmed Strikes

An unarmed strike (HTH option `t`, bare hands) uses the normal
[Attack Roll](../attack-rolls): `d20 + to-hit bonus ≥ Target Number`.

- **To-hit bonus:** your DEX combat modifier (the
  [attribute ladder](../attack-rolls#the-attribute-ladder)), the HTH +4, and any
  situational modifiers — same formula as any other attack. No Weapon
  skill applies; there is no bare-hands entry in the skill catalog; if you
  drew a dagger first (option `u`), use its own Weapon skill instead.
  Bare hands means hands free: you drop any other weapon first (see
  [Hands Free or a Dagger](#hands-free-or-a-dagger)).
- **Target Number:** bare hands resolve on the **Striking** row of the
  [Target Number matrix](../attack-rolls#base-target-number-matrix) — the
  closest published class to a punch or a grab-and-strike. A shield still
  adds its usual TN bonus against an incoming punch; it's a physical
  object in the way regardless of what's swinging.
- **Damage:** use the [Bare-Handed Damage by
  STR](../special-combat-situations#bare-handed-damage-by-str) table, then
  subtract the target's armour `stops` exactly as in the normal damage
  formula. Against a Striking TN of 13–18, most unarmed strikes land; against
  Heavy armour's stops, most of them do nothing. The table already reads
  your STR, so a bare-handed strike adds no
  [STR bonus](../attack-rolls#str-and-damage); a drawn dagger rolls its own
  damage and adds its finesse bonus like any Piercing weapon.
- **Naturals:** the usual [Natural Rolls](../attack-rolls#natural-rolls)
  apply — a natural 20 still confirms for a severe crit, a natural 1 still
  fumbles. With no weapon to drop or break, every number on the fumble table
  means the same to bare hands: **1–6**, you are off-balance (−2 to your next
  action).

## Initiating a Grapple

Grappling is a separate HTH option: instead of striking, you attempt to
seize and hold the enemy. Make the same attack roll as an unarmed strike,
but check it against the **Flexible/Snare** row of the Target Number
matrix instead of Striking — grabbing and controlling a body is a control
technique, not a blow, and the matrix already prices control techniques as
"poor vs. anything rigid." A hit grapples the target instead of dealing
damage; no damage dice are rolled.

**Armour interaction:** this is where armour matters most. Flexible/Snare
TN runs 13 (unarmoured) → 16 (Light) → 19 (Medium) → 22 (Heavy) — a target
in plate is nearly ungrabbable (a 22 needs a natural 20, same as a dagger
against plate). Leather and cloth barely slow a grapple down; chainmail and
plate are real protection against it. A shield adds its normal TN bonus
here too — you can't close a grip around someone who's got a shield
between you.

**Naturals:** a natural 20 grapples automatically and the target is
briefly stunned — off-balance (−2 to their next action), no separate
confirm roll (there's no damage to double). A natural 1 fumbles: roll 1d6
on the usual [fumble table](../attack-rolls#natural-rolls), reading "drop
weapon" as "you overextend and end up prone" and "weapon takes stress" as
"off-balance instead" — there's no weapon to lose or break.

## Being Grappled

While grappled, you are held where you are, beside your attacker, and your
options shrink to three, chosen in the Actions phase like anything else:

- **Struggle Free** — see [Escaping](#escaping), below.
- **Strike Back** — a normal unarmed strike (or dagger, if already drawn)
  against your captor, at the same HTH +4 both of you already have. A
  grappled hand can still throw an elbow or a headbutt. If you hold any
  other weapon you drop it, free, and strike bare-handed.
- **Hold still** — do nothing and eat whatever your captor does next.

What you **cannot** do: move independently (Phases 3–4 below), ready a new
weapon or swap to one that needs a free hand, make a melee attack with a
weapon you kept in hand (see [Hands Free or a Dagger](#hands-free-or-a-dagger)),
fire a missile weapon, gain any benefit from a shield, or Dodge/Defend. Spellcasting is limited to a
spell you can cast with no hand gestures and no verbal component — Spell
Mastery level 2 and 3 respectively (see [Spell Mastery](../../../magic/spell-mastery)) — since one or both hands are occupied holding on or being held.

The grappler, meanwhile, chooses each turn between:

- **Maintain** — keep the hold; nothing else happens this turn.
- **Squeeze** — a bare-handed strike against the held target, using the
  same Bare-Handed Damage table and armour `stops` as any unarmed strike.
  It ignores every defence the held figure has against being hit: its
  DEX-dodge, its shield, the Shield spell, Blur, Dodge and Defend.
- **Release** — a free action that ends the grapple immediately.

The hold takes nothing from the grappler's own defences. The held figure is
easier to hurt, and how much easier depends on who strikes it:

| What the held figure has | Against a Squeeze | Against anyone else |
| ------------------------ | ----------------- | ------------------- |
| The armour it wears | Its stops come off the damage | Its stops come off the damage |
| A shield | No help: it adds nothing to the Target Number and stops no damage | No help |
| Dodge or Defend, even one taken before the hold | No help | No help, against weapons or aimed spells |
| Its DEX-dodge | No help | Adds to the Target Number |
| The Shield spell, or Blur | No help | Works as usual |

A main-gauche counts as a shield here. If the blow is a Heavy Striking weapon's
against Heavy armour, take the shield's stops away first and halve what is left.

## Escaping

Struggling free uses the same roll as a plain HTH [Disengage](../special-combat-situations#disengaging)
(option `v`) — **roll 4d6 ≤ effective DEX** — success stands you up and
moves you to an adjacent empty hex; failure leaves you held. Heavy armour's
DEX penalty is already baked into effective DEX, so the same armour that
made you hard to grab in the first place also makes you slower to break
free of one — there's no separate penalty to track.

## The Six-Phase Turn

Grappling doesn't add phases; it changes what happens inside the existing
[six phases](../../turn-sequence):

| Phase | What changes for a grapple |
| ----- | --------------------------- |
| 1. Initiative | Rolled normally by both combatants — it decides action order in Phase 5, not whether the grapple holds. |
| 2. Renew Spells | A grappled caster can only renew a spell that needs no gestures (Spell Mastery 2+); anything else lapses. |
| 3. Initial Movement | Neither combatant moves — both are locked in place, side by side, until the grapple ends. |
| 4. Final Movement | Same as above — a grapple has no movement to yield or take. |
| 5. Actions | Grapple, Strike, Squeeze, Struggle Free, Strike Back, Hold Still, and Release are all resolved here, in adjDEX order, with the HTH +4 applying to both sides. |
| 6. Forced Retreat | Not available against — or to — a grappled figure; there's no hex to push someone into while you're holding them. Retreat becomes available again the turn after the grapple ends, however it ended: until then neither of the two forces a retreat or is forced into one. |
