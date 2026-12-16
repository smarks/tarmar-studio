/**
 * A fight one turn from the end of battle 26 (tarmar-studio #366): a wizard
 * whose own Runaway is about to take the last of their mana, with most of
 * their Fatigue and Body left, so their gauges are long when they fall.
 */

const { TEST_ADMIN } = require('./fixtures');
const { readDjangoJson } = require('./django');
const { LONG_NAME } = require('./battle-windows');

/**
 * Put that fight on the board for the signed-in Game Master. The next Advance
 * ends it, by the engine's own rules: the drain, the fall and the winner are
 * the turn's, and only the Runaway's beginning is written here, after an
 * initiative like any turn's: it ties the log's names to the figures.
 * @param {string} name - the battle's name
 * @param {{winnerPlayed?: boolean, player?: string, linesBefore?: number, longNames?: boolean}} [fight]
 *     ``winnerPlayed``: a person decides for the winner, so the turn that ends
 *     the fight first waits on them, the loser already down; ``player``: the
 *     account that person signs in with, not the Game Master's; ``linesBefore``:
 *     how many lines the log has from before the fight; ``longNames``: near
 *     the longest a figure may have
 * @returns {{battle: number, session: number, winner: string, loser: string,
 *     spell: string, pools: string[]}}
 *     The battle, a Games Master session it is the fight of, its figures, and
 *     the loser's gauges as their card will print them.
 */
function seedRunawayEnding(name, {
    winnerPlayed = false, player = '', linesBefore = 0, longNames = false,
} = {}) {
    const surname = longNames ? ` ${LONG_NAME}` : '';
    const loserName = `Tamor Stonemead${surname}`;
    const winnerName = `Doris Coldwater${surname}`;
    return readDjangoJson(`
import json
from django.contrib.auth import get_user_model
from battle import control
from battle.log_lines import spell_name
from battle.magic_rules import magic_rules
from battle.models import Battle, BattleEvent
from battle.services import create_battle, rename_combatant, set_combatant_control_mode
from gm.models import GMSession
owner = get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)})
battle = create_battle(owner, name=${JSON.stringify(name)}, count=2, seed=5, archetypes=("wizard",))
loser, winner = battle.combatants.order_by("pk")
loser_name, winner_name = ${JSON.stringify(loserName)}, ${JSON.stringify(winnerName)}
rename_combatant(battle.pk, loser.pk, loser_name)
rename_combatant(battle.pk, winner.pk, winner_name)
if ${winnerPlayed ? 'True' : 'False'}:
    set_combatant_control_mode(battle.pk, winner.pk, control.MANUAL)
player = get_user_model().objects.filter(username=${JSON.stringify(player)}).first()
if player:
    battle.combatants.filter(pk=winner.pk).update(player=player)
battle.refresh_from_db()
state = battle.state_json
entry = next(e for e in state["combatants"] if e["combatant_id"] == loser.pk)
spell, cost = "fire_missile", 2
drain = magic_rules().runaway.drain(cost)
entry.update(
    fatigue=14, max_fatigue=46, body=25 + drain - 1, max_body=31, mana=1,
    runaway={"spell_key": spell, "original_cost": cost, "turns_running": 0, "caught_from": None},
)
for line in range(${linesBefore}):
    BattleEvent.objects.create(
        battle=battle, turn=0, phase=5, sequence=state["next_sequence"],
        event_type=BattleEvent.INFO, message=f"Line {line} from before the fight",
    )
    state["next_sequence"] += 1
for actor, payload, message in (
    (loser_name, {"purpose": "initiative", "total": 4}, f"{loser_name} initiative 1d6: [4] = 4"),
    (winner_name, {"purpose": "initiative", "total": 3}, f"{winner_name} initiative 1d6: [3] = 3"),
    ("", {"order": [loser.pk, winner.pk]}, f"Movement order: {loser_name}, {winner_name}"),
):
    BattleEvent.objects.create(
        battle=battle, turn=0, phase=1, sequence=state["next_sequence"],
        event_type=BattleEvent.ROLL if actor else BattleEvent.INFO,
        actor=actor, payload=payload, message=message,
    )
    state["next_sequence"] += 1
BattleEvent.objects.create(
    battle=battle, turn=0, phase=5, sequence=state["next_sequence"],
    event_type=BattleEvent.STATUS, actor=loser_name,
    payload={"runaway_begins": True, "spell": spell, "original_cost": cost},
    message=f"{spell_name(spell)} runs away and will feed on {loser_name} each turn",
)
state["next_sequence"] += 1
Battle.objects.filter(pk=battle.pk).update(state_json=state)
session = GMSession.objects.create(user=owner, name=battle.name, battle=battle)
print("made " + json.dumps({
    "battle": battle.pk, "session": session.pk, "spell": spell_name(spell),
    "winner": winner_name, "loser": loser_name,
    "pools": ["fatigue 14/46", "body 25/31"],
}))
`, 'made');
}

module.exports = { seedRunawayEnding };
