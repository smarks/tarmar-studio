/**
 * An owner takes up their character nobody plays, once the battle has its
 * board (tarmar-studio #316).
 *
 * Spencer's #252 ruling keeps another player's character in a player's
 * battle unplayed "until their owner joins", and the lobby's claim covers
 * open seats before the start only: the owner who opened the started battle
 * had nothing to press. Their card offers a button now, and the press seats
 * them and writes the battle log's line. In a Game Master's battle he chose
 * who plays it, so the owner has no button and he hands it over with his.
 *
 * Every row is seeded through the Django shell and named for the worker, the
 * repeat and the moment, so a run with --repeat-each finds only its own.
 */

const { test, expect, submitPassphrase, loginAs, untilAnswered, POSTS } = require('./fixtures');
const { readDjangoJson, runDjangoShell } = require('./django');
const { specAccountsScript } = require('./accounts');
const { startCoverage, stopCoverage } = require('./coverage');
const { uniqueStamp } = require('./unique-name');
const { rosterCard } = require('./battle-turn');
const { battleWord } = require('./rulings');

const WORKER = Number(process.env.TEST_PARALLEL_INDEX || 0);
const ACCOUNT_PREFIX = `seat316-p${WORKER}-`;
const TAKE_UP_LABEL = battleWord('turn_panel', 'take_up');
const HAND_OVER_LABEL = battleWord('turn_panel', 'hand_over');

/**
 * A player, a Game Master and an owner. The player's battle holds a copy of
 * the owner's Tamsin, given to the AI; the Game Master's holds the owner's
 * Wren, which he plays himself.
 */
function seed() {
    const stamp = `${ACCOUNT_PREFIX}${uniqueStamp()}`;
    const maker = { username: `${stamp}-mk`, password: 'seat316-maker-pass' };
    const master = { username: `${stamp}-gm`, password: 'seat316-master-pass' };
    const owner = { username: `${stamp}-ow`, password: 'seat316-owner-pass' };
    const seeded = readDjangoJson(`${specAccountsScript([maker, { ...master, dm: true }, owner])}
from django.contrib.auth import get_user_model
import json
from battle.services import create_battle
from common.test_helpers import create_character
User = get_user_model()
maker = User.objects.get(username=${JSON.stringify(maker.username)})
master = User.objects.get(username=${JSON.stringify(master.username)})
owner = User.objects.get(username=${JSON.stringify(owner.username)})
tamsin = create_character(owner, name=${JSON.stringify(`Tamsin ${stamp}`)}, is_public=True)
wren = create_character(owner, name=${JSON.stringify(`Wren ${stamp}`)})
own = create_character(maker, name=${JSON.stringify(`Ilse ${stamp}`)})
players = create_battle(maker, name=${JSON.stringify(`Until they join ${stamp}`)}, count=1, seed=3, character_ids=(own.pk, tamsin.pk), auto_start=True)
table = create_battle(master, name=${JSON.stringify(`His table ${stamp}`)}, count=1, seed=4, character_ids=(wren.pk,), manual_character_ids=(wren.pk,), auto_start=True)
print("seeded " + json.dumps({
    "players": players.pk,
    "table": table.pk,
    "tamsin": players.combatants.get(character=tamsin).display_name,
    "wren": table.combatants.get(character=wren).display_name,
}))
`, 'seeded');
    return { maker, master, owner, stamp, ...seeded };
}

test.describe('An owner takes up their character in a started battle (#316)', () => {
    test.afterAll(() => {
        // This worker's accounts only, and the battles and characters they made.
        runDjangoShell(`
from django.contrib.auth import get_user_model
from battle.models import Battle
users = get_user_model().objects.filter(username__startswith=${JSON.stringify(ACCOUNT_PREFIX)})
Battle.objects.filter(created_by__in=users).delete()
users.delete()
`);
    });

    test('the owner presses their own button in a player\'s battle; at a Game Master\'s table he hands it over', async ({ page, browser }, testInfo) => {
        const run = seed();
        await loginAs(page, run.owner);

        // The player's battle: nobody plays Tamsin, and her owner may.
        await page.goto(`/tarmar/battles/${run.players}/`);
        const tamsin = rosterCard(page, run.tamsin);
        const takeUp = tamsin.getByRole('button', { name: TAKE_UP_LABEL });
        await expect(takeUp).toBeVisible();
        await untilAnswered(tamsin, POSTS.seatTakeUp, () => takeUp.click());
        await expect(takeUp).toHaveCount(0);
        await expect(page.locator('#battle-log')).toContainText(
            battleWord('services', 'seat_taken_up', { name: run.tamsin, owner: run.owner.username })
        );
        // A reload says the same: the seat is stored, not painted.
        await page.reload();
        await expect(rosterCard(page, run.tamsin)).toBeVisible();
        await expect(rosterCard(page, run.tamsin).locator('.seat-hand-off')).toHaveCount(0);

        // The Game Master's table: he chose to play Wren, so the owner waits.
        await page.goto(`/tarmar/battles/${run.table}/`);
        await expect(rosterCard(page, run.wren)).toBeVisible();
        await expect(rosterCard(page, run.wren).locator('.seat-hand-off')).toHaveCount(0);

        const context = await browser.newContext();
        try {
            const master = await context.newPage();
            await startCoverage(master);
            await submitPassphrase(master);
            await loginAs(master, run.master);
            await master.goto(`/tarmar/battles/${run.table}/`);
            const wren = rosterCard(master, run.wren);
            const handOver = wren.getByRole('button', { name: HAND_OVER_LABEL });
            await expect(handOver).toBeVisible();
            await untilAnswered(wren, POSTS.seatTakeUp, () => handOver.click());
            await expect(handOver).toHaveCount(0);
            await expect(master.locator('#battle-log')).toContainText(
                battleWord('services', 'seat_taken_up', { name: run.wren, owner: run.owner.username })
            );
            await stopCoverage(master, `${testInfo.title} (Game Master context)`);
        } finally {
            await context.close();
        }
    });
});
