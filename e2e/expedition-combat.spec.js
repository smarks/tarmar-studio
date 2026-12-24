/**
 * The adventure dashboard's combat panel (tarmar-studio #427), as a Game
 * Master uses it at the table: set one fighter against another with two
 * presses, the keyboard or a drag; read what the attacker needs on the d20;
 * state the arc, the range and his own modifier; have a figure defend; and
 * begin the next turn.
 *
 * Nothing is rolled here and no number is this file's. What the page shows
 * for a pairing is held to what the server reads from the records for it
 * (expeditions.combat.read_exchange, asked through a Django shell), which is
 * the engine's own arithmetic; and a change of the facts is held to the
 * engine's own difference for it. No row of any canon is written here.
 *
 * No control is found by what it says: the dashboard's words are
 * configuration (config/expeditions.toml).
 */

const {
    test, expect, loginAs, TEST_ADMIN, untilAnswered, scrollsSideways, createNamedCharacter,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoJson } = require('./django');
const { pinDice } = require('./dice');
const { PHONE_SCREEN, inEitherFont, expectTouchTarget } = require('./phone-layout');
const {
    EXPEDITION_POSTS, CONFIRM_YES, startExpedition, addMember, addBeastNamed,
    deleteExpeditionsNamed, armWithASword,
} = require('./expedition');

const LOG_ENTRY = '#expedition-log .expedition-log-entry';
const COMBAT = '[data-expedition-panel="combat"]';
const EXCHANGE = '.expedition-exchange';
const LINE = '.expedition-exchange-line';
const ARROW = '[data-expedition-arrows] line';
const PICK = '[data-expedition-pick]';

/**
 * The lowest face of the d20 that hits, by the rules: the roll and its bonus
 * must reach the Target Number, a natural 20 always hits and a natural 1
 * never does.
 * @param {{target_number: number, bonus: number}} exchange
 */
const faceNeeded = (exchange) => Math.min(20, Math.max(2, exchange.target_number - exchange.bonus));

/**
 * What the server reads for each pairing of the expedition a dashboard path
 * names, and what the engine says each fact is worth.
 * @param {string} dashboard - the dashboard's path
 */
function onTheRecord(dashboard) {
    const id = Number(dashboard.match(/(\d+)\/$/)[1]);
    return readDjangoJson(`
import json
from tarmar_engine import hexes
from expeditions.combat import combat_table
from expeditions.models import Expedition
from expeditions.wording import words

expedition = Expedition.objects.get(pk=${id})
table = combat_table(expedition)
print("COMBAT_RECORD " + json.dumps({
    "turn": table.turn,
    "kinds": list(expedition.events.values_list("kind", flat=True)),
    "exchanges": [
        {
            "attacker": exchange.attacker,
            "target": exchange.target,
            "arc": exchange.pairing.arc,
            "range": exchange.pairing.range_hexes,
            "modifier": exchange.pairing.modifier,
            "line": exchange.line,
            "why_not": exchange.why_not,
            "face": exchange.face,
            "target_number": exchange.target_number,
            "bonus": exchange.bonus,
            "options": [option.letter for option in exchange.options],
        }
        for exchange in table.exchanges
    ],
    "stances": {seat.pk: seat.table_state for seat in expedition.seats.all()},
    "pairings": expedition.pairings.count(),
    "held": [pairing.stated for pairing in expedition.pairings.order_by("pk")],
    "figures": [
        {"fatigue_damage": figure.fatigue_damage, "body_damage": figure.body_damage}
        for figure in expedition.figures.order_by("pk")
    ],
    "newest_action_rolls": [
        {"purpose": roll["purpose"], "stated": roll["stated"]}
        for roll in (
            expedition.events.filter(kind="action").order_by("-sequence").values_list("payload", flat=True).first()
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
    "resolve_words": {
        "resolved_all": words().combat_panel.resolved_all,
        "no_monster_set": words().combat_panel.no_monster_set,
    },
}))
`, 'COMBAT_RECORD');
}

/**
 * Seeds for the pinned dice, found by asking the engine and not by knowing
 * any beast's dice. Each seed is played on the pairings' own tables with a
 * roller seeded as the pin seeds one (common.rolling.pinned_dice), and
 * nothing is written.
 *   hit: the first pairing's attack lands and wounds;
 *   miss: it misses, with no fumble;
 *   allMiss: every monster's pairing, played in order off one roller as
 *     "Resolve every monster's attack" plays them, misses with no fumble.
 * @param {string} dashboard - the dashboard's path
 * @param {'monsters'|'members'|'rolled-here'} [whose] - whose pairings are
 *   played: every monster's and person's (as before a member is set to be
 *   rolled here), the party members' own, or everyone "resolve every attack"
 *   takes in
 * @returns {{hit: number, miss: number, allMiss: number}}
 */
