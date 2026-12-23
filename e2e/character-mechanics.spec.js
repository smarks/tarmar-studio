/**
 * E2E for the rules the sheet recorded and never acted on (issues #753,
 * #756, #757, #755/#774), each driven in a real browser:
 *
 * - #753: the attack panel offers no skill choice; an untied Weapon skill
 *   adds nothing until the player ties it once, and then the panel and the
 *   battle board price the same level.
 * - #756: the skill-check control rolls on the server, the result stays on
 *   the page, and the roll is in the history after a reload.
 * - #157: the dice log keeps its newest lines, and a check that trims a full
 *   log puts the server's sentence above it, without a reload and after one.
 * - #757: buying catalog gear spends the purse, and a purchase the purse
 *   cannot cover is refused.
 * - #774/#755: a spell learned with a skill point is on the sheet, and the
 *   saved caster is seated in a battle with it and its Mana Pool.
 * - #18: the player rolls a school of magic once, chooses from the row the
 *   roll lands on, and learns only that school's spells.
 * - #191: a player climbs an element tier by tier: the sheet offers each
 *   element's first tier, refuses a tier whose rung below is not held, and
 *   offers it once the rung is learned; a Game Master teaches a tier past its
 *   rung, and the history says so.
 * - #18: a spell is cast in the story from the sheet, by the player (a
 *   spell they know, from their Pool) and by a Game Master (any spell, with
 *   a total rolled at his table); the page shows the server's line and Mana.
 * - #208: a Protection player learns Counter 1 and then Counter 2, each
 *   listed as learned and never cast and neither offered to cast; Counter 2
 *   is refused before Counter 1, and a player of another school is refused
 *   Counter 1.
 *
 * Characters are written from an export file for the player, so a repeat gets
 * its own: a player's import of a hand-made file keeps only what a player
 * sets on the sheet (#744), so it cannot bring these attributes and skills
 * in. What only a Game Master may give (coin, mana) is given by one, not
 * carried in the file (the #757 review).
 */

