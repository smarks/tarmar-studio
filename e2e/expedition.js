/**
 * What the adventure dashboard's specs share (tarmar-studio #427): starting
 * an expedition, adding a member, finding a member's row, and removing what a
 * spec made.
 *
 * The dashboard's words are configuration (config/expeditions.toml), which
 * Spencer edits with no spec, so nothing here finds a control by what it
 * says: every selector is an id, a class or the address a control posts to.
 */

const { untilTheNextPressCounts } = require('./answered');
const { expect, searchPicker, untilAnswered, TEST_ADMIN } = require('./fixtures');
const { runDjangoShell, readDjangoJson, readDjangoJsonOnce } = require('./django');
const { pinDice } = require('./dice');

/** Where the pages live. */
const EXPEDITIONS_PATH = '/tarmar/gm/expeditions/';
/** The posts the dashboard's controls make, by the end of the path. */
const EXPEDITION_POSTS = {
    add: '/party/add/',
    createCharacter: '/party/create-character/',
    remove: '/remove/',
    pools: '/pools/',
    markDead: '/mark-dead/',
    revive: '/revive/',
    days: '/days/',
    // Encounters and monsters.
    encounterRoll: '/encounters/roll/',
    beastsAdd: '/encounters/add/',
    beastsAddRandom: '/encounters/add-random/',
    peopleAdd: '/encounters/add-people/',
    encounterClear: /\/encounters\/\d+\/clear\/$/,
    figurePools: /\/figures\/\d+\/pools\/$/,
    /** A person's sheet saved in the edit panel. */
    figureSheetChanged: /\/figures\/\d+\/sheet\/changed\/$/,
    figureRename: /\/figures\/\d+\/rename\/$/,
    figureRefine: /\/figures\/\d+\/refine\/$/,
    figureTables: /\/figures\/\d+\/tables\/$/,
    // The combat panel.
    unpair: /\/combat\/pairings\/\d+\/unpair\/$/,
    nextTurn: '/combat/next-turn/',
    endTurn: '/combat/end-turn/',
    rollInitiative: '/combat/roll-initiative/',
    setInitiative: '/combat/set-initiative/',
    /** Roll pressed for one of the rolls outside the workbench. */
    reroll: '/rolls/reroll/',
    workbenchChoose: '/combat/workbench/',
    workbenchNextActor: '/combat/workbench/next-actor/',
    // The Action Resolution panel: a number typed, Roll or Reroll, Accept.
    actionChange: '/combat/action/change/',
    actionRoll: '/combat/action/roll/',
    actionAccept: '/combat/action/accept/',
    endCombat: '/combat/end/',
    // Who has fallen: the saves accepted, a death and a return.
    fighterSave: '/combat/save/',
    fighterMarkDead: '/combat/mark-dead/',
    fighterRevive: '/combat/revive/',
    undo: /\/expeditions\/\d+\/undo\/$/,
    figureRemove: /\/figures\/\d+\/remove\/$/,
    // The name and the notes, each saved when its box is left (autosave.js).
    field: /\/expeditions\/\d+\/update-field\/$/,
};

/** The log's lines, newest first, and the lines under one of them. */
const LOG_ENTRY = '#expedition-log .expedition-log-entry';
const LOG_UNDER = '.expedition-log-under li';
/**
 * One of the dashboard's panels, by the name it carries.
 * @param {string} name
 */
const panel = (name) => `[data-expedition-panel="${name}"]`;
const PARTY_PANEL = panel('party');
/** New expedition on the top bar, and End, or Reopen once it has ended (#548). */
const NEW_EXPEDITION = '#expedition-new';
const END_EXPEDITION = '#expedition-end';
const REOPEN_EXPEDITION = '#expedition-reopen';
/** The top bar's menu, the button that opens and shuts it, and what it holds. */
const EXPEDITION_MENU = '#expedition-menu';
const EXPEDITION_MENU_BUTTON = '#expedition-menu-button';
/** The stage's title: words only, so a press on it presses nothing. */
const STAGE_TITLE = '#expedition-zone-stage-title';
const EXPEDITION_MENU_BODY = '#expedition-menu-body';
const DAYS_PANEL = panel('days');
const MONSTERS_PANEL = panel('monsters');
/**
 * The combat panel; in it the list of who is set against whom, and the
 * workbench with its line, and the action last resolved, kept above the
 * choices as the workbench moves on (issue #520).
 */
const COMBAT = panel('combat');
const PAIRING = '.expedition-pairing';
const WORKBENCH = '#expedition-workbench';
const WORKBENCH_LINE = '#expedition-workbench-line';
/** The Action Resolution panel (issue #594): its dice, all thrown, and one
 *  Accept for the whole action; the same before everything is chosen, every
 *  control of it off; and with its dice thrown. */
const ACTION = '#expedition-action';
const ACTION_WAITING = `${ACTION}[data-action-waiting]`;
const ACTION_THROWN = `${ACTION}:not([data-action-waiting]) #expedition-action-form`;
const ACTION_WHY_NOT = '#expedition-action-why-not';
const ACTION_ACCEPT = '#expedition-action-accept';
const ACTION_REROLL = '#expedition-action-reroll';
/** What the first attack's roll and its damage are called in the page. */
const ATTACK_ROLL = '1-attack-1';
const DAMAGE_ROLL = '1-damage-1';
/** A roll's row, its number, its Roll and what came of it, by its name. */
const actionRow = (slot) => `${ACTION} [data-action-row="${slot}"]`;
const actionBox = (slot) => `${actionRow(slot)} input[name="total:${slot}"]`;
const actionRoll = (slot) => `#expedition-action-${slot}-roll`;
const actionVerdict = (slot) => `#expedition-action-${slot}-verdict`;
/** What to press next, at the foot of the workbench (#583): Next actor while
 *  somebody else can act, End turn while anybody can, Next turn once nobody. */
const NEXT_ACTOR = '#expedition-workbench-next-actor';
const END_TURN = '#expedition-end-turn';
const NEXT_TURN = '#expedition-next-turn';
/** What stands in place of the choices once the turn is over. */
const TURN_OVER = '#expedition-turn-over';
/** The fold in it, with the choices for a fighter who has acted. */
const TURN_OVER_CHANGE = '#expedition-turn-over-change';
/** Every request to an expedition, its page and a reload of it included: a die
 *  may be thrown at any of them, since a roll is made as what asks for it is
 *  drawn. startExpedition pins them all, for every tab, to a seed whose numbers
 *  no spec types that then asks whether its dice were typed: a number typed is
 *  taken for the site's own roll when it is the one the site threw. It gives a
 *  low d20 above the 2, and damage dice that show neither their least nor
 *  their most. A spec after another number pins that one address besides
 *  (pinDice on its page), which goes before this. */
const EXPEDITION_THROWS = '**/gm/expeditions/**';
const SEED_OF_NO_NUMBER_TYPED = 1;
/** Seeds whose d20, first d6s and first 3d6s are none of them what that seed
 *  gives in the same place, nor what each other gives (throwOtherNumbers). */
const SEED_OF_OTHER_NUMBERS = 13;
const SEED_OF_A_THIRD_SET = 29;
const SEED_OF_A_NATURAL_20 = 5;
const SEED_OF_A_NATURAL_1 = 31;
const WORKBENCH_LAST_BLOW = '#expedition-workbench-last-blow';
/** The turn's rolls for initiative waiting to be accepted: the set, and the
 *  one fighter's row of it, whose parts' ids begin with the row's. */
const INITIATIVE_ROLLS = '#expedition-initiative-rolls';
const INITIATIVE_ROW = `${INITIATIVE_ROLLS} [data-roll]`;
/** The fold that holds the rows of everybody outside the party (#596). */
const INITIATIVE_OTHERS = `${INITIATIVE_ROLLS}-others`;
/** The survival saves waiting to be accepted, over the rest of the page, the
 *  same way; their panel, which is always there; and the lines that name who
 *  is dying and lead to it, each at its own place (SAVES_PLACES) or on a
 *  fighter's card. */
const SAVES_PANEL = panel('saves');
const SAVE_ROLLS = '#expedition-saves-rolls';
const SAVE_ROW = `${SAVE_ROLLS} [data-roll]`;
const SAVES_WAITING = '[data-saves-waiting]';
/** The places where a press can make a save due, each with such a line, as
 *  expeditions/saves_waiting.py names them. */
const SAVES_PLACES = ['days', 'turn', 'workbench', 'undo'];
/** The link at one of them, or on a fighter's card, by their ref. */
const savesLink = (place) => `[data-expedition-saves-waiting="${place}"] a`;
/** Says which roll stands in a place that another may take. */
const ROW_OF = 'data-expedition-row-of';
/** Marks a roll whose box holds a number somebody dies of. */
const GRAVE = 'data-roll-grave';
/** Where the workbench writes, once, that it waits for those rolls. */
const WORKBENCH_WAITS = '#expedition-workbench-target-why-not';
/**
 * The combat panel's two sides, the party's cards and everyone else's, and a
 * fighter's card.
 */