function seedsFor(dashboard, whose = 'monsters') {
    const id = Number(dashboard.match(/(\d+)\/$/)[1]);
    const played = {
        monsters: 'Q(attacker__member__isnull=True)',
        members: 'Q(attacker__member__isnull=False)',
        'rolled-here': 'Q(attacker__member__isnull=True) | Q(attacker__member_id__in=expedition.rolled_here)',
    }[whose];
    return readDjangoJson(`
import json
from tarmar_engine.engine import TurnRunner
from battle.profiles import tarmar_engine_profile
from django.db.models import Q
from common.rolling import Roller
from expeditions.combat import ATTACKER_ID, TARGET_ID, lay_pairing, menu_for, paired_attack
from expeditions.models import Expedition
from expeditions.seating import seated

expedition = Expedition.objects.get(pk=${id})
pairings = list(expedition.pairings.filter(${played}).order_by("pk"))

def played(pairing, roller, rolls):
    """The attack's d20, what the blow took and how many rolls it made."""
    attacker = seated(pairing.attacker, ATTACKER_ID)
    target = seated(pairing.target, TARGET_ID)
    laid = lay_pairing(pairing, attacker, target)
    option = paired_attack(pairing, menu_for(laid, attacker))
    attacker.chosen_letter, attacker.chosen_target = option.letter, option.target_id
    before = (target.fatigue, target.body)
    made = len(rolls)
    TurnRunner(laid.state, roller, lambda event: None, tarmar_engine_profile()).execute_action(attacker)
    took = before[0] - target.fatigue + before[1] - target.body
    return rolls[made].faces[0], took, len(rolls) - made

def a_clean_miss(d20, took, thrown):
    return took == 0 and thrown == 1 and d20 > 1

seeds = {}
for seed in range(1, 2000):
    rolls = []
    roller = Roller(seed=seed, on_roll=rolls.append)
    first = played(pairings[0], roller, rolls)
    if "hit" not in seeds and first[1] > 0:
        seeds["hit"] = seed
    if "miss" not in seeds and a_clean_miss(*first):
        seeds["miss"] = seed
    # A miss changes no record, so the rest are played as they will be.
    if "allMiss" not in seeds and a_clean_miss(*first) and all(
        a_clean_miss(*played(pairing, roller, rolls)) for pairing in pairings[1:]
    ):
        seeds["allMiss"] = seed
    if len(seeds) == 3:
        break
print("COMBAT_SEEDS " + json.dumps(seeds))
`, 'COMBAT_SEEDS');
}

/** The numbers a pairing's line carries on the page. */
async function shown(row) {
    const line = row.locator(LINE);
    return {
        face: Number(await line.getAttribute('data-face')),
        target_number: Number(await line.getAttribute('data-target-number')),
        bonus: Number(await line.getAttribute('data-bonus')),
        line: (await line.textContent()).trim(),
    };
}

/** The numbers the server reads for the same pairing. */
function read(exchange) {
    return {
        face: exchange.face, target_number: exchange.target_number, bonus: exchange.bonus, line: exchange.line,
    };
}