const {
    test, expect, loginAs, TEST_USER, TEST_ADMIN, createBattleViaSetup, postAsGameMaster,
    postAllAsGameMaster, characterIdFromUrl, seedCharactersFromExport, seedCharactersFromExportAndRead,
    submitPassphrase,
    untilAnswered, untilLoadedAfter,
    POSTS,
    breakdownValue,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { startCoverage } = require('./coverage');
const { pinDice } = require('./dice');
const { diceLogLine } = require('./dice-log');
const { runDjangoShell, readDjangoJson } = require('./django');
const { refusal, refusalFixedParts, gameMasterCallNote } = require('./refusals');
const { loadedSkillRules } = require('./skill-rules');
const { item, sheetValues } = require('./equipment-rules');
const {
    catalogSpells, counterLadder, elementalLadder, lastStoryCast, schoolRowForPercentile,
} = require('./magic-rules');

/** The school roll's dice pinned (issue #959) to a known face. */
const SCHOOL_ROLL_SEED = 1;
/**
 * The d100 face the school roll gives on that seed. Asserting it on the page
 * is what proves the pin took (see dice.js); the row it lands on is the
 * loaded canon's table's call, read from the server.
 */
const SEEDED_SCHOOL_FACE = 18;

/** The cast's dice pinned (issue #959) to known faces. */
const STORY_CAST_SEED = 4;
/**
 * The casting dice that seed gives, as the server's line writes them.
 * Asserting them in the line is what proves the pin took (see dice.js);
 * what the total does is the loaded canon's call, read from the record.
 */
const SEEDED_CAST_DICE = '[2, 3, 1] = 6';

/** Why the school steps are skipped under a canon with no school table. */
const NULL_SCHOOLS_REASON =
    "the loaded canon's schools block is null: it gates no spell by school, so there is no table to roll on";

/**
 * Roll the school on the pinned face, choose a school of the row it lands on
 * that the battle has spells for, and return the first of those spells
 * (issue #18). Before the roll the player has no spell to learn; afterwards
 * they roll no more, choose once, and are offered only the school's spells.
 * @param {import('@playwright/test').Page} page
 * @param {{label: string, schools: string[], spells: Object<string, string[]>}} row
 *     The row the server says the face lands on.
 * @returns {Promise<string>} The spell key to learn.
 */
async function rollAndChooseSchool(page, row) {
    await expect(page.locator('#learn-spell-select')).toHaveCount(0);
    await expect(page.locator('#learn-spell-note')).toBeVisible();
    await pinDice(page, '**/roll/magic_school/', SCHOOL_ROLL_SEED);
    await untilLoadedAfter(page, POSTS.roll, () => page.locator('#roll-magic-school-btn').click());
    await expect(page.locator('#magic-school-roll')).toHaveText(
        `(d100 ${SEEDED_SCHOOL_FACE}: ${row.label}, ${row.schools.join(', ')})`
    );
    await expect(page.locator('#roll-magic-school-btn')).toHaveCount(0);
    await expect(page.locator('#choose-school-select option')).toHaveText(row.schools);
    const school = row.schools.find((name) => row.spells[name].length > 0);
    await page.locator('#choose-school-select').selectOption(school);
    await untilLoadedAfter(page, POSTS.chooseSchool, () => page.locator('#choose-school-btn').click());
    await expect(page.locator('#magic-school')).toHaveText(school);
    await expect(page.locator('#choose-school-select')).toHaveCount(0);
    await expect(page.locator('#learn-spell-select option')).toHaveCount(
        row.spells[school].length
    );
    return row.spells[school][0];
}

function mechanicsCharacter(name) {
    return {
        _format: 'tarmar-character',
        _version: 1,
        data: {
            name,
            strength: 14,
            dexterity: 16,
            intelligence: 14,
            wisdom: 12,
            constitution: 12,
            charisma: 12,
            appearance_roll: '3',
            height_roll: '3',
            weight_roll: '3',
            fatigue_roll: 7,
            provenance_class: 'commoner',
            provenance_detail: 'Laborer',
            location: 'Village',
            wealth_level: 'Moderate',
            starting_coin: 100,
            // An untied Weapon skill at level 3, Knowledge V, Stealth II.
            skills: { weapon: 6, knowledge: 15, stealth: 3 },
            free_skill_points: 2,
            equipment: [{ item_id: 'saber', quantity: 1 }],
            pack_dropped: false,
            total_xp: 1500,
            age: 20,
            experience_terms: 1,
            experience_log: [],
            money_earned: 0,
            aging_str_penalty: 0,
            aging_dex_penalty: 0,
            aging_int_penalty: 0,
            aging_wis_penalty: 0,
            aging_con_penalty: 0,
            is_alive: true,
            death_cause: '',
        },
    };
}

/**
 * Seed a mechanicsCharacter for ``account`` for each of ``seeds``, in one
 * Django shell, and return each one's id and name by its key. A spec's
 * ``beforeAll`` calls it, so no test boots Django to seed its own character
 * inside its time budget: a shell's boot is a second on a quiet machine and
 * five to nine under load, and a test that seeded its own spent its 30 s on
 * it (issue #462). Each test has a character of its own, which no other test
 * reads or changes.
 * @param {{username: string}} account
 * @param {Object<string, {prefix: string, prepare?: string}>} seeds - by key:
 *     the name's prefix (``uniqueName``), and Python statements run on the
 *     stored ``character`` in the same shell, for a state no export carries
 * @returns {Object<string, {characterId: number, name: string}>}
 */
function seedMechanicsCharacters(account, seeds) {
    const entries = Object.entries(seeds).map(([key, seed]) => [key, { ...seed, name: uniqueName(seed.prefix) }]);
    const prepared = entries.filter(([, seed]) => seed.prepare);
    const prelude = prepared.map(([, seed], index) => `
def prepare_${index}(character):
${seed.prepare.trim().split('\n').map((line) => `    ${line}`).join('\n')}
`).join('') + `
PREPARE = {${prepared.map(([, seed], index) => `${JSON.stringify(seed.name)}: prepare_${index}`).join(', ')}}
`;
    const seeded = seedCharactersFromExportAndRead(
        account,
        entries.map(([, seed]) => mechanicsCharacter(seed.name)),
        { prelude, readFrom: 'PREPARE[character.name](character) if character.name in PREPARE else None' },
    );
    return Object.fromEntries(entries.map(([key, seed], index) => [
        key, { characterId: seeded[index].characterId, name: seed.name },
    ]));
}

/**
 * Land on the edit page of character ``characterId``.
 * @param {import('@playwright/test').Page} page
 * @param {number} characterId
 */
async function openCharacter(page, characterId) {
    await page.goto(`/tarmar/characters/${characterId}/`);
}

/**
 * Ask the server to put a point into a spell as the signed-in player, with a
 * hand-built POST, so a spell the sheet does not offer still meets the
 * server's own refusal.
 * @returns {Promise<{status: number, body: Object}>}
 */
async function learnSpellByHand(page, characterId, spell) {
    return page.evaluate(async ({ id, key }) => {
        const token = document.querySelector('meta[name="csrf-token"]').content;
        const response = await fetch(`/tarmar/characters/${id}/learn-spell/`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': token },
            body: JSON.stringify({ spell: key }),
        });
        return { status: response.status, body: await response.json() };
    }, { id: characterId, key: spell });
}

/** Have a Game Master set a character's school of magic, then reload the sheet. */
async function setSchoolAsGameMaster(page, browser, characterId, school) {
    const chosen = await postAsGameMaster(
        browser, `/tarmar/characters/${characterId}/choose-school/`, { school }
    );
    expect(chosen.status).toBe(200);
    await page.reload();
    await expect(page.locator('#magic-school')).toHaveText(school);
}