const PARTY_SIDE = '[data-combat-side="party"]';
const OTHERS_SIDE = '[data-combat-side="others"]';
const FIGHTER_CARD = '.expedition-fighter';
const OTHERS_CARD = `${OTHERS_SIDE} ${FIGHTER_CARD}`;

/**
 * The expedition's id in a dashboard's path.
 * @param {string} dashboard - the dashboard's path, as startExpedition returns it
 * @returns {number}
 */
function expeditionIdOf(dashboard) {
    return Number(dashboard.match(/(\d+)\/$/)[1]);
}

/** The party's cards on the combat panel. */
const partyCards = (page) => page.locator(`${COMBAT} ${PARTY_SIDE} ${FIGHTER_CARD}`);
/** Everyone else's cards on the combat panel: monsters and people. */
const othersCards = (page) => page.locator(`${COMBAT} ${OTHERS_SIDE} ${FIGHTER_CARD}`);

/**
 * How the page names a fighter (``member-<id>`` or ``figure-<id>``): the
 * card's own attribute, the value the workbench's lists send.
 * @param {import('@playwright/test').Locator} card - a fighter's card
 * @returns {Promise<string>}
 */
const fighterRef = (card) => card.getAttribute('data-fighter');

/**
 * A form static/js/expedition.js has posted and not yet heard back on: it
 * marks the form as it posts, and clears the mark in the same synchronous run
 * that paints the answer (or shows the refusal), with no wait between. While
 * the mark stands, the page drops another submit of that form.
 */
const PENDING_FORM = '[data-expedition-pending]';

/**
 * Wait until no form on the dashboard is waiting for its answer: every action
 * form posted through submitAction has been painted, or its refusal shown.
 *
 * Only those forms carry the mark. A self-saving field's save (autosave.js)
 * and a card's repaint (repaintCharacter) post without it, so this does not wait
 * for them; nor for a pending form that a paint has since replaced, which is
 * no longer on the page to be found. Then until the next press counts, for the
 * presses a spec makes by hand, without untilAnswered.
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<void>}
 */
async function untilNothingPending(page) {
    await page.waitForFunction((selector) => !document.querySelector(selector), PENDING_FORM);
    await untilTheNextPressCounts(page);
}

/**
 * Do something on the dashboard that posts, and come back once the page has
 * painted the server's answer (issue #512): the answer lands before
 * static/js/expedition.js draws it, so a read straight after untilAnswered
 * can see the panel as it stood before.
 *
 * It waits first for any earlier post to be painted, so the action works on
 * the page that post drew and is not dropped as a second submit of a form
 * still waiting; then, after the answer, for no form to be waiting. As the
 * mark is cleared in the same run as the paint, that means painted, and it
 * holds for a refusal too, drawn with the record it carries or written beside
 * the form.
 * @param {import('@playwright/test').Page} page
 * @param {string} post - one of EXPEDITION_POSTS
 * @param {() => Promise<unknown>} action - what posts, e.g. a click
 * @param {object} [options] - as untilAnswered takes them
 * @returns {Promise<import('@playwright/test').Response>} the server's answer
 */
async function untilPainted(page, post, action, options = {}) {
    await untilNothingPending(page);
    const answer = await untilAnswered(page, post, action, options);
    await untilNothingPending(page);
    return answer;
}

/**
 * Make one choice on the combat workbench (the actor, the target, the arc,
 * an option, a response) and come back once the page has painted it.
 * @param {import('@playwright/test').Page} page
 * @param {() => Promise<unknown>} action - what chooses, e.g. a selectOption
 * @returns {Promise<import('@playwright/test').Response>} the server's answer
 */
function chooseAndPaint(page, action) {
    return untilPainted(page, EXPEDITION_POSTS.workbenchChoose, action);
}

/**
 * Every control on the dashboard that is there and disabled, which none may
 * be (#582) but a form on its way and, in the Action Resolution panel (#594),
 * the whole panel while a choice is wanting, a gray row (the damage of an
 * attack that did none), and Accept beside a number that cannot be used. A
 * button that is hidden is not there; one in a shut fold is.
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<string[]>} each one's opening tag
 */
async function disabledControls(page) {
    await untilNothingPending(page);
    return page.locator('#expedition-dashboard').evaluate((dashboard, meant) => (
        Array.from(dashboard.querySelectorAll(':disabled, [aria-disabled="true"]'))
            .filter((control) => !control.closest(meant) && getComputedStyle(control).visibility !== 'hidden')
            .map((control) => control.cloneNode(false).outerHTML)
    ), `${ACTION_WAITING}, ${ACTION} .is-off, ${ACTION}:has([aria-invalid="true"]) ${ACTION_ACCEPT}`);
}

/**
 * Choose on the combat workbench, each choice sent as it changes: the actor
 * and the target by their refs, the range when one is given, one of the
 * actor's options and, when the option asks for one, the target's response.
 * A choice the workbench already shows is not sent again.
 * @param {import('@playwright/test').Page} page
 * @param {{actor: string, target: string, range?: string, letter?: string|null, response?: string}} choices
 *   - letter: the option's letter; left out, the first that can be chosen;
 *     null, none is chosen. response: by its value, "none" unless another
 *     is given.
 * @returns {Promise<import('@playwright/test').Locator>} the workbench
 */
async function chooseOnTheWorkbench(page, {
    actor, target, range = undefined, letter = undefined, response = 'none',
}) {
    const bench = page.locator(`${COMBAT} ${WORKBENCH}`);
    // What the workbench shows is read before each choice, so a post the
    // spec made before this is painted first.
    await untilNothingPending(page);
    for (const [select, ref] of [['#expedition-workbench-actor', actor], ['#expedition-workbench-target', target]]) {
        if (await bench.locator(select).inputValue() !== ref) {
            await chooseAndPaint(page, () => bench.locator(select).selectOption(ref));
        }
    }
    if (range !== undefined && await bench.locator('input[name="range"]').inputValue() !== range) {
        await setOnTheWorkbench(page, 'range', range);
    }
    if (letter === null) return bench;
    // The first is the actor's own; one named may be the Game Master's call.
    const option = letter ? optionOf(page, letter)
        : bench.locator('#expedition-workbench-options input[name="letter"]').first();
    await expect(option).toBeEnabled();
    if (!await option.isChecked()) await chooseAndPaint(page, () => option.check());
    const responses = bench.locator('#expedition-workbench-responses');
    const chosen = responses.locator(`input[value="${response}"]`);
    if (await responses.locator('input').count() > 0 && !await chosen.isChecked()) {
        await chooseAndPaint(page, () => chosen.check());
    }
    return bench;
}

/**
 * One of the actor's options on the combat workbench, theirs or the Game
 * Master's call: its radio button.
 * @param {import('@playwright/test').Page} page
 * @param {string} letter - what it sends
 */
const optionOf = (page, letter) => page.locator(`${COMBAT} ${WORKBENCH} input[name="letter"][value="${letter}"]`);

/**
 * Have a fighter do one of the things that change how they stand or what they
 * hold, on the workbench, the one place it is chosen (issue #597): chosen with
 * Nobody the target, and accepted. Once the turn is over the choices are in a
 * fold, which is opened.
 * @param {import('@playwright/test').Page} page
 * @param {string} dashboard - the dashboard's path
 * @param {string} actor - the fighter's ref
 * @param {'defend'|'dodge'|'standUp'|'stopDefending'|'stopDodging'|'goDown'|'readyAgain'} does
 *   - the first three are offered as the rules offer them, Defend to one who
 *     is engaged and Dodge to one who is not, and take the fighter's action
 */
async function doOnTheWorkbench(page, dashboard, actor, does) {
    await untilNothingPending(page);
    const { nobody, sends } = onTheRecord(dashboard);
    const change = page.locator(TURN_OVER_CHANGE);
    if (await change.count()) await openFold(change);
    await chooseOnTheWorkbench(page, { actor, target: nobody, letter: sends[does] });
    await untilPainted(page, EXPEDITION_POSTS.actionAccept, () => page.click(`${COMBAT} ${ACTION_ACCEPT}`));
}

/**
 * Two fighters engaged, and a turn begun in which neither has acted: one
 * strikes the other and misses, the next turn begins and its rolls for
 * initiative are accepted.
 * @param {import('@playwright/test').Page} page
 * @param {string} dashboard - the dashboard's path
 * @param {{actor: string, target: string}} fighters
 */
async function engageAndBeginTheNextTurn(page, dashboard, { actor, target }) {
    const bench = await chooseThePricedAttack(page, dashboard, { actor, target });
    const face = Number(await bench.locator(WORKBENCH_LINE).getAttribute('data-face'));
    expect(face, 'a number that misses without a natural 1').toBeGreaterThan(2);
    await resolveWithAttack(page, face - 1);
    await nextTurnAndItsInitiative(page);
}

