/**
 * E2E test for pushing mana into a cast (issue #960).
 *
 * The default canon's magic rules (the public configuration) offer Push for a
 * damage spell, rolled against INT with a cap of three pushed mana and a
 * Channel that leaves room past that cap. What only a real browser proves:
 * the seated wizard's spell stage offers the push as a control beside the
 * cast, under a label naming the wizard's Channel, listing exactly the amounts
 * the engine put on the menu with none picked; picking one and taking the
 * action sends it; and the turn's log carries the pushed cast, its Control
 * Roll and that roll's outcome.
 *
 * Under the Tarmar canon the same generated wizard is offered the push its
 * Channel allows past Fire Missile's cost (tarmar-studio #196): the spec
 * reads the wizard's Channel, the spell's cost and the most the engine lets
 * it push from the running server, checks the Channel is no more than the
 * cost, so that with the cost counted against Channel nothing could be
 * pushed, and that the stage offers exactly the amounts the server gives,
 * under a label naming that Channel; then it pushes the most and the log
 * carries the pushed cast. The numbers are the canon's.
 *
 * Borrowing (tarmar-engine #28), in the second test: the same wizard, its
 * pool emptied before the turn, is short of mana for every spell. Under the
 * default canon the stage still opens, Fire Missile offers a borrowing
 * control listing exactly the copies the engine put on the menu (no plain
 * cast), and borrowing the mana it lacks logs the borrowed cast and its
 * debt roll against WIS. Under the Tarmar canon the spec pins that the
 * control lists exactly the borrowing copies the menu holds, which it reads
 * from the server, and that the debt roll is logged; why, and the numbers,
 * are the canon's.
 *
 * A failed Debt Roll (tarmar-studio #190), in the third and fourth tests,
 * one for the canon's first band that takes a pool and one for its last,
 * open-ended band. Before the turn the Django shell empties the wizard's
 * pool and dry-runs the turn exactly as the server will, with the wizard's
 * borrowing Fire Missile recorded, to read the Debt Roll's natural total off
 * the fixed seed. It then sets the wizard's WIS (and, where WIS would fall
 * below 1, Debt it already owes) so that total misses by the band's lowest
 * margin, and dry-runs again to check the band. WIS feeds nothing rolled
 * before the Debt Roll, so the real turn rolls the same total; the log
 * assertions check that. Under either canon the log then names the band, its
 * cost is in the failure line and in a cost line of its own when it takes a
 * pool, and a band that is a Runaway starts one. The spec names no band,
 * pool or number: each is read from the canon.
 *
 * Runaway (tarmar-engine #30), in the fifth test. Under the default canon
 * the turns' seed is pinned so the wizard's Fire Missile, pushed by two, is
 * a Runaway on its Control Roll's automatic total: the roster card shows it
 * running, the next turn's Renew Spells phase drains the wizard's mana, and
 * the wizard takes the anchor the menu offers, whose roll holds and ends it.
 * Under the Tarmar canon, whose turns the spec pins no seed for, the Runaway
 * is started on the board before the turn, and the spec pins only that the card
 * shows it, the wizard's own anchor is the AI's pick, and the drain and the
 * anchor roll are logged; the numbers are the canon's.
 *
 * Counterspell (tarmar-engine #31), in the sixth test: two seated wizards,
 * the test user's and the Game Master's, face each other. The test user's
 * counters the Game Master's with a commitment the counter control offers,
 * and the Game Master's casts Fire Missile at it. Under the default canon the
 * turns' seed is pinned so the defender wins the opposed roll: the log reads
 * the declaration, both totals and the result, and the caster's card shows
 * the spell standing countered. The next turn the caster presses it again,
 * the stage marking the cast as such, and the defender lets it through by
 * doing something else: the contest ends unopposed and the casting roll is
 * made. Under the Tarmar canon the spec pins only what its rulings give: the
 * test user's wizard may counter the enemy caster, the AI's pick is never a
 * counter, the commitments rise one mana at a time, and the opposed roll
 * and its result are logged; the numbers are the canon's.
 *
 * A casting roll's failing totals (tarmar-engine #46), in the seventh and
 * eighth tests. The spec reads the loaded canon's casting_failure block
 * through the Django shell and names no total of its own, so it asserts the
 * same under either canon: the wizard's plain Fire Missile fails when its
 * total is over the attribute or at or above the floor, and the wizard's
 * pool, as the roster card shows it, changes exactly when the cast succeeds
 * or the total is one the block says spends the mana. Under the default
 * canon the turns' seeds are pinned so one cast lands on the floor itself,
 * a failure that spends the mana, and the other on a total over the floor
 * that the block does not name, a failure that keeps it; the spec checks
 * each landed where it was meant to.
 *
 * Every die is pinned. The battle's seed fixes the turn's rolls and the
 * opponent; the wizard is generated on the claim, so that one request names
 * its dice (X-E2E-Dice-Seed, e2e/dice.js). The seeds were chosen, by
 * running the turn on the started battle for each seed, so the casting roll
 * succeeds under the default canon's fumble floor and the Control Roll (or
 * the debt roll) is made, and in the seventh and eighth tests so it fails; the
 * log assertions are what prove the pin took.
 */

