/**
 * The battle log marks which rolls succeeded and who won initiative (#363).
 *
 * Spencer, reading battle 26, could not tell at a glance a failed roll from a
 * made one, or which of two initiative rolls won. The outcome word is green
 * and bold where the roll succeeded for the figure that made it, red and bold
 * where it failed, and nothing else on the line is.
 *
 * What only a browser proves: the words a turn appended live carries are the
 * ones a reload carries, the turn so far carries them too, and the colours
 * painted are a green and a red that read on the log's own ground. Which rolls
 * are expected to have won is worked out here from their stored dice, not from
 * the outcome the page was rendered from.
 */

const {
    test, expect, advanceTurn, createBattleViaSetup, TEST_ADMIN,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoJson } = require('./django');
const { rulingWords } = require('./rulings');
const { battleIdFromUrl } = require('./battle-turn');

/** The seed under which, of two figures, the AI's acts first and moves. */
const AI_MOVES_FIRST_SEED = 1;

/**
 * What each saved roll of a battle came to, from its dice, and who moved
 * first each turn.
 * @param {number} battleId
 * @returns {{won: string[], lost: string[], plain: string[], first: string[],
 *     actions: Object<string, string>}}
 *     The rolls' element ids, those with no target in ``plain``; ``first``
 *     holds each turn's first mover by name; ``actions`` sorts each line that
 *     says what a roll came to, a blow's or a cast's, as that roll is sorted.
 */
function rollFacts(battleId) {
    return readDjangoJson(`
import json
from battle.models import Battle
battle = Battle.objects.get(pk=${battleId})
names = dict(battle.combatants.values_list("pk", "display_name"))
facts = {"won": [], "lost": [], "plain": [], "first": [], "actions": {}}
for event in battle.events.all():
    stored = event.payload
    if "order" in stored:
        facts["first"].append(names[stored["order"][0]])
    if event.event_type == event.ACTION:
        rolled = stored.get("attack_roll", stored.get("casting_roll"))
        for sort in ("won", "lost"):
            if f"event-{rolled}" in facts[sort]:
                facts["actions"][f"event-{event.sequence}"] = sort
    if event.event_type != event.ROLL:
        continue
    if stored["target_number"] is None:
        sort = "plain"
    elif stored["specification"] == "1d20" and stored["faces"][0] in (1, 20):
        sort = "won" if stored["faces"][0] == 20 else "lost"
    elif stored["roll_under"]:
        sort = "won" if stored["total"] <= stored["target_number"] else "lost"
    else:
        sort = "won" if stored["total"] >= stored["target_number"] else "lost"
    facts[sort].append(f"event-{event.sequence}")
print("facts " + json.dumps(facts))
`, 'facts');
}

/**
 * The marks on the page's roll lines.
 * @param {import('@playwright/test').Page} page
 * @param {string} initiativeWon the words on the roll that won initiative
 * @returns {Promise<{won: string[], lost: string[], first: string[]}>} as
 *     rollFacts', the rolls that won initiative apart in ``first``, each by
 *     the figure its line opens with.
 */
async function rollMarks(page, initiativeWon) {
    return page.evaluate((wonWords) => {
        const marks = { won: [], lost: [], first: [] };
        document.querySelectorAll('#battle-log .event-roll').forEach((line) => {
            const words = [...line.querySelectorAll('.event-outcome')];
            if (words.length > 1) { throw new Error(`two marks on ${line.id}`); }
            if (!words.length) { return; }
            const [word] = words;
            if (word.textContent === wonWords) {
                marks.first.push(line.textContent.trim().split(' initiative ')[0]);
            } else {
                marks[word.classList.contains('is-won') ? 'won' : 'lost'].push(line.id);
            }
        });
        return marks;
    }, initiativeWon);
}

/** A marked roll's marks and facts, in one order whatever the log's. */
function sorted({ won, lost, first }) {
    return { won: [...won].sort(), lost: [...lost].sort(), first: [...first].sort() };
}

/** The computed colour of an element's text, as [red, green, blue]. */
async function inkOf(locator) {
    return locator.evaluate((element) => (
        getComputedStyle(element).color.match(/\d+/g).slice(0, 3).map(Number)
    ));
}

/** The computed font of an element's text. */
async function fontOf(locator) {
    return locator.evaluate((element) => getComputedStyle(element).fontFamily);
}