/**
 * Choose the attack the workbench prices for an actor against a target (the
 * paired attack, or the shot from a range), as the server reads it.
 * @param {import('@playwright/test').Page} page
 * @param {string} dashboard - the dashboard's path
 * @param {{actor: string, target: string, range?: string, response?: string}} choices
 * @returns {Promise<import('@playwright/test').Locator>} the workbench
 */
async function chooseThePricedAttack(page, dashboard, choices) {
    await chooseOnTheWorkbench(page, { ...choices, letter: null });
    const letter = onTheRecord(dashboard).pricedLetter;
    expect(letter, 'the workbench prices an attack').not.toBe('');
    return chooseOnTheWorkbench(page, { ...choices, letter });
}

/**
 * Set one of the workbench's numbers (the range or the modifier) and send it
 * as the box is left.
 * @param {import('@playwright/test').Page} page
 * @param {'range'|'modifier'} name
 * @param {string} value
 */
async function setOnTheWorkbench(page, name, value) {
    const box = page.locator(`${COMBAT} ${WORKBENCH} input[name="${name}"]`);
    await chooseAndPaint(page, () => box.fill(value).then(() => box.blur()));
}

/**
 * Type a number into a box of the Action Resolution panel and leave the box,
 * and come back once the page has drawn what it comes to. A number that is
 * there already is not sent.
 * @param {import('@playwright/test').Page} page
 * @param {string|number} total
 * @param {string} [box] - the box's selector: the attack's unless given
 * @param {object} [options] - as untilAnswered takes them
 */
async function typeOnTheAction(page, total, box = actionBox(ATTACK_ROLL), options = {}) {
    await untilNothingPending(page);
    const number = page.locator(box);
    if (await number.inputValue() === String(total)) return;
    const { actionChange } = EXPEDITION_POSTS;
    await untilPainted(page, actionChange, () => number.fill(String(total)).then(() => number.blur()), options);
}

/**
 * Accept the action with the numbers its panel shows, and come back once it is
 * written.
 * @param {import('@playwright/test').Page} page
 */
async function acceptAction(page) {
    await untilPainted(page, EXPEDITION_POSTS.actionAccept, () => (
        page.locator(`${COMBAT} ${ACTION_ACCEPT}`).click()
    ));
    await expect(page.locator(`${COMBAT} ${WORKBENCH_LAST_BLOW}`)).toBeVisible();
}

/**
 * Type the attack's number and accept the action with it, the rest of its
 * dice as the site threw them.
 * @param {import('@playwright/test').Page} page
 * @param {string|number} total
 */
async function resolveWithAttack(page, total) {
    await typeOnTheAction(page, total);
    await acceptAction(page);
}

/**
 * One fighter's row of the rolls that wait together.
 * @param {string} set - INITIATIVE_ROLLS or SAVE_ROLLS
 * @param {string} ref - how the page names them, as fighterRef gives it
 * @returns {string} the row's selector
 */
const rollRow = (set, ref) => `${set}-${ref}`;
/** One fighter's row of the rolls for initiative. */
const initiativeRow = (ref) => rollRow(INITIATIVE_ROLLS, ref);
/** One fighter's row of the survival saves. */
const saveRow = (ref) => rollRow(SAVE_ROLLS, ref);

/**
 * The rolls of a set the page shows as waiting, by the fighter's ref: the
 * number in each one's box.
 * @param {import('@playwright/test').Page} page
 * @param {string} set - INITIATIVE_ROLLS or SAVE_ROLLS
 * @returns {Promise<Object<string, number>>}
 */
function rollsWaiting(page, set) {
    return page.locator(`${set} [data-roll]`).evaluateAll((rows, before) => Object.fromEntries(rows.map((row) => [
        row.id.slice(before.length), Number(row.querySelector('input[name="total"]').value),
    ])), `${set}-`.slice(1));
}
/** The rolls for initiative the page shows as waiting. */
const initiativeWaiting = (page) => rollsWaiting(page, INITIATIVE_ROLLS);
/** The survival saves the page shows as waiting. */
const savesWaiting = (page) => rollsWaiting(page, SAVE_ROLLS);

/**
 * What the site threw for a roll, as the server last drew it, whatever has
 * been typed over it since: the page puts a typed number back in a box drawn
 * again, so the box alone would hide a die thrown afresh.
 * @param {import('@playwright/test').Page} page
 * @param {string} row - the roll's selector: initiativeRow or saveRow
 * @returns {Promise<number>}
 */
const thrownFor = async (page, row) => Number(
    await page.locator(`${row} input[name="total"]`).getAttribute('value'),
);

/**
 * Press Accept all on a set of rolls, each taken at the number in its box,
 * and come back with none waiting.
 * @param {import('@playwright/test').Page} page
 * @param {string} set - INITIATIVE_ROLLS or SAVE_ROLLS
 * @param {string} post - what takes them, one of EXPEDITION_POSTS
 */
async function acceptEveryRoll(page, set, post) {
    await untilPainted(page, post, () => page.click(`${set}-accept-all`));
    await expect(page.locator(set)).toHaveCount(0);
}
/** Accept every roll for initiative. */
const acceptEveryInitiative = (page) => acceptEveryRoll(page, INITIATIVE_ROLLS, EXPEDITION_POSTS.rollInitiative);
/** Accept every survival save. */
const acceptEverySave = (page) => acceptEveryRoll(page, SAVE_ROLLS, EXPEDITION_POSTS.fighterSave);

/**
 * Accept one fighter's survival save at the number in its box.
 * @param {import('@playwright/test').Page} page
 * @param {string} ref
 * @param {object} [options] - as untilAnswered takes them
 */
function acceptSave(page, ref, options = {}) {
    return untilPainted(page, EXPEDITION_POSTS.fighterSave, () => page.click(`${saveRow(ref)}-accept`), options);
}

/**
 * Press Accept with the keyboard and, its answer held back, press it again and
 * go on with Tab; then let the answer come. Meanwhile nothing the page says of
 * itself changes, nor anything of the button that has the keyboard. The change
 * is then said once.
 * @param {import('@playwright/test').Page} page
 * @param {object} asked
 * @param {string} asked.row - the roll or the action accepted, its selector
 * @param {string} asked.post - what takes it, one of EXPEDITION_POSTS
 * @param {string} asked.tabbedTo - what Tab goes to while the answer is
 *     awaited, a selector
 * @param {string} asked.then - what the keyboard is on once it has come
 */
async function tabWhileAnAcceptIsAwaited(page, {
    row, post, tabbedTo, then,
}) {
    await untilNothingPending(page);
    let letGo;
    const held = new Promise((resolve) => { letGo = resolve; });
    const address = `**${post}`;
    await page.route(address, async (route) => {
        await held;
        await route.fallback();
    });
    const accept = page.locator(`${row}-accept`);
    await accept.focus();
    await page.evaluate(() => {
        window.heard = [];
        window.said = [];
        const status = document.querySelector('[data-expedition-status]');
        const note = (records) => records.forEach(({ target, type, attributeName }) => {
            const element = target.nodeType === Node.ELEMENT_NODE ? target : target.parentElement;
            if (!element) return;
            if (type === 'attributes' && target === document.activeElement) window.heard.push(attributeName);
            if (type !== 'attributes' && element.closest('[aria-live], [role="status"], [role="alert"]')) window.heard.push('live');
        });
        new MutationObserver(note).observe(document.body, {
            attributes: true, childList: true, characterData: true, subtree: true,
        });
        new MutationObserver(() => { if (status.textContent) window.said.push(status.textContent); })
            .observe(status, { childList: true });
    });
    const answered = page.waitForResponse((response) => response.url().endsWith(post));
    await page.keyboard.press('Enter');
    await expect(page.locator(PENDING_FORM)).toHaveCount(1);
    await page.keyboard.press('Enter');
    expect(await page.evaluate(() => window.heard)).toEqual([]);
    await page.keyboard.press('Tab');
    await expect(page.locator(tabbedTo)).toBeFocused();
    letGo();
    await (await answered).finished();
    await untilNothingPending(page);
    await expect(page.locator(then)).toBeFocused();
    await expect(page.locator('[data-expedition-status]')).not.toBeEmpty();
    expect(await page.evaluate(() => window.said)).toHaveLength(1);
    await page.unroute(address);
}

/** How far down the screen a control stands for a press, as standAt takes it:
 *  near its foot, near its top, or in its middle. */
const NEAR_THE_FOOT = 0.98;
const NEAR_THE_TOP = 0.02;
const IN_THE_MIDDLE = 0.5;

/**
 * Put a control at a stated height on the screen, wherever the page was
 * scrolled to. What a press brings under the pointer depends on it. The page
 * is given a screen of room above and below, so that its ends keep nothing
 * from its place.
 * @param {import('@playwright/test').Page} page
 * @param {string|import('@playwright/test').Locator} control
 * @param {number} [down] - how far down: 0 its top at the top of the screen,
 *     1 its foot at the foot
 */