/** An amount of coin in whole cents, so sums compare exactly. */
function cents(amount) {
    return Math.round(Number(amount) * 100);
}

/**
 * The coin in a purse as the sheet prints it (``"20 gp"``), in whole cents.
 * @param {string} printed
 * @returns {number}
 */
function coinIn(printed) {
    return cents(printed.replace(/[^0-9.]/g, ''));
}

/**
 * The purse comes to ``target`` gp on the server, and the sheet's purse
 * readout prints it as the server does (issue #75).
 *
 * Call it once the page has reloaded after the purse last moved: the record
 * is then settled, so one read of it is the answer. Polling the record
 * started a Django shell per try, seconds apiece on a loaded machine, and
 * outran the test's timeout (issue #156).
 */
async function expectStoredPurse(page, target) {
    const { purse, purse_text: printed } = sheetValues(characterIdFromUrl(page));
    expect(cents(purse)).toBe(cents(target));
    await expect(page.locator('#purse')).toHaveText(printed);
}

/**
 * The equipment post ``answered`` left the purse at ``target`` gp, and the
 * sheet's two purse readouts print it as the server answered (issue #75).
 *
 * The answer's purse is the server's words for the record as the post saved
 * it, so no Django shell is needed to read it (issue #156).
 * @param {import('@playwright/test').Page} page
 * @param {import('@playwright/test').Response} answered
 * @param {number} target
 */
async function expectAnsweredPurse(page, answered, target) {
    const { purse: printed } = await answered.json();
    expect(coinIn(printed)).toBe(cents(target));
    await expect(page.locator('#purse')).toHaveText(printed);
    await expect(page.locator('#equipment-purse')).toHaveText(printed);
}

/** Set the purse to exactly `target` gp, as a Game Master. */
async function setPurse(page, browser, target) {
    const held = coinIn(await page.locator('#purse').textContent()) / 100;
    if (held !== target) {
        const moved = await postAsGameMaster(
            browser, `/tarmar/characters/${characterIdFromUrl(page)}/coin/`,
            { amount: target - held, reason: 'e2e seed' }
        );
        expect(moved.status).toBe(200);
    }
    await page.reload();
    await expectStoredPurse(page, target);
}