test.describe('The battle log marks how its rolls came out', () => {
    test('live and on reload, by the dice, with the initiative winner',
        async ({ adminPage }) => {
            const { initiative_won: initiativeWon } = rulingWords().battle_log;
            await createBattleViaSetup(adminPage, {
                name: uniqueName('E2E Log outcomes'),
                fighters: 3,
                seed: 42,
                controlMode: 'automatic',
            });
            const battleId = battleIdFromUrl(adminPage);
            for (let turn = 1; turn <= 4; turn += 1) {
                await advanceTurn(adminPage);
                await expect(adminPage.locator(`.turn-group[data-turn="${turn}"]`))
                    .toBeVisible();
            }
            const facts = rollFacts(battleId);
            // The premise: the seed rolls a success, a failure and damage.
            expect(facts.won.length).toBeGreaterThan(0);
            expect(facts.lost.length).toBeGreaterThan(0);
            expect(facts.plain.length).toBeGreaterThan(facts.first.length);
            expect(facts.first).toHaveLength(4);

            expect(sorted(await rollMarks(adminPage, initiativeWon))).toEqual(sorted(facts));
            await adminPage.reload();
            expect(sorted(await rollMarks(adminPage, initiativeWon))).toEqual(sorted(facts));

            // With the dice hidden, the lines that say what they came to
            // still say it in the mark, and they are the only marks left.
            expect(new Set(Object.values(facts.actions))).toEqual(new Set(['won', 'lost']));
            const dice = adminPage.locator('#battle-log-dice');
            await dice.uncheck();
            await expect(adminPage.locator(`#${facts.won[0]}`)).toBeHidden();
            const left = await adminPage.locator('#battle-log .event-outcome:visible')
                .evaluateAll((words) => Object.fromEntries(words.map((word) => [
                    word.closest('[id]').id,
                    word.classList.contains('is-won') ? 'won' : 'lost',
                ])));
            expect(left).toEqual(facts.actions);
            await dice.check();

            // Green and red, bold, on the word alone.
            const won = adminPage.locator(`#${facts.won[0]} .event-outcome`);
            const lost = adminPage.locator(`#${facts.lost[0]} .event-outcome`);
            const [wonRed, wonGreen] = await inkOf(won);
            const [lostRed, lostGreen] = await inkOf(lost);
            expect(wonGreen).toBeGreaterThan(wonRed);
            expect(lostRed).toBeGreaterThan(lostGreen);
            for (const word of [won, lost]) {
                const weight = await word.evaluate(
                    (element) => Number(getComputedStyle(element).fontWeight)
                );
                expect(weight).toBeGreaterThanOrEqual(700);
                // In the page's face, whose bold is drawn: the rolls' own
                // has none on many a Mac, and the weight alone would not say.
                expect(await fontOf(word)).toBe(await fontOf(adminPage.locator('body')));
            }
            for (const [id, word] of [[facts.won[0], won], [facts.lost[0], lost]]) {
                expect(await inkOf(adminPage.locator(`#${id}`)))
                    .not.toEqual(await inkOf(word));
            }
        });

    test('in the turn so far, before the turn is saved', async ({ adminPage }) => {
        const seeded = readDjangoJson(`
import json
from django.contrib.auth import get_user_model
from battle import control
from battle.services import create_battle, set_combatant_control_mode
owner = get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)})
battle = create_battle(owner, name=${JSON.stringify(uniqueName('E2E So far outcomes'))}, count=2, seed=${AI_MOVES_FIRST_SEED})
seated, ai = battle.combatants.order_by("pk")
set_combatant_control_mode(battle.pk, seated.pk, control.MANUAL)
print("seeded " + json.dumps({"battle": battle.pk, "ai": ai.display_name}))
`, 'seeded');
        await adminPage.goto(`/tarmar/battles/${seeded.battle}/`);
        await advanceTurn(adminPage);
        const marked = adminPage.locator('#battle-turn-so-far .event-roll', {
            has: adminPage.locator('.event-outcome.is-won'),
        });
        const { initiative_won: initiativeWon } = rulingWords().battle_log;
        // The AI's figure moved first, so the initiative is its.
        const aiWon = async () => {
            await expect(marked.filter({ hasText: initiativeWon })).toHaveCount(1);
            await expect(marked.filter({ hasText: initiativeWon }))
                .toContainText(`${seeded.ai} initiative`);
        };
        await aiWon();
        await adminPage.reload();
        await aiWon();
    });

    test('a classic log, whose engine hands over text alone, is unmarked',
        async ({ adminPage }) => {
            await createBattleViaSetup(adminPage, {
                name: uniqueName('E2E Classic outcomes'),
                fighters: 2,
                seed: 4242,
                rulesProfile: 'classic-melee',
                controlMode: 'automatic',
            });
            const log = adminPage.locator('#battle-log');
            for (let turn = 1; turn <= 3; turn += 1) {
                await advanceTurn(adminPage);
                await expect(log.locator(`.turn-group[data-turn="${turn}"]`)).toBeVisible();
            }
            await expect(log.locator('.event-info').first()).toBeVisible();
            await expect(log.locator('.event-outcome')).toHaveCount(0);
            await adminPage.reload();
            await expect(log.locator('.event-info').first()).toBeVisible();
            await expect(log.locator('.event-outcome')).toHaveCount(0);
        });
});