async function standAt(page, control, down = IN_THE_MIDDLE) {
    const one = typeof control === 'string' ? page.locator(control) : control;
    const off = await one.evaluate((element, share) => {
        document.body.style.paddingBlock = '100vh';
        const box = element.getBoundingClientRect();
        window.scrollBy({ top: box.top - share * (window.innerHeight - box.height), behavior: 'instant' });
        const now = element.getBoundingClientRect();
        return Math.abs(now.top - share * (window.innerHeight - now.height));
    }, down);
    expect(off, `the control stands ${down} down the screen`).toBeLessThan(2);
}

/** When a page's own clock starts for acceptWithADoublePress. */
const DOUBLE_PRESS_DAY = '2030-01-01T00:00:00Z';

/**
 * Press an Accept twice, of a set, of one roll or of an action, as a double
 * click, a double tap or two quick Enters do, and hold the page to taking the
 * one roll, whether the answer comes between the two presses or after them
 * both. With the answer the next roll is drawn, the keyboard on it, and a
 * third press there does nothing either. The page's timers are stopped meanwhile, so no press
 * waits on the clock.
 * @param {import('@playwright/test').Page} page - its clock installed at
 *     DOUBLE_PRESS_DAY
 * @param {object} asked
 * @param {string} asked.row - the roll accepted, its selector
 * @param {string} [asked.gone] - what an answer takes off the page, where
 *     that is not the roll: its selector
 * @param {string} [asked.button] - which of its buttons, as its id ends
 * @param {string} [asked.control] - what is pressed instead, a set's Accept
 *     all, its selector
 * @param {string} [asked.next] - the roll the keyboard is then on, which may
 *     stand in the same place; none when the last of them is accepted
 * @param {string} [asked.after] - what the keyboard is on then instead
 * @param {string} asked.post - what takes a roll, one of EXPEDITION_POSTS
 * @param {'click'|'Enter'} asked.by
 * @param {boolean} asked.late - whether the answer comes after both presses
 * @param {number} asked.hour - the hour of that day the page's clock stops at,
 *     later at each call, since a clock only goes forward
 */
async function acceptWithADoublePress(page, {
    row, gone, button = 'accept', control = `${row}-${button}`, next, after, post, by, late, hour,
}) {
    await untilNothingPending(page);
    const accept = page.locator(control);
    const which = gone || `${row}[${ROW_OF}="${await page.locator(row).getAttribute(ROW_OF)}"]`;
    const pressed = page.locator(which);
    await expect(pressed).toHaveCount(1);
    await standAt(page, accept);
    const box = await accept.boundingBox();
    const at = [box.x + box.width / 2, box.y + box.height / 2];
    // Whatever the second press lands on, it posts nothing.
    const posts = [];
    const posted = (request) => { if (request.method() === 'POST') posts.push(new URL(request.url()).pathname); };
    page.on('request', posted);
    let letGo;
    const held = new Promise((resolve) => { letGo = resolve; });
    const address = `**${post}`;
    await page.route(address, async (route) => {
        if (late) await held;
        await route.fallback();
    });
    await page.clock.pauseAt(`2030-01-01T${String(hour).padStart(2, '0')}:00:00Z`);
    const press = async (clickCount) => {
        if (by === 'Enter') await page.keyboard.press('Enter');
        else {
            await page.mouse.down({ clickCount });
            await page.mouse.up({ clickCount });
        }
    };
    if (by === 'Enter') await accept.focus();
    else await page.mouse.move(...at);
    const answered = page.waitForResponse((response) => response.url().endsWith(post));
    await press(1);
    const drawn = async () => {
        await (await answered).finished();
        await expect(pressed).toHaveCount(0);
        await expect(page.locator(next || after)).toBeFocused();
    };
    if (!late) await drawn();
    await press(2);
    letGo();
    if (late) await drawn();
    await press(3);
    await page.clock.resume();
    await untilNothingPending(page);
    expect(posts.map((path) => path.endsWith(post)), `posts by ${by}, the answer ${late ? 'late' : 'at once'}: ${posts}`).toEqual([true]);
    page.off('request', posted);
    await page.unroute(address);
}

/**
 * Press Roll on one fighter's survival save, the dice pinned.
 * @param {import('@playwright/test').Page} page
 * @param {string} ref
 * @param {number} seed - the seed whose dice the spec names
 */
async function rollSaveWithSeed(page, ref, seed) {
    const throws = `**${EXPEDITION_POSTS.reroll}`;
    await pinDice(page, throws, seed);
    await untilPainted(page, EXPEDITION_POSTS.reroll, () => page.click(`${saveRow(ref)}-again`));
    await page.unroute(throws);
}

/**
 * What the server says each number of a roll comes to, as it sent them with
 * the row: the page looks a number up here and knows no rule.
 * @param {import('@playwright/test').Page} page
 * @param {string} row - the row's selector
 * @returns {Promise<{lowest: number, highest: number, words: string, grave: boolean}[]>}
 */
async function bandsOf(page, row) {
    return JSON.parse(await page.locator(row).getAttribute('data-bands'))
        .map(([lowest, highest, words, grave]) => ({ lowest, highest, words, grave }));
}

/**
 * The highest number a fighter lives of and the lowest one they die of, by
 * what the server sent with their save.
 * @param {import('@playwright/test').Page} page
 * @param {string} ref
 * @returns {Promise<{lives: {total: number, words: string}, dies: {total: number, words: string}}>}
 */
async function savesOf(page, ref) {
    const bands = await bandsOf(page, saveRow(ref));
    const lives = bands.findLast((band) => !band.grave);
    const dies = bands.find((band) => band.grave);
    return {
        lives: { total: lives.highest, words: lives.words },
        dies: { total: dies.lowest, words: dies.words },
    };
}

/**
 * Begin the next turn as the page lets the Game Master, whoever has acted:
 * Next turn once everybody who can has, else End turn, its question answered
 * yes (#583). Comes back once the turn begun is painted.
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<import('@playwright/test').Response>} the server's answer
 */
async function beginNextTurn(page) {
    await untilNothingPending(page);
    await expect(page.locator(`${NEXT_TURN}, ${END_TURN}`)).toBeVisible();
    if (await page.locator(NEXT_TURN).count()) {
        return untilPainted(page, EXPEDITION_POSTS.nextTurn, () => page.click(NEXT_TURN));
    }
    return untilPainted(page, EXPEDITION_POSTS.endTurn, async () => {
        await page.click(END_TURN);
        await page.click(CONFIRM_YES);
    });
}

/**
 * Begin the next turn and accept every roll for its initiative, so the
 * workbench is on the first to move.
 * @param {import('@playwright/test').Page} page
 */
async function nextTurnAndItsInitiative(page) {
    await beginNextTurn(page);
    await acceptEveryInitiative(page);
}

/**
 * Hold the Action Resolution panel to the rolls it shows, in order, the gray
 * ones with them: by their names, as actionRow takes them.
 * @param {import('@playwright/test').Page} page
 * @param {string[]} slots
 */
async function expectRolls(page, slots) {
    await expect.poll(() => page.locator(`${ACTION} [data-action-row]`).evaluateAll(
        (rows) => rows.map((row) => row.dataset.actionRow),
    )).toEqual(slots);
}

/**
 * Type the d20 the workbench's line says hits, short of a natural 20, and the
 * least its damage dice can show, or with `end` 'max' the most, and accept: the
 * same blow on every run, where dice the site rolled could miss, fumble or
 * fell (#527).
 * @param {import('@playwright/test').Page} page
 * @param {'min'|'max'} [end]
 */
async function typeAHit(page, end = 'min') {
    const bench = page.locator(`${COMBAT} ${WORKBENCH}`);
    const face = await bench.locator(WORKBENCH_LINE).getAttribute('data-face');
    expect(Number(face)).toBeLessThan(20);
    await typeOnTheAction(page, face);
    const damage = actionBox(DAMAGE_ROLL);
    await typeOnTheAction(page, await page.locator(damage).getAttribute(end), damage);
    await acceptAction(page);
}

/**
 * Open one of the dashboard's folds, if it is not open already.
 * @param {import('@playwright/test').Locator} fold - its `details`
 * @returns {Promise<import('@playwright/test').Locator>} the fold
 */
async function openFold(fold) {
    if (!await fold.evaluate((details) => details.open)) {
        await fold.locator(':scope > summary').click();
    }
    await expect(fold).toHaveAttribute('open', '');
    return fold;
}

/**
 * Open the fold that holds the rolls for initiative of everybody outside the
 * party, whose rows cannot be seen or pressed until it is.
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<import('@playwright/test').Locator>} the fold
 */
function openOthersInitiative(page) {
    return openFold(page.locator(INITIATIVE_OTHERS));
}