test.describe('Sheet mechanics', () => {
    // Each test's own character, by the test's key: the player's in one
    // shell, the Game Master's in another, outside any test's time budget
    // (issue #462). #208 seeds its two in its own test, since the same shell
    // closes the accounts' rate windows just before it posts.
    let own;
    test.beforeAll(() => {
        own = {
            ...seedMechanicsCharacters(TEST_USER, {
                tier: { prefix: 'Tier' },
                sneak: { prefix: 'Sneak' },
                // A log already at the server's cap
                // (characters.models.MAX_DICE_LOG_LINES).
                longlog: {
                    prefix: 'Longlog',
                    prepare: `
from characters.models import MAX_DICE_LOG_LINES
character.dice_log = chr(10).join(["earlier roll"] * MAX_DICE_LOG_LINES)
character.save(update_fields=["dice_log"])`,
                },
                buyer: { prefix: 'Buyer' },
                ownCaster: { prefix: 'Own Caster' },
                storyCaster: { prefix: 'Story Caster' },
                ladderClimber: { prefix: 'Ladder Climber' },
            }),
            ...seedMechanicsCharacters(TEST_ADMIN, {
                natural: { prefix: 'Natural' },
                // Not known to read: a literacy roll over INT, with the skill.
                unread: {
                    prefix: 'Unread',
                    prepare: `
Character.objects.filter(pk=character.pk).update(intelligence=10, skills={'literacy': 3}, literacy_roll=18, literacy_rolled=True)`,
                },
            }),
        };
    });

    test('#753: the Weapon skill is tied once and priced by the record', async ({ page }) => {
        await loginAs(page, TEST_USER);
        await openCharacter(page, own.tier.characterId);

        await expect(page.locator('#attack-skill')).toHaveCount(0);
        await untilAnswered(page, POSTS.attack, () => page.locator('#attack-resolve-btn').click());
        // Knowledge V is on the sheet and adds nothing; the Weapon skill is
        // not tied yet, so the swing is untrained.
        await expect(breakdownValue(page, 'Skill')).toHaveText('untrained');

        const tie = page.locator('.skill-row[data-skill="weapon"] .weapon-skill-tie');
        await tie.locator('select[name="item_id"]').selectOption('saber');
        await untilLoadedAfter(page, POSTS.weaponSkill, () => tie.locator('.mechanics-submit').click());
        await expect(page.locator('.skill-row[data-skill="weapon (saber)"]')).toBeVisible();
        await expect(page.locator('.weapon-skill-tie')).toHaveCount(0);

        await untilAnswered(page, POSTS.attack, () => page.locator('#attack-resolve-btn').click());
        await expect(breakdownValue(page, 'Skill')).toHaveText(
            'weapon (saber) level 3 (full: the weapon it was taken for)'
        );
    });

    test('#756: a skill check rolls on the server and is kept in the history', async ({ page }) => {
        await loginAs(page, TEST_USER);
        await openCharacter(page, own.sneak.characterId);

        await page.locator('#skill-check-skill').selectOption('stealth');
        // The difficulty is the Game Master's to set; a player is not offered
        // it, nor the attribute override (the #756 review).
        await expect(page.locator('#skill-check-difficulty')).toHaveCount(0);
        await expect(page.locator('select[name="attribute"]')).toHaveCount(0);
        await untilAnswered(page, POSTS.skillCheck, () => page.locator('#skill-check-btn').click());
        const result = page.locator('#skill-check-result');
        await expect(result).toBeVisible();
        // DEX 16 is +3 and Stealth II is +2; no difficulty, so no outcome,
        // only a natural named if the dice made one.
        await expect(result).toContainText(/^stealth: 2d6 \[\d, \d\] = \d+ \+3 DEX \(16\) \+2 level = \d+( \(natural (12|2)\))?$/);
        // The dice join the character's dice log on this page (#147), the
        // same faces the line shows.
        const [, faces, diceTotal] = (await result.textContent()).match(/2d6 \[(\d, \d)\] = (\d+)/);
        const logged = diceLogLine(
            'SKILL_CHECK_LOG_LABEL', { skill: 'stealth' }, '2d6', faces.split(', ').map(Number), Number(diceTotal),
        );
        await expect(page.locator('#dice-log')).toBeVisible();
        await expect(page.locator('#dice-log-text')).toContainText(logged);

        await page.reload();
        await expect(page.locator('#recent-changes')).toContainText('stealth check: 2d6');
        await expect(page.locator('#dice-log-text')).toContainText(logged);
    });

    test('#157: a check that trims a full dice log says earlier rolls were dropped', async ({ page }) => {
        await loginAs(page, TEST_USER);
        // Seeded with a log already at the server's cap.
        const { characterId } = own.longlog;
        await openCharacter(page, characterId);
        const dropped = page.locator('#dice-log-dropped');
        await expect(page.locator('#dice-log')).toBeVisible();
        await expect(dropped).toBeHidden();

        await page.locator('#skill-check-skill').selectOption('stealth');
        await untilAnswered(page, POSTS.skillCheck, () => page.locator('#skill-check-btn').click());
        await expect(page.locator('#skill-check-result')).toBeVisible();

        // The server's configured sentence, as the record now gives it.
        const note = readDjangoJson(
            'import json; from characters.models import Character; '
            + `print("DROPPED_NOTE", json.dumps(Character.objects.get(pk=${characterId}).dice_log_dropped_note))`,
            'DROPPED_NOTE',
        );
        expect(note).not.toBe('');
        await expect(dropped).toBeVisible();
        await expect(dropped).toHaveText(note);
        await page.reload();
        await expect(dropped).toBeVisible();
        await expect(dropped).toHaveText(note);
    });

    test.describe('#70 Natural success', () => {
        /**
         * The loaded canon's skill check, read before the test: its timeout is
         * for the check, not for the shell reading the canon, which a worker
         * started afresh pays for again (issue #462, as #319).
         */
        let check;
        test.beforeAll(() => {
            ({ skill_check: check } = loadedSkillRules());
        });

        test('#70: the check rolls the canon\'s dice and its natural success succeeds', async ({ page }) => {
            // Read from the loaded canon, so this holds under either canon: the
            // dice, the natural success, a skill the canon governs, and a seed
            // whose pinned dice make the natural.
            const [skill] = check.governed_skills;
            await loginAs(page, TEST_ADMIN);
            await openCharacter(page, own.natural.characterId);

            await pinDice(page, '**/skill-check/', check.natural_success_seed);
            await page.locator('#skill-check-skill').selectOption(skill);
            // A difficulty no total reaches: only the natural makes it a success.
            await page.locator('#skill-check-difficulty').fill(String(check.max_difficulty));
            await untilAnswered(page, POSTS.skillCheck, () => page.locator('#skill-check-btn').click());
            const result = page.locator('#skill-check-result');
            await expect(result).toContainText(`${skill}: ${check.dice} [`);
            await expect(result).toContainText(`= ${check.natural_success} `);
            await expect(result).toContainText(
                `vs ${check.max_difficulty}: success (natural ${check.natural_success})`
            );
            const total = Number((await result.textContent()).match(/= (-?\d+) vs /)[1]);
            expect(total, 'the total must fall short of the difficulty').toBeLessThan(check.max_difficulty);
            await page.reload();
            await expect(page.locator('#recent-changes')).toContainText(`${skill} check: ${check.dice}`);
        });
    });

    test.describe('#85 Call note', () => {
        /**
         * The server's call note and the words it holds, read before the test:
         * its timeout is for the check, not for the shells reading the
         * configured words, which a worker started afresh pays for again (issue #462, as #319).
         */
        let note;
        let gameMastersCall;
        test.beforeAll(() => {
            note = gameMasterCallNote('not known to read');
            gameMastersCall = refusal('characters', 'common', 'a_game_masters_call');
        });

        test("#85: a Game Master's Literacy check for one not known to read ends with the server's call note", async ({ page }) => {
            // The note is the server's configured words, sent with the check's
            // answer; the sheet's script holds no copy of them.
            await loginAs(page, TEST_ADMIN);
            // Seeded not known to read (INT 10, a literacy roll of 18).
            await openCharacter(page, own.unread.characterId);
            await page.locator('#skill-check-skill').selectOption('literacy');
            await untilAnswered(page, POSTS.skillCheck, () => page.locator('#skill-check-btn').click());
            const result = page.locator('#skill-check-result');
            await expect(result).toBeVisible();
            expect(note).toContain(gameMastersCall);
            await expect(result).toContainText(note.trim());
            expect((await result.textContent()).endsWith(note), 'the line ends with the note').toBe(true);
        });
    });

    test.describe('#757 Purse', () => {
        /**
         * The loaded catalog's prices and the refusal the test expects, read
         * before the test: its timeout is for the purchases, not for the shells
         * reading the catalog and the configured words, which a worker started
         * afresh pays for again (issue #462, as #319).
         */
        let sword;
        let mail;
        let notEnough;
        test.beforeAll(() => {
            sword = item('broadsword').cost;
            mail = item('chainmail').cost;
            [notEnough] = refusalFixedParts('characters', 'purse', 'not_enough');
        });

        test('#757: catalog gear is bought from the purse', async ({ page, browser }) => {
            // The prices are the loaded catalog's (#75): enough for a broadsword
            // and a chainmail with a tenth of the chainmail's price left over, so
            // a second chainmail is refused.
            const leftOver = Math.round(mail * 10) / 100;
            const purse = sword + mail + leftOver;
            await loginAs(page, TEST_USER);
            await openCharacter(page, own.buyer.characterId);
            await setPurse(page, browser, purse);

            await page.locator('#equipment-category').selectOption('weapons');
            await page.locator('#equipment-item').selectOption('broadsword');
            const swordBought = await untilAnswered(page, POSTS.equipmentAdd, () => page.locator('#add-equipment-btn').click());
            await expectAnsweredPurse(page, swordBought, purse - sword);

            // With the chainmail's price and a tenth over it is bought, and then
            // nothing that costs more than that tenth is.
            await page.locator('#equipment-category').selectOption('armor');
            await page.locator('#equipment-item').selectOption('chainmail');
            const mailBought = await untilAnswered(page, POSTS.equipmentAdd, () => page.locator('#add-equipment-btn').click());
            await expectAnsweredPurse(page, mailBought, leftOver);
            await page.locator('#equipment-category').selectOption('armor');
            await page.locator('#equipment-item').selectOption('chainmail');
            await untilAnswered(page, POSTS.equipmentAdd, () => page.locator('#add-equipment-btn').click(), { expectStatus: 400 });
            await expect(page.locator('.notice .notice-text').first()).toContainText(notEnough);

            // Removing an item returns nothing (the #757 review ruling).
            const swordRow = page.locator('.equipment-row', { hasText: 'Broadsword' });
            await swordRow.locator('.remove-btn').click();
            await untilAnswered(page, POSTS.equipmentRemove, () => page.locator('.notice-confirm button:has-text("Remove")').click());
            await expect(page.locator('.equipment-row', { hasText: 'Broadsword' })).toHaveCount(0);
            await page.reload();
            await expectStoredPurse(page, leftOver);
        });
    });

    test.describe('#774 School and spell', () => {
        /**
         * The school row the pinned roll lands on, read before the test: its
         * timeout is for the school and the spell, not for the shell reading
         * the canon, which a worker started afresh pays for again (issue #462, as #319).
         */
        let row;
        test.beforeAll(() => {
            row = schoolRowForPercentile(SEEDED_SCHOOL_FACE);
        });

        test('#774/#755/#18: a spell of the rolled school is learned, on the sheet and seated in battle', async ({ page, browser }) => {
            const { name, characterId } = own.ownCaster;
            await loginAs(page, TEST_USER);
            await openCharacter(page, characterId);

            // The player cannot grant mana; a Game Master can.
            await expect(page.locator('#mana-pool')).toHaveText('0');
            await expect(page.locator('.grant-mana')).toHaveCount(0);
            const granted = await postAsGameMaster(
                browser, `/tarmar/characters/${characterIdFromUrl(page)}/grant-mana/`, { amount: 6 }
            );
            expect(granted.status).toBe(200);
            await page.reload();
            await expect(page.locator('#mana-pool')).toHaveText('6');
            await expect(page.locator('#no-spells')).toBeVisible();

            // #18: the school roll and choice. Under a canon whose schools block
            // is null nothing gates a spell by school, so those steps are skipped,
            // with the reason recorded, and the first spell on offer is learned.
            let spell;
            if (row === null) {
                test.info().annotations.push({ type: 'skipped steps', description: NULL_SCHOOLS_REASON });
                await expect(page.locator('#roll-magic-school-btn')).toHaveCount(0);
                spell = await page.locator('#learn-spell-select option').first().getAttribute('value');
            } else {
                spell = await rollAndChooseSchool(page, row);
            }

            await page.locator('#learn-spell-select').selectOption(spell);
            await untilLoadedAfter(page, POSTS.learnSpell, () => page.locator('#learn-spell-btn').click());
            await expect(page.locator(`.known-spell[data-spell="${spell}"]`)).toBeVisible();
            await expect(page.locator('#free-points')).toHaveText('1');

            await createBattleViaSetup(page, {
                name: uniqueName('E2E Own Caster'),
                fighters: 1,
                seed: 5,
                characterNames: [name],
            });
            const card = page.locator('.combatant-card', { hasText: name });
            await card.locator('.combatant-detail summary').click();
            const panel = card.locator('.combatant-detail');
            await expect(panel).toContainText(spell);
            await expect(panel).toContainText('6 / 6');
        });
    });

    test.describe('#18 Story casting', () => {
        /**
         * The spells that can be cast, read before the test: a Counter is
         * learned and never cast (tarmar-studio#208), so the sheet lists it for
         * nobody. Its timeout is for the two casts, not for the shell reading
         * the canon, which a worker started afresh pays for again (issue #462,
         * as #319).
         */
        let catalog;
        test.beforeAll(() => {
            catalog = catalogSpells();
        });

        test('#18: a spell is cast in the story from the sheet, by a player and a Game Master', async ({ page, browser }) => {
            const { characterId } = own.storyCaster;
            await loginAs(page, TEST_USER);
            await openCharacter(page, characterId);
            const spells = catalog.filter((spell) => !spell.neverCast);
            expect(spells.length).toBeLessThan(catalog.length);
            // A spell that need not hit for the player, one off the record for the
            // Game Master; the server's catalog names both.
            const known = spells.find((spell) => !spell.targeted).key;
            const offRecord = spells.find((spell) => spell.key !== known).key;
            // Both in one Game Master sign-in (issue #462, as #319): a context
            // apiece, each recorded and written out as it closes, spent the
            // test's timeout under load.
            const granted = await postAllAsGameMaster(browser, [
                { path: `/tarmar/characters/${characterId}/grant-mana/`, body: { amount: 6 } },
                { path: `/tarmar/characters/${characterId}/learn-spell/`, body: { spell: known } },
            ]);
            expect(granted.map((answer) => answer.status)).toEqual([200, 200]);
            await page.reload();

            // The player: only the spell they know, and no total of their own.
            await expect(page.locator('#cast-spell-select option')).toHaveCount(1);
            await expect(page.locator('#cast-spell-select option')).toHaveAttribute('value', known);
            await expect(page.locator('#cast-spell input[name="total"]')).toHaveCount(0);
            await pinDice(page, '**/cast-spell/', STORY_CAST_SEED);
            await untilAnswered(page, POSTS.castSpell, () => page.locator('#cast-spell-btn').click());
            const result = page.locator('#cast-spell-result');
            await expect(result).toBeVisible();
            const playerCast = lastStoryCast(characterId);
            expect(playerCast.line).toContain(SEEDED_CAST_DICE);
            await expect(result).toHaveText(playerCast.line);
            // The Mana it spent is on the page without a reload, in the Magic
            // section and the injury readout alike.
            await expect(page.locator('#mana-current')).toHaveText(String(playerCast.current_mana));
            await expect(page.locator('#current-mana')).toHaveText(String(playerCast.current_mana));
            await expect(page.locator('#recent-changes-rows')).toContainText(playerCast.line);

            // A Game Master: any spell, with a total rolled at his table.
            const context = await browser.newContext();
            try {
                const gameMaster = await context.newPage();
                await startCoverage(gameMaster);
                await submitPassphrase(gameMaster);
                await loginAs(gameMaster, TEST_ADMIN);
                await gameMaster.goto(`/tarmar/characters/${characterId}/`);
                await expect(gameMaster.locator('#cast-spell-select option')).toHaveCount(spells.length);
                const neverCast = catalog.find((spell) => spell.neverCast).key;
                await expect(gameMaster.locator(`#cast-spell-select option[value="${neverCast}"]`)).toHaveCount(0);
                await gameMaster.locator('#cast-spell-select').selectOption(offRecord);
                await gameMaster.locator('#cast-spell-total').fill('10');
                await untilAnswered(gameMaster, POSTS.castSpell, () => gameMaster.locator('#cast-spell-btn').click());
                const gameMasterResult = gameMaster.locator('#cast-spell-result');
                await expect(gameMasterResult).toBeVisible();
                const gameMasterCast = lastStoryCast(characterId);
                expect(gameMasterCast.line).not.toBe(playerCast.line);
                await expect(gameMasterResult).toHaveText(gameMasterCast.line);
                await expect(gameMaster.locator('#mana-current')).toHaveText(String(gameMasterCast.current_mana));
                // The stated total was for that cast only.
                await expect(gameMaster.locator('#cast-spell-total')).toHaveValue('');
            } finally {
                await context.close();
            }
        });
    });

    test.describe('#191 Element ladder', () => {
        /**
         * The loaded canon's Elemental ladder and the refusals the test
         * expects, read before the test: its timeout is for the ladder, not for
         * the shells reading the canon and the configured words, which a worker
         * started afresh pays for again (issue #462, as #319).
         */
        let ladder;
        let climbs;
        let refusals;
        test.beforeAll(() => {
            ladder = elementalLadder();
            climbs = !ladder.schoolTable || ladder.tableNamesSchool;
            if (!climbs) { return; }
            const [, tierTwo] = ladder.rungs;
            const pastTheRung = ladder.secondRungs[1];
            refusals = {
                lowerRungFirst: refusal('characters', 'magic', 'lower_rung_first', {
                    spell: tierTwo.name, rung_below: tierTwo.below,
                }),
                pastTheRung: refusal('characters', 'magic', 'game_master_past_the_rung', {
                    rung_below: pastTheRung.below,
                }),
                // One point is level I (characters.skills.format_skill_level).
                taughtLine: refusal('characters', 'magic', 'learn_line', {
                    spell: pastTheRung.name, held: 0, points: 1, mastery: 'I',
                }),
            };
        });

        test('#191: a player climbs an element tier by tier, a rung skipped is refused, and a Game Master teaches past it', async ({ page, browser }) => {
            test.skip(
                !climbs,
                "the loaded canon's school table names no Elemental school, so no player learns its spells"
            );
            const { characterId } = own.ladderClimber;
            await loginAs(page, TEST_USER);
            await openCharacter(page, characterId);
            if (ladder.schoolTable) {
                // A Game Master sets the school, as the roll-and-choose test walks
                // a player through it; the ladder is what this test is about.
                await setSchoolAsGameMaster(page, browser, characterId, ladder.school);
            }
            const [tierOne, tierTwo] = ladder.rungs;

            // Every element's first tier is offered, and no rung above one.
            for (const key of ladder.tierOnes) {
                await expect(page.locator(`#learn-spell-select option[value="${key}"]`)).toHaveCount(1);
            }
            await expect(page.locator(`#learn-spell-select option[value="${tierTwo.key}"]`)).toHaveCount(0);

            // The refusal is the server's: a hand-built POST for the rung above is
            // refused in the configured words, and spends nothing.
            const refused = await learnSpellByHand(page, characterId, tierTwo.key);
            expect(refused.status).toBe(400);
            expect(refused.body.error).toBe(refusals.lowerRungFirst);
            await page.reload();
            await expect(page.locator('#free-points')).toHaveText('2');

            // The first tier learned, the second is offered and learned in turn.
            for (const [rung, freeAfter] of [[tierOne, '1'], [tierTwo, '0']]) {
                await page.locator('#learn-spell-select').selectOption(rung.key);
                await untilLoadedAfter(page, POSTS.learnSpell, () => page.locator('#learn-spell-btn').click());
                await expect(page.locator(`.known-spell[data-spell="${rung.key}"]`)).toBeVisible();
                await expect(page.locator('#free-points')).toHaveText(freeAfter);
            }

            // A Game Master teaches another element's second tier with its first
            // not held: allowed, no point spent, and the history line names the
            // rung he taught past, in the server's words.
            const pastTheRung = ladder.secondRungs[1];
            const taught = await postAsGameMaster(
                browser, `/tarmar/characters/${characterId}/learn-spell/`, { spell: pastTheRung.key }
            );
            expect(taught.status).toBe(200);
            await page.reload();
            await expect(page.locator(`.known-spell[data-spell="${pastTheRung.key}"]`)).toBeVisible();
            await expect(page.locator('#free-points')).toHaveText('0');
            await expect(page.locator('#recent-changes-rows')).toContainText(
                `${refusals.taughtLine} (${refusals.pastTheRung})`
            );
        });
    });

    test.describe('#208 Counter ladder', () => {
        /**
         * The loaded canon's Counters and the refusals the test expects, read
         * before it: its timeout is for the ladder, not for the shells reading
         * the canon and the configured words, which a worker started afresh
         * pays for again (issue #319).
         */
        let counters;
        let refusals;
        test.beforeAll(() => {
            counters = counterLadder();
            const [first, second] = counters.rungs;
            refusals = {
                lowerRungFirst: refusal('characters', 'magic', 'lower_rung_first', {
                    spell: second.name, rung_below: second.below,
                }),
                neverCastCell: refusal('characters', 'magic', 'never_cast_cell'),
                outsideSchool: counters.otherSchool === null ? null : refusal('characters', 'magic', 'outside_school', {
                    spell: first.name, spell_school: counters.school, school: counters.otherSchool,
                }),
            };
        });

        test('#208: a Protection player learns Counter 1, then Counter 2, and a player of another school cannot', async ({ page, browser }) => {
            test.skip(
                !counters.tableNamesSchool || counters.otherSchool === null,
                "the loaded canon's school table does not gate the Counters by school, so no player is refused one for their school"
            );
            const [counterOne, counterTwo] = counters.rungs;
            // Both players seeded in one shell and given their schools in one
            // Game Master sign-in (issue #319): a shell or a sign-in apiece spent
            // the test's timeout under load. The seeding closes the worker
            // accounts' rate windows, so copies of this test run back to back
            // are not refused learn-spell for the copies before them.
            const [characterId, outsiderId] = seedCharactersFromExport(TEST_USER, [
                mechanicsCharacter(uniqueName('Counter Climber')),
                mechanicsCharacter(uniqueName('Counter Outsider')),
            ], { freshAllowances: [TEST_USER, TEST_ADMIN] });
            const schoolsChosen = await postAllAsGameMaster(browser, [
                { path: `/tarmar/characters/${characterId}/choose-school/`, body: { school: counters.school } },
                { path: `/tarmar/characters/${outsiderId}/choose-school/`, body: { school: counters.otherSchool } },
            ]);
            expect(schoolsChosen.map((chosen) => chosen.status)).toEqual([200, 200]);
            await loginAs(page, TEST_USER);
            await page.goto(`/tarmar/characters/${characterId}/`);
            await expect(page.locator('#magic-school')).toHaveText(counters.school);

            // The first Counter is offered and the second is not; a hand-built
            // POST for the second is refused in the configured words and spends
            // nothing.
            await expect(page.locator(`#learn-spell-select option[value="${counterOne.key}"]`)).toHaveCount(1);
            await expect(page.locator(`#learn-spell-select option[value="${counterTwo.key}"]`)).toHaveCount(0);
            const skipped = await learnSpellByHand(page, characterId, counterTwo.key);
            expect(skipped.status).toBe(400);
            expect(skipped.body.error).toBe(refusals.lowerRungFirst);
            await page.reload();
            await expect(page.locator('#free-points')).toHaveText('2');

            // Counter 1 learned, Counter 2 is offered and learned in turn, a
            // point a rung. Each is listed as learned and never cast, with no
            // mana cost and no roll, and the sheet offers neither to cast.
            for (const [rung, freeAfter] of [[counterOne, '1'], [counterTwo, '0']]) {
                await page.locator('#learn-spell-select').selectOption(rung.key);
                await untilLoadedAfter(page, POSTS.learnSpell, () => page.locator('#learn-spell-btn').click());
                const row = page.locator(`.known-spell[data-spell="${rung.key}"]`);
                await expect(row).toBeVisible();
                await expect(row.locator('.known-spell-never-cast')).toHaveText(refusals.neverCastCell);
                await expect(row.locator('td')).toHaveCount(4);
                await expect(page.locator('#free-points')).toHaveText(freeAfter);
            }
            await expect(page.locator('#cast-spell')).toHaveCount(0);

            // A player of another school: the first Counter is not offered, and
            // the server refuses it by school, spending nothing.
            await page.goto(`/tarmar/characters/${outsiderId}/`);
            await expect(page.locator('#magic-school')).toHaveText(counters.otherSchool);
            await expect(page.locator(`#learn-spell-select option[value="${counterOne.key}"]`)).toHaveCount(0);
            const outside = await learnSpellByHand(page, outsiderId, counterOne.key);
            expect(outside.status).toBe(400);
            expect(outside.body.error).toBe(refusals.outsideSchool);
            await page.reload();
            await expect(page.locator('#free-points')).toHaveText('2');
            await expect(page.locator(`.known-spell[data-spell="${counterOne.key}"]`)).toHaveCount(0);
        });
    });
});
