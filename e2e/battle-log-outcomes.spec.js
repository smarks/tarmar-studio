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
 * A seed whose six classic figures include casters, and the turns in which
 * its lines tell of every outcome the classic engine sends (#371).
 */
const CASTERS_SEED = 3;
const CASTERS_TURNS = 8;

/**
 * A classic battle, its first figure the admin's to play where asked.
 * @param {{count: number, seed: number, seatFirst?: boolean}} wanted
 * @returns {{battle: number, key: string}} The battle's id, and the key its
 *     waiting turn keeps the turn so far under.
 */
function classicBattle({ count, seed, seatFirst = false }) {
    return readDjangoJson(`
import json
from django.contrib.auth import get_user_model
from battle import control
from battle.persistence import CLASSIC_PROFILE
from battle.profiles import EVENTS_SO_FAR_KEY
from battle.services import create_battle, set_combatant_control_mode
owner = get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)})
battle = create_battle(owner, name=${JSON.stringify(uniqueName('E2E Classic outcomes'))}, count=${count}, seed=${seed}, rules_profile=CLASSIC_PROFILE)
if ${seatFirst ? 'True' : 'False'}:
    set_combatant_control_mode(battle.pk, battle.combatants.order_by("pk").first().pk, control.MANUAL)
print("seeded " + json.dumps({"battle": battle.pk, "key": EVENTS_SO_FAR_KEY}))
`, 'seeded');
}

/**
 * The outcomes a classic battle's stored lines carry, and which the installed
 * engine sends: none, for one from before outcomes.
 * @param {number} battleId
 * @returns {{sends: string[], outcomes: Object<string, string>}} ``outcomes``
 *     by the line's element id.
 */
function classicFacts(battleId) {
    return readDjangoJson(`
import importlib.util, json
from battle.models import Battle
module = "tarmar_engine.classic.log_line"
sends = []
if importlib.util.find_spec(module):
    sends = list(importlib.import_module(module).OUTCOMES)
events = Battle.objects.get(pk=${battleId}).events.all()
outcomes = {f"event-{event.sequence}": event.payload["outcome"] for event in events if "outcome" in event.payload}
print("classic " + json.dumps({"sends": sends, "outcomes": outcomes}))
`, 'classic');
}

/**
 * What each saved roll of a battle came to, from its dice, and who moved
 * first each turn.
 * @param {number} battleId
 * @returns {{won: string[], lost: string[], plain: string[], first: string[],
 *     actions: Object<string, string>, names: string[]}}
 *     The rolls' element ids, those with no target in ``plain``; ``first``
 *     holds each turn's first mover by name; ``actions`` sorts each line that
 *     says what a roll came to, a blow's or a cast's, as that roll is sorted;
 *     ``names`` holds every figure's.
 */
function rollFacts(battleId) {
    return readDjangoJson(`
import json
from battle.models import Battle
battle = Battle.objects.get(pk=${battleId})
names = dict(battle.combatants.values_list("pk", "display_name"))
facts = {"won": [], "lost": [], "plain": [], "first": [], "actions": {}, "names": list(names.values())}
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
 * @param {string[]} names the battle's figures
 * @returns {Promise<{won: string[], lost: string[], first: string[]}>} as
 *     rollFacts', the rolls that won initiative apart in ``first``, each by
 *     the figure its line opens with.
 */
async function rollMarks(page, initiativeWon, names) {
    return page.evaluate(([wonWords, figures]) => {
        const marks = { won: [], lost: [], first: [] };
        document.querySelectorAll('#battle-log .event-roll').forEach((line) => {
            const words = [...line.querySelectorAll('.event-outcome')];
            if (words.length > 1) { throw new Error(`two marks on ${line.id}`); }
            if (!words.length) { return; }
            const [word] = words;
            if (word.textContent === wonWords) {
                // The longest name that fits: "Dire Wolf 2", not "Dire Wolf".
                marks.first.push(
                    figures
                        .filter((name) => line.textContent.trim().startsWith(`${name} `))
                        .sort((one, other) => other.length - one.length)[0]
                );
            } else {
                marks[word.classList.contains('is-won') ? 'won' : 'lost'].push(line.id);
            }
        });
        return marks;
    }, [initiativeWon, names]);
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

            expect(sorted(await rollMarks(adminPage, initiativeWon, facts.names))).toEqual(sorted(facts));
            await adminPage.reload();
            expect(sorted(await rollMarks(adminPage, initiativeWon, facts.names))).toEqual(sorted(facts));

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
                // In the page's face, whose bold is drawn: a monospaced one
                // has none on many a Mac, and the weight alone would not say.
                expect(await fontOf(word)).toBe(await fontOf(adminPage.locator('body')));
            }
            for (const [id, word] of [[facts.won[0], won], [facts.lost[0], lost]]) {
                expect(await inkOf(adminPage.locator(`#${id}`)))
                    .not.toEqual(await inkOf(word));
            }
        });

    test('at the words of the line after a roll, with none added', async ({ adminPage }) => {
        // As the engine stores them from the release that says how the roll
        // came out beside the line; a battle seldom comes to either.
        const { battle: battleId, won, lost } = readDjangoJson(`
import json
from django.contrib.auth import get_user_model
from battle.models import BattleEvent
from battle.services import create_battle
owner = get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)})
battle = create_battle(owner, name=${JSON.stringify(uniqueName('E2E Told outcomes'))}, count=2, seed=3)
name = battle.combatants.order_by("pk").first().display_name
last = battle.events.order_by("-sequence").values_list("sequence", flat=True).first() or 0
lines = {}
for place, (key, told, outcome) in enumerate([
    ("won", "but keeps their feet", "keeps their feet"),
    ("lost", "and falls", "falls"),
], start=1):
    event = BattleEvent.objects.create(
        battle=battle, turn=1, phase=1, sequence=last + place, event_type=BattleEvent.STATUS,
        message=f"{name} has no retreat hex {told}", actor=name,
        payload={"purpose": "retreat save", "outcome": outcome},
    )
    lines[key] = {"id": f"event-{event.sequence}", "message": event.message}
print("seeded " + json.dumps({"battle": battle.pk, **lines}))
`, 'seeded');
        await adminPage.goto(`/tarmar/battles/${battleId}/`);
        const { told_won: saidWon, told_lost: saidLost } = rulingWords().battle_log;
        for (const [line, said, mark] of [
            [won, saidWon, 'is-won'], [lost, saidLost, 'is-lost'],
        ]) {
            const shown = adminPage.locator(`#${line.id}`);
            await expect(shown).toHaveText(line.message);
            await expect(shown.locator(`.event-outcome.${mark}`))
                .toHaveText(said['retreat save'][0]);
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
                .toContainText(`${seeded.ai} `);
        };
        await aiWon();
        await adminPage.reload();
        await aiWon();
    });

    test('a classic log marks the lines its engine sends an outcome with, and no other',
        async ({ adminPage }) => {
            const { battle: battleId } = classicBattle({ count: 6, seed: CASTERS_SEED });
            await adminPage.goto(`/tarmar/battles/${battleId}/`);
            const log = adminPage.locator('#battle-log');
            for (let turn = 1; turn <= CASTERS_TURNS; turn += 1) {
                await advanceTurn(adminPage);
                await expect(log.locator(`.turn-group[data-turn="${turn}"]`)).toBeVisible();
            }
            const { sends, outcomes } = classicFacts(battleId);
            // An engine from before outcomes sends none, and its log is plain.
            expect(new Set(Object.values(outcomes)))
                .toEqual(new Set(sends));
            const { classic_outcomes: said } = rulingWords().battle_log;

            const marks = async () => {
                const shown = await log.locator('.battle-event').evaluateAll((lines) =>
                    lines.filter((line) => line.querySelector('.event-outcome'))
                        .map((line) => {
                            const word = line.querySelector('.event-outcome');
                            return [line.id, word.textContent, word.classList.contains('is-won')];
                        }));
                expect(shown.map(([id]) => id).sort()).toEqual(Object.keys(outcomes).sort());
                for (const [id, word, won] of shown) {
                    expect(said[outcomes[id]], id).toContain(word);
                    expect(won, id).toBe(['hits', 'success'].includes(outcomes[id]));
                }
                return shown;
            };
            await expect(log.locator('.event-info').first()).toBeVisible();
            const live = await marks();
            await adminPage.reload();
            await expect(log.locator('.event-info').first()).toBeVisible();
            expect(await marks()).toEqual(live);
        });

    test('a classic turn so far marks a line handed over at the pause',
        async ({ adminPage }) => {
            const { battle: battleId, key } = classicBattle({
                count: 2, seed: AI_MOVES_FIRST_SEED, seatFirst: true,
            });
            await adminPage.goto(`/tarmar/battles/${battleId}/`);
            await advanceTurn(adminPage);
            const soFar = adminPage.locator('#battle-turn-so-far');
            await expect(soFar.locator('.event-info').first()).toBeVisible();
            // The AI only moves before the player, and a move rolls nothing.
            // So the outcome is put on a stored line as the engine sends it.
            const message = readDjangoJson(`
import json
from battle.models import Battle
battle = Battle.objects.get(pk=${battleId})
line = next(event for event in battle.pending_input_json["${key}"] if event["event_type"] == "info")
line["payload"] = {"outcome": "misses"}
battle.save(update_fields=["pending_input_json"])
print("line " + json.dumps(line["message"]))
`, 'line');
            await adminPage.reload();
            const { classic_outcomes: said } = rulingWords().battle_log;
            const marked = soFar.locator('.event-info', {
                has: adminPage.locator('.event-outcome.is-lost'),
            });
            await expect(marked).toHaveCount(1);
            await expect(marked).toContainText(`${message} — ${said.misses[0]}`);
        });
});
