/**
 * A board for aiming a spell (#365, #368): the generated wizard at the centre
 * with the given spells, a friend on the next hex east, and a foe beside the
 * friend, so that one empty hex touches all three. Nobody but the wizard can
 * move, and the friend and the foe stand where they are put when it casts.
 */

const { readDjangoShell, runDjangoShell } = require('./django');

/** The empty hex beside the wizard, the friend and the foe. */
const BESIDE_ALL_THREE = [1, -1];
/** Where the friend and the foe stand; the wizard is at [0, 0]. */
const FRIEND_AT = [1, 0];
const FOE_AT = [2, -1];
/** A hex the wizard may Shift to when the one beside him faces him. */
const SHIFT_TO = [0, 1];
/** A hex beside that one, and two from the wizard. */
const PAST_THE_SHIFT = [0, 2];

/**
 * @param {number} battleId - a started battle of the wizard and two fighters
 * @param {{spells?: string[], foeHexes?: number, names?: {friend: string,
 *     foe: string}, befriended?: boolean, engaged?: boolean}} [options] - the wizard's spells,
 *     by their catalog keys, how many hexes the foe covers, what the other
 *     two are called, their own names unless given, and whether the one
 *     beside him is a friend, or false for a second foe; engaged turns that
 *     foe to face him, so that he may Shift a hex before he casts, to
 *     SHIFT_TO or its like on the other side
 * @returns {{wizard: object, friend: object, foe: object}} each figure's
 *     `id` and `name`
 */
function placeToAim(
    battleId,
    {
        spells = ['fire_missile', 'fire_ball', 'heal', 'shield'], foeHexes = 1, names = {},
        befriended = true, engaged = false,
    } = {}
) {
    const output = readDjangoShell(`
import json
from battle.models import Battle
from battle.persistence import dump_state, load_state
battle = Battle.objects.get(pk=${battleId})
state = load_state(battle.state_json, battle.rules_profile)
wizard = next(figure for figure in state.combatants if figure.spells)
friend, foe = [figure for figure in state.combatants if figure is not wizard]
wizard.position = (0, 0)
wizard.spells = ${JSON.stringify(spells)}
wizard.spell_skill_levels = dict.fromkeys(wizard.spells, 3)
wizard.mana = wizard.max_mana = 12
wizard.team = "The wizard's side"
friend.team = wizard.team if ${befriended ? 'True' : 'False'} else foe.team
if ${engaged ? 'True' : 'False'}:
    friend.team = foe.team
    friend.facing = 3
friend.position = tuple(${JSON.stringify(FRIEND_AT)})
foe.position = tuple(${JSON.stringify(FOE_AT)})
foe.size_hexes = ${foeHexes}
names = json.loads(${JSON.stringify(JSON.stringify(names))})
friend.name = names.get("friend", friend.name)
foe.name = names.get("foe", foe.name)
for figure in (friend, foe):
    figure.move_walk = figure.move_jog = figure.move_run = figure.move_sprint = 0
battle.state_json = dump_state(state)
battle.save(update_fields=["state_json"])
print("PLACED " + json.dumps({
    role: {"id": figure.combatant_id, "name": figure.name}
    for role, figure in (("wizard", wizard), ("friend", friend), ("foe", foe))
}))
`);
    return JSON.parse(output.match(/^PLACED (.*)$/m)[1]);
}

/**
 * Take a spell from the wizard, as of the next menu made for it.
 * @param {number} battleId
 * @param {string} spell - its catalog key
 */
function takeSpellAway(battleId, spell) {
    runDjangoShell(`
from battle.models import Battle
from battle.persistence import dump_state, load_state
battle = Battle.objects.get(pk=${battleId})
state = load_state(battle.state_json, battle.rules_profile)
wizard = next(figure for figure in state.combatants if figure.spells)
wizard.spells = [known for known in wizard.spells if known != ${JSON.stringify(spell)}]
battle.state_json = dump_state(state)
battle.save(update_fields=["state_json"])
`);
}

module.exports = {
    BESIDE_ALL_THREE, FRIEND_AT, FOE_AT, PAST_THE_SHIFT, SHIFT_TO, placeToAim, takeSpellAway,
};