/** The dashboard's other values set by hand, each by its form's id: every
 *  one is folded under a line of its own (issue #553). */
const BY_HAND = {
    initiative: '#expedition-initiative-set-form',
    daysCount: '#expedition-days-set-form',
    beastByName: '#expedition-beast-by-name',
    beastAtRandom: '#expedition-beast-at-random',
    people: '#expedition-people-by-hand',
};

/**
 * The fold a form of the dashboard is kept in.
 * @param {import('@playwright/test').Page} page
 * @param {string} form - the form's selector, one of BY_HAND
 * @returns {import('@playwright/test').Locator} its `details`
 */
function foldOf(page, form) {
    return page.locator(`details.expedition-control:has(> ${form})`);
}

/**
 * Open the folds some of the values set by hand are kept in.
 * @param {import('@playwright/test').Page} page
 * @param {...string} forms - each one of BY_HAND
 */
async function openByHand(page, ...forms) {
    for (const form of forms) await openFold(foldOf(page, form));
}

/** The page's confirm panel (static/js/notify.js), and the buttons in it
 *  that say yes and no. */
const CONFIRM_PANEL = '.notice-confirm';
const CONFIRM_YES = `${CONFIRM_PANEL} .confirm-actions button:not(.secondary)`;
const CONFIRM_NO = `${CONFIRM_PANEL} .confirm-actions button.secondary`;

/**
 * Start an expedition; ends on its dashboard. Its dice are pinned from here on
 * (EXPEDITION_THROWS), in every tab of the page's context.
 * @param {import('@playwright/test').Page} page - a Game Master's page
 * @param {string} name - a name no other test shares (e2e/unique-name.js)
 * @param {{party?: string}} [options] - the name of a party that stands, to
 *     take it; without one the expedition forms a new party of its own name
 * @returns {Promise<string>} the dashboard's path
 */
async function startExpedition(page, name, { party = '' } = {}) {
    // Once, however many expeditions a test starts.
    await page.context().unroute(EXPEDITION_THROWS);
    await pinDice(page.context(), EXPEDITION_THROWS, SEED_OF_NO_NUMBER_TYPED);
    await page.goto(`${EXPEDITIONS_PATH}create/`);
    await page.fill('#id_name', name);
    if (party) await choosePartyNamed(page, party);
    await page.click('.expedition-form button[type="submit"]');
    await page.waitForURL(/\/tarmar\/gm\/expeditions\/\d+\/$/);
    await expect(page.locator('h1')).toHaveText(name);
    return new URL(page.url()).pathname;
}

/**
 * Have every die thrown for this page from here on show another number than the
 * dice startExpedition pinned. Each request starts its seed afresh, so a roll
 * thrown again shows the number it had: a test that a reload, a second tab or
 * a redraw keeps a roll asks for this once the roll is thrown and before what
 * draws it again, or it could not fail.
 * @param {import('@playwright/test').Page} page - the page, or the second tab
 * @param {number} [seed] - SEED_OF_A_THIRD_SET for one of two tabs that are to
 *     agree on a roll thrown after both were asked for other numbers
 */
async function throwOtherNumbers(page, seed = SEED_OF_OTHER_NUMBERS) {
    await pinDice(page, EXPEDITION_THROWS, seed);
}

/**
 * Have the dice for this page be the ones startExpedition pinned again, for
 * another roll to be thrown before throwOtherNumbers is asked for once more.
 * @param {import('@playwright/test').Page} page
 */
async function throwTheFirstNumbers(page) {
    await page.unroute(EXPEDITION_THROWS);
}

/**
 * Choose a party by name in an expedition's party picker: search for it, as
 * a Game Master with more parties than one page would, then select it.
 * @param {import('@playwright/test').Page} page - on a page with the picker
 * @param {string} partyName
 */
async function choosePartyNamed(page, partyName) {
    await searchPicker(page, '#expedition-party-picker-search', partyName);
    const option = page.locator('#expedition-party-select option', { hasText: partyName });
    await page.selectOption('#expedition-party-select', await option.getAttribute('value'));
}

/**
 * Set a member's current Fatigue through the card's own control.
 * @param {import('@playwright/test').Page} page - on the dashboard
 * @param {string} characterName
 * @param {number|string} fatigue
 * @param {{expectStatus?: number}} [options] - the status a refusal under
 *     test answers with
 */
async function setFatigue(page, characterName, fatigue, options = {}) {
    const row = memberRow(page, characterName);
    await openFold(row.locator('details.expedition-control').first());
    await untilPainted(page, EXPEDITION_POSTS.pools, async () => {
        await row.locator('input[name="fatigue"]').fill(String(fatigue));
        await row.locator('form[action$="/pools/"] button[type="submit"]').click();
    }, options);
}

/**
 * Set a monster's current Body through its own card's control.
 * @param {import('@playwright/test').Page} page - on the dashboard
 * @param {number|string} body
 * @param {number} [which] - the card's place in the monsters panel
 */
async function setMonsterBody(page, body, which = 0) {
    const card = figureCards(page).nth(which);
    await openFold(card.locator('details.expedition-control').first());
    await card.locator('input[name="body"]').fill(String(body));
    await untilPainted(page, EXPEDITION_POSTS.figurePools, () => (
        card.locator('form[action$="/pools/"] button[type="submit"]').click()
    ));
}

/**
 * A member's current Fatigue and its maximum, read off the card: "44/44".
 * @param {import('@playwright/test').Locator} row
 * @returns {Promise<{current: number, maximum: number}>}
 */
async function fatigueOf(row) {
    const figure = await row.locator('.expedition-pool-fatigue .expedition-pool-figure').textContent();
    const [current, maximum] = figure.trim().split('/').map(Number);
    return { current, maximum };
}

/**
 * Run a few lines of Python against the suite's database, for what a spec
 * needs done that no page does (a party's owner deleting their account).
 * @param {string} script
 */
function inTheDatabase(script) {
    runDjangoShell(script);
}

/**
 * A member's row on the dashboard.
 * @param {import('@playwright/test').Page} page
 * @param {string} characterName
 */
function memberRow(page, characterName) {
    return page.locator('.expedition-member', { hasText: characterName });
}

/**
 * Add a character to the expedition's party through the dashboard's picker.
 * @param {import('@playwright/test').Page} page - on the dashboard
 * @param {string} characterName
 */
async function addMember(page, characterName) {
    const shelfRow = page.locator('.party-addable-row', { hasText: characterName });
    await untilPainted(page, EXPEDITION_POSTS.add, async () => {
        await searchPicker(page, '#expedition-character-filter', characterName);
        await shelfRow.locator('button').click();
    });
    await expect(memberRow(page, characterName)).toBeVisible();
}

/**
 * Dice for an encounter that is a band of people the loaded canon's group
 * tables split, with what the tables make of the same dice; or null when the
 * loaded canon has no such tables. Asked of the server's own code, so no row
 * of any canon is written in a spec. The tables do not change under a
 * running server, so this is read once for the worker.
 * @returns {{terrain: string, seed: number, entry: string, count: number,
 *     strength: string, roles: string[], people: number, beasts: number}|null}
 */
function pinnedBand() {
    return readDjangoJsonOnce(`
import json
from common.rolling import Roller
from encounters.generation import TERRAINS, generate_encounter
from expeditions.groups import compose_group, load_groups

def found():
    split = load_groups()
    for terrain in TERRAINS:
        for seed in range(1, 300):
            roller = Roller(seed=seed)
            rolled = generate_encounter(terrain, roller=roller)
            if rolled.entry.name in split and 3 <= (rolled.count or 0) <= 6:
                band = compose_group(rolled.entry.name, rolled.count, roller)
                people = [m for m in band.members if m.fights_as.archetype]
                if len(people) >= 2:
                    return {
                        "terrain": terrain,
                        "seed": seed,
                        "entry": rolled.entry.name,
                        "count": rolled.count,
                        "strength": band.strength,
                        "roles": [m.role for m in band.members],
                        "people": len(people),
                        "beasts": len(band.members) - len(people),
                    }
    return None

print("PINNED_BAND " + json.dumps(found()))
`, 'PINNED_BAND');
}

/**
 * Every monster's card on the dashboard.
 * @param {import('@playwright/test').Page} page - on the dashboard
 * @returns {import('@playwright/test').Locator}
 */
function figureCards(page) {
    return page.locator('.expedition-figure');
}

/**
 * Add a catalog beast by name through the encounters panel's own form.
 *
 * A name the box's list lacks leaves Add switched off (#490), so a spec that
 * wants the server's own refusal of one says sentAnyway: the form is sent
 * past its switched-off button, as a stale or scripted page would send it.
 * @param {import('@playwright/test').Page} page - on the dashboard
 * @param {string} beastName - a name the bestiary has, unless sentAnyway
 * @param {number} [count]
 * @param {{expectStatus?: number, sentAnyway?: boolean}} [options] - the
 *     status a refusal under test answers with, and whether to send the
 *     form with its Add switched off
 */
