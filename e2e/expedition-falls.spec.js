/**
 * Who has fallen on the adventure dashboard (tarmar-studio #427): a monster
 * struck to nothing is shown down, one deep enough below nothing owes a
 * survival save, which the server rolls by the engine's own rule and the Game
 * Master accepts, and one that fails is dead: chosen on the workbench by nobody until the Game
 * Master brings it back. A party member's save is their character record's own.
 * How the saves waiting are accepted is expedition-roll-saves.spec.js's.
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
const {
    EXPEDITION_POSTS, CONFIRM_YES, startExpedition, throwOtherNumbers, addMember, addBeastNamed, setFatigue, memberRow,
    deleteExpeditionsNamed, armWithASword, LOG_ENTRY, COMBAT, WORKBENCH_LINE, PARTY_SIDE,
    expeditionIdOf, MONSTERS_PANEL, FIGHTER_CARD, OTHERS_CARD, LOG_UNDER, fighterRef,
    chooseOnTheWorkbench, expectOutcome, setMonsterBody, untilPainted,
    SAVES_PANEL, SAVE_ROW, SAVES_WAITING, SAVES_PLACES, savesLink, GRAVE, saveRow, savesWaiting, savesOf, acceptSave, rollSaveWithSeed,
} = require('./expedition');

/**
 * What the records hold of an expedition's fallen, and the dice that would
 * make and fail each save now owed, found by the rules themselves: each
 * seed with what it throws, which the spec holds the line to (that is what
 * proves the pin took).
 * @param {string} dashboard - the dashboard's path
 */
