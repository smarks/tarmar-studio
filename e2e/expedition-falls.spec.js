/**
 * Who has fallen on the adventure dashboard (tarmar-studio #427): a monster
 * struck to nothing is shown down, one deep enough below nothing owes a
 * survival save, which the server rolls by the engine's own rule, and one
 * that fails is dead: set against nobody until the Game Master brings it
 * back. A party member's save is their character record's own.
 *
 * No number here is this file's. Which dice make a save and which fail it
 * are found by running the rules themselves beside the server (the engine's
 * survival saves for a monster, the record's own target for a character),
 * through a Django shell. No row of any canon is written here.
 *
 * No control is found by what it says: the dashboard's words are
 * configuration (config/expeditions.toml).
 */

const {
    test, expect, loginAs, TEST_ADMIN, untilAnswered, createNamedCharacter,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoJson } = require('./django');
const { pinDice } = require('./dice');
const {
    EXPEDITION_POSTS, CONFIRM_YES, startExpedition, addMember, addBeastNamed, setFatigue,
    memberRow, deleteExpeditionsNamed, armWithASword,
} = require('./expedition');

const LOG_ENTRY = '#expedition-log .expedition-log-entry';
const COMBAT = '[data-expedition-panel="combat"]';
const MONSTERS = '[data-expedition-panel="monsters"]';
const EXCHANGE = '.expedition-exchange';
const PICK = '[data-expedition-pick]';
const SAVE_DUE = '[data-save-due]';
const SAVE_ADDRESS = '**/combat/save/';
/** The form that rolls a save. */
const ROLL_SAVE = 'form[action$="/combat/save/"]';

/**
 * What the records hold of an expedition's fallen, and the dice that would
 * make and fail each save now owed, found by the rules themselves: each
 * seed with what it throws, which the spec holds the line to (that is what
 * proves the pin took).
 * @param {string} dashboard - the dashboard's path
 */
function onTheRecord(dashboard) {
    const id = Number(dashboard.match(/(\d+)\/$/)[1]);
    return readDjangoJson(`
import json
from tarmar_engine.engine import TurnRunner
from tarmar_engine.state import BattleState
from battle.profiles import tarmar_engine_profile
from characters.dice import roll_dice_logged
from characters.services import SURVIVAL_SAVE_DICE
from common.rolling import Roller
from expeditions.models import Expedition, Seat
from expeditions.seating import fall_of, save_due, seated
from expeditions.undo import offer

expedition = Expedition.objects.get(pk=${id})

def monster_s_seeds(figure):
    """A seed whose dice make the engine's save for a monster, and one
    whose dice fail it."""
    seeds = {}
    for seed in range(1, 400):
        monster = seated(Seat(figure=figure), 1)
        if not save_due(monster):
            break
        rolls = []
        TurnRunner(
            BattleState(arena_radius=1, combatants=[monster]),
            Roller(seed=seed, on_roll=rolls.append),
            lambda event: None,
            tarmar_engine_profile(),
        ).survival_saves()
        seeds.setdefault(
            "made" if monster.alive else "failed",
            {"seed": seed, "faces": list(rolls[0].faces)},
        )
        if len(seeds) == 2:
            break
    return seeds

def character_s_save(character):
    """The total a character's save must not pass, and a seed each way."""
    condition = character.condition
    if condition is None or condition.survival_save_target is None or condition.survival_save_penalty is None:
        return None
    target = condition.survival_save_target + condition.survival_save_penalty
    seeds = {}
    for seed in range(1, 400):
        total, dice = roll_dice_logged(SURVIVAL_SAVE_DICE, Roller(seed=seed))
        seeds.setdefault(
            "made" if total <= target else "failed", {"seed": seed, "dice": dice}
        )
        if len(seeds) == 2:
            break
    return {"target": target, "seeds": seeds}

figures = []
for figure in expedition.figures.filter(encounter__cleared_at__isnull=True).order_by("pk"):
    fall = fall_of(seated(Seat(figure=figure), 1))
    figures.append({
        "id": figure.pk,
        "name": figure.display_name,
        "is_dead": figure.is_dead,
        "body_maximum": figure.body_maximum,
        "body": figure.current_body,
        "state": fall.state,
        "save_due": fall.save_due,
        "seeds": monster_s_seeds(figure),
    })
members = []
for membership in expedition.party.memberships.select_related("character").order_by("pk"):
    character = membership.character
    members.append({
        "name": character.name,
        "is_alive": character.is_alive,
        "fatigue_maximum": character.pools()[0],
        "last_save": character.last_survival_save_pools,
        "save": character_s_save(character),
    })
saves = expedition.events.filter(kind="survival_save").order_by("-sequence")
newest_save = saves.first()
print("FALLS_RECORD " + json.dumps({
    # The dice of the newest save a monster made or failed, as its line keeps them.
    "newest_save_faces": [
        roll["faces"] for roll in (newest_save.payload.get("rolls", []) if newest_save else [])
    ],
    "figures": figures,
    "members": members,
    "pairings": expedition.pairings.count(),
    "kinds": list(expedition.events.order_by("sequence").values_list("kind", flat=True)),
    # What the page says above the log when its newest line stands.
    "undo_last_stands": offer(expedition).last_stands,
    "newest_undoable": expedition.events.order_by("-sequence").values_list("undoable", flat=True).first(),
}))
`, 'FALLS_RECORD');
}