async function addBeastNamed(page, beastName, count = 1, { sentAnyway = false, ...options } = {}) {
    await openByHand(page, BY_HAND.beastByName);
    const form = page.locator(BY_HAND.beastByName);
    await untilPainted(page, EXPEDITION_POSTS.beastsAdd, async () => {
        await form.locator('input[name="beast"]').fill(beastName);
        await form.locator('input[name="count"]').fill(String(count));
        await (sentAnyway
            ? form.evaluate((sent) => sent.requestSubmit())
            : form.locator('button[type="submit"]').click());
    }, options);
}

/**
 * Add people by hand through the encounters panel's own form.
 *
 * Someone the server says it cannot build leaves Add switched off (#493), so
 * a spec that wants the add's own refusal says sentAnyway, as for a beast.
 * @param {import('@playwright/test').Page} page - on the dashboard
 * @param {string} calling - who: an archetype's name or a calling
 * @param {number} [count]
 * @param {{expectStatus?: number, sentAnyway?: boolean}} [options] - the
 *     status a refusal under test answers with, and whether to send the
 *     form with its Add switched off
 */
async function addPeople(page, calling, count = 1, { sentAnyway = false, ...options } = {}) {
    await openByHand(page, BY_HAND.people);
    const form = page.locator(BY_HAND.people);
    await untilPainted(page, EXPEDITION_POSTS.peopleAdd, async () => {
        await form.locator('input[name="person"]').fill(calling);
        await form.locator('input[name="count"]').fill(String(count));
        await (sentAnyway
            ? form.evaluate((sent) => sent.requestSubmit())
            : form.locator('button[type="submit"]').click());
    }, options);
}

/**
 * The day count as the dashboard shows it.
 * @param {import('@playwright/test').Page} page - on the dashboard
 * @returns {import('@playwright/test').Locator}
 */
function daysCount(page) {
    return page.locator('#expedition-days-count');
}

/**
 * Open the top bar's menu (#526), which holds the expedition's name and
 * Delete: shut as the page loads, it hides them. Pressed as the Game Master
 * presses it, and only when it is shut, so a spec may call this before each
 * thing it does in the menu.
 * @param {import('@playwright/test').Page} page - on the dashboard
 */
async function openExpeditionMenu(page) {
    const menu = page.locator(EXPEDITION_MENU);
    if (!(await menu.evaluate((details) => details.open))) await page.click(EXPEDITION_MENU_BUTTON);
    await expect(page.locator(EXPEDITION_MENU_BODY)).toBeVisible();
}

/**
 * Shut the top bar's menu, as the Game Master does: by its button. Open, it
 * is drawn over the page under it, and on a narrow screen that is the first
 * of the party's cards, so a spec shuts it before it presses anything there.
 * @param {import('@playwright/test').Page} page - on the dashboard
 */
async function shutExpeditionMenu(page) {
    const menu = page.locator(EXPEDITION_MENU);
    if (await menu.evaluate((details) => details.open)) await page.click(EXPEDITION_MENU_BUTTON);
    await expect(page.locator(EXPEDITION_MENU_BODY)).toBeHidden();
}

/** On an ended expedition's page alone: that it has ended. */
const ENDED_NOTICE = '#expedition-ended-notice';

/**
 * End the expedition, as the Game Master does, and wait for its own page to
 * come back as an ended one's.
 * @param {import('@playwright/test').Page} page - on the dashboard
 */
async function endExpedition(page) {
    await page.click(END_EXPEDITION);
    await page.click(CONFIRM_YES);
    await expect(page.locator(ENDED_NOTICE)).toBeVisible();
}

/**
 * Reopen an ended expedition, and wait for its page to come back as one
 * under way.
 * @param {import('@playwright/test').Page} page - on the ended dashboard
 */
async function reopenExpedition(page) {
    await page.click(REOPEN_EXPEDITION);
    await page.click(CONFIRM_YES);
    await expect(page.locator(ENDED_NOTICE)).toHaveCount(0);
}

/**
 * Type in one of the dashboard's self-saving boxes and leave it, coming back
 * once the server has answered the save.
 * @param {import('@playwright/test').Page} page - on the dashboard
 * @param {string} box - the box's selector: '#expedition-notes', or
 *     '#expedition-name' once openExpeditionMenu has shown it
 * @param {string} text
 * @param {{expectStatus?: number}} [options] - the status a refusal under
 *     test answers with
 */
async function saveBox(page, box, text, options = {}) {
    await page.locator(box).fill(text);
    await untilAnswered(page, EXPEDITION_POSTS.field, () => page.locator(box).blur(), options);
}

/**
 * Delete the expeditions a spec made, and the people their dashboards
 * generated. An expedition outlives the account that started it (its log is
 * kept), so the teardown's account delete does not reach it. A generated
 * person is a character of the account that rolled, which a spec shares with
 * every other, so each is deleted here: the ones a figure still names, and
 * the ones whose figure was removed, which carry the expedition's name before
 * their own (battle.generation.generate_character). Fails if one is left.
 * @param {string} name - the exact name the spec gave it, one no other
 *     record's name starts with (e2e/unique-name.js)
 */
function deleteExpeditionsNamed(name) {
    runDjangoShell(`
from characters.constants import name_within_rule
from characters.models import Character
from expeditions.models import Expedition, ExpeditionFigure

name = ${JSON.stringify(name)}
expeditions = Expedition.objects.filter(name=name)
named = name_within_rule(name, fallback=name) + " "
linked = ExpeditionFigure.objects.filter(
    expedition__in=expeditions, character__isnull=False
).values_list("character_id", flat=True)
Character.objects.filter(pk__in=list(linked)).delete()
Character.objects.filter(name__startswith=named, is_played=False).delete()
expeditions.delete()
assert not Character.objects.filter(name__startswith=named).exists(), "a generated character was left behind"
`);
}

/**
 * Put one weapon in the hands of the characters a Django filter names, and
 * give them the same attributes and pools every run. Given several, the first
 * is in hand and the rest carried (issue #524). The weapons replace their
 * whole kit: armour, shield, arrows and anything else they carried
 * go. A character's attributes are rolled, and what a row needs, who may
 * close with whom, how long a crossbow takes to load and how much a wound
 * leaves all turn on them: left to the draw, a spec here could pass for one
 * character and fail for the next. Fails if the filter names nobody.
 * @param {string} filter - the arguments of a `Character.objects.filter`
 * @param {string|string[]} itemId - the weapon's item id in the loaded
 *     canon, or several, the one in hand first
 * @param {{trainedInItAlone?: boolean}} [options] - set their skills to the
 *     weapon in hand's own Weapon skill at level 1 and nothing else (a location's
 *     skill goes too, and the record of where it came from), for a
 *     character whose skills were rolled with a weapon of its own
 */
function armCharacters(filter, itemId, { trainedInItAlone = false } = {}) {
    runDjangoShell(`
from characters.models import Character
from characters.skills import points_for_level
from characters.weapon_skill import weapon_skill_name

item_ids = ${JSON.stringify([].concat(itemId))}
item_id = item_ids[0]
fixed = dict(
    equipment=[{"item_id": each, "quantity": 1} for each in item_ids],
    strength=14, dexterity=12, intelligence=10, wisdom=13, constitution=15, charisma=8,
    fatigue_roll=7, fatigue_damage=0, body_damage=0,
)
if ${trainedInItAlone ? 'True' : 'False'}:
    fixed["skills"] = {weapon_skill_name(item_id): points_for_level(1)}
    fixed["origin_skill"] = ""
updated = Character.objects.filter(${filter}).update(**fixed)
assert updated >= 1, "no character was armed"
`);
}

/**
 * Put one weapon in a character's hand, with the same numbers every run
 * ({@link armCharacters}); given several, the first in hand and the rest
 * carried.
 * @param {string} characterName - the exact name the spec gave them
 * @param {string|string[]} itemId - the weapon's item id in the loaded canon,
 *     or several
 */
function armWith(characterName, itemId) {
    armCharacters(`name=${JSON.stringify(characterName)}`, itemId);
}

/**
 * Put one weapon in the hand of every person a dashboard has generated,
 * trained in it alone, with the same numbers every run
 * ({@link armCharacters}). A person's weapon and its Weapon skill were
 * rolled with the rest of them, so the skill goes with the weapon. The
 * figures read their characters afresh, so the dashboard's next answer
 * shows them armed.
 * @param {string} dashboard - the dashboard's path
 * @param {string} itemId - the weapon's item id in the loaded canon
 */
function armPeopleWith(dashboard, itemId) {
    const id = expeditionIdOf(dashboard);
    const people = readDjangoJson(`
import json
from expeditions.models import ExpeditionFigure

ids = list(
    ExpeditionFigure.objects.filter(expedition_id=${id}, character__isnull=False)
    .values_list("character_id", flat=True)
)
print("PEOPLE " + json.dumps(ids))
`, 'PEOPLE');
    armCharacters(`pk__in=${JSON.stringify(people)}`, itemId, { trainedInItAlone: true });
}