const {
    test, expect, TEST_USER, loginAs, submitPassphrase, createBattleViaSetup, battleRowOnList,
    loadedCanon, DEFAULT_CANON, escaped,
    advanceTurn,
    confirmTurn,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { battleWord, chosenBy, rulingWords } = require('./rulings');
const { diceCameUp, diceTotal, madeTotal, neededOn, rollLines } = require('./roll-lines');
const { filledSentence } = require('./sentences');
const { startCoverage, stopCoverage } = require('./coverage');
const {
    BATTLE_SEED, PUSH_TURNS_SEED, WIZARD_SEED, pinTheTurns, claimAWizard, openTheWizardsStage, stageSpell,
} = require('./wizard-stage');
const { readDjangoJson, readDjangoShell, runDjangoShell } = require('./django');
const { menuWords, menuLine, sentencePattern } = require('./turn-menu');
const { battleIdFromUrl, optionRow } = require('./battle-turn');
// The page's own sign writer: a pushed amount is shown signed (#342).
const { formatSigned } = require('../static/js/api.js');

/**
 * The turns' seed for the Runaway branch (tarmar-engine #30), set after the
 * battle starts: turn 1's Control Roll is an 18 and turn 2's anchor roll
 * holds, under the default canon.
 */
const RUNAWAY_TURNS_SEED = 502;
/**
 * The casting failure tests (tarmar-engine #46): each pins the turns' seed,
 * set after the battle starts, and says which of the loaded block's cases its
 * turn 1 casting roll lands in under the default canon. The checks are the
 * block's own, so they hold under any canon; only `landsOn` is default-canon.
 */
const CASTING_FAILURE_CASES = [
    {
        title: 'a casting roll at the fumble floor fails and spends the mana',
        seed: 10,
        landsOn: (total, block) => total === block.fumble_floor,
    },
    {
        title: 'a casting roll past the floor that no total names fails and keeps the mana',
        seed: 5,
        landsOn: (total, block) => total > block.fumble_floor
            && !block.mana_lost_totals.includes(total),
    },
];
/** The Game Master's claim's seed: the caster's attributes. */
const CASTER_SEED = 23;
/**
 * The turns' seed for the Counterspell branch (tarmar-engine #31), set after
 * the battle starts: turn 1's opposed roll goes to the defender under the
 * default canon.
 */
const COUNTER_TURNS_SEED = 1;
/** The commitment the defender picks under the default canon. */
const COUNTER_MANA = 4;

/**
 * Empty the battle's wizard's mana pool, before the turn it decides in.
 *
 * @param {number} battleId
 */
function emptyTheWizardsPool(battleId) {
    runDjangoShell(`
from battle.models import Battle
from battle.persistence import dump_state, load_state
battle = Battle.objects.get(pk=${battleId})
state = load_state(battle.state_json, battle.rules_profile)
for figure in state.combatants:
    if figure.spells:
        figure.mana = 0
battle.state_json = dump_state(state)
battle.save(update_fields=["state_json"])
`);
}

/** Which of the loaded canon's Debt Roll bands each failed-debt test lands in. */
const DEBT_BAND_CASES = [
    { title: 'first band that takes a pool', band: 'first_costed' },
    { title: 'last, open-ended band', band: 'last' },
];

/**
 * Before the turn, empty the battle's wizard's pool and set its Debt Roll to
 * miss by the chosen band's lowest margin. The turn is dry-run in the shell
 * as the server runs it (the same roller, the same decider, the wizard's
 * borrowing Fire Missile recorded as the stage's first borrowing copy), so
 * the fixed seed's Debt Roll total and target are read rather than chosen.
 * The wizard's WIS, and Debt already owed where WIS would otherwise fall
 * below 1, are then set so the target sits the band's lowest margin under
 * that total. Working from the dry run's actual target keeps every other
 * term in it (the per-Debt penalty and the action roll's injury and
 * off-balance penalties) as the engine computed them. A second dry run
 * checks the roll fails into the band itself.
 *
 * @param {number} battleId
 * @param {'first_costed'|'last'} which - the band to land in
 * @returns {{label: string, cost_pool: string|null, cost: number,
 *   runaway: boolean, runaway_rules: boolean, owed: number, natural: number}}
 *   the band, what it takes, whether it is a Runaway and the canon runs one,
 *   the Debt owed at the roll, and the roll's natural total
 */
function setTheWizardsDebtRoll(battleId, which) {
    return readDjangoJson(`
import json
from battle import profiles
from battle.models import Battle
from battle.magic_rules import magic_rules
from battle.persistence import dump_state
from battle.services import PlayerInputNeeded, _human_decider, manual_controllers
from tarmar_engine.spells import get_spell
rules = magic_rules()
borrowing = rules.borrowing
bands = borrowing.failure_bands
band = bands[-1] if ${JSON.stringify(which)} == "last" else next(
    candidate for candidate in bands if candidate.cost_pool and candidate.cost_per_debt
)
battle = Battle.objects.get(pk=${battleId})
profile = profiles.for_battle(battle)
controllers = manual_controllers(battle)
state = profile.load(battle.state_json)
(wizard,) = [figure for figure in state.combatants if figure.spells]
wizard.mana = 0
def menu_of(state):
    try:
        profile.run_turn(state, profile.roller(), _human_decider(profile, controllers, {}))
    except PlayerInputNeeded as needed:
        return needed.candidates
    raise SystemExit("the turn asked the wizard nothing")
def dry_run(state, wizard_id, recorded):
    trial = profile.load(dump_state(state))
    events = profile.run_turn(
        trial, profile.roller(),
        _human_decider(profile, controllers, {str(wizard_id): recorded}),
    )
    payloads = [event.get("payload", {}) for event in events]
    debt_roll = next(payload for payload in payloads if "debt_roll" in payload)
    failure = next((payload for payload in payloads if "debt_failure" in payload), None)
    return debt_roll, failure
wizard_id = profile.actor_id(wizard)
borrowing_cast = next(
    candidate for candidate in menu_of(profile.load(dump_state(state)))
    if candidate.spell_key == "fire_missile" and candidate.borrow and not candidate.push_mana
)
recorded = borrowing_cast.to_payload()
first_roll, _ = dry_run(state, wizard_id, recorded)
natural = first_roll["natural"]
if natural in borrowing.automatic_failure_totals and band is not bands[-1]:
    raise SystemExit(f"the seed's Debt Roll is an automatic {natural}, the last band")
borrowed = get_spell("fire_missile").level - wizard.mana
# The target moves one for one with WIS and down by the per-Debt penalty for
# each point owed; everything else in it is the first dry run's as rolled.
# Debt carried in is the only owed term setup changes: the borrowing and any
# refund the seed's casting roll pays are the first dry run's, already in its
# target, so the Debt owed at the roll moves by exactly the carried change.
wanted_target = natural - band.lowest_margin
first_wisdom = wizard.wisdom
original_debt = wizard.debt
def wisdom_for(carried):
    return (
        first_wisdom + wanted_target - first_roll["target"]
        + borrowing.penalty_per_debt * (carried - original_debt)
    )
carried = 0
while wisdom_for(carried) < 1:
    carried += 1
    if borrowing.max_debt is not None and carried + borrowed > borrowing.max_debt:
        raise SystemExit("the canon's debt cap leaves no WIS that lands the band")
wizard.debt = carried
wizard.wisdom = wisdom_for(carried)
checked_roll, checked_failure = dry_run(state, wizard_id, recorded)
if (
    checked_roll["natural"] != natural
    or checked_failure is None
    or checked_failure["debt_failure"] != band.key
):
    raise SystemExit(f"the dry run missed the band: {checked_roll} {checked_failure}")
owed = checked_roll["debt"]
battle.state_json = dump_state(state)
battle.save(update_fields=["state_json"])
print("DEBT_BAND " + json.dumps({
    "label": band.label,
    "cost_pool": band.cost_pool,
    "cost": band.cost(owed),
    "runaway": band.is_runaway,
    "runaway_rules": rules.runaway is not None,
    "owed": owed,
    "natural": natural,
}))
`, 'DEBT_BAND');
}

/**
 * Seed the started battle's turns so turn 1's pushed Fire Missile reaches a
 * Control Roll of 18, the default canon's automatic Runaway total, and turn
 * 2's anchor roll holds. The opponent and the wizard are already made from
 * BATTLE_SEED and WIZARD_SEED; only the turns' dice follow this seed.
 *
 * @param {number} battleId
 */
function pinTheRunawayTurns(battleId) {
    pinTheTurns(battleId, RUNAWAY_TURNS_SEED);
}

/**
 * Start a Runaway of Fire Missile on the battle's wizard before the first
 * turn, under a canon whose Push this wizard is not offered.
 *
 * @param {number} battleId
 */
function startARunaway(battleId) {
    runDjangoShell(`
from battle.models import Battle
from battle.persistence import dump_state, load_state
from tarmar_engine.state import RunawayState
battle = Battle.objects.get(pk=${battleId})
state = load_state(battle.state_json, battle.rules_profile)
for figure in state.combatants:
    if figure.spells:
        figure.runaway = RunawayState("fire_missile", 1)
battle.state_json = dump_state(state)
battle.save(update_fields=["state_json"])
`);
}

/**
 * The loaded canon's casting_failure block, as the battle engine has it, or
 * null when the canon names none.
 *
 * @returns {{fumble_floor: number, mana_lost_totals: number[]} | null}
 */
function loadedCastingFailure() {
    const output = readDjangoShell(`
import json
from battle.magic_rules import magic_rules
block = magic_rules().casting_failure
print("CASTING_FAILURE " + json.dumps(None if block is None else {
    "fumble_floor": block.fumble_floor,
    "mana_lost_totals": sorted(block.mana_lost_totals),
}))
`);
    return JSON.parse(output.match(/^CASTING_FAILURE (.*)$/m)[1]);
}

/**
 * The mana pushed by each borrowing copy of a spell the battle's paused menu
 * offers the wizard, least first, as the server stored the menu.
 *
 * @param {number} battleId
 * @param {string} spellKey - the engine's spell key, e.g. "fire_missile"
 * @returns {number[]}
 */
function offeredBorrowingPushes(battleId, spellKey) {
    return readDjangoJson(`
import json
from battle.models import Battle
pending = Battle.objects.get(pk=${battleId}).pending_input_json
pushes = {
    entry.get("push_mana") or 0
    for entry in pending["candidates"]
    if entry.get("spell_key") == ${JSON.stringify(spellKey)} and entry.get("borrow")
}
print('BORROWING_PUSHES', json.dumps(sorted(pushes)))
`, 'BORROWING_PUSHES');
}

/**
 * What the engine lets the battle's wizard push into a casting of a spell,
 * as the cast stage reckons it: the wizard's Channel for the spell
 * (MagicRules.channel_for, which the push control's label names), the
 * spell's cost, and the most mana it may push past that cost
 * (PushRules.push_room within MagicRules.channel_bound, tarmar-studio #196).
 *
 * @param {number} battleId
 * @param {string} spellKey - the engine's spell key, e.g. "fire_missile"
 * @returns {{channel: number|null, cost: number, most_push: number}}
 */
function wizardsPush(battleId, spellKey) {
    return readDjangoJson(`
import json
from battle import profiles
from battle.magic_rules import magic_rules
from battle.models import Battle
from tarmar_engine.spells import get_spell
battle = Battle.objects.get(pk=${battleId})
state = profiles.for_battle(battle).load(battle.state_json)
(wizard,) = [figure for figure in state.combatants if figure.spells]
spell = get_spell(${JSON.stringify(spellKey)})
rules = magic_rules()
print('WIZARDS_PUSH', json.dumps({
    'channel': rules.channel_for(wizard, spell),
    'cost': spell.level,
    'most_push': rules.push.push_room(
        spell, wizard.mana, rules.channel_bound(wizard, spell)
    ),
}))
`, 'WIZARDS_PUSH');
}

/**
 * The seated wizard's pool as its roster card shows it ("10 / 10"): the one
 * card with a Mana row, since the opponent casts nothing.
 *
 * @param {import('@playwright/test').Page} page
 * @returns {import('@playwright/test').Locator}
 */
function wizardsPool(page) {
    // The row is named as the cast stage names the pool (#159).
    const pool = battleWord('cast_stage', 'mana_pool');
    return page.locator(`.combatant-card dt:text-is(${JSON.stringify(pool)}) + dd .detail-value`);
}

/**
 * Take one turn in which each of two seated players chooses, in whatever
 * order the turn asks them: each page's choice runs when its panel asks.
 *
 * @param {Array<{page: import('@playwright/test').Page,
 *     choose: () => Promise<void>}>} players
 */
async function bothChoose(players) {
    const waiting = [...players];
    while (waiting.length) {
        // The page the poll found asked, kept from that same read (#9): a
        // second read could miss a prompt that went in between, and
        // splice(-1, 1) would then take the wrong player.
        let askedIndex = -1;
        await expect.poll(async () => {
            const asked = await Promise.all(waiting.map(
                ({ page }) => page.locator('#turn-panel .turn-prompt').isVisible()
            ));
            askedIndex = asked.indexOf(true);
            return askedIndex;
        }, { timeout: 15000 }).toBeGreaterThan(-1);
        const [player] = waiting.splice(askedIndex, 1);
        await player.choose();
        await expect(player.page.locator('#turn-panel .turn-prompt')).toHaveCount(0);
    }
}

test.describe('Pushing mana into a cast', () => {
    /** The player's page, kept so a failure can show the player's panel. */
    let playerPage = null;

    test.afterEach(async ({}, testInfo) => {
        if (!playerPage) { return; }
        if (testInfo.status !== testInfo.expectedStatus && !playerPage.isClosed()) {
            await testInfo.attach('player page', {
                body: await playerPage.content(), contentType: 'text/html',
            });
            await testInfo.attach('player screenshot', {
                body: await playerPage.screenshot({ fullPage: true }),
                contentType: 'image/png',
            });
        }
        await playerPage.context().close();
        playerPage = null;
    });

    test('a seated wizard is offered the push its canon allows, and a pushed cast is logged', async ({ adminPage, browser }, testInfo) => {
        test.setTimeout(120000);
        // The push amounts and the rolls below are the default canon's; under
        // any other canon the spec reads the amounts from the server.
        await adminPage.goto('/tarmar/gm/');
        const defaultCanon = (await loadedCanon(adminPage)) === DEFAULT_CANON;
        const battleName = uniqueName('E2E Push');
        let wizardsBattle = null;

        playerPage = await openTheWizardsStage(adminPage, browser, battleName, {
            beforeTurn: (battleId) => {
                wizardsBattle = battleId;
                if (defaultCanon) { pinTheTurns(battleId, PUSH_TURNS_SEED); }
            },
        });
        const { channel, cost, most_push: mostPush } = wizardsPush(wizardsBattle, 'fire_missile');

        // The spell stage: Fire Missile carries the push control, with
        // nothing pushed until the player picks an amount.
        const { row: missile, open: missileGroup } = stageSpell(playerPage, 'Fire Missile');
        // A cast the menu offers pushed copies of carries the push control;
        // asserted, so a menu without them fails here and says so.
        await missile.click();
        await expect(missileGroup.locator('.turn-push')).toBeVisible();
        const amounts = missileGroup.locator('.turn-push-amount');
        if (defaultCanon) {
            // The default canon caps a push at three mana, and the wizard
            // has the mana for all three.
            expect(mostPush).toBe(3);
        } else {
            // A Channel no more than the spell's cost: counted with the cost,
            // as before tarmar-studio #196, it would leave nothing to push.
            expect(channel).not.toBeNull();
            expect(channel).toBeLessThanOrEqual(cost);
            expect(mostPush).toBeGreaterThan(0);
        }
        const { panel, tarmar } = menuWords();
        const offered = Array.from({ length: mostPush }, (_, index) => index + 1);
        await expect(amounts).toHaveText([
            menuLine(panel.push_none),
            ...offered.map((mana) => menuLine(panel.push_amount, { mana: escaped(formatSigned(mana)) })),
        ]);
        await expect(amounts.first()).toHaveAttribute('aria-pressed', 'true');
        // Both canons bound the cast by Channel, so the control's label
        // names the wizard's, as the server reckons it.
        await expect(missileGroup.locator('.turn-push-label')).toHaveText(
            menuLine(panel.push_label_channel, { channel: String(channel) })
        );

        // Under the default canon two, which its pinned turn rolls for; under
        // any other the most offered.
        const pushed = defaultCanon ? 2 : mostPush;
        await amounts.nth(pushed).click();
        await expect(amounts.nth(pushed)).toHaveAttribute('aria-pressed', 'true');
        await expect(missileGroup.locator('.turn-push-cost')).toHaveText(
            menuLine(panel.costs, {
                cost: sentencePattern(tarmar.push_cost, {
                    total: String(cost + pushed), level: String(cost), pushed: String(pushed),
                }),
            })
        );
        await confirmTurn(playerPage.locator('#turn-panel .turn-confirm'));

        // The turn ran: the player's pushed cast, and under the default
        // canon its Control Roll against INT and the roll's outcome, all in
        // the log.
        await expect(playerPage.locator('#battle-turn')).toHaveText('1');
        await expect(playerPage.locator('.event-decision', {
            hasText: chosenBy(TEST_USER.username),
        })).toContainText(`Fire Missile (PUSH ${pushed} MANA)`);
        if (!defaultCanon) {
            await stopCoverage(playerPage, `${testInfo.title} (player context)`);
            return;
        }
        const controlRoll = rollLines(playerPage, 'control');
        await expect(controlRoll).toHaveCount(1);
        await expect(controlRoll).toContainText(neededOn('INT'));
        await expect(playerPage.locator('.battle-event', {
            hasText: /pushed Fire Missile|Fire Missile runs away/,
        })).toHaveCount(1);

        await stopCoverage(playerPage, `${testInfo.title} (player context)`);
    });
    test('a seated wizard short of mana borrows what it lacks, and the debt roll is logged', async ({ adminPage, browser }, testInfo) => {
        test.setTimeout(120000);
        await adminPage.goto('/tarmar/gm/');
        const defaultCanon = (await loadedCanon(adminPage)) === DEFAULT_CANON;
        let wizardsBattle = null;
        playerPage = await openTheWizardsStage(
            adminPage, browser, uniqueName('E2E Borrow'),
            {
                beforeTurn: (battleId) => {
                    wizardsBattle = battleId;
                    emptyTheWizardsPool(battleId);
                },
            }
        );
        const stage = playerPage.locator('#turn-panel .turn-cast-stage');
        // The configured words, the pool named as the server names it.
        const pool = { pool_label: escaped(menuWords().stage.mana_pool), pool: '0' };
        await expect(stage.locator('.turn-cast-pool')).toHaveText(menuLine(
            menuWords().panel.stage_pool,
            {
                pool: `(?:${sentencePattern(menuWords().panel.pool, pool)}`
                    + `|${sentencePattern(menuWords().panel.pool_owing, pool)})`,
            }
        ));

        // Fire Missile has no plain cast with an empty pool: its row is
        // marked with the server's reason, and opens on a borrowing control
        // that lists what the menu offers, nothing picked.
        const { row: missile, open: missileGroup } = stageSpell(playerPage, 'Fire Missile');
        await expect(missile.locator('.turn-spell-note')).toHaveClass(/is-blocked/);
        // Fire Missile's level 1 against an empty pool: one short, borrowed.
        await expect(missile.locator('.turn-spell-note'))
            .toHaveText(menuLine(menuWords().stage.mana_borrowable, {
                level: '1', mana: '0', shortfall: '1',
            }));
        await missile.click();
        await expect(playerPage.locator('#turn-panel .turn-confirm')).toBeDisabled();
        const copies = missileGroup.locator('.turn-borrow-amount');
        const { panel } = menuWords();
        const borrowOne = menuLine(panel.borrow_amount, { borrowed: '1' });
        if (defaultCanon) {
            // The default canon: a debt cap of four and a push cap of three,
            // within a Channel that leaves room past both.
            await expect(copies).toHaveText([borrowOne, ...[1, 2, 3].map((pushed) => menuLine(
                panel.borrow_pushed, { pushed: escaped(formatSigned(pushed)), borrowed: String(pushed + 1) }
            ))]);
        } else {
            // The pool is empty, so each copy borrows its pushed mana and the
            // 1 the cost lacks.
            await expect(copies).toHaveText(
                offeredBorrowingPushes(wizardsBattle, 'fire_missile').map((pushed) => (
                    pushed === 0
                        ? borrowOne
                        : menuLine(panel.borrow_pushed, {
                            pushed: escaped(formatSigned(pushed)), borrowed: String(pushed + 1),
                        })
                ))
            );
        }
        await expect(copies.first()).toHaveAttribute('aria-pressed', 'false');

        await copies.first().click();
        await expect(copies.first()).toHaveAttribute('aria-pressed', 'true');
        await expect(missileGroup.locator('.turn-borrow-cost'))
            .toContainText('borrows the 1 you lack as debt');
        await confirmTurn(playerPage.locator('#turn-panel .turn-confirm'));

        // The turn ran: the borrowing cast, then its debt roll and how it
        // went, all in the log.
        await expect(playerPage.locator('#battle-turn')).toHaveText('1');
        await expect(playerPage.locator('.event-decision', {
            hasText: chosenBy(TEST_USER.username),
        })).toContainText('Fire Missile (BORROW 1 MANA)');
        await expect(playerPage.locator('.event-action', { hasText: 'casts Fire Missile' }))
            .toContainText('borrows 1, debt 1');
        const debtRoll = rollLines(playerPage, 'debt');
        await expect(debtRoll).toHaveCount(1);
        if (defaultCanon) {
            await expect(debtRoll).toContainText(neededOn('WIS'));
        }
        await expect(playerPage.locator('.battle-event', {
            hasText: /(holds|fails) the debt roll for Fire Missile \(1 owed\)/,
        })).toHaveCount(1);

        await stopCoverage(playerPage, `${testInfo.title} (player context)`);
    });

    for (const { title, band: which } of DEBT_BAND_CASES) {
        test(`a failed debt roll lands in the canon's ${title}, and the log names it and what it cost`, async ({ adminPage, browser }, testInfo) => {
            test.setTimeout(120000);
            await adminPage.goto('/tarmar/gm/');
            let band = null;
            playerPage = await openTheWizardsStage(
                adminPage, browser, uniqueName('E2E Debt Band'),
                { beforeTurn: (battleId) => { band = setTheWizardsDebtRoll(battleId, which); } }
            );
            const { row: missile, open: missileGroup } = stageSpell(playerPage, 'Fire Missile');
            await missile.click();
            await missileGroup.locator('.turn-borrow-amount').first().click();
            await confirmTurn(playerPage.locator('#turn-panel .turn-confirm'));

            await expect(playerPage.locator('#battle-turn')).toHaveText('1');
            // The real turn rolled the total the dry run read: WIS fed nothing
            // rolled before it.
            await expect(rollLines(playerPage, 'debt'))
                .toContainText(madeTotal(band.natural));
            await expect(playerPage.locator('.battle-event', {
                hasText: `fails the debt roll for Fire Missile (${band.owed} owed)`,
            })).toHaveCount(1);
            // The failure names the band, and what it takes when it takes a pool.
            const takes = band.cost ? `, costing ${band.cost} ${band.cost_pool}` : '';
            const failure = playerPage.locator('.battle-event', {
                hasText: `failed debt for Fire Missile: ${band.label}`,
            });
            await expect(failure).toHaveCount(1);
            await expect(failure).toContainText(`: ${band.label}${takes}`);
            // The cost comes off in a line of its own, through the engine's
            // cost path, or not at all.
            await expect(playerPage.locator('.battle-event', {
                hasText: 'on the failed debt for Fire Missile',
            })).toHaveText(band.cost ? [
                new RegExp(`spends ${band.cost} ${band.cost_pool} on the failed debt for Fire Missile`),
            ] : []);
            // A Runaway band starts a Runaway when the canon runs one.
            await expect(playerPage.locator('.battle-event', {
                hasText: 'Fire Missile runs away and will feed on',
            })).toHaveCount(band.runaway && band.runaway_rules ? 1 : 0);

            await stopCoverage(playerPage, `${testInfo.title} (player context)`);
        });
    }

    test('a pushed cast that runs away feeds on its caster, and the caster anchors it', async ({ adminPage, browser }, testInfo) => {
        test.setTimeout(120000);
        await adminPage.goto('/tarmar/gm/');
        const defaultCanon = (await loadedCanon(adminPage)) === DEFAULT_CANON;
        playerPage = await openTheWizardsStage(
            adminPage, browser, uniqueName('E2E Runaway'),
            { beforeTurn: defaultCanon ? pinTheRunawayTurns : startARunaway }
        );
        const runawayLine = playerPage.locator('.combatant-runaway');

        if (defaultCanon) {
            // Turn 1: Fire Missile pushed by 2, a 3 mana casting, whose
            // Control Roll is the default canon's automatic Runaway total.
            const { row: missile, open: missileGroup } = stageSpell(playerPage, 'Fire Missile');
            await missile.click();
            await missileGroup.locator('.turn-push-amount').nth(2).click();
            await confirmTurn(playerPage.locator('#turn-panel .turn-confirm'));
            await expect(playerPage.locator('#battle-turn')).toHaveText('1');
            await expect(rollLines(playerPage, 'control'))
                .toContainText(madeTotal(18));
            await expect(rollLines(playerPage, 'control')).toContainText(neededOn('INT'));
            await expect(playerPage.locator('.battle-event', {
                hasText: 'Fire Missile runs away and will feed on',
            })).toContainText('(3 mana cast)');
            // The card says so, from the state: the drain is the cost and 1.
            await expect(runawayLine).toHaveText(
                battleWord('runaway_card', 'drains', {
                    line: battleWord('runaway_card', 'began', { spell: 'Fire Missile' }),
                    drain: 4,
                    pool: battleWord('runaway_card', 'from_mana'),
                })
            );

            await advanceTurn(adminPage);
            await expect(adminPage.locator('#battle-status')).toHaveText('Awaiting players');
        }

        // The anchor is the caster's own, and the AI's pick: an AI-run
        // caster always anchors its own Runaway.
        const anchor = playerPage.locator('#turn-panel .turn-option-anchor');
        await expect(anchor).toHaveCount(1, { timeout: 15000 });
        await expect(anchor.locator('.turn-option-ai-pick')).toBeVisible();
        // The configured words, with the default canon's roll: 3d6 against WIS.
        await expect(anchor.locator('.turn-option-plain')).toHaveText(
            menuLine(menuWords().tarmar.self_anchor, {
                spell: 'Fire Missile',
                ...(defaultCanon ? { dice: '3d6', attribute: 'WIS' } : {}),
            })
        );
        await expect(runawayLine).toHaveCount(1);
        await anchor.click();
        await confirmTurn(playerPage.locator('#turn-panel .turn-confirm'));

        // The turn ran: the spell fed in the Renew Spells phase, then the
        // caster's anchor roll and how it went, all in the log.
        await expect(playerPage.locator('#battle-turn')).toHaveText(defaultCanon ? '2' : '1');
        const drain = playerPage.locator('.battle-event', { hasText: 'Fire Missile feeds on' });
        await expect(drain).toHaveCount(1);
        await expect(drain).toContainText('turn 1: it drains');
        const anchorRoll = rollLines(playerPage, 'anchor');
        await expect(anchorRoll).toHaveCount(1);
        if (defaultCanon) {
            await expect(drain).toContainText('turn 1: it drains 4 mana (3 left)');
            await expect(anchorRoll).toContainText(neededOn('WIS'));
            await expect(anchorRoll).toContainText('— held');
            // Fire Missile is not a continuing spell: held, the Runaway ends,
            // and the card no longer shows one.
            await expect(playerPage.locator('.battle-event', {
                hasText: 'anchors Fire Missile after 1 turn(s)',
            })).toHaveCount(1);
            await expect(runawayLine).toHaveCount(0);
        } else {
            await expect(playerPage.locator('.battle-event', {
                hasText: /anchors Fire Missile after|fails to anchor Fire Missile/,
            })).toHaveCount(1);
        }

        await stopCoverage(playerPage, `${testInfo.title} (player context)`);
    });

    for (const { title, seed, landsOn } of CASTING_FAILURE_CASES) {
        test(title, async ({ adminPage, browser }, testInfo) => {
            test.setTimeout(120000);
            await adminPage.goto('/tarmar/gm/');
            const defaultCanon = (await loadedCanon(adminPage)) === DEFAULT_CANON;
            const block = loadedCastingFailure();
            playerPage = await openTheWizardsStage(
                adminPage, browser, uniqueName('E2E Casting failure'),
                { beforeTurn: (battleId) => pinTheTurns(battleId, seed) }
            );
            const poolBefore = (await wizardsPool(playerPage).textContent()).trim();
            // The plain cast, under either canon: no push picked.
            await stageSpell(playerPage, 'Fire Missile').row.click();
            await confirmTurn(playerPage.locator('#turn-panel .turn-confirm'));

            await expect(playerPage.locator('#battle-turn')).toHaveText('1');
            const castingRoll = rollLines(playerPage, 'casting');
            await expect(castingRoll).toHaveCount(1);
            const rolled = await castingRoll.textContent();
            const [total, attribute] = [diceTotal(), neededOn('INT')]
                .map((said) => Number(rolled.match(said)[1]));
            if (defaultCanon) {
                // The pin took, and the roll is the case this test is for.
                expect(block).not.toBeNull();
                expect(landsOn(total, block)).toBe(true);
            }
            const failed = total > attribute
                || (block !== null && total >= block.fumble_floor);
            const spends = !failed
                || (block !== null && block.mana_lost_totals.includes(total));
            const cast = playerPage.locator('.event-action', { hasText: 'casts Fire Missile' });
            await expect(cast).toContainText(failed ? ': failure (' : ': success (');

            // The pool after the turn, from the saved state: changed exactly
            // when the cast paid.
            await playerPage.reload();
            const poolAfter = (await wizardsPool(playerPage).textContent()).trim();
            if (spends) {
                expect(poolAfter).not.toBe(poolBefore);
            } else {
                expect(poolAfter).toBe(poolBefore);
            }

            await stopCoverage(playerPage, `${testInfo.title} (player context)`);
        });
    }

    test('a wizard counters another\'s spell, and the caster presses it again', async ({ adminPage, browser }, testInfo) => {
        test.setTimeout(150000);
        await adminPage.goto('/tarmar/gm/');
        const defaultCanon = (await loadedCanon(adminPage)) === DEFAULT_CANON;
        const battleName = uniqueName('E2E Counter');
        await createBattleViaSetup(adminPage, {
            name: battleName, seed: BATTLE_SEED, playerSeats: 2,
        });
        await expect(adminPage.locator('#battle-status')).toHaveText('Lobby');
        const battleId = battleIdFromUrl(adminPage);

        // The defender: the test user's wizard, in a context of its own.
        const playerContext = await browser.newContext();
        playerPage = await playerContext.newPage();
        await startCoverage(playerPage);
        await submitPassphrase(playerPage);
        await loginAs(playerPage, TEST_USER);
        const listRow = await battleRowOnList(playerPage, battleName);
        await listRow.locator('a', { hasText: battleName }).first().click();
        const defender = await claimAWizard(playerPage, WIZARD_SEED);
        // The caster: the Game Master's own wizard. The Game Master's lobby
        // polls and reloads itself once the defender's claim and ready land
        // (battle.js initLobbyPage); a reload of the test's own raced that
        // one and was aborted with net::ERR_ABORTED (#452), so wait for the
        // page's own reload to show the defender ready.
        await expect(adminPage.locator('.lobby-seat', { hasText: defender })
            .locator('.lobby-ready-chip.is-ready')).toBeVisible({ timeout: 15000 });
        await claimAWizard(adminPage, CASTER_SEED);
        await adminPage.click('.battle-start-form button[type="submit"]');
        await expect(playerPage.locator('#battle-arena')).toBeVisible({ timeout: 15000 });
        // And the Game Master's own start has landed on the battle, which
        // reloads itself only on a rewind, before the test reloads it.
        await expect(adminPage.locator('#battle-arena')).toBeVisible({ timeout: 15000 });
        if (defaultCanon) {
            pinTheTurns(battleId, COUNTER_TURNS_SEED);
        }
        await adminPage.reload();
        await advanceTurn(adminPage);

        // Turn 1: the defender counters, the caster casts Fire Missile at it.
        let committed = '';
        await bothChoose([
            {
                page: playerPage,
                choose: async () => {
                    const control = playerPage.locator('#turn-panel .turn-counter');
                    await expect(control).toHaveCount(1);
                    // The AI never counters: no commitment is its pick.
                    await expect(control.locator('.turn-option-ai-pick')).toHaveCount(0);
                    const amounts = control.locator('.turn-counter-amount');
                    // Each button names its commitment in the configured
                    // words, and carries it as data-counter-mana.
                    const mana = (await amounts.evaluateAll((buttons) => buttons
                        .map((button) => button.dataset.counterMana))).map(Number);
                    await expect(amounts).toHaveText(mana.map((amount) => menuLine(
                        menuWords().panel.counter_amount, { mana: String(amount) }
                    )));
                    // One button per mana from the least the canon allows.
                    expect(mana).toEqual(mana.map((_amount, index) => mana[0] + index));
                    await expect(amounts.first()).toHaveAttribute('aria-pressed', 'false');
                    const picked = defaultCanon ? COUNTER_MANA - mana[0] : 0;
                    if (defaultCanon) {
                        // The default canon: 1 to 5 mana.
                        expect(mana).toEqual([1, 2, 3, 4, 5]);
                    }
                    committed = String(mana[picked]);
                    await amounts.nth(picked).click();
                    await expect(amounts.nth(picked)).toHaveAttribute('aria-pressed', 'true');
                    await expect(control.locator('.turn-counter-cost')).toContainText(
                        new RegExp(sentencePattern(menuWords().tarmar.counter_cost, {
                            mana: committed,
                        }))
                    );
                    await confirmTurn(playerPage.locator('#turn-panel .turn-confirm'));
                },
            },
            {
                page: adminPage,
                choose: async () => {
                    await adminPage.locator('#turn-panel .turn-option-cast').click();
                    await stageSpell(adminPage, 'Fire Missile').row.click();
                    await confirmTurn(adminPage.locator('#turn-panel .turn-confirm'));
                },
            },
        ]);
        await expect(playerPage.locator('#battle-turn')).toHaveText('1');
        await expect(playerPage.locator('.battle-event', {
            hasText: `${defender} commits ${committed} mana to counter`,
        })).toHaveCount(1);
        const opposed = rollLines(playerPage, 'counter');
        await expect(opposed).toHaveCount(2);
        const result = playerPage.locator('.battle-event', {
            hasText: /Fire Missile (is countered|gets through): \d+ against \d+/,
        });
        await expect(result).toHaveCount(1);
        if (!defaultCanon) {
            await stopCoverage(playerPage, `${testInfo.title} (player context)`);
            return;
        }
        await expect(opposed.first()).toContainText(diceCameUp('two', 'ten'));
        await expect(result).toContainText('Fire Missile is countered');
        await expect(playerPage.locator('.battle-event', {
            hasText: `Fire Missile is countered by ${defender}: no casting roll`,
        })).toHaveCount(1);
        // The caster's card shows the spell standing countered.
        const contest = playerPage.locator('.combatant-contest');
        const card = rulingWords().contest_card;
        await expect(contest).toHaveText(filledSentence(card.press_at, {
            line: filledSentence(card.countered_by, {
                line: filledSentence(card.countered_once, { spell: 'Fire Missile' }),
                defenders: defender,
            }),
            aimed: defender,
        }));

        // Turn 2: the caster presses it again; the defender does something
        // else, so no counter meets it.
        await advanceTurn(adminPage);
        await bothChoose([
            {
                page: playerPage,
                choose: async () => {
                    await optionRow(playerPage, 'DODGE').click();
                    await confirmTurn(playerPage.locator('#turn-panel .turn-confirm'));
                },
            },
            {
                page: adminPage,
                choose: async () => {
                    await adminPage.locator('#turn-panel .turn-option-cast').click();
                    const pressed = adminPage.locator('#turn-panel .turn-spell.is-escalation');
                    await expect(pressed.locator('.turn-spell-escalate')).toHaveText(
                        menuLine(menuWords().tarmar.press_again_at, {
                            spell: 'Fire Missile', aimed: escaped(defender),
                        })
                    );
                    await pressed.click();
                    await confirmTurn(adminPage.locator('#turn-panel .turn-confirm'));
                },
            },
        ]);
        await expect(playerPage.locator('#battle-turn')).toHaveText('2');
        await expect(playerPage.locator('.battle-event', {
            hasText: 'presses it again and no counter meets it: the contest over Fire '
                + 'Missile ends after 1 counter(s)',
        })).toHaveCount(1);
        await expect(rollLines(playerPage, 'casting'))
            .toHaveCount(1);
        await expect(contest).toHaveCount(0);

        await stopCoverage(playerPage, `${testInfo.title} (player context)`);
    });
});