function onTheRecord(dashboard) {
    const id = expeditionIdOf(dashboard);
    return readDjangoJson(`
import json
from tarmar_engine.engine import TurnRunner
from tarmar_engine.state import BattleState
from battle.profiles import tarmar_engine_profile
from characters.dice import roll_dice_logged
from characters.services import SURVIVAL_SAVE_DICE
from common.rolling import Roller
from expeditions import workbench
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
        "save_due": save_due(seated(Seat(figure=figure), 1)),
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
draft = expedition.workbenches.first()
bench = workbench.reading(expedition, draft.game_master) if draft else None
print("FALLS_RECORD " + json.dumps({
    # Why the workbench will not take each fighter as its target, by ref.
    "target_why_not": {choice.ref: choice.why_not for choice in bench.targets} if bench else {},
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

    const beastCard = (page) => page.locator(`${COMBAT} ${OTHERS_CARD}`).first();
    /** That a line shows the dice a seed throws and what they come to. */
    async function saysTheDice(line, dice) {
        for (const written of dice.split(' = ')) await expect(line).toContainText(written);
    }

    const monsterCard = (page) => page.locator(`${MONSTERS_PANEL} .expedition-figure`).first();

    test('a monster brought down owes a save, thrown and then accepted; failed, it is dead and chosen by nobody until it is brought back', async ({ page }) => {
        test.setTimeout(180000);
        const { dashboard, member } = await aTable(page, 'E2E Monster Falls');
        const combat = page.locator(COMBAT);
        const beastRef = await fighterRef(beastCard(page));
        const memberRef = await fighterRef(combat.locator(`${PARTY_SIDE} ${FIGHTER_CARD}`, { hasText: member }));
        /** The beast in a list of the workbench's. */
        const listed = (list) => combat.locator(`#expedition-workbench-${list} option[value="${beastRef}"]`);
        // A fallen target is not listed (issue #518); the workbench, which
        // still names it as the target, says why in place of the options.
        const notATarget = async (why) => {
            await expect(listed('target')).toHaveCount(0);
            await expect(combat.locator('#expedition-workbench-options-why-not')).toContainText(why);
        };

        // Standing: nothing says it has fallen, and no save is shown.
        await expect(monsterCard(page).locator('.expedition-figure-fallen')).toHaveCount(0);
        await expect(page.locator(SAVE_ROW)).toHaveCount(0);
        await expect(page.locator(SAVES_WAITING)).toHaveCount(0);

        // The member's blow at it is chosen on the workbench, then it is
        // brought to nothing: down and unconscious on both its cards, no
        // blow priced at it, and owing no save yet.
        await chooseOnTheWorkbench(page, { actor: memberRef, target: beastRef });
        await expect(combat.locator(WORKBENCH_LINE)).toHaveCount(1);
        await setMonsterBody(page, 0);
        let record = onTheRecord(dashboard);
        expect(record.figures[0].save_due).toBe(false);
        await expect(monsterCard(page).locator('.expedition-figure-fallen')).toHaveText(record.figures[0].state);
        await expect(beastCard(page).locator('.expedition-fighter-state')).toHaveText(record.figures[0].state);
        await expect(combat.locator('#expedition-workbench-roll')).toHaveCount(0);
        await expect(combat.locator('#expedition-workbench-resolve')).toBeDisabled();
        await expect(page.locator(SAVE_ROW)).toHaveCount(0);

        // Deep below nothing it owes a save: shown over the page, and named
        // with a link to it on its card and wherever a press can make one due.
        await setMonsterBody(page, -record.figures[0].body_maximum);
        record = onTheRecord(dashboard);
        expect(record.figures[0].save_due).toBe(true);
        expect(Object.keys(record.figures[0].seeds).sort()).toEqual(['failed', 'made']);
        // Down, it is no target for a blow, and the workbench says why.
        const downWhyNot = record.target_why_not[beastRef];
        expect(downWhyNot).not.toBe('');
        await notATarget(downWhyNot);
        const owed = page.locator(saveRow(beastRef));
        expect(Object.keys(await savesWaiting(page))).toEqual([beastRef]);
        await expect(owed).toBeVisible();
        for (const place of [...SAVES_PLACES, beastRef]) {
            await expect(page.locator(savesLink(place))).toContainText(record.figures[0].name);
        }

        // A turn begins, with a save of its own shown in the turn's answer:
        // the roll it asked for is another one, by its key.
        const keyOf = () => owed.locator('input[name="key"]').first().inputValue();
        const before = await keyOf();
        await untilPainted(page, EXPEDITION_POSTS.nextTurn, () => (
            combat.locator('form[action$="/combat/next-turn/"] button').click()
        ));
        await expect(owed).toBeVisible();
        expect(await keyOf()).not.toBe(before);

        // The turn let go of the target chosen (issue #545). The blow is
        // chosen again with the beast on its feet, and it is brought down as
        // before, so the workbench names it as the target from here on.
        await setMonsterBody(page, record.figures[0].body_maximum);
        await chooseOnTheWorkbench(page, { actor: memberRef, target: beastRef });
        await setMonsterBody(page, -record.figures[0].body_maximum);
        await notATarget(downWhyNot);

        // Made, the dice pinned: a line of its own with the rules' own line
        // under it, the monster alive, as deep below nothing as it was and
        // asked for no other this turn, and Undo takes the line back.
        const verdict = owed.locator('[data-roll-verdict]');
        const sum = (faces) => faces.reduce((total, face) => total + face, 0);
        const { lives, dies } = await savesOf(page, beastRef);
        const { made, failed } = record.figures[0].seeds;
        await rollSaveWithSeed(page, beastRef, made.seed);
        expect(await savesWaiting(page)).toEqual({ [beastRef]: sum(made.faces) });
        await expect(verdict).toHaveText(lives.words);
        await expect(owed).not.toHaveAttribute(GRAVE);
        await acceptSave(page, beastRef);
        await expect(page.locator(SAVE_ROW)).toHaveCount(0);
        await expect(page.locator(SAVES_WAITING)).toHaveCount(0);
        let line = page.locator(LOG_ENTRY).first();
        await expect(line).toHaveAttribute('data-event-kind', 'survival_save');
        expect(await line.locator(LOG_UNDER).count()).toBeGreaterThan(0);
        record = onTheRecord(dashboard);
        expect(record.newest_save_faces).toEqual([made.faces]);
        expect(record.figures[0].is_dead).toBe(false);
        expect(record.figures[0].save_due).toBe(true);
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'undone');
        await expect(owed).toBeVisible();

        // Failed: said to be a death before it is accepted, and then it is
        // dead. Its cards say so, no save is owed, the
        // workbench offers it neither as an actor nor as a target, and the
        // line cannot be undone.
        await rollSaveWithSeed(page, beastRef, failed.seed);
        expect(await savesWaiting(page)).toEqual({ [beastRef]: sum(failed.faces) });
        await expect(verdict).toHaveText(dies.words);
        await expect(owed).toHaveAttribute(GRAVE, '');
        await acceptSave(page, beastRef);
        record = onTheRecord(dashboard);
        expect(record.newest_save_faces).toEqual([failed.faces]);
        expect(record.figures[0].is_dead).toBe(true);
        expect(record.newest_undoable).toBe(false);
        await expect(monsterCard(page).locator('.expedition-figure-fallen')).toHaveText(record.figures[0].state);
        await expect(beastCard(page).locator('.expedition-fighter-state')).toHaveText(record.figures[0].state);
        await expect(page.locator(SAVE_ROW)).toHaveCount(0);
        const deadWhyNot = record.target_why_not[beastRef];
        expect(deadWhyNot).not.toBe(downWhyNot);
        await expect(listed('actor')).toHaveAttribute('disabled', '');
        await notATarget(deadWhyNot);
        await expect(monsterCard(page).locator('form[action$="/combat/mark-dead/"]')).toHaveCount(0);
        // The log marks the line as one that cannot be undone, and Undo's
        // offer says the last line stands, in the server's own sentence,
        // where it would otherwise name an older line as if it were next.
        await expect(page.locator(LOG_ENTRY).first()).toHaveClass(/expedition-log-final/);
        await expect(page.locator(LOG_ENTRY).first().locator('.expedition-log-final-mark')).toBeVisible();
        await expect(page.locator(`${LOG_ENTRY} .expedition-log-final-mark`)).toHaveCount(1);
        expect(record.undo_last_stands).not.toBe('');
        await expect(page.locator('#expedition-undo-would')).toHaveText(record.undo_last_stands);

        // Nothing was set at the table for the blow only chosen.
        expect(record.pairings).toBe(0);

        // Brought back, asked first: alive and as hurt as it was. This
        // turn's save is behind it.
        await monsterCard(page).locator('form[action$="/combat/revive/"] button').click();
        await untilPainted(page, EXPEDITION_POSTS.fighterRevive, () => page.click(CONFIRM_YES));
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'revive');
        record = onTheRecord(dashboard);
        expect(record.figures[0].is_dead).toBe(false);
        expect(record.figures[0].save_due).toBe(true);
        // Down, not dead: the workbench says so of it again.
        expect(record.target_why_not[beastRef]).toBe(downWhyNot);
        await notATarget(downWhyNot);
        await expect(page.locator(SAVE_ROW)).toHaveCount(0);

        // Marked dead by the Game Master's own word, with its cause.
        const dead = monsterCard(page).locator('details[data-expedition-details^="figure-dead-"]');
        await dead.locator('summary').click();
        await dead.locator('input[name="cause"]').fill('the rockfall');
        await untilAnswered(page, EXPEDITION_POSTS.fighterMarkDead, () => dead.locator('button[type="submit"]').click());
        line = page.locator(LOG_ENTRY).first();
        await expect(line).toHaveAttribute('data-event-kind', 'death');
        await expect(line).toContainText('the rockfall');
        // An enemy's death is good for the party, in its colour (#551).
        await expectOutcome(line.locator('.expedition-log-line'), 'good');
        await expect(page.locator(SAVE_ROW)).toHaveCount(0);
        expect(onTheRecord(dashboard).figures[0].is_dead).toBe(true);

        // A reload draws the same: the death is the record's.
        await page.reload();
        await notATarget(deadWhyNot);
        await expect(monsterCard(page).locator('form[action$="/combat/revive/"]')).toHaveCount(1);

        // Brought back once more, the next turn asks for its save again.
        await monsterCard(page).locator('form[action$="/combat/revive/"] button').click();
        await untilPainted(page, EXPEDITION_POSTS.fighterRevive, () => page.click(CONFIRM_YES));
        await expect(page.locator(SAVE_ROW)).toHaveCount(0);
        await untilPainted(page, EXPEDITION_POSTS.nextTurn, () => page.click('#expedition-next-turn'));
        await expect(owed).toBeVisible();
    });

    test('a member at the threshold is shown their save; made it is undone, failed they are dead on their own record', async ({ page }) => {
        test.setTimeout(180000);
        const { dashboard, member } = await aTable(page, 'E2E Member Falls');
        const combat = page.locator(COMBAT);
        const card = combat.locator(`${PARTY_SIDE} ${FIGHTER_CARD}`, { hasText: member });

        // The beast's blow at the member is chosen on the workbench, and the
        // member is then brought to minus their whole Fatigue on their own
        // card: the save is due.
        const memberRef = await fighterRef(card);
        await chooseOnTheWorkbench(page, { actor: await fighterRef(beastCard(page)), target: memberRef });
        await expect(page.locator(SAVE_ROW)).toHaveCount(0);
        let record = onTheRecord(dashboard);
        await setFatigue(page, member, -record.members[0].fatigue_maximum);
        record = onTheRecord(dashboard);
        const save = record.members[0].save;
        expect(save).not.toBeNull();
        expect(Object.keys(save.seeds).sort()).toEqual(['failed', 'made']);
        const owed = page.locator(saveRow(memberRef));
        await expect(owed).toBeVisible();
        const { lives, dies } = await savesOf(page, memberRef);
        // The most that makes it, as the row has it, is the record's target.
        expect(lives.total).toBe(save.target);

        // A turn begins, and its answer shows the turn's own save.
        await untilPainted(page, EXPEDITION_POSTS.nextTurn, () => (
            combat.locator('form[action$="/combat/next-turn/"] button').click()
        ));
        await expect(owed).toBeVisible();

        // Made: the record keeps the save, and Undo puts the record back as
        // it was before it.
        await rollSaveWithSeed(page, memberRef, save.seeds.made.seed);
        await expect(owed.locator('[data-roll-verdict]')).toHaveText(lives.words);
        await acceptSave(page, memberRef);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'survival_save');
        // The line is the sheet's own, with the dice the seed throws and the
        // number they had to come in at or under (#549).
        await saysTheDice(page.locator(LOG_ENTRY).first(), save.seeds.made.dice);
        await expect(page.locator(LOG_ENTRY).first()).toContainText(`(need ${save.target} or less)`);
        record = onTheRecord(dashboard);
        expect(record.members[0].is_alive).toBe(true);
        expect(record.members[0].last_save).not.toBe('');
        await expect(page.locator(SAVE_ROW)).toHaveCount(0);
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        record = onTheRecord(dashboard);
        expect(record.members[0].last_save).toBe('');
        expect(record.members[0].is_alive).toBe(true);
        await expect(owed).toBeVisible();

        // Failed: dead on their own record, and the party panel, the table
        // and the workbench all show it.
        await rollSaveWithSeed(page, memberRef, save.seeds.failed.seed);
        await expect(owed.locator('[data-roll-verdict]')).toHaveText(dies.words);
        await expect(owed).toHaveAttribute(GRAVE, '');
        await acceptSave(page, memberRef);
        await saysTheDice(page.locator(LOG_ENTRY).first(), save.seeds.failed.dice);
        await expect(page.locator(LOG_ENTRY).first()).toContainText(`(need ${save.target} or less)`);
        record = onTheRecord(dashboard);
        expect(record.members[0].is_alive).toBe(false);
        expect(record.newest_undoable).toBe(false);
        await expect(memberRow(page, member)).toHaveClass(/expedition-member-dead/);
        await expect(combat.locator(`#expedition-workbench-actor option[value="${memberRef}"]`)).toHaveAttribute('disabled', '');
        await expect(page.locator(SAVE_ROW)).toHaveCount(0);
        await expect(combat.locator(WORKBENCH_LINE)).toHaveCount(0);
    });

    test('a save accepted twice as first drawn is made once: the stale press is refused and its page drawn again', async ({ page, context }) => {
        test.setTimeout(180000);
        const { dashboard } = await aTable(page, 'E2E One Save');
        let record = onTheRecord(dashboard);
        await setMonsterBody(page, -record.figures[0].body_maximum);
        const beastRef = await fighterRef(beastCard(page));
        const { made, failed } = onTheRecord(dashboard).figures[0].seeds;
        const { dies } = await savesOf(page, beastRef);
        await rollSaveWithSeed(page, beastRef, made.seed);

        // A second tab draws the same roll, before it is accepted, and a
        // number that would kill is typed over it there.
        const other = await context.newPage();
        await other.clock.install();
        await throwOtherNumbers(other);
        await other.goto(dashboard);
        expect(await savesWaiting(other)).toEqual(await savesWaiting(page));
        await other.locator(`${saveRow(beastRef)}-total`).fill(String(dies.total));

        // The first tab accepts the save, and it is made.
        await acceptSave(page, beastRef);

        // The second tab's press has not seen it. Its number would have
        // killed: nothing is taken, the refusal is said over the saves it was
        // pressed in, and the page is drawn again showing the save the tab
        // had not seen.
        await acceptSave(other, beastRef, { expectStatus: 409 });
        const refusal = other.locator(`${SAVES_PANEL} [data-expedition-error]`);
        await expect(refusal).toBeVisible();
        await expect(refusal.locator('[data-expedition-error-text]')).not.toBeEmpty();
        await expect(other.locator(SAVE_ROW)).toHaveCount(0);
        await expect(other.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'survival_save');
        record = onTheRecord(dashboard);
        expect(record.kinds.filter((kind) => kind === 'survival_save')).toHaveLength(1);
        expect(record.figures[0].is_dead).toBe(false);
        // It stays until it is put away: ten minutes on by the page's own
        // clock, every timer it had set gone off, it is still there.
        await other.clock.fastForward('10:00');
        await expect(refusal).toBeVisible();

        // The next turn asks for another, accepted on the page as it now is,
        // and these dice fail it.
        await untilPainted(other, EXPEDITION_POSTS.nextTurn, () => other.click('#expedition-next-turn'));
        await rollSaveWithSeed(other, beastRef, failed.seed);
        await acceptSave(other, beastRef);
        record = onTheRecord(dashboard);
        expect(record.kinds.filter((kind) => kind === 'survival_save')).toHaveLength(2);
        expect(record.newest_save_faces).toEqual([failed.faces]);
        expect(record.figures[0].is_dead).toBe(true);
        await other.close();
    });
});
