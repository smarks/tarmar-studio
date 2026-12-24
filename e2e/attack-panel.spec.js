/**
 * E2E test for the Attack Resolution panel (issue #101).
 *
 * The one thing neither the Jest suite nor the Django tests can prove on their
 * own: that a click in a real browser reaches the endpoint, that the numbers
 * painted into the page are the ones the server sent, and — the part the
 * project's no-transient-UI rule actually turns on — that the resolved attack
 * is still on the page after a reload, because it was persisted rather than
 * merely displayed.
 *
 * The character is written from an export file by the test, matching
 * skill-ladder.spec.js, so each run gets its own character. A player's import
 * no longer carries rolled attributes or equipment modifiers (#744), so the
 * file is seeded for the player rather than uploaded.
 */

const {
    test, expect, loginAs, seedCharacterFromExport, seedCharactersFromExportAndRead, TEST_USER,
    untilAnswered,
    POSTS,
    breakdownValue,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const {
    BLOW_DAMAGE_PRELUDE, blowDamageOfCharacter, loadedEquipment, group,
    targetNumber: serverTargetNumber, weaponChoice,
} = require('./equipment-rules');
const { attackLogLine } = require('./dice-log');
const { PINNED_DICE_HEADER } = require('./dice');

// A saber behind a backpack, so the panel's weapon select
// has to filter the non-weapon out AND the surviving option's value has to be
// the saber's *equipment index* (1), not its position among the weapons (0).
const ATTACK_CHARACTER = {
    _format: 'tarmar-character',
    _version: 1,
    data: {
        name: 'Attack Testwright',
        strength: 14,
        dexterity: 16,
        intelligence: 12,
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
        // A Weapon skill tied to the saber, and Knowledge V beside it: only
        // the Weapon skill may add to the swing (issue #753).
        skills: { knowledge: 15, 'weapon (saber)': 10, 'maker skill': 1 },
        free_skill_points: 0,
        free_spell_points: 0,
        equipment: [
            { item_id: 'backpack', quantity: 1 },
            { item_id: 'saber', quantity: 1 },
        ],
        pack_dropped: false,
        total_xp: 1500,
        age: 20,
        experience_terms: 1,
        experience_log: [],
        money_earned: 200,
        aging_str_penalty: 0,
        aging_dex_penalty: 0,
        aging_int_penalty: 0,
        aging_wis_penalty: 0,
        aging_con_penalty: 0,
        is_alive: true,
        death_cause: '',
    },
};

/**
 * Give the player ATTACK_CHARACTER and land on its edit page. Seeded rather
 * than imported: a player's import keeps no rolled or earned value (#744).
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<number>} The character's id.
 */
async function importAttackCharacter(page) {
    return seedCharacterFromExport(page, TEST_USER, ATTACK_CHARACTER);
}

/**
 * Give the player the character ``payload`` describes, read in the same
 * Django shell what a blow with ``weaponId`` deals for it (``blowDamage``),
 * and land on its edit page. One shell, not two, inside the test's time
 * budget (issue #462): each boots Django, a second on a quiet machine and
 * several under load.
 * @param {import('@playwright/test').Page} page
 * @param {object} payload - a tarmar-character export document
 * @param {string} weaponId
 * @returns {Promise<{characterId: number, blow: object}>}
 */
async function seedReadingBlow(page, payload, weaponId) {
    const [{ characterId, value: blow }] = seedCharactersFromExportAndRead(TEST_USER, [payload], {
        prelude: BLOW_DAMAGE_PRELUDE, readFrom: blowDamageOfCharacter(weaponId),
    });
    await page.goto(`/tarmar/characters/${characterId}/`);
    return { characterId, blow };
}

test.describe('Attack Resolution panel', () => {
    // The canon's catalog, its dodge bounds and the Target Number the first
    // test expects are fixed for the run: read here, outside any test's time
    // budget (issue #462, as 9fa33d84 did for the mechanics spec).
    let defenderDodge;
    let expectedTarget;
    test.beforeAll(() => {
        const bounds = loadedEquipment().defender_dodge;
        defenderDodge = Math.min(bounds.minimum + 1, bounds.maximum);
        expectedTarget = serverTargetNumber('saber', 'Medium', 'large_shield', defenderDodge);
    });

    test('resolves an attack, shows the server breakdown, and keeps the log across a reload', async ({ page }) => {
        await loginAs(page, TEST_USER);
        await importAttackCharacter(page);

        // The two numbers that were computed and exported but never displayed
        // before this feature.
        await expect(page.locator('#dex-combat-mod')).toBeVisible();
        await expect(page.locator('#dodge-modifier')).toBeVisible();

        // Only the catalog weapon is offered, and its value is its position in
        // the equipment list (1), not its position among the weapons (0).
        // toHaveValue reads a form control's value, so it goes on the <select>
        // (whose value is its selected option's) — an <option> is not an input
        // element and Playwright refuses it.
        const weaponSelect = page.locator('#attack-weapon');
        await expect(weaponSelect.locator('option')).toHaveCount(1);
        await expect(weaponSelect).toHaveValue('1');

        // Nothing has been rolled, so there is neither a result nor a log.
        await expect(page.locator('#attack-result')).toBeHidden();
        await expect(page.locator('.no-combat-log')).toBeVisible();

        // A defender the GM has described: medium armour, 3 stops, a large
        // shield, dodging a point above the canon's least, and the attacker
        // is flanking for +2.
        // No skill select: the record decides which skill applies (#753).
        const dodge = defenderDodge;
        const expected = expectedTarget;
        const targetNumber = expected.total;
        await expect(page.locator('#attack-skill')).toHaveCount(0);
        await page.locator('#attack-armour-tier').selectOption('Medium');
        await page.locator('#attack-stops').fill('3');
        await page.locator('#attack-shield').selectOption('large_shield');
        await page.locator('#attack-dodge').fill(String(dodge));
        await page.locator('#attack-situational').fill('2');
        await untilAnswered(page, POSTS.attack, () => page.locator('#attack-resolve-btn').click());

        // The breakdown appears and carries the server's Target Number: the
        // matrix's base for the saber's loaded class against Medium, the
        // loaded large shield's bonus and the dodge, each as the server
        // gives it. The page never computed any of it.
        await expect(page.locator('#attack-result')).toBeVisible();
        await expect(breakdownValue(page, 'Target Number')).toHaveText(
            `${expected.base} base + ${expected.shield} shield + ${dodge} dodge = ${targetNumber}`
        );
        await expect(breakdownValue(page, 'To hit')).toContainText('+2 situational');
        await expect(breakdownValue(page, 'Skill')).toHaveText(
            'weapon (saber) level 4 (full: the weapon it was taken for)'
        );
        await expect(breakdownValue(page, 'To hit')).toContainText('+4 skill');
        await expect(breakdownValue(page, 'Attack roll')).toContainText(`vs ${targetNumber}`);
        await expect(page.locator('#attack-outcome')).not.toBeEmpty();
        await expect(page.locator('#attack-dice-log li').first()).toContainText(`vs TN ${targetNumber}`);
        // The d20 joins the character's dice log on this page (#147).
        // The face is the response's own (data.attack.attack_roll.die), read
        // off the page as the panel printed it.
        const attackLine = await page.locator('#attack-dice-log li').first().textContent();
        const face = Number(attackLine.match(/^attack \S+: (\d+) /)[1]);
        await expect(page.locator('#dice-log')).toBeVisible();
        await expect(page.locator('#dice-log-text')).toContainText(
            attackLogLine('Saber', 'ATTACK_TO_HIT_PART', 'D20_DICE', face)
        );

        // The roll's own outcome is whatever the die gave; what matters is
        // that the same outcome is what got written to the log.
        const outcome = (await page.locator('#attack-outcome').textContent()).trim();

        // The line joins the log on this page (#792), and survives a reload
        // because it was persisted. The empty line is hidden, not removed:
        // this asserted toHaveCount(0) after the reload, which held only
        // because the log was server-rendered once and never repainted.
        await expect(page.locator('.combat-log-entry').first()).toContainText('Saber');
        await expect(page.locator('.no-combat-log')).toBeHidden();
        await page.reload();
        await expect(page.locator('.no-combat-log')).toBeHidden();
        const entry = page.locator('.combat-log-entry').first();
        await expect(entry.locator('.combat-log-weapon')).toHaveText('Saber');
        await expect(entry.locator('.combat-log-outcome')).toHaveText(outcome);
        await expect(entry.locator('.combat-log-roll')).toContainText(`vs TN ${targetNumber}`);

        // The result panel itself is this page's copy of the last response, so
        // a fresh load starts empty again while the log stays.
        await expect(page.locator('#attack-result')).toBeHidden();

        // A second attack appends rather than replacing.
        await untilAnswered(page, POSTS.attack, () => page.locator('#attack-resolve-btn').click());
        await expect(page.locator('#attack-result')).toBeVisible();
        await page.reload();
        await expect(page.locator('.combat-log-entry')).toHaveCount(2);
    });

    test('a bad defender number is refused by the server and nothing is rendered', async ({ page }) => {
        await loginAs(page, TEST_USER);
        await importAttackCharacter(page);

        // The dodge input is bounded by the loaded canon's dodge (#75).
        const bounds = loadedEquipment().defender_dodge;
        const dodgeInput = page.locator('#attack-dodge');
        await expect(dodgeInput).toHaveAttribute('min', String(bounds.minimum));
        await expect(dodgeInput).toHaveAttribute('max', String(bounds.maximum));
        await expect(dodgeInput).toHaveValue(String(bounds.minimum));

        // The input's max attribute is advisory; fill() bypasses it, which is
        // exactly what a hand-rolled request would do. The server decides.
        await dodgeInput.fill(String(bounds.maximum + 1));
        await untilAnswered(page, POSTS.attack, () => page.locator('#attack-resolve-btn').click(), { expectStatus: 400 });

        await expect(page.locator('#attack-result')).toBeHidden();
        // The notice is state-driven and stays until dismissed (notify.js).
        await expect(page.locator('.notice .notice-text').first()).toContainText(
            `Defender dodge must be between ${bounds.minimum} and ${bounds.maximum}`
        );

        // The canon's most is accepted.
        await dodgeInput.fill(String(bounds.maximum));
        await untilAnswered(page, POSTS.attack, () => page.locator('#attack-resolve-btn').click());
        await expect(breakdownValue(page, 'Target Number')).toContainText(
            `${bounds.maximum} dodge`
        );
    });

    test('Archery covers the loaded Missile classes and no other (#75)', async ({ page }) => {
        // A weapon of a loaded Missile class with damage the dice can roll,
        // beside the saber, and Archery on the sheet. Archery is the skill
        // for the first and nothing for the second.
        const equipment = loadedEquipment();
        const missile = group('weapons').items.find((weapon) =>
            equipment.missile_classes.includes(weapon.weapon_class)
            && weapon.subcategory !== 'unusual'
            && /^\d+d\d+([+-]\d+)?$/.test(weapon.damage || ''));
        expect(missile, 'the loaded catalog sells no rollable Missile weapon').toBeDefined();
        await loginAs(page, TEST_USER);
        const { characterId, blow } = await seedReadingBlow(page, {
            ...ATTACK_CHARACTER,
            data: {
                ...ATTACK_CHARACTER.data,
                name: uniqueName('Archer'),
                skills: { archery: 6 },
                equipment: [
                    { item_id: missile.id, quantity: 1 },
                    { item_id: 'saber', quantity: 1 },
                ],
            },
        }, missile.id);

        const weaponSelect = page.locator('#attack-weapon');
        const missileOption = weaponSelect.locator(`option[data-item-id="${missile.id}"]`);
        // The first weapon carried is the one in hand, which its option says,
        // and a missile weapon has no length to say (#369).
        expect(missile.length).toBeUndefined();
        await expect(missileOption).toHaveText(weaponChoice(characterId, missile.id, { inHand: true, blow }));
        await weaponSelect.selectOption(await missileOption.getAttribute('value'));
        await untilAnswered(page, POSTS.attack, () => page.locator('#attack-resolve-btn').click());
        await expect(breakdownValue(page, 'Skill')).toContainText('(full: Archery, a Missile weapon)');

        const saberOption = weaponSelect.locator('option[data-item-id="saber"]');
        await weaponSelect.selectOption(await saberOption.getAttribute('value'));
        await untilAnswered(page, POSTS.attack, () => page.locator('#attack-resolve-btn').click());
        await expect(breakdownValue(page, 'Skill')).toHaveText('untrained');
    });

    test('equipment edits refresh the weapon list and show saved or refused states (#339 items 22, 24)', async ({ page }) => {
        await loginAs(page, TEST_USER);
        // The dagger's blow is read as the character is seeded: a blow moves
        // with effective STR and combat DEX, and of the equipment only worn
        // armour and shields move those (Character.combat_dexterity), so
        // adding a dagger leaves it as read.
        const { characterId, blow: daggerBlow } = await seedReadingBlow(page, ATTACK_CHARACTER, 'dagger');
        const weaponSelect = page.locator('#attack-weapon');
        await expect(weaponSelect.locator('option')).toHaveCount(1);

        // Item 24: adding a catalog weapon extends the select with no reload.
        await page.locator('#equipment-category').selectOption('weapons');
        await page.locator('#equipment-item').selectOption('dagger');
        await untilAnswered(page, POSTS.equipmentAdd, () => page.locator('#add-equipment-btn').click());
        await expect(weaponSelect.locator('option')).toHaveCount(2);
        await expect(weaponSelect.locator('option[data-item-id="dagger"]'))
            .toHaveText(weaponChoice(characterId, 'dagger', { blow: daggerBlow }));

        // Item 22: a row field that saves says so on the field itself.
        const backpackRow = page.locator('.equipment-row', { hasText: 'Backpack' });
        await backpackRow.locator('input[data-field="quantity"]').fill('2');
        await untilAnswered(backpackRow, POSTS.equipmentUpdate, () => backpackRow.locator('input[data-field="quantity"]').press('Tab'));
        await expect(page.locator('.equipment-row', { hasText: 'Backpack' }).locator('.item-quantity')).toHaveClass(/saved/);

        // A refused value is explained beside the field and put back.
        const refusedRow = page.locator('.equipment-row', { hasText: 'Backpack' });
        await refusedRow.locator('input[data-field="quantity"]').fill('0');
        await untilAnswered(refusedRow, POSTS.equipmentUpdate, () => refusedRow.locator('input[data-field="quantity"]').press('Tab'), { expectStatus: 400 });
        const quantityField = refusedRow.locator('.item-quantity');
        await expect(quantityField).toHaveClass(/error/);
        await expect(quantityField.locator('.autosave-error')).toHaveText('Quantity must be at least 1');
        await expect(refusedRow.locator('input[data-field="quantity"]')).toHaveValue('2');

        // A skill rename that saves marks the name saved. A rename a player
        // may make (issue #768): naming the Maker Skill's craft. "Blade" moved
        // Knowledge's points into another skill, which only a Game Master may.
        const skillName = page.locator('.skill-row .skill-name', { hasText: 'Maker Skill' });
        await skillName.click();
        await skillName.fill('Maker Skill (Smith)');
        await untilAnswered(skillName, POSTS.renameSkill, () => skillName.press('Enter'));
        await expect(page.locator('.skill-row .skill-name.saved')).toHaveText(/^Maker Skill \(smith\)$/i);

        // Removing the saber takes it out of the select, again without a reload.
        const saberRow = page.locator('.equipment-row', { hasText: 'Saber' });
        await saberRow.locator('.remove-btn').click();
        await untilAnswered(page, POSTS.equipmentRemove, () => page.locator('.notice-confirm button:has-text("Remove")').click());
        await expect(weaponSelect.locator('option')).toHaveCount(1);
        await expect(weaponSelect.locator('option')).toHaveAttribute('data-item-id', 'dagger');
    });

    // A blow adds the wielder's STR on the attribute ladder; a Piercing weapon
    // the larger of STR and combat DEX, which the breakdown calls finesse
    // (#293). Each case's bonus is the rule's (attack-rolls.md, STR and
    // Damage): STR 14 is +2; the rapier's wielder wears no armour, so its
    // combat DEX is 18, +4, over STR 8's +0. The server must agree, the page
    // has to show it, and the rolled total has to carry it.
    const BLOW_CASES = [
        { weapon: 'broadsword', strength: 14, dexterity: 12, finesse: false, bonus: 2 },
        { weapon: 'rapier', strength: 8, dexterity: 18, finesse: true, bonus: 4 },
    ];
    // The breakdown's damage line, as attack-panel.js writes it: a modifier
    // signs with "+" or the typographic minus (#342).
    const DAMAGE_DICE_LINE = /^\[([\d, ]*)\] × (\d+) roll\(s\) ([+\u2212]\d+) weapon ([+\u2212]\d+) (\S+) = (-?\d+)$/;
    // Enough seeds that some swing lands under any canon's Target Number;
    // each request gets the next one, so the run is the same every time.
    const MOST_SWINGS = 40;

    for (const blowCase of BLOW_CASES) {
        test(`a STR ${blowCase.strength} / DEX ${blowCase.dexterity} ${blowCase.weapon} adds its ${blowCase.finesse ? 'finesse' : 'STR'} bonus to the damage (#293)`, async ({ page }) => {
            await loginAs(page, TEST_USER);
            const { characterId, blow } = await seedReadingBlow(page, {
                ...ATTACK_CHARACTER,
                data: {
                    ...ATTACK_CHARACTER.data,
                    name: uniqueName('Blow'),
                    strength: blowCase.strength,
                    dexterity: blowCase.dexterity,
                    equipment: [{ item_id: blowCase.weapon, quantity: 1 }],
                },
            }, blowCase.weapon);
            expect(blow.finesse).toBe(blowCase.finesse);
            expect(blow.term).toBe(blowCase.finesse ? blow.finesse_term : blow.strength_term);
            expect(blow.bonus).toBe(blowCase.bonus);
            const signedBonus = `+${blow.bonus}`;

            // The sheet states the bonus, and the select the blow's damage.
            await expect(page.locator('#strength-damage-bonus')).toHaveText(signedBonus);
            await expect(page.locator(`#attack-weapon option[data-item-id="${blowCase.weapon}"]`))
                .toHaveText(weaponChoice(characterId, blowCase.weapon, { inHand: true, blow }));

            // Swing until one lands, each swing on the next pinned seed.
            let seed = 0;
            await page.route(`**${POSTS.attack}`, (route) => {
                seed += 1;
                return route.continue({
                    headers: { ...route.request().headers(), [PINNED_DICE_HEADER]: String(seed) },
                });
            });
            const situational = page.locator('#attack-situational');
            await situational.fill(await situational.getAttribute('max'));
            const damageDice = breakdownValue(page, 'Damage dice');
            for (let swing = 0; swing < MOST_SWINGS; swing += 1) {
                await untilAnswered(page, POSTS.attack, () => page.locator('#attack-resolve-btn').click());
                await expect(page.locator('#attack-result')).toBeVisible();
                if (await damageDice.count()) break;
            }
            await expect(damageDice, `no swing of ${MOST_SWINGS} landed`).toBeVisible();

            // The line names the bonus with the server's word, and its total
            // is the dice, the expression's modifier, the weapon's and the bonus.
            const match = (await damageDice.textContent()).trim().match(DAMAGE_DICE_LINE);
            expect(match, 'the damage line keeps its shape').not.toBeNull();
            const [, faces, , weaponMod, bonus, term, total] = match;
            expect(bonus).toBe(signedBonus);
            expect(term).toBe(blow.term);
            const diceSum = faces.split(',').map(Number).reduce((sum, face) => sum + face, 0);
            expect(Number(total)).toBe(diceSum + blow.modifier + Number(weaponMod.replace('\u2212', '-')) + blow.bonus);
        });
    }
});