test.describe('The adventure dashboard: combat, set and read', () => {
    /** The expeditions each test starts, deleted when the test is over. */
    let expeditionNames = [];

    function named(prefix) {
        const name = uniqueName(prefix);
        expeditionNames.push(name);
        return name;
    }

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
    });

    /**
     * An expedition with one armed member and two of a catalog beast.
     * @returns {Promise<{dashboard: string, member: string}>}
     */
    async function aTable(page, prefix) {
        const member = uniqueName('Swordhand');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWithASword(member);
        const dashboard = await startExpedition(page, named(prefix));
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 2);
        return { dashboard, member };
    }

    const memberButton = (page, member) => page.locator(`${COMBAT} ${PICK}`, { hasText: member });
    const beastButtons = (page) => page.locator(`${COMBAT} [data-combat-side="others"] ${PICK}`);

    test('fighters are set against each other by two presses and by the keyboard, and each row says what the attacker needs', async ({ page }) => {
        test.setTimeout(150000);
        const { dashboard, member } = await aTable(page, 'E2E Combat');
        const combat = page.locator(COMBAT);
        await expect(combat.locator(`[data-combat-side="party"] ${PICK}`)).toHaveCount(1);
        await expect(beastButtons(page)).toHaveCount(2);
        await expect(combat.locator('#expedition-no-exchanges')).toBeVisible();

        // Two presses: the member, then a beast. The first is shown as chosen.
        await memberButton(page, member).click();
        await expect(memberButton(page, member)).toHaveAttribute('aria-pressed', 'true');
        await untilAnswered(page, EXPEDITION_POSTS.pair, () => beastButtons(page).first().click());
        const rows = combat.locator(EXCHANGE);
        await expect(rows).toHaveCount(1);
        await expect(memberButton(page, member)).toHaveAttribute('aria-pressed', 'false');
        await expect(page.locator(ARROW)).toHaveCount(1);

        // The line is what the server reads from the records: the engine's.
        let record = onTheRecord(dashboard);
        expect(record.exchanges).toHaveLength(1);
        expect(record.exchanges[0].attacker).toBe(member);
        expect(record.exchanges[0].face).toBeGreaterThanOrEqual(2);
        expect(await shown(rows.first())).toEqual(read(record.exchanges[0]));
        // Arranging the table writes no line in the log.
        expect(record.kinds).toEqual(['started', 'member_added', 'beasts_added']);

        // The keyboard: the beast, Enter; the member, Enter. Escape lets go.
        await beastButtons(page).first().focus();
        await page.keyboard.press('Enter');
        await expect(beastButtons(page).first()).toHaveAttribute('aria-pressed', 'true');
        const letGoWords = await combat.locator('[data-expedition-combat]').getAttribute('data-let-go-words');
        const beastName = await beastButtons(page).first().getAttribute('data-fighter-name');
        await page.keyboard.press('Escape');
        await expect(beastButtons(page).first()).toHaveAttribute('aria-pressed', 'false');
        // Said, too, for whoever cannot see the button let go.
        expect(letGoWords).toContain('{name}');
        await expect(page.locator('[data-expedition-status]')).toHaveText(letGoWords.replace('{name}', beastName));
        await page.keyboard.press('Enter');
        await memberButton(page, member).focus();
        await untilAnswered(page, EXPEDITION_POSTS.pair, () => page.keyboard.press('Enter'));
        await expect(rows).toHaveCount(2);
        await expect(page.locator(ARROW)).toHaveCount(2);
        await expect(memberButton(page, member)).toBeFocused();

        // The same pair again is refused on the panel, and nothing is added.
        await memberButton(page, member).click();
        await untilAnswered(page, EXPEDITION_POSTS.pair, () => beastButtons(page).first().click(), { expectStatus: 400 });
        await expect(combat.locator('[data-expedition-error]').first()).toBeVisible();
        await expect(rows).toHaveCount(2);
        await combat.locator('[data-expedition-error-dismiss]').first().click();

        // Everything the attacker may do is listed, the engine's own menu.
        const mine = rows.first();
        await mine.locator('details summary').click();
        record = onTheRecord(dashboard);
        await expect(mine.locator('.expedition-options li')).toHaveCount(record.exchanges[0].options.length);
        expect(record.exchanges[0].options.length).toBeGreaterThan(1);

        // From the side: the bonus is the engine's side bonus better.
        const before = record.exchanges[0];
        await mine.locator('select[name="arc"]').selectOption('side');
        await untilAnswered(page, EXPEDITION_POSTS.pairingFacts, () => (
            mine.locator('form[action$="/facts/"] button').click()
        ));
        record = onTheRecord(dashboard);
        expect(record.exchanges[0].arc).toBe('side');
        expect(record.exchanges[0].bonus - before.bonus).toBe(record.side_bonus);
        expect(await shown(mine)).toEqual(read(record.exchanges[0]));
        // The row shows what the position added, the engine's number: in
        // the choice's own label and broken out under the line.
        const signed = (number) => `${number >= 0 ? '+' : ''}${number}`;
        const breakdown = mine.locator('.expedition-exchange-breakdown');
        expect(record.side_bonus).toBeGreaterThan(0);
        expect(record.rear_bonus).toBeGreaterThan(record.side_bonus);
        await expect(breakdown).toHaveAttribute('data-position-bonus', String(record.side_bonus));
        await expect(breakdown).toHaveAttribute('data-priced-arc', 'side');
        await expect(breakdown).toContainText(signed(record.side_bonus));
        await expect(mine.locator('select[name="arc"] option[value="side"]')).toContainText(`(${signed(record.side_bonus)})`);
        await expect(mine.locator('select[name="arc"] option[value="rear"]')).toContainText(`(${signed(record.rear_bonus)})`);
        await expect(mine.locator('select[name="arc"] option[value="front"]')).toContainText(`(${signed(0)})`);
        // From the rear, the rear's; then back to the side for what follows.
        await mine.locator('select[name="arc"]').selectOption('rear');
        await untilAnswered(page, EXPEDITION_POSTS.pairingFacts, () => (
            mine.locator('form[action$="/facts/"] button').click()
        ));
        await expect(breakdown).toHaveAttribute('data-position-bonus', String(record.rear_bonus));
        await expect(breakdown).toHaveAttribute('data-priced-arc', 'rear');
        await expect(breakdown).toContainText(signed(record.rear_bonus));
        expect(onTheRecord(dashboard).exchanges[0].bonus - before.bonus).toBe(record.rear_bonus);
        await mine.locator('select[name="arc"]').selectOption('side');
        await untilAnswered(page, EXPEDITION_POSTS.pairingFacts, () => (
            mine.locator('form[action$="/facts/"] button').click()
        ));
        await expect(breakdown).toHaveAttribute('data-position-bonus', String(record.side_bonus));

        // His own modifier is added to the roll, and the face needed moves.
        await mine.locator('input[name="modifier"]').fill('-3');
        await untilAnswered(page, EXPEDITION_POSTS.pairingFacts, () => (
            mine.locator('form[action$="/facts/"] button').click()
        ));
        const modified = onTheRecord(dashboard).exchanges[0];
        expect(modified.bonus - record.exchanges[0].bonus).toBe(-3);
        expect(modified.target_number).toBe(record.exchanges[0].target_number);
        // Three higher, unless only a natural 20 hits by then.
        expect(record.exchanges[0].face).toBe(faceNeeded(record.exchanges[0]));
        expect(modified.face).toBe(faceNeeded(modified));
        expect(modified.face).toBeGreaterThan(record.exchanges[0].face);
        expect(await shown(mine)).toEqual(read(modified));

        // A sword set at a range has no shot, and the engine offers the
        // charge: the row prices that, at the engine's numbers.
        await mine.locator('input[name="range"]').fill('6');
        await untilAnswered(page, EXPEDITION_POSTS.pairingFacts, () => (
            mine.locator('form[action$="/facts/"] button').click()
        ));
        const charging = onTheRecord(dashboard).exchanges[0];
        expect(charging.why_not).toBe('');
        expect(await shown(mine)).toEqual(read(charging));
        await expect(mine.locator('.expedition-exchange-table-note')).toBeVisible();
        // Farther than a charge reaches, there is no attack by any name:
        // no number, and the row says why.
        await mine.locator('input[name="range"]').fill('30');
        await untilAnswered(page, EXPEDITION_POSTS.pairingFacts, () => (
            mine.locator('form[action$="/facts/"] button').click()
        ));
        await expect(mine.locator(LINE)).toHaveCount(0);
        const outOfReach = onTheRecord(dashboard).exchanges[0].why_not;
        expect(outOfReach).not.toBe('');
        await expect(mine.locator('.expedition-exchange-none')).toHaveText(outOfReach);
        await mine.locator('input[name="range"]').fill('');
        await untilAnswered(page, EXPEDITION_POSTS.pairingFacts, () => (
            mine.locator('form[action$="/facts/"] button').click()
        ));
        await expect(mine.locator(LINE)).toHaveCount(1);

        // After a reload the table is as it was left.
        await page.reload();
        await expect(page.locator(`${COMBAT} ${EXCHANGE}`)).toHaveCount(2);
        await expect(page.locator(ARROW)).toHaveCount(2);
        expect(await shown(page.locator(`${COMBAT} ${EXCHANGE}`).first())).toEqual(read(modified));

        // Parted: one row and one arrow fewer.
        await untilAnswered(page, EXPEDITION_POSTS.unpair, () => (
            page.locator(`${COMBAT} ${EXCHANGE}`).first().locator('form[action$="/unpair/"] button').click()
        ));
        await expect(page.locator(`${COMBAT} ${EXCHANGE}`)).toHaveCount(1);
        await expect(page.locator(ARROW)).toHaveCount(1);
    });

    test('a target that defends is harder to hit until the next turn begins', async ({ page }) => {
        test.setTimeout(150000);
        const { dashboard, member } = await aTable(page, 'E2E Stance');
        const combat = page.locator(COMBAT);
        await memberButton(page, member).click();
        await untilAnswered(page, EXPEDITION_POSTS.pair, () => beastButtons(page).first().click());
        const row = combat.locator(EXCHANGE).first();
        const plain = onTheRecord(dashboard).exchanges[0];
        const beast = combat.locator('[data-combat-side="others"] .expedition-fighter').first();

        await untilAnswered(page, EXPEDITION_POSTS.stance, () => (
            beast.locator('[data-focus-key^="defending-"]').click()
        ));
        await expect(beast.locator('.expedition-chip')).toHaveCount(1);
        let record = onTheRecord(dashboard);
        expect(record.exchanges[0].target_number - plain.target_number).toBe(record.defend_bonus);
        expect(await shown(row)).toEqual(read(record.exchanges[0]));
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'stance');
        // The button pressed still has the focus, and now lets the stance go.
        await expect(beast.locator('[data-focus-key^="defending-"]')).toBeFocused();

        // The next turn lets go of it, the engine's way, and counts the turn.
        await expect(page.locator('#expedition-turn')).toHaveAttribute('data-turn', '0');
        await untilAnswered(page, EXPEDITION_POSTS.nextTurn, () => page.click('#expedition-next-turn'));
        await expect(page.locator('#expedition-turn')).toHaveAttribute('data-turn', '1');
        await expect(beast.locator('.expedition-chip')).toHaveCount(0);
        record = onTheRecord(dashboard);
        expect(record.turn).toBe(1);
        expect(record.exchanges[0].target_number).toBe(plain.target_number);
        expect(await shown(row)).toEqual(read(record.exchanges[0]));
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'turn');

        // Down stays down across a turn.
        await untilAnswered(page, EXPEDITION_POSTS.stance, () => (
            beast.locator('[data-focus-key^="prone-"]').click()
        ));
        await untilAnswered(page, EXPEDITION_POSTS.nextTurn, () => page.click('#expedition-next-turn'));
        await expect(beast.locator('.expedition-chip')).toHaveCount(1);
        expect(Object.values(onTheRecord(dashboard).stances)).toContainEqual({ prone: true });
    });

    test('a wound set on a card moves the combat panel with it, and a drag sets a pairing', async ({ page }) => {
        test.setTimeout(150000);
        const { dashboard, member } = await aTable(page, 'E2E Combat Drag');
        const combat = page.locator(COMBAT);

        // A drag with the mouse, from the member's name to a beast's card.
        // The mouse works in the window's own co-ordinates, so the two are
        // brought into it first.
        await combat.locator('.expedition-combat-sides').scrollIntoViewIfNeeded();
        const from = await memberButton(page, member).boundingBox();
        const onto = await combat.locator('[data-combat-side="others"] .expedition-fighter').first().boundingBox();
        await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2);
        await page.mouse.down();
        await page.mouse.move(onto.x + onto.width / 2, onto.y + onto.height / 2, { steps: 6 });
        await untilAnswered(page, EXPEDITION_POSTS.pair, () => page.mouse.up());
        await expect(combat.locator(EXCHANGE)).toHaveCount(1);
        expect(onTheRecord(dashboard).exchanges[0].attacker).toBe(member);

        // The beast is brought to nothing on its own card in the monsters
        // panel: the combat panel is drawn again with it, and says the
        // target is out of the fight where the number was.
        const card = page.locator('[data-expedition-panel="monsters"] .expedition-figure').first();
        await card.locator('details.expedition-control').first().locator('summary').click();
        await card.locator('input[name="body"]').fill('0');
        await untilAnswered(page, EXPEDITION_POSTS.figurePools, () => (
            card.locator('form[action$="/pools/"] button[type="submit"]').click()
        ));
        const record = onTheRecord(dashboard).exchanges[0];
        expect(record.face).toBeNull();
        await expect(combat.locator(EXCHANGE).first().locator(LINE)).toHaveCount(0);
        await expect(combat.locator(EXCHANGE).first().locator('.expedition-exchange-none')).toHaveText(record.why_not);
        await expect(combat.locator('[data-combat-side="others"] .expedition-fighter-state').first()).toBeVisible();
    });

    test('a monster\'s attack is resolved with the server\'s dice, undone, and the fight closed with one line in the member\'s history', async ({ page }) => {
        test.setTimeout(180000);
        const { dashboard, member } = await aTable(page, 'E2E Resolve');
        const combat = page.locator(COMBAT);
        const party = page.locator('[data-expedition-panel="party"] .expedition-member', { hasText: member });
        const pool = party.locator('.expedition-pool-fatigue .expedition-pool-figure');
        const resolveAddress = '**/combat/pairings/*/resolve/';

        // The beast is set against the member; the member's own row, the
        // other way round, has no Resolve: their player throws those dice.
        await beastButtons(page).first().click();
        await untilAnswered(page, EXPEDITION_POSTS.pair, () => memberButton(page, member).click());
        await memberButton(page, member).click();
        await untilAnswered(page, EXPEDITION_POSTS.pair, () => beastButtons(page).first().click());
        const rows = combat.locator(EXCHANGE);
        await expect(rows).toHaveCount(2);
        const beasts = rows.first();
        const members = rows.nth(1);
        await expect(beasts.locator('form[action$="/resolve/"]').first()).toBeVisible();
        // The member's own row, the other way round, has Resolve too, and
        // says the player's dice may be typed in its place.
        await expect(members.locator('form[action$="/resolve/"]:not(.expedition-option-act)')).toHaveCount(1);
        await expect(members.locator('.expedition-exchange-member-note')).toBeVisible();

        let record = onTheRecord(dashboard);
        const whole = record.members[0].fatigue_maximum;
        await expect(pool).toHaveText(`${whole}/${whole}`);
        const seeds = seedsFor(dashboard);
        expect(Object.keys(seeds).sort()).toEqual(['allMiss', 'hit', 'miss']);

        // A miss, the dice pinned: the log has the engine's lines and the
        // member is as they were.
        await pinDice(page, resolveAddress, seeds.miss);
        await untilAnswered(page, EXPEDITION_POSTS.resolve, () => (
            beasts.locator('form[action$="/resolve/"] button').first().click()
        ));
        let line = page.locator(LOG_ENTRY).first();
        await expect(line).toHaveAttribute('data-event-kind', 'action');
        expect(await line.locator('.expedition-log-under li').count()).toBeGreaterThan(0);
        await expect(pool).toHaveText(`${whole}/${whole}`);
        expect(onTheRecord(dashboard).members[0].fatigue_damage).toBe(0);

        // A hit: the wound is on the member's record at once, and the party
        // panel and the combat panel both show the record.
        await page.unroute(resolveAddress);
        await pinDice(page, resolveAddress, seeds.hit);
        await untilAnswered(page, EXPEDITION_POSTS.resolve, () => (
            beasts.locator('form[action$="/resolve/"] button').first().click()
        ));
        record = onTheRecord(dashboard);
        const hurt = record.members[0];
        expect(hurt.fatigue_damage + hurt.body_damage).toBeGreaterThan(0);
        await expect(pool).toHaveText(`${hurt.fatigue}/${whole}`);
        expect(hurt.fight_lines).toBe(0);
        await expect(page.locator('#expedition-undo-would')).toBeVisible();

        // Undo hands it back, and the line stays in the log, marked.
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(pool).toHaveText(`${whole}/${whole}`);
        expect(onTheRecord(dashboard).members[0].fatigue_damage).toBe(0);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'undone');
        await expect(page.locator(`${LOG_ENTRY}.expedition-log-undone`)).toHaveCount(1);

        // Struck again, and the fight ended, asked first: one line in the
        // member's history, the table cleared, the wound kept.
        await untilAnswered(page, EXPEDITION_POSTS.resolve, () => (
            beasts.locator('form[action$="/resolve/"] button').first().click()
        ));
        await page.click('#expedition-end-combat');
        await untilAnswered(page, EXPEDITION_POSTS.endCombat, () => page.click(CONFIRM_YES));
        await expect(combat.locator(EXCHANGE)).toHaveCount(0);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'combat_ended');
        record = onTheRecord(dashboard);
        expect(record.pairings).toBe(0);
        expect(record.turn).toBe(0);
        expect(record.members[0].fight_lines).toBe(1);
        expect(record.members[0].fatigue_damage + record.members[0].body_damage).toBeGreaterThan(0);
        await page.reload();
        await expect(page.locator('[data-expedition-panel="party"] .expedition-member', { hasText: member })
            .locator('.expedition-pool-fatigue .expedition-pool-figure')).toHaveText(`${record.members[0].fatigue}/${whole}`);
    });

    test('a member\'s blow is rolled here when asked, and "resolve every attack" takes in a member set to it', async ({ page }) => {
        test.setTimeout(180000);
        const { dashboard, member } = await aTable(page, 'E2E Member Rolls');
        const combat = page.locator(COMBAT);
        await memberButton(page, member).click();
        await untilAnswered(page, EXPEDITION_POSTS.pair, () => beastButtons(page).first().click());
        await beastButtons(page).nth(1).click();
        await untilAnswered(page, EXPEDITION_POSTS.pair, () => memberButton(page, member).click());
        const mine = combat.locator(EXCHANGE).first();
        const resolveAddress = '**/combat/pairings/*/resolve/';

        // Resolve on the member's own row: the site's dice, a hit, and the
        // beast is hurt. Nothing was stated.
        let seeds = seedsFor(dashboard, 'members');
        expect(seeds.hit).toBeDefined();
        await pinDice(page, resolveAddress, seeds.hit);
        await untilAnswered(page, EXPEDITION_POSTS.resolve, () => (
            mine.locator('form[action$="/resolve/"]:not(.expedition-option-act) button').click()
        ));
        let record = onTheRecord(dashboard);
        expect(record.figures[0].fatigue_damage + record.figures[0].body_damage).toBeGreaterThan(0);
        expect(record.newest_action_rolls.every((roll) => !roll.stated)).toBe(true);
        expect(record.kinds.filter((kind) => kind === 'action')).toHaveLength(1);

        // Every attack at once leaves the member for their player: the
        // second beast's alone is resolved.
        seeds = seedsFor(dashboard, 'rolled-here');
        await pinDice(page, '**/combat/resolve-all/', seeds.allMiss);
        await untilAnswered(page, EXPEDITION_POSTS.resolveAll, () => page.click('#expedition-resolve-all'));
        expect(onTheRecord(dashboard).kinds.filter((kind) => kind === 'action')).toHaveLength(2);

        // Set to be rolled here on their card: the card says so, and every
        // attack at once now takes theirs in with the beast's.
        const card = combat.locator('[data-combat-side="party"] [data-fighter]').first();
        await untilAnswered(page, EXPEDITION_POSTS.rolledHere, () => (
            card.locator('form[action$="/rolled-here/"] button').click()
        ));
        await expect(card.locator('.expedition-chip-dice')).toBeVisible();
        await page.unroute('**/combat/resolve-all/');
        seeds = seedsFor(dashboard, 'rolled-here');
        expect(seeds.allMiss).toBeDefined();
        await pinDice(page, '**/combat/resolve-all/', seeds.allMiss);
        await untilAnswered(page, EXPEDITION_POSTS.resolveAll, () => page.click('#expedition-resolve-all'));
        record = onTheRecord(dashboard);
        expect(record.kinds.filter((kind) => kind === 'action')).toHaveLength(4);
        // It outlasts a reload, and a second press hands them back to their player.
        await page.reload();
        await expect(card.locator('.expedition-chip-dice')).toBeVisible();
        await untilAnswered(page, EXPEDITION_POSTS.rolledHere, () => (
            card.locator('form[action$="/rolled-here/"] button').click()
        ));
        await expect(card.locator('.expedition-chip-dice')).toHaveCount(0);
    });

    test('Undo asks first before it takes back figures it stood, and is one press for any other line', async ({ page }) => {
        test.setTimeout(150000);
        const { dashboard } = await aTable(page, 'E2E Undo Asks');
        await expect(beastButtons(page)).toHaveCount(2);

        // A day counted is one press.
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click('#expedition-days-more'));
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'undone');

        // The beasts' arrival is next: the page asks, naming the line, and
        // sends nothing until it is answered.
        const arrival = page.locator(`${LOG_ENTRY}[data-event-kind="beasts_added"] .expedition-log-line`);
        const line = (await arrival.textContent()).trim();
        let posted = 0;
        page.on('request', (request) => {
            if (request.method() === 'POST' && /\/undo\/$/.test(new URL(request.url()).pathname)) posted += 1;
        });
        await page.click('#expedition-undo');
        const question = page.locator('.notice-confirm');
        await expect(question).toBeVisible();
        await expect(question).toContainText(line);
        expect(posted).toBe(0);
        expect(onTheRecord(dashboard).kinds.filter((kind) => kind === 'undone')).toHaveLength(1);

        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click(CONFIRM_YES));
        await expect(beastButtons(page)).toHaveCount(0);
        expect(onTheRecord(dashboard).kinds.filter((kind) => kind === 'undone')).toHaveLength(2);
    });

    test('every monster\'s attack is resolved by one press, and an option of the engine\'s menu by its own button', async ({ page }) => {
        test.setTimeout(150000);
        const { dashboard, member } = await aTable(page, 'E2E Resolve All');
        const combat = page.locator(COMBAT);
        for (const index of [0, 1]) {
            await beastButtons(page).nth(index).click();
            await untilAnswered(page, EXPEDITION_POSTS.pair, () => memberButton(page, member).click());
        }
        await expect(combat.locator(EXCHANGE)).toHaveCount(2);

        // The dice are pinned to a seed on which both miss and neither
        // fumbles, so what follows does not turn on the throw: nobody is
        // hurt, and no beast is left off-balance.
        const seeds = seedsFor(dashboard);
        expect(seeds.allMiss).toBeDefined();
        await pinDice(page, '**/combat/resolve-all/', seeds.allMiss);
        await untilAnswered(page, EXPEDITION_POSTS.resolveAll, () => page.click('#expedition-resolve-all'));
        let record = onTheRecord(dashboard);
        expect(record.kinds.filter((kind) => kind === 'action')).toHaveLength(2);
        await expect(page.locator(`${LOG_ENTRY}[data-event-kind="action"]`)).toHaveCount(2);
        // How many were resolved is shown under the button, not only said to
        // a screen reader, and stays until it is put away.
        const outcome = combat.locator('[data-expedition-outcome="resolve-all"]');
        await expect(outcome).toBeVisible();
        await expect(outcome.locator('[data-expedition-outcome-text]')).toHaveText(record.resolve_words.resolved_all.replace('{count}', '2'));
        await outcome.locator('[data-expedition-outcome-dismiss]').click();
        await expect(outcome).toBeHidden();
        expect(record.members[0].fatigue_damage + record.members[0].body_damage).toBe(0);
        expect(Object.values(record.stances)).toEqual([{}, {}, {}]);

        // The first beast defends, through the engine's own option.
        const row = combat.locator(EXCHANGE).first();
        await row.locator('[data-expedition-details^="options-"] summary').click();
        await untilAnswered(page, EXPEDITION_POSTS.resolve, () => (
            row.locator('.expedition-option-act input[value="k"] ~ button').click()
        ));
        record = onTheRecord(dashboard);
        expect(Object.values(record.stances)).toContainEqual({ defending: true });
        await expect(combat.locator('[data-combat-side="others"] .expedition-chip')).toHaveCount(1);
        expect(record.kinds.filter((kind) => kind === 'action')).toHaveLength(3);
    });

    test('resolving every monster\'s attack when no monster is set against anyone says so where it was pressed', async ({ page }) => {
        // Spencer's preview, 2026-12-23: the only pairing was a member against
        // a beast, and four presses answered with the same page and said nothing.
        test.setTimeout(120000);
        const { dashboard, member } = await aTable(page, 'E2E Nothing To Resolve');
        const combat = page.locator(COMBAT);
        await memberButton(page, member).click();
        await untilAnswered(page, EXPEDITION_POSTS.pair, () => beastButtons(page).first().click());
        await expect(combat.locator(EXCHANGE)).toHaveCount(1);
        const lines = await page.locator(LOG_ENTRY).count();

        await untilAnswered(page, EXPEDITION_POSTS.resolveAll, () => page.click('#expedition-resolve-all'), { expectStatus: 400 });

        const record = onTheRecord(dashboard);
        const refusal = combat.locator('[data-expedition-error]').first();
        await expect(refusal).toBeVisible();
        await expect(refusal.locator('[data-expedition-error-text]')).toHaveText(record.resolve_words.no_monster_set);
        await expect(combat.locator('[data-expedition-outcome="resolve-all"]')).toBeHidden();
        expect(record.kinds.filter((kind) => kind === 'action')).toHaveLength(0);
        await expect(page.locator(LOG_ENTRY)).toHaveCount(lines);
        // It stays until it is put away.
        await refusal.locator('[data-expedition-error-dismiss]').click();
        await expect(refusal).toBeHidden();
    });

    test('a player\'s dice are stated one roll at a time, a reload keeps what is held, and the blow is resolved and undone', async ({ page }) => {
        test.setTimeout(180000);
        const { dashboard, member } = await aTable(page, 'E2E Stated');
        const combat = page.locator(COMBAT);
        await memberButton(page, member).click();
        await untilAnswered(page, EXPEDITION_POSTS.pair, () => beastButtons(page).first().click());
        const row = combat.locator(EXCHANGE).first();
        const box = row.locator('form[action$="/state/"]');
        const total = box.locator('input[name="total"]');
        const beastCard = combat.locator('[data-combat-side="others"] [data-fighter]').first();
        const whole = await beastCard.innerText();

        // The row asks for the attack's d20, beside its Resolve.
        await expect(box).toHaveAttribute('data-owed-purpose', 'attack');
        await expect(box).toHaveAttribute('data-owed-dice', '1d20');
        await expect(row.locator('form[action$="/resolve/"]:not(.expedition-option-act)')).toHaveCount(1);
        const face = onTheRecord(dashboard).exchanges[0].face;
        expect(face).toBeLessThan(20);

        // A total the die cannot show is refused where it was typed.
        await total.fill('21');
        await total.evaluate((input) => input.form.setAttribute('novalidate', ''));
        await untilAnswered(page, EXPEDITION_POSTS.state, () => total.press('Enter'), { expectStatus: 400 });
        await expect(row.locator('[data-expedition-error]').first()).toBeVisible();
        expect(onTheRecord(dashboard).held).toEqual([[]]);

        // The face the row names hits: nothing is written, the die is held,
        // and the same box now asks for the damage, the keyboard still in it.
        await total.fill(String(face));
        await untilAnswered(page, EXPEDITION_POSTS.state, () => total.press('Enter'));
        await expect(box).toHaveAttribute('data-owed-purpose', 'damage');
        await expect(total).toBeFocused();
        await expect(total).toHaveValue('');
        await expect(row.locator('.expedition-stated-so-far')).toBeVisible();
        let record = onTheRecord(dashboard);
        expect(record.held).toEqual([[face]]);
        expect(record.kinds).not.toContain('action');
        expect(record.figures[0].fatigue_damage + record.figures[0].body_damage).toBe(0);
        // The numbers the die was thrown against are locked.
        await expect(row.locator('select[name="arc"]')).toBeDisabled();
        await expect(row.locator('input[name="modifier"]')).toBeDisabled();

        // A reload in mid-entry keeps the stated die.
        await page.reload();
        await expect(box).toHaveAttribute('data-owed-purpose', 'damage');
        await expect(row.locator('.expedition-stated-so-far')).toBeVisible();

        // The damage, the most its dice can show: the blow is resolved, the
        // beast is hurt on its card, and the log's line is marked as stated.
        const most = await total.getAttribute('max');
        await total.fill(most);
        await untilAnswered(page, EXPEDITION_POSTS.state, () => box.locator('button').click());
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'action');
        record = onTheRecord(dashboard);
        expect(record.held).toEqual([[]]);
        expect(record.newest_action_rolls).toEqual([
            { purpose: 'attack', stated: true }, { purpose: 'damage', stated: true },
        ]);
        expect(record.figures[0].fatigue_damage + record.figures[0].body_damage).toBeGreaterThan(0);
        await expect(beastCard).not.toHaveText(whole);
        await expect(box).toHaveAttribute('data-owed-purpose', 'attack');
        await expect(row.locator('select[name="arc"]')).toBeEnabled();

        // Undo hands it back, as it does a blow rolled here.
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        record = onTheRecord(dashboard);
        expect(record.figures[0].fatigue_damage + record.figures[0].body_damage).toBe(0);
        await expect(beastCard).toHaveText(whole);
    });

    test('a natural 20 stated asks for the confirm and each damage roll, and Start over lets the dice go', async ({ page }) => {
        test.setTimeout(180000);
        const { dashboard, member } = await aTable(page, 'E2E Natural');
        const combat = page.locator(COMBAT);
        await memberButton(page, member).click();
        await untilAnswered(page, EXPEDITION_POSTS.pair, () => beastButtons(page).first().click());
        const row = combat.locator(EXCHANGE).first();
        const box = row.locator('form[action$="/state/"]');
        const total = box.locator('input[name="total"]');
        const state = async (value) => {
            await total.fill(String(value));
            await untilAnswered(page, EXPEDITION_POSTS.state, () => total.press('Enter'));
        };

        // Stated, then let go: the row asks for the attack again.
        await state(20);
        await expect(box).toHaveAttribute('data-owed-purpose', 'confirm');
        await untilAnswered(page, EXPEDITION_POSTS.startOver, () => (
            row.locator('form[action$="/start-over/"] button').click()
        ));
        await expect(box).toHaveAttribute('data-owed-purpose', 'attack');
        await expect(row.locator('form[action$="/start-over/"]')).toHaveCount(0);
        expect(onTheRecord(dashboard).held).toEqual([[]]);

        // A natural 20, a confirm that fails, and the damage rolled twice.
        await state(20);
        await expect(box).toHaveAttribute('data-owed-purpose', 'confirm');
        await state(2);
        let damageRolls = 0;
        while (onTheRecord(dashboard).held[0].length > 0) {
            await expect(box).toHaveAttribute('data-owed-purpose', 'damage');
            damageRolls += 1;
            expect(damageRolls).toBeLessThan(4);
            await state(await total.getAttribute('min'));
        }
        const record = onTheRecord(dashboard);
        expect(damageRolls).toBe(2);
        expect(record.newest_action_rolls.map((roll) => roll.purpose)).toEqual(['attack', 'confirm', 'damage', 'damage']);
        expect(record.newest_action_rolls.every((roll) => roll.stated)).toBe(true);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'action');
    });

    test('an ended expedition shows the table as it was left and offers no way to change it', async ({ page }) => {
        test.setTimeout(120000);
        const { member } = await aTable(page, 'E2E Combat Ended');
        await memberButton(page, member).click();
        await untilAnswered(page, EXPEDITION_POSTS.pair, () => beastButtons(page).first().click());
        await page.click('#expedition-end');
        await page.click(CONFIRM_YES);
        await expect(page.locator('#expedition-ended-notice')).toBeVisible();

        const combat = page.locator(COMBAT);
        await expect(combat.locator(EXCHANGE)).toHaveCount(1);
        await expect(combat.locator(LINE)).toHaveCount(1);
        for (const gone of [PICK, 'form', '#expedition-next-turn']) {
            await expect(combat.locator(gone), gone).toHaveCount(0);
        }
    });

    test('on a phone the pairings are a list, no arrows are drawn, and a thumb can hit the controls', async ({ page }) => {
        test.setTimeout(150000);
        const { member } = await aTable(page, 'E2E Combat Phone');
        await memberButton(page, member).click();
        await untilAnswered(page, EXPEDITION_POSTS.pair, () => beastButtons(page).first().click());
        await expect(page.locator(ARROW)).toHaveCount(1);
        // A die held for the pairing (a natural 20 always owes its
        // confirm), so the row draws the box, what is held and Start over.
        const stated = page.locator(`${COMBAT} ${EXCHANGE} form[action$="/state/"]`).first();
        await stated.locator('input[name="total"]').fill('20');
        await untilAnswered(page, EXPEDITION_POSTS.state, () => stated.locator('button').click());

        await page.setViewportSize(PHONE_SCREEN);
        await page.reload();
        const combat = page.locator(COMBAT);
        await expect(combat.locator(EXCHANGE)).toHaveCount(1);
        await expect(page.locator(ARROW)).toHaveCount(0);
        await combat.locator(`${EXCHANGE} details summary`).first().click();
        const controls = combat.locator('button:visible, select:visible, input:visible, summary:visible');
        await inEitherFont(page, async (font) => {
            expect(await scrollsSideways(page), `the page scrolls sideways${font}`).toBe(false);
            const count = await controls.count();
            expect(count).toBeGreaterThan(16);
            for (let index = 0; index < count; index += 1) {
                await expectTouchTarget(controls.nth(index), `control ${index}${font}`);
                const box = await controls.nth(index).boundingBox();
                expect(box.x + box.width, `control ${index} ends on the screen${font}`)
                    .toBeLessThanOrEqual(PHONE_SCREEN.width);
            }
        });
    });
});
