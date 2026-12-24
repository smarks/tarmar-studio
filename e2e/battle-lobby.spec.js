/**
 * E2E test for the battle lobby and remote play (issue #250).
 *
 * What only two real browsers can prove: a DM opens a battle with a player
 * seat, a second browser context claims the seat and readies up, the DM's
 * polling lobby notices, the battle starts, and when the DM advances into
 * the player's turn the player's page offers the action menu, the choice
 * completes the turn on BOTH pages (the DM side purely by polling), and the
 * decision is logged crediting the player. Then a reload reproduces it all
 * from the database — no state lives only in the browser.
 */

const {
    test, expect, TEST_USER, TEST_WATCHER, loginAs, submitPassphrase, createBattleViaSetup, battleRowOnList,
    advanceTurn,
    confirmTurn,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { battleWord, chosenBy, ownManualLine } = require('./rulings');
const { startCoverage, stopCoverage } = require('./coverage');
const { menuWords, sentencePattern } = require('./turn-menu');

test.describe('Battle lobby and remote play', () => {
    test('DM opens a lobby; a player claims, readies, and plays their turn', async ({ adminPage, browser }, testInfo) => {
        test.setTimeout(120000);
        const battleName = uniqueName('E2E Lobby');

        // The DM opens a battle: one generated AI fighter plus one player seat.
        await createBattleViaSetup(adminPage, {
            name: battleName, fighters: 1, seed: 42, playerSeats: 1,
        });

        // Landed in the lobby: one filled card, one open seat, Start visible.
        await expect(adminPage.locator('h1')).toHaveText(battleName);
        await expect(adminPage.locator('#battle-status')).toHaveText('Lobby');
        await expect(adminPage.locator('.lobby-seat.is-open')).toHaveCount(1);
        const battleUrl = adminPage.url();

        // A player arrives in a second, fully separate browser context.
        const playerContext = await browser.newContext();
        const playerPage = await playerContext.newPage();
        await startCoverage(playerPage);
        await submitPassphrase(playerPage);
        await loginAs(playerPage, TEST_USER);

        // The open lobby is on their battle list; they claim the seat with a
        // generated archer and mark themselves ready.
        const listRow = await battleRowOnList(playerPage, battleName);
        await listRow.locator('a', { hasText: battleName }).first().click();
        await expect(playerPage.locator('.lobby-lede')).toContainText(battleWord('lobby', 'lede_open'));
        await playerPage.click(`summary:has-text(${JSON.stringify(battleWord('lobby', 'take_place'))})`);
        await playerPage.selectOption('select[name="archetype"]', 'archer');
        await playerPage.click('button:has-text("Join with a generated fighter")');
        await expect(playerPage.locator('.lobby-seat.is-you')).toBeVisible();

        // With the only seat claimed, anyone else is told so instead of being
        // invited to claim a seat that is gone (issue #339, item 25).
        const watcherContext = await browser.newContext();
        const watcherPage = await watcherContext.newPage();
        await submitPassphrase(watcherPage);
        await loginAs(watcherPage, TEST_WATCHER);
        await watcherPage.goto(battleUrl);
        await expect(watcherPage.locator('.lobby-lede')).toContainText(battleWord('lobby', 'lede_full'));
        await expect(watcherPage.locator('.lobby-lede')).not.toContainText(battleWord('lobby', 'lede_open'));
        await watcherContext.close();

        await playerPage.click('button:has-text("I\'m ready")');
        await expect(
            playerPage.locator('.lobby-ready-chip.is-ready')
        ).toBeVisible();

        // The DM's lobby is polling: the claim and the ready chip arrive
        // without the DM touching anything. Then the DM starts the battle.
        await expect(adminPage.locator('.lobby-ready-chip.is-ready'))
            .toBeVisible({ timeout: 15000 });
        await adminPage.click('.battle-start-form button[type="submit"]');
        await expect(adminPage.locator('#battle-status')).toHaveText('Setup');
        await expect(adminPage.locator('#battle-arena .arena-combatant'))
            .toHaveCount(2);

        // The player's lobby page notices the start by polling and lands on
        // the battle view, their combatant tagged as theirs.
        await expect(playerPage.locator('#battle-arena'))
            .toBeVisible({ timeout: 15000 });
        await expect(playerPage.locator('.combatant-card', { hasText: ownManualLine() }))
            .toBeVisible();

        // The DM advances into the player's turn: the battle parks awaiting
        // the player, and the DM sees who it waits on.
        await advanceTurn(adminPage);
        await expect(adminPage.locator('#battle-status'))
            .toHaveText('Awaiting players');
        await expect(adminPage.locator('#turn-panel')).toContainText(
            `Waiting for`, { timeout: 15000 }
        );
        await expect(adminPage.locator('#advance-turn')).toBeDisabled();

        // The player's page polls its way into the action menu: the engine's
        // legal options, each read as a plain line with its cost, and the
        // policy's advice one switch away. This asserted "score" on the
        // option itself, which pinned #788: the AI's scoring sheet was the
        // first thing a player read. They pick the first option and confirm.
        const firstOption = playerPage.locator('#turn-panel .turn-option').first();
        await expect(firstOption).toBeVisible({ timeout: 15000 });
        await expect(firstOption.locator('.turn-option-plain')).not.toBeEmpty();
        // The configured words: what it costs, or that it costs nothing.
        const { panel } = menuWords();
        await expect(firstOption.locator('.turn-option-cost')).toHaveText(new RegExp(
            `^(?:${sentencePattern(panel.costs)}|${sentencePattern(panel.costs_nothing)})$`
        ));
        await playerPage.click('#turn-panel .turn-scoring-toggle');
        await expect(firstOption).toContainText('score');
        await firstOption.click();
        await expect(firstOption).toHaveAttribute('aria-pressed', 'true');
        await confirmTurn(playerPage.locator('#turn-panel .turn-confirm'));

        // The turn completes on the player's page, the decision credited to
        // them with the alternatives preserved.
        await expect(playerPage.locator('#battle-turn')).toHaveText('1');
        const decision = playerPage.locator('.event-decision', {
            hasText: chosenBy(TEST_USER.username),
        });
        await expect(decision).toBeVisible();
        await decision.locator('summary').click();
        await expect(decision.locator('ul li').first()).toContainText('score');

        // The DM's page catches the completed turn purely by polling, and
        // Advance is theirs again.
        await expect(adminPage.locator('#battle-turn'))
            .toHaveText('1', { timeout: 15000 });
        await expect(adminPage.locator('#advance-turn')).toBeEnabled();

        // A full reload reproduces the played turn from the database.
        await playerPage.reload();
        await expect(playerPage.locator('.turn-group[data-turn="1"]')).toBeVisible();
        await expect(
            playerPage.locator('.event-decision', {
                hasText: chosenBy(TEST_USER.username),
            })
        ).toBeVisible();

        await stopCoverage(playerPage, `${testInfo.title} (player context)`);
        await playerContext.close();
    });

    // Issue #210: the player's lobby reloads when the battle starts, and the
    // page it leaves keeps running until the started page's response
    // arrives. Its poll used to ask for the reload again on every tick, and
    // each reload aborts the one before it, so a started page slower to
    // answer than one poll (a loaded machine) never arrived and the player
    // stayed in the lobby.
    // Holding the player's page load for longer than two polls makes that
    // window certain instead of a matter of load.
    test('a started page slower than the poll still takes the player out of the lobby', async ({ adminPage, browser }, testInfo) => {
        test.setTimeout(60000);
        const battleName = uniqueName('E2E Slow Start');
        await createBattleViaSetup(adminPage, {
            name: battleName, fighters: 1, seed: 42, playerSeats: 1,
        });
        await expect(adminPage.locator('#battle-status')).toHaveText('Lobby');
        const battlePath = new URL(adminPage.url()).pathname;

        const playerContext = await browser.newContext();
        const playerPage = await playerContext.newPage();
        await startCoverage(playerPage);
        await submitPassphrase(playerPage);
        await loginAs(playerPage, TEST_USER);
        await playerPage.goto(battlePath);
        await playerPage.click(`summary:has-text(${JSON.stringify(battleWord('lobby', 'take_place'))})`);
        await playerPage.selectOption('select[name="archetype"]', 'archer');
        await playerPage.click('button:has-text("Join with a generated fighter")');
        // Wait for the joined lobby before Ready, or the click can land on
        // the page the join is replacing (issue #493).
        await expect(playerPage.locator('.lobby-seat.is-you')).toBeVisible();
        await playerPage.click('button:has-text("I\'m ready")');
        await expect(playerPage.locator('.lobby-ready-chip.is-ready')).toBeVisible();
        await expect(playerPage.locator('#battle-status')).toHaveText('Lobby');

        // From here every load of the battle page is held for two and a half
        // polls, and every poll sent while one is held is counted.
        const pollInterval = await playerPage.evaluate(
            () => window.battlePage.POLL_INTERVAL_MS
        );
        const statePath = `${battlePath}state/`;
        let loadsHeld = 0;
        let pageLoads = 0;
        let pollsWhileHeld = 0;
        playerPage.on('request', (request) => {
            if (loadsHeld > 0 && new URL(request.url()).pathname === statePath) {
                pollsWhileHeld += 1;
            }
        });
        await playerPage.route((url) => url.pathname === battlePath, async (route) => {
            pageLoads += 1;
            loadsHeld += 1;
            await new Promise((resolve) => { setTimeout(resolve, pollInterval * 2.5); });
            loadsHeld -= 1;
            await route.continue();
        });

        await expect(adminPage.locator('.lobby-ready-chip.is-ready'))
            .toBeVisible({ timeout: 15000 });
        await adminPage.click('.battle-start-form button[type="submit"]');
        await expect(adminPage.locator('#battle-arena')).toBeVisible({ timeout: 15000 });

        await expect(playerPage.locator('#battle-arena')).toBeVisible({ timeout: 15000 });
        expect(pageLoads).toBe(1);
        expect(pollsWhileHeld).toBe(0);

        await stopCoverage(playerPage, `${testInfo.title} (player context)`);
        await playerContext.close();
    });

    // A refused start is answered with the lobby at the start's own address,
    // where a reload would send the start again (#398).
    test('a refused start is not sent again when the lobby changes', async ({ adminPage, browser }, testInfo) => {
        await createBattleViaSetup(adminPage, {
            name: uniqueName('E2E Refused Start'), fighters: 2, seed: 42, playerSeats: 1,
        });
        const battlePath = new URL(adminPage.url()).pathname;
        const playerContext = await browser.newContext();
        const playerPage = await playerContext.newPage();
        await startCoverage(playerPage);
        await submitPassphrase(playerPage);
        await loginAs(playerPage, TEST_USER);
        await playerPage.goto(battlePath);
        await playerPage.click(`summary:has-text(${JSON.stringify(battleWord('lobby', 'take_place'))})`);
        await playerPage.selectOption('select[name="archetype"]', 'archer');
        await playerPage.click('button:has-text("Join with a generated fighter")');

        // The player is not ready, so the start is refused.
        const startsSent = [];
        adminPage.on('request', (request) => {
            if (new URL(request.url()).pathname === `${battlePath}start/`) {
                startsSent.push(request.method());
            }
        });
        // The Game Master's lobby reloads itself once the player's claim
        // lands; going to it again raced that reload (#452), so wait for it.
        await expect(adminPage.locator('.lobby-ready-chip:not(.is-ready)'))
            .toBeVisible({ timeout: 15000 });
        await adminPage.click('.battle-start-form button[type="submit"]');
        await expect(adminPage).toHaveURL(new RegExp(`${battlePath}start/$`));

        // Readying changes the lobby, and the battle still waits for a start.
        await playerPage.click('button:has-text("I\'m ready")');
        await expect(adminPage.locator('.lobby-ready-chip.is-ready'))
            .toBeVisible({ timeout: 15000 });
        await expect(adminPage).toHaveURL(new RegExp(`${battlePath}$`));
        await expect(adminPage.locator('#battle-status')).toHaveText('Lobby');
        expect(startsSent).toEqual(['POST']);

        await stopCoverage(playerPage, `${testInfo.title} (player context)`);
        await playerContext.close();
    });

    test('starting with a place open asks first, and says why the action waits', async ({ adminPage }) => {
        await createBattleViaSetup(adminPage, {
            name: uniqueName('E2E Open Place'), fighters: 2, seed: 42, playerSeats: 1,
        });
        const start = adminPage.locator('.battle-start-form button[type="submit"]');
        const question = adminPage.locator('.notice-confirm');
        const openPlace = adminPage.locator('.lobby-seat.is-open');

        // Asked, and backed out of: the place is still there to take.
        await start.click();
        await expect(question).toContainText(battleWord('lobby', 'start_open_one'));
        await question.getByRole('button', { name: 'Cancel' }).click();
        await expect(question).toHaveCount(0);
        await adminPage.reload();
        await expect(openPlace).toHaveCount(1);

        // Taken, the start asks nothing and the place fights.
        await adminPage.click(`summary:has-text(${JSON.stringify(battleWord('lobby', 'take_place'))})`);
        await adminPage.selectOption('select[name="archetype"]', 'archer');
        await adminPage.click('button:has-text("Join with a generated fighter")');
        // Wait for the joined lobby before Ready, or the click can land on
        // the page the join is replacing (issue #493).
        await expect(adminPage.locator('.lobby-seat.is-you')).toBeVisible();
        await adminPage.click('button:has-text("I\'m ready")');
        await expect(adminPage.locator('.lobby-ready-chip.is-ready')).toBeVisible();
        await start.click();
        const tokens = adminPage.locator('#battle-arena .arena-combatant');
        await expect(tokens).toHaveCount(3);

        // Only the maker's own figure is marked, on the board and its card (#399).
        const own = adminPage.locator('#battle-arena .arena-combatant.is-yours');
        await expect(own).toHaveCount(1);
        await expect(own.locator('.own-ring')).toHaveCount(1);
        const fills = await tokens.evaluateAll((each) => each.map((token) => (
            [token.classList.contains('is-yours'), token.querySelector('circle').getAttribute('fill')]
        )));
        const ownFill = fills.find(([isYours]) => isYours)[1];
        expect(fills.filter(([, fill]) => fill === ownFill)).toHaveLength(1);
        await expect(adminPage.locator('.combatant-card .own-mark')).toHaveCount(1);

        // On their move the button says what it waits for, until an action is
        // chosen, and choosing one moves the button nowhere (#401).
        await advanceTurn(adminPage);
        const confirm = adminPage.locator('.turn-confirm');
        const needs = adminPage.locator('.turn-needs');
        await expect(confirm).toBeDisabled();
        await expect(needs).toBeVisible();
        await expect(needs).toHaveText(battleWord('turn_panel', 'needs_action'));
        await expect(confirm).toHaveAccessibleDescription(battleWord('turn_panel', 'needs_action'));
        await expect(own.locator('.own-turn')).toHaveCount(1);
        const before = await confirm.boundingBox();
        await adminPage.locator('#turn-panel .turn-option').first().click();
        await expect(confirm).toBeEnabled();
        await expect(needs).toBeHidden();
        expect(await confirm.boundingBox()).toEqual(before);
    });

    test('starting anyway removes the open place', async ({ adminPage }) => {
        await createBattleViaSetup(adminPage, {
            name: uniqueName('E2E Start Without'), fighters: 2, seed: 42, playerSeats: 1,
        });
        await adminPage.click('.battle-start-form button[type="submit"]');
        await adminPage.locator('.notice-confirm')
            .getByRole('button', { name: battleWord('lobby', 'start_open_one_button') }).click();
        await expect(adminPage.locator('#battle-arena .arena-combatant')).toHaveCount(2);
    });
});