/**
 * Put a broadsword in a character's hand, with the same numbers every run
 * ({@link armWith}).
 * @param {string} characterName - the exact name the spec gave them
 */
function armWithASword(characterName) {
    armWith(characterName, 'broadsword');
}

/**
 * The lowest face of the d20 that hits, by the rules: the roll and its bonus
 * must reach the Target Number, a natural 20 always hits and a natural 1
 * never does.
 * @param {{target_number: number, bonus: number}} exchange
 */
const faceNeeded = (exchange) => Math.min(20, Math.max(2, exchange.target_number - exchange.bonus));

/**
 * What the server reads for each pairing of the expedition a dashboard path
 * names (with the engine's name for the attack each priced row resolves),
 * each fighter's card, what the engine says each fact is worth, and the
 * Game Master's workbench: the draft, its reasons and what its actions wrote.
 * @param {string} dashboard - the dashboard's path
 */
function onTheRecord(dashboard) {
    const id = expeditionIdOf(dashboard);
    return readDjangoJson(`
import json
from tarmar_engine import hexes
from tarmar_engine.actions import DISENGAGED_OPTIONS, ENGAGED_OPTIONS
from expeditions.combat import combat_table, members_at_the_table, read_exchange
from expeditions import free_options, workbench
from expeditions.models import KIND_ACTION, Expedition, Seat
from expeditions.resolve import PAYLOAD_PAIRING, PAYLOAD_SEATS, ROLLS
from expeditions.seating import DEFENDING
from expeditions.wording import words

expedition = Expedition.objects.get(pk=${id})
table = combat_table(expedition)
draft = expedition.workbenches.first()
bench = workbench.reading(expedition, draft.game_master) if draft else None
member_seat = Seat.objects.filter(expedition=expedition, member__isnull=False).first()
member = next(iter(members_at_the_table(expedition)), None)
action = expedition.events.filter(kind=KIND_ACTION, undone_at__isnull=True).order_by("-sequence").first()

print("COMBAT_RECORD " + json.dumps({
    "turn": table.turn,
    # What Select target sends for Nobody, the actor's own action.
    "nobody": workbench.NOBODY,
    "kinds": list(expedition.events.values_list("kind", flat=True)),
    # The kind an action's line is written with, as the log marks it.
    "kindAction": KIND_ACTION,
    "exchanges": [
        {
            "attacker": exchange.attacker,
            "target": exchange.target,
            "arc": exchange.pairing.arc,
            "range": exchange.pairing.range_hexes,
            "modifier": exchange.pairing.modifier,
            "line": exchange.line,
            # A priced row has both its fighters seated.
            "attack": exchange.priced_attack if exchange.line else None,
            "why_not": exchange.why_not,
            "face": exchange.face,
            "target_number": exchange.target_number,
            "bonus": exchange.bonus,
            "options": [option.letter for option in exchange.options],
        }
        for exchange in (read_exchange(pairing) for pairing in expedition.pairings.order_by("pk"))
    ],
    # The workbench's line for the option chosen, priced as the engine
    # prices it, with the facts it was priced from.
    "bench": {
        "arc": bench.arc,
        "range": bench.range_hexes,
        "modifier": bench.modifier,
        "line": next((option.details for option in bench.options if option.chosen), ""),
        # The engine's name for the attack the line prices, before anything
        # is thrown: a throw can change it (a fumble that drops the weapon).
        "attack": bench.exchange.priced_attack if bench.exchange.line else None,
        "face": bench.exchange.face,
        "target_number": bench.exchange.target_number,
        "bonus": bench.exchange.bonus,
        "options": [option.letter for option in bench.options],
        "acted": bench.actor_acted,
    } if bench and bench.exchange and bench.priced else None,
    # Why the action chosen cannot be taken yet: what the Action Resolution
    # panel says while it waits.
    "actionWhyNot": workbench.action_why_not(bench) if bench else "",
    # The options the workbench lists, whatever is chosen, each with whether
    # it is aimed at the target (an option aimed at nobody is the actor's own
    # action, issue #524).
    "shownOptions": [
        {"letter": option.letter, "aimed": option.aimed} for option in bench.shown_options
    ] if bench else [],
    "pricedLetter": bench.exchange.priced_letter if bench and bench.exchange else "",
    "stances": {seat.pk: seat.table_state for seat in expedition.seats.all()},
    "cards": {
        card.ref: {
            "chips": list(card.chips),
            # What the workbench offers them that uses no action (issue #597).
            "free": [option.code for option in free_options.offered(card.figure)] if card.figure else [],
            "reload": card.figure.weapon.reload_turns_left if card.figure else None,
            "last_shot_spent": card.figure.last_shot_spent if card.figure else None,
        }
        for card in (*table.party, *table.others)
    },
    "pairings": expedition.pairings.count(),
    # The workbench's draft and what it says, whatever is chosen.
    "actor": bench.actor if bench else "",
    "target": bench.target if bench else "",
    "letter": bench.letter if bench else "",
    "response": bench.response if bench else "",
    # The action last resolved, shown above the choices (issue #520): whose
    # it was, then drawn as the log draws it, the summary and the lines
    # under it (issue #521).
    "lastBlow": {
        "heading": bench.last_blow.heading,
        "summary": bench.last_blow.entry.heading,
        "details": [detail.text for detail in bench.last_blow.entry.details],
    } if bench and bench.last_blow else None,
    "nextActorWhyNot": bench.next_actor_why_not if bench else "",
    # Why the actor or target the draft names reads as not chosen: felled
    # since, or dead.
    "unchosenWhyNot": bench.unchosen_why_not if bench else "",
    # What the workbench's form sends for each thing a fighter does about how
    # they stand and what they hold, by doOnTheWorkbench's names for them.
    "sends": {
        "defend": next(letter for letter, name in ENGAGED_OPTIONS.items() if name == "DEFEND"),
        "dodge": next(letter for letter, name in DISENGAGED_OPTIONS.items() if name == "DODGE"),
        "standUp": next(letter for letter, name in ENGAGED_OPTIONS.items() if name == "STAND UP"),
        "stopDefending": free_options.STOP_DEFENDING,
        "stopDodging": free_options.STOP_DODGING,
        "goDown": free_options.GOES_DOWN,
        "readyAgain": free_options.READY_AGAIN,
    },
    "defendingWord": words().combat_panel.defending,
    "seats": expedition.seats.count(),
    "actions": expedition.events.filter(kind=KIND_ACTION, undone_at__isnull=True).count(),
    # The newest action's line: the pairing it was for, its sides and rolls.
    "newestPairing": action.payload.get(PAYLOAD_PAIRING) if action else None,
    "newestSides": len(action.payload.get(PAYLOAD_SEATS, [])) if action else 0,
    "newestRolls": len(action.payload.get(ROLLS, [])) if action else 0,
    "memberDefends": bool(member_seat and member_seat.table_state.get(DEFENDING)),
    "memberId": member.pk if member else None,
    "memberFatigue": member.current_fatigue if member else None,
    "figures": [
        {"fatigue_damage": figure.fatigue_damage, "body_damage": figure.body_damage}
        for figure in expedition.figures.order_by("pk")
    ],
    "newest_action_rolls": [
        {key: roll[key] for key in ("purpose", "faces", "stated", "rolled_again")}
        for roll in (
            expedition.events.filter(kind=KIND_ACTION).order_by("-sequence").values_list("payload", flat=True).first()
            or {"rolls": []}
        )["rolls"]
    ],
    "members": [
        {
            "name": membership.character.name,
            "fatigue": membership.character.current_fatigue,
            "fatigue_maximum": membership.character.pools()[0],
            "fatigue_damage": membership.character.fatigue_damage,
            "body_damage": membership.character.body_damage,
            "fight_lines": sum(
                expedition.name in str(entry.get("new", ""))
                for entry in membership.character.history or []
            ),
        }
        for membership in (expedition.party.memberships.select_related("character") if expedition.party else [])
    ],
    "side_bonus": hexes.arc_to_hit_bonus("side"),
    "rear_bonus": hexes.arc_to_hit_bonus("rear"),
    "defend_bonus": hexes.DEFEND_DODGE_TN_BONUS,
}))
`, 'COMBAT_RECORD');
}

/** In the log, the words that say how a line came out (#551). */
const OUTCOME = '.expedition-outcome';

/**
 * That a line of the log has one outcome marked in it, and that the browser
 * paints it the colour the sheets name for what it means for the party.
 * @param {import('@playwright/test').Locator} line - a heading or a line under it
 * @param {'good'|'bad'|'neutral'} tone
 * @returns {Promise<string>} the colour painted
 */