test.describe('The adventure dashboard: who has fallen', () => {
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
     * An expedition with one armed member and one of a catalog beast.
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
        await addBeastNamed(page, beast, 1);
        return { dashboard, member };
    }

    const memberButton = (page, member) => page.locator(`${COMBAT} ${PICK}`, { hasText: member });
    const beastCard = (page) => page.locator(`${COMBAT} [data-combat-side="others"] .expedition-fighter`).first();
    const monsterCard = (page) => page.locator(`${MONSTERS} .expedition-figure`).first();

    /** Set the one monster's Body on its own card in the monsters panel. */
    async function setMonsterBody(page, body) {
        const card = monsterCard(page);
        const pools = card.locator('details.expedition-control').first();
        if (!await pools.evaluate((details) => details.open)) await pools.locator('summary').click();
        await card.locator('input[name="body"]').fill(String(body));
        await untilAnswered(page, EXPEDITION_POSTS.figurePools, () => (
            card.locator('form[action$="/pools/"] button[type="submit"]').click()
        ));
    }

    test('a monster brought down owes a save, which the server rolls; failed, it is dead and set against nobody until it is brought back', async ({ page }) => {
        test.setTimeout(180000);
        const { dashboard, member } = await aTable(page, 'E2E Monster Falls');
        const combat = page.locator(COMBAT);

        // Standing: nothing says it has fallen, and no save is offered.
        await expect(monsterCard(page).locator('.expedition-figure-fallen')).toHaveCount(0);
        await expect(page.locator(SAVE_DUE)).toHaveCount(0);

        // The member is set against it, then it is brought to nothing: down
        // and unconscious on both its cards, priced nothing, and owing no
        // save yet.
        await memberButton(page, member).click();
        await untilAnswered(page, EXPEDITION_POSTS.pair, () => beastCard(page).locator(PICK).click());
        const row = combat.locator(EXCHANGE).first();
        await setMonsterBody(page, 0);
        let record = onTheRecord(dashboard);
        expect(record.figures[0].save_due).toBe(false);
        await expect(monsterCard(page).locator('.expedition-figure-fallen')).toHaveText(record.figures[0].state);
        await expect(beastCard(page).locator('.expedition-fighter-state')).toHaveText(record.figures[0].state);
        await expect(row.locator('.expedition-exchange-line')).toHaveCount(0);
        await expect(page.locator(SAVE_DUE)).toHaveCount(0);

        // Deep below nothing it owes a save: said, and offered, on its card
        // in the monsters panel, on its card at the table and on its row.
        await setMonsterBody(page, -record.figures[0].body_maximum);
        record = onTheRecord(dashboard);
        expect(record.figures[0].save_due).toBe(true);
        expect(Object.keys(record.figures[0].seeds).sort()).toEqual(['failed', 'made']);
        for (const place of [monsterCard(page), beastCard(page), row]) {
            await expect(place.locator(SAVE_DUE)).toBeVisible();
            await expect(place.locator(`${SAVE_DUE} button`)).toBeVisible();
        }

        // A turn begins. Each button says the turn its page shows, so the
        // turn's answer draws the monsters panel again with the table: the
        // save is pressed below on the row and then on the monsters card,
        // and neither press is taken for one from a page gone stale.
        await untilAnswered(page, EXPEDITION_POSTS.nextTurn, () => (
            combat.locator('form[action$="/combat/next-turn/"] button').click()
        ));
        for (const place of [monsterCard(page), beastCard(page), row]) {
            await expect(place.locator(`${ROLL_SAVE} input[name="turn"]`)).toHaveValue('1');
        }

        // Made, the dice pinned: a line of its own with the rules' own line
        // under it, the monster alive and still owing one, and Undo takes
        // the line back.
        const { made, failed } = record.figures[0].seeds;
        await pinDice(page, SAVE_ADDRESS, made.seed);
        await untilAnswered(page, EXPEDITION_POSTS.fighterSave, () => row.locator(`${SAVE_DUE} button`).click());
        let line = page.locator(LOG_ENTRY).first();
        await expect(line).toHaveAttribute('data-event-kind', 'survival_save');
        expect(await line.locator('.expedition-log-under li').count()).toBeGreaterThan(0);
        record = onTheRecord(dashboard);
        expect(record.newest_save_faces).toEqual([made.faces]);
        expect(record.figures[0].is_dead).toBe(false);
        expect(record.figures[0].save_due).toBe(true);
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'undone');

        // Failed: it is dead. Its cards say so, no save is owed, its name at
        // the table is no button to choose, and the line cannot be undone.
        await page.unroute(SAVE_ADDRESS);
        await pinDice(page, SAVE_ADDRESS, failed.seed);
        await untilAnswered(page, EXPEDITION_POSTS.fighterSave, () => (
            monsterCard(page).locator(`${SAVE_DUE} button`).click()
        ));
        await page.unroute(SAVE_ADDRESS);
        record = onTheRecord(dashboard);
        expect(record.newest_save_faces).toEqual([failed.faces]);
        expect(record.figures[0].is_dead).toBe(true);
        expect(record.newest_undoable).toBe(false);
        await expect(monsterCard(page).locator('.expedition-figure-fallen')).toHaveText(record.figures[0].state);
        await expect(beastCard(page).locator('.expedition-fighter-state')).toHaveText(record.figures[0].state);
        await expect(page.locator(SAVE_DUE)).toHaveCount(0);
        await expect(beastCard(page).locator(PICK)).toHaveCount(0);
        await expect(monsterCard(page).locator('form[action$="/combat/mark-dead/"]')).toHaveCount(0);
        // The log marks the line as one that cannot be undone, and Undo's
        // offer says the last line stands, in the server's own sentence,
        // where it would otherwise name an older line as if it were next.
        await expect(page.locator(LOG_ENTRY).first()).toHaveClass(/expedition-log-final/);
        await expect(page.locator(LOG_ENTRY).first().locator('.expedition-log-final-mark')).toBeVisible();
        await expect(page.locator(`${LOG_ENTRY} .expedition-log-final-mark`)).toHaveCount(1);
        expect(record.undo_last_stands).not.toBe('');
        await expect(page.locator('#expedition-undo-would')).toHaveText(record.undo_last_stands);

        // Chosen as a target all the same (a member's name pressed, then
        // nothing to press on the dead): no second pairing can be made.
        expect(record.pairings).toBe(1);

        // Brought back, asked first: alive, as hurt as it was, and owing
        // its save again.
        await monsterCard(page).locator('form[action$="/combat/revive/"] button').click();
        await untilAnswered(page, EXPEDITION_POSTS.fighterRevive, () => page.click(CONFIRM_YES));
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'revive');
        record = onTheRecord(dashboard);
        expect(record.figures[0].is_dead).toBe(false);
        expect(record.figures[0].save_due).toBe(true);
        await expect(beastCard(page).locator(PICK)).toHaveCount(1);
        await expect(monsterCard(page).locator(SAVE_DUE)).toBeVisible();

        // Marked dead by the Game Master's own word, with its cause.
        const dead = monsterCard(page).locator('details[data-expedition-details^="figure-dead-"]');
        await dead.locator('summary').click();
        await dead.locator('input[name="cause"]').fill('the rockfall');
        await untilAnswered(page, EXPEDITION_POSTS.fighterMarkDead, () => dead.locator('button[type="submit"]').click());
        line = page.locator(LOG_ENTRY).first();
        await expect(line).toHaveAttribute('data-event-kind', 'death');
        await expect(line).toContainText('the rockfall');
        expect(onTheRecord(dashboard).figures[0].is_dead).toBe(true);

        // A reload draws the same: the death is the record's.
        await page.reload();
        await expect(beastCard(page).locator(PICK)).toHaveCount(0);
        await expect(monsterCard(page).locator('form[action$="/combat/revive/"]')).toHaveCount(1);
    });

    test('a member at the threshold is offered their save at the table; made it is undone, failed they are dead on their own record', async ({ page }) => {
        test.setTimeout(180000);
        const { dashboard, member } = await aTable(page, 'E2E Member Falls');
        const combat = page.locator(COMBAT);
        const card = combat.locator('[data-combat-side="party"] .expedition-fighter', { hasText: member });

        // The beast is set against the member, who is then brought to minus
        // their whole Fatigue on their own card: the save is due.
        await beastCard(page).locator(PICK).click();
        await untilAnswered(page, EXPEDITION_POSTS.pair, () => memberButton(page, member).click());
        const row = combat.locator(EXCHANGE).first();
        await expect(page.locator(`${COMBAT} ${SAVE_DUE}`)).toHaveCount(0);
        let record = onTheRecord(dashboard);
        await setFatigue(page, member, -record.members[0].fatigue_maximum);
        record = onTheRecord(dashboard);
        const save = record.members[0].save;
        expect(save).not.toBeNull();
        expect(Object.keys(save.seeds).sort()).toEqual(['failed', 'made']);
        await expect(card.locator(SAVE_DUE)).toBeVisible();
        await expect(row.locator(SAVE_DUE)).toBeVisible();

        // A turn begins, and the party panel's own button, on the member's
        // row there, is drawn again saying it: pressed, the save is rolled,
        // not refused as a press from the turn before. Undo takes it back.
        await untilAnswered(page, EXPEDITION_POSTS.nextTurn, () => (
            combat.locator('form[action$="/combat/next-turn/"] button').click()
        ));
        const partyButton = memberRow(page, member).locator('form[action$="/survival-save/"]');
        await expect(partyButton.locator('input[name="turn"]')).toHaveValue('1');
        await pinDice(page, '**/survival-save/', save.seeds.made.seed);
        await untilAnswered(page, EXPEDITION_POSTS.survivalSave, () => partyButton.locator('button').click());
        await page.unroute('**/survival-save/');
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'survival_save');
        await expect(page.locator(LOG_ENTRY).first()).toContainText(save.seeds.made.dice);
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        expect(onTheRecord(dashboard).members[0].last_save).toBe('');

        // Made, on the card: the record keeps the save, and Undo puts the
        // record back as it was before it.
        await pinDice(page, SAVE_ADDRESS, save.seeds.made.seed);
        await untilAnswered(page, EXPEDITION_POSTS.fighterSave, () => card.locator(`${ROLL_SAVE} button`).click());
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'survival_save');
        // The line is the sheet's own, with the dice the seed throws.
        await expect(page.locator(LOG_ENTRY).first()).toContainText(save.seeds.made.dice);
        record = onTheRecord(dashboard);
        expect(record.members[0].is_alive).toBe(true);
        expect(record.members[0].last_save).not.toBe('');
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        record = onTheRecord(dashboard);
        expect(record.members[0].last_save).toBe('');
        expect(record.members[0].is_alive).toBe(true);

        // Failed, on the row: dead on their own record, and the party
        // panel, the table and the row all show it.
        await page.unroute(SAVE_ADDRESS);
        await pinDice(page, SAVE_ADDRESS, save.seeds.failed.seed);
        await untilAnswered(page, EXPEDITION_POSTS.fighterSave, () => row.locator(`${ROLL_SAVE} button`).click());
        await page.unroute(SAVE_ADDRESS);
        await expect(page.locator(LOG_ENTRY).first()).toContainText(save.seeds.failed.dice);
        record = onTheRecord(dashboard);
        expect(record.members[0].is_alive).toBe(false);
        expect(record.newest_undoable).toBe(false);
        await expect(memberRow(page, member)).toHaveClass(/expedition-member-dead/);
        await expect(card.locator(PICK)).toHaveCount(0);
        await expect(page.locator(`${COMBAT} ${SAVE_DUE}`)).toHaveCount(0);
        await expect(row.locator('.expedition-exchange-line')).toHaveCount(0);
    });

    test('a save pressed twice as first drawn is rolled once: the stale press is refused and its page drawn again', async ({ page, context }) => {
        test.setTimeout(180000);
        const { dashboard } = await aTable(page, 'E2E One Save');
        let record = onTheRecord(dashboard);
        await setMonsterBody(page, -record.figures[0].body_maximum);
        const { made, failed } = onTheRecord(dashboard).figures[0].seeds;

        // A second tab draws the same button, before any save is rolled.
        const other = await context.newPage();
        await other.goto(dashboard);
        const stale = other.locator(`${COMBAT} [data-combat-side="others"] .expedition-fighter`).first();
        await expect(stale.locator(`${ROLL_SAVE} input[name="saves"]`)).toHaveValue('0');

        // The first tab rolls the save, and it is made.
        await pinDice(page, SAVE_ADDRESS, made.seed);
        await untilAnswered(page, EXPEDITION_POSTS.fighterSave, () => (
            monsterCard(page).locator(`${ROLL_SAVE} button`).click()
        ));
        await expect(monsterCard(page).locator(`${ROLL_SAVE} input[name="saves"]`)).toHaveValue('1');

        // The second tab's press has not seen it. Its dice would have
        // killed: nothing is rolled, the refusal is said on the combat
        // panel it was pressed in, and the panel is drawn again showing the
        // save the tab had not seen.
        await pinDice(other, SAVE_ADDRESS, failed.seed);
        await untilAnswered(other, EXPEDITION_POSTS.fighterSave, () => (
            stale.locator(`${ROLL_SAVE} button`).click()
        ), { expectStatus: 409 });
        const refusal = other.locator(`${COMBAT} [data-expedition-error]`).first();
        await expect(refusal).toBeVisible();
        await expect(refusal.locator('[data-expedition-error-text]')).not.toBeEmpty();
        await expect(stale.locator(`${ROLL_SAVE} input[name="saves"]`)).toHaveValue('1');
        await expect(other.locator(`${MONSTERS} ${ROLL_SAVE} input[name="saves"]`)).toHaveValue('1');
        await expect(other.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'survival_save');
        record = onTheRecord(dashboard);
        expect(record.kinds.filter((kind) => kind === 'survival_save')).toHaveLength(1);
        expect(record.figures[0].is_dead).toBe(false);
        // It stays until it is put away.
        await other.waitForTimeout(1500);
        await expect(refusal).toBeVisible();

        // Pressed again on the page as it now is, a further save is the
        // Game Master's own call, and these dice fail it.
        await untilAnswered(other, EXPEDITION_POSTS.fighterSave, () => (
            stale.locator(`${ROLL_SAVE} button`).click()
        ));
        record = onTheRecord(dashboard);
        expect(record.kinds.filter((kind) => kind === 'survival_save')).toHaveLength(2);
        expect(record.newest_save_faces).toEqual([failed.faces]);
        expect(record.figures[0].is_dead).toBe(true);
        await other.close();
    });
});
