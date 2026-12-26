/**
 * The GM chat's sessions and turns, as the specs seed, stub and play them.
 *
 * A seeding script run through the Django shell prints ``SESSION <id>`` for
 * the session it made; a stubbed stream answers a turn with the frames
 * gm_stream sends; a played turn is sent from the chat's input and waited on
 * until its reply is in and the turn is saved.
 */

const { expect } = require('@playwright/test');
const { runDjangoShell } = require('./django');
const { specAccountsScript } = require('./accounts');
const { battleIdFromPath } = require('./battle-turn');

/**
 * The session id a seeding script printed as ``SESSION <id>``.
 *
 * @param {string} output - what the script printed
 * @returns {string}
 */
function sessionIdFrom(output) {
    const match = output.match(/SESSION (\d+)/);
    expect(match, `no session id in: ${output}`).not.toBeNull();
    return match[1];
}

/**
 * A stubbed stream's body: one SSE token frame and a done frame, as gm_stream
 * would send them.
 *
 * @param {string} fullResponse - the reply's whole text
 * @param {object} [doneFields] - what else the done frame carries, such as
 *     the turn's ``notices`` or the ``session_id`` it was saved to
 * @returns {string}
 */
function sseBody(fullResponse, doneFields = {}) {
    return [
        `data: ${JSON.stringify({ token: fullResponse })}`,
        '',
        `data: ${JSON.stringify({ done: true, full_response: fullResponse, ...doneFields })}`,
        '',
        '',
    ].join('\n');
}

/**
 * Send ``message`` and wait for this turn's own reply to hold ``replyText``,
 * then for the turn to be saved: ``.last()`` alone would match the previous
 * turn's reply. Send comes back only once the stream has closed, after the
 * done frame the server sends once the turn is saved (issue #910).
 *
 * @param {import('@playwright/test').Page} page
 * @param {string} message
 * @param {string} [replyText] - words the reply holds: by default the fake
 *     model's quiet reply (e2e/fake-ollama.js)
 */
async function sendAndAwaitSavedReply(page, message, replyText = 'nothing stirs') {
    const replies = page.locator('.message.assistant');
    const before = await replies.count();
    await page.fill('#user-input', message);
    await page.click('#send-btn');
    await expect(replies.nth(before)).toContainText(replyText, { timeout: 30000 });
    await expect(page.locator('#send-btn')).toBeEnabled({ timeout: 30000 });
}

/**
 * The Django shell lines that finish every running turn of these accounts,
 * the stand-ins a spec started so the server would count them.
 *
 * @param {{username: string}[]} accounts
 * @returns {string}
 */
function finishRunningTurnsScript(accounts) {
    const usernames = JSON.stringify(accounts.map((account) => account.username));
    return `
from gm.models import GMTurnRecord
GMTurnRecord.objects.filter(
    user__username__in=${usernames}, outcome=GMTurnRecord.OUTCOME_RUNNING
).update(outcome=GMTurnRecord.OUTCOME_ERROR, error="e2e: a spec's stand-in turn")
`;
}

/**
 * The Django shell lines that print how many turns of these accounts are
 * still running, as ``RUNNING_TURNS <count>``, for readDjangoJson. A turn's
 * record leaves "running" only once its history is saved, so a count of 0
 * means each reply is in its session.
 *
 * @param {{username: string}[]} accounts
 * @returns {string}
 */
function runningTurnsScript(accounts) {
    const usernames = JSON.stringify(accounts.map((account) => account.username));
    return `
from gm.models import GMTurnRecord
print("RUNNING_TURNS", GMTurnRecord.objects.filter(
    user__username__in=${usernames}, outcome=GMTurnRecord.OUTCOME_RUNNING
).count())
`;
}

/**
 * The Django shell lines that make each of these accounts a GM player with
 * no sessions: the accounts made afresh (specAccountsScript, which reads each
 * one's ``dm``), then every GM session they hold deleted. A spec runs them
 * before each test, so a turn starts from an empty chat whatever an earlier
 * test or a killed run left behind.
 *
 * The loop leaves ``user`` at the last account; a spec that seeds more reads
 * each account back by username.
 *
 * @param {{username: string, password: string, dm?: boolean}[]} accounts
 * @returns {string}
 */
function freshGmPlayersScript(accounts) {
    const usernames = JSON.stringify(accounts.map((account) => account.username));
    return `${specAccountsScript(accounts)}
from gm.models import GMSession
GMSession.objects.filter(user__username__in=${usernames}).delete()
`;
}

/**
 * Seed a character for ``ownerUsername`` who comes onto the board past any
 * survival save (issue #750): a fight starts from the record's pools (#751),
 * so the engine's own phase 6 kills them on their first turn.
 *
 * @param {string} ownerUsername
 * @param {string} name
 */
function seedDyingCharacter(ownerUsername, name) {
    runDjangoShell(`
from django.contrib.auth import get_user_model
from characters.models import Character

owner = get_user_model().objects.get(username=${JSON.stringify(ownerUsername)})
character = Character.objects.create(
    user=owner, name=${JSON.stringify(name)},
    strength=12, dexterity=12, intelligence=12, wisdom=12, constitution=12,
    charisma=12, appearance_roll='3', height_roll='3', weight_roll='3',
    fatigue_roll=7,
)
character.fatigue_damage = character.fatigue + 5
character.body_damage = character.body + 200
character.save()
`);
}

/**
 * Stand the foes of the session's fight where the fight opens them, far from
 * the party (#528). The server draws a fight's seed itself and no request
 * header pins it, so a wolf that reaches the party on the first turn could
 * down a figure the spec goes on to read as standing.
 *
 * @param {import('@playwright/test').Page} page - a session page showing the fight
 */
async function holdTheFoes(page) {
    const href = await page.locator('.gm-battle-name a').getAttribute('href');
    runDjangoShell(`
from battle import profiles
from battle.models import Battle
from battle.persistence import dump_state
from gm.fight import FOE_TEAM
battle = Battle.objects.get(pk=${battleIdFromPath(href)})
state = profiles.for_battle(battle).load(battle.state_json)
for foe in state.combatants:
    if foe.team == FOE_TEAM:
        foe.move_walk = foe.move_jog = foe.move_run = foe.move_sprint = 0
battle.state_json = dump_state(state)
battle.save(update_fields=["state_json"])
`);
}

module.exports = {
    sessionIdFrom,
    holdTheFoes,
    sseBody,
    sendAndAwaitSavedReply,
    finishRunningTurnsScript,
    runningTurnsScript,
    freshGmPlayersScript,
    seedDyingCharacter,
};