async function expectOutcome(line, tone) {
    const outcome = line.locator(OUTCOME);
    await expect(outcome).toHaveCount(1);
    await expect(outcome).toHaveClass(new RegExp(`\\bis-${tone}\\b`));
    const { painted, named } = await outcome.evaluate((words, property) => {
        const probe = document.createElement('span');
        probe.style.color = `var(${property})`;
        document.body.append(probe);
        const colours = { painted: getComputedStyle(words).color, named: getComputedStyle(probe).color };
        probe.remove();
        return colours;
    }, `--colour-outcome-${tone}`);
    expect(painted).toBe(named);
    return painted;
}

/** The first word of the line daysThatMeetNothing's read prints. */
const QUIET_DAYS_TAG = 'QUIET_DAYS';

/**
 * A seed under which the days one request adds each meet nothing: every
 * day's check by day and check in the evening come up "no encounter" on the
 * loaded canon's page for `terrain` (by default the plains a new expedition
 * starts on, #490), so none calls for a follow-up or stands an encounter.
 * The seed holds for one request of up to `days` days: pinned on the days
 * address (dice.js pinDice) it is sent afresh with every request, whose
 * rolls start again from it, so every "+1 day", and every count set no more
 * than `days` higher, meets nothing; Undo stays one press and no figure
 * stands by chance. With what the days panel says of the terrain's checks,
 * and the two lines the first day's checks write.
 * @param {{terrain?: string, days?: number}} [options]
 * @returns {{terrain: string, seed: number, note: string, lines: string[]}}
 */
function daysThatMeetNothing({ terrain, days = 1 } = {}) {
    return readDjangoJsonOnce(`
import json
from common.rolling import Roller, pinned_dice
from expeditions import days as day_count
from expeditions.encounter_checks import load_checks
from expeditions.models import STARTING_TERRAIN, Expedition

def found(terrain, days):
    here = (load_checks() or {}).get(terrain)
    if here is None:
        raise SystemExit(f"the loaded canon does not check the {terrain}")
    checks = (here.by_day, here.in_the_evening)
    for seed in range(1, 5000):
        with pinned_dice(seed):
            faces = [
                Roller().roll(check.dice, purpose=day_count.CHECK_PURPOSES[check.kind]).total
                for _day in range(days)
                for check in checks
            ]
        if not any(check.meets(face) for check, face in zip(checks * days, faces)):
            return {
                "terrain": terrain,
                "seed": seed,
                "note": day_count.check_note(Expedition(terrain=terrain)),
                "lines": [
                    day_count.check_line(check, 1, face)
                    for check, face in zip(checks, faces)
                ],
            }
    raise SystemExit(f"no seed under 5000 meets nothing for {days} days on the {terrain}")

print("${QUIET_DAYS_TAG} " + json.dumps(found(${terrain ? JSON.stringify(terrain) : 'STARTING_TERRAIN'}, ${Number(days)})))
`, QUIET_DAYS_TAG);
}

/**
 * Put a character on the board of a live battle of the Game Master's.
 * @param {string} characterName - the exact name the spec gave them
 * @param {string} battleName
 * @returns {string} the path of the battle's own page
 */
function onALiveBoard(characterName, battleName) {
    return readDjangoJson(`
import json
from django.contrib.auth import get_user_model
from django.urls import reverse
from battle.services import create_battle
from characters.models import Character
battle = create_battle(
    get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)}),
    name=${JSON.stringify(battleName)}, count=1, seed=3,
    character_ids=(Character.objects.get(name=${JSON.stringify(characterName)}).pk,),
)
print("BATTLE " + json.dumps(reverse("battle:detail", args=[battle.pk])))
`, 'BATTLE');
}

/** Delete the battles of a name, which lets go whoever they hold. */
function deleteBattlesNamed(name) {
    inTheDatabase(`
from battle.models import Battle
Battle.objects.filter(name=${JSON.stringify(name)}).delete()
`);
}

/** The dashboard's edit panel, and the sheet framed in it. */
const EDIT_PANEL = '#expedition-edit-panel';
const EDIT_PANEL_CLOSE = `${EDIT_PANEL} [data-edit-panel-close]`;
/** The name on a card that opens the character's sheet in it. */
const OPENS_EDITOR = '[data-expedition-edit-panel]';

/**
 * Open a character's sheet in the edit panel by the name on their card, a
 * party member's or a person's, and come back once the editor is there.
 * @param {import('@playwright/test').Page} page - on the dashboard
 * @param {import('@playwright/test').Locator} card
 * @param {(name: import('@playwright/test').Locator) => Promise<unknown>} [press]
 *     how the name is pressed, a click unless told otherwise
 * @returns {Promise<import('@playwright/test').FrameLocator>} the sheet
 */
async function openEditorOf(page, card, press = (name) => name.click()) {
    const name = card.locator(OPENS_EDITOR);
    const character = await card.getAttribute('data-character-id');
    await press(name);
    await expect(page.locator(EDIT_PANEL)).toBeVisible();
    const frame = `${EDIT_PANEL} iframe`;
    await expect(page.locator(frame)).toHaveAttribute('src', new RegExp(`/${character}/`));
    const sheet = page.frameLocator(frame);
    await expect(sheet.locator('#id_name')).toHaveValue(/\S/);
    return sheet;
}

module.exports = {
    ACTION, ACTION_WAITING, ACTION_THROWN, ACTION_WHY_NOT, ACTION_ACCEPT, ACTION_REROLL, ATTACK_ROLL, DAMAGE_ROLL,
    actionRow, actionBox, actionRoll, actionVerdict, typeOnTheAction, acceptAction, resolveWithAttack, expectRolls,
    disabledControls,
    EDIT_PANEL,
    EDIT_PANEL_CLOSE,
    OPENS_EDITOR,
    openEditorOf,
    onALiveBoard,
    deleteBattlesNamed,
    untilNothingPending,
    OUTCOME,
    expectOutcome,
    daysThatMeetNothing,
    EXPEDITIONS_PATH,
    EXPEDITION_POSTS,
    CONFIRM_PANEL,
    CONFIRM_YES,
    CONFIRM_NO,
    LOG_ENTRY,
    COMBAT,
    PAIRING,
    WORKBENCH,
    WORKBENCH_LINE,
    NEXT_ACTOR,
    END_TURN,
    NEXT_TURN,
    TURN_OVER,
    TURN_OVER_CHANGE,
    beginNextTurn,
    SEED_OF_A_NATURAL_20,
    SEED_OF_A_NATURAL_1,
    WORKBENCH_LAST_BLOW,
    PARTY_SIDE,
    partyCards,
    othersCards,
    fighterRef,
    chooseOnTheWorkbench,
    chooseThePricedAttack,
    optionOf,
    doOnTheWorkbench,
    engageAndBeginTheNextTurn,
    openFold,
    setOnTheWorkbench,
    INITIATIVE_ROLLS,
    INITIATIVE_ROW,
    SAVES_PANEL,
    SAVE_ROLLS,
    SAVE_ROW,
    SAVES_WAITING,
    SAVES_PLACES,
    savesLink,
    DOUBLE_PRESS_DAY,
    acceptWithADoublePress,
    tabWhileAnAcceptIsAwaited,
    NEAR_THE_FOOT,
    NEAR_THE_TOP,
    standAt,
    GRAVE,
    saveRow,
    savesWaiting,
    savesOf,
    acceptSave,
    acceptEverySave,
    rollSaveWithSeed,
    WORKBENCH_WAITS,
    INITIATIVE_OTHERS,
    openOthersInitiative,
    initiativeRow,
    initiativeWaiting,
    acceptEveryInitiative,
    nextTurnAndItsInitiative,
    typeAHit,
    untilPainted,
    chooseAndPaint,
    OTHERS_SIDE,
    expeditionIdOf,
    MONSTERS_PANEL,
    PARTY_PANEL,
    DAYS_PANEL,
    FIGHTER_CARD,
    OTHERS_CARD,
    LOG_UNDER,
    startExpedition,
    throwOtherNumbers,
    SEED_OF_A_THIRD_SET,
    throwTheFirstNumbers,
    thrownFor,
    choosePartyNamed,
    memberRow,
    addMember,
    BY_HAND,
    foldOf,
    openByHand,
    setFatigue,
    setMonsterBody,
    fatigueOf,
    daysCount,
    NEW_EXPEDITION,
    END_EXPEDITION,
    REOPEN_EXPEDITION,
    EXPEDITION_MENU,
    EXPEDITION_MENU_BUTTON,
    STAGE_TITLE,
    EXPEDITION_MENU_BODY,
    openExpeditionMenu,
    shutExpeditionMenu,
    endExpedition,
    reopenExpedition,
    saveBox,
    figureCards,
    pinnedBand,
    addBeastNamed,
    addPeople,
    inTheDatabase,
    deleteExpeditionsNamed,
    armWith,
    armPeopleWith,
    armWithASword,
    faceNeeded,
    onTheRecord,
};
