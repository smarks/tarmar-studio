/**
 * Attack Resolution panel controller (issue #101).
 *
 * A separate module from character-edit.js on purpose: the two share a page
 * but nothing else, and issue #63's whole point was that untestable page logic
 * belongs in files Jest can reach. This one is small because it is meant to
 * be: it collects the form's values, posts them, and prints the numbers that
 * come back.
 *
 * It computes nothing. Every Target Number, bonus, die, multiplier and damage
 * figure below is read straight off the response — the same rule the skill
 * rows follow (issues #146, #154). If a number is not in the payload, the fix
 * is to add it server-side, not to derive it here.
 *
 * Its words are configuration (config/characters-refusals.toml's
 * [attack_breakdown], issue #297), handed over in the config block: each row's
 * label, and a sentence per line whose {names} this fills.
 *
 * postWithCsrf/csrfToken/uiNotify/filledWords/roleName come from api.js,
 * which base.html loads in <head>.
 * Node/Jest has no shared script scope, so require it there.
 */
if (typeof module !== 'undefined' && module.exports) {
    require('./api.js');
}

(function () {
    const configBlock = document.getElementById('attack-panel-config');
    const form = document.getElementById('attack-form');
    // The panel renders its form only when the character owns a catalog
    // weapon, so both of these are legitimately absent on some sheets.
    if (!configBlock || !form) return;

    const CONFIG = JSON.parse(configBlock.textContent);
    const WORDS = CONFIG.words;
    const resultBox = document.getElementById('attack-result');
    const outcomeHeading = document.getElementById('attack-outcome');
    const breakdownList = document.getElementById('attack-breakdown');
    const diceLogList = document.getElementById('attack-dice-log');
    const resolveButton = document.getElementById('attack-resolve-btn');

    // Sign a modifier the way the sheet's combat tiles do: +3, +0, -2. The
    // one definition is api.js's formatSigned (#338 item 22).
    const signed = formatSigned;

    /** The request body, read off the form's controls. */
    function attackParams() {
        return {
            // No skill: the server decides which skill applies to the weapon
            // from the character's record (issue #753).
            weapon_index: document.getElementById('attack-weapon').value,
            armour_tier: document.getElementById('attack-armour-tier').value,
            defender_stops: document.getElementById('attack-stops').value,
            shield_item_id: document.getElementById('attack-shield').value,
            defender_dodge: document.getElementById('attack-dodge').value,
            situational: document.getElementById('attack-situational').value
        };
    }

    /**
     * The itemized lines, as [label, value] pairs.
     *
     * Built as data rather than as a template string so the renderer can use
     * textContent for every value — nothing here is ever parsed as markup.
     */
    function breakdownRows(attack) {
        const targetNumber = attack.target_number;
        const toHit = attack.to_hit;
        const damage = attack.damage;
        const skill = attack.skill || {};
        const skillText = skill.name
            ? filledWords(WORDS.skill_line, { skill: skill.name, level: skill.level, rule: skill.rule })
            : WORDS.untrained;
        const rows = [
            [WORDS.skill_label, skillText],
            [WORDS.target_number_label, filledWords(WORDS.target_number_line, {
                base: targetNumber.base,
                shield: targetNumber.shield_bonus,
                dodge: targetNumber.defender_dodge,
                total: targetNumber.total
            })],
            [WORDS.to_hit_label, filledWords(WORDS.to_hit_line, {
                dex: signed(toHit.dex_modifier),
                skill: signed(toHit.skill_bonus),
                strength: signed(toHit.strength_fit_penalty),
                weapon: signed(toHit.weapon_mod),
                situational: signed(toHit.situational),
                // The injury table's -1/-2 (issue #840), named only when it bites.
                injured: toHit.injury_penalty
                    ? ' ' + filledWords(WORDS.to_hit_injured, { injury: signed(toHit.injury_penalty) })
                    : '',
                total: signed(toHit.total)
            })],
            [WORDS.attack_roll_label, filledWords(WORDS.attack_roll_line, {
                die: attack.attack_roll.die,
                modifier: signed(toHit.total),
                total: attack.attack_roll.total,
                target: targetNumber.total
            })]
        ];
        if (attack.confirm) {
            rows.push([WORDS.confirmation_label, filledWords(WORDS.confirmation_line, {
                die: attack.confirm.die,
                total: attack.confirm.total,
                verdict: attack.confirm.hit ? WORDS.confirmed : WORDS.not_confirmed
            })]);
        }
        if (attack.fumble) {
            rows.push([WORDS.fumble_label, filledWords(
                attack.fumble.effect ? WORDS.fumble_effect_line : WORDS.fumble_line,
                { die: attack.fumble.die, result: attack.fumble.label, effect: attack.fumble.effect }
            )]);
        }
        if (damage.multiplier > 0) {
            // The weapon's modifier and the wielder's STR (or finesse) bonus,
            // each added once however many times the dice were rolled; the
            // server names both (issue #293).
            rows.push([WORDS.damage_dice_label, filledWords(WORDS.damage_dice_line, {
                rolls: damage.rolls.join(', '),
                multiplier: damage.multiplier,
                weapon_modifier: signed(damage.weapon_mod),
                weapon_term: damage.weapon_mod_term,
                strength_bonus: signed(damage.strength_bonus),
                strength_term: damage.strength_bonus_term,
                total: damage.raw_total
            })]);
            rows.push([WORDS.armour_label, filledWords(
                damage.hybrid_bypass ? WORDS.armour_hybrid_line : WORDS.armour_line,
                { applied: damage.applied_stops, stops: damage.stops }
            )]);
            rows.push([WORDS.damage_through_label, String(damage.final)]);
        }
        if (attack.severe) rows.push([WORDS.severe_label, WORDS.severe_line]);
        if (attack.bleeding) {
            rows.push([WORDS.bleeding_label, filledWords(WORDS.bleeding_line, {
                dm: roleName('human', 'informal')
            })]);
        }
        if (damage.multiplier > 0) {
            rows.push([WORDS.reaches_body_label,
                attack.reaches_body ? WORDS.reaches_body_yes : WORDS.reaches_body_no]);
        }
        return rows;
    }

    /** Paint one resolved attack into the result box. */
    function renderAttack(attack) {
        outcomeHeading.textContent = attack.attack_roll.outcome;
        outcomeHeading.className = 'attack-outcome ' + attack.attack_roll.outcome.replace(/\s+/g, '-');

        breakdownList.textContent = '';
        breakdownRows(attack).forEach(function (row) {
            const item = document.createElement('li');
            const label = document.createElement('span');
            label.className = 'attack-label';
            label.textContent = row[0];
            const value = document.createElement('span');
            value.className = 'attack-value';
            value.textContent = row[1];
            item.appendChild(label);
            item.appendChild(value);
            breakdownList.appendChild(item);
        });

        diceLogList.textContent = '';
        attack.dice_log.forEach(function (line) {
            const entry = document.createElement('li');
            entry.textContent = line;
            diceLogList.appendChild(entry);
        });

        resultBox.hidden = false;
    }

    /**
     * Put the attack's line at the top of Recent attacks (issue #792).
     *
     * The log was rendered at load, so it said "No attacks resolved yet."
     * beside the result of the first one. The line is the server's own
     * rendering, the one a reload shows.
     *
     * @param {string|undefined} entryHtml - The rendered log line.
     */
    function appendToCombatLog(entryHtml) {
        const list = document.getElementById('combat-log-list');
        if (!list || !entryHtml) return;
        const holder = document.createElement('template');
        holder.innerHTML = String(entryHtml).trim();
        list.insertBefore(holder.content.firstElementChild, list.firstChild);
        // The record keeps the latest MAX_COMBAT_LOG_ENTRIES, and so does the
        // page, so it never shows a line a reload would not.
        const limit = CONFIG.maxCombatLogEntries;
        while (limit && list.children.length > limit) list.lastElementChild.remove();
        const empty = document.querySelector('.no-combat-log');
        if (empty) empty.hidden = true;
    }

    async function resolveAttack() {
        resolveButton.disabled = true;
        try {
            // After the sheet's own saves (issue #255): the swing is resolved
            // against STR, DEX and gear a save may be changing, so it waits
            // on the page's queue, and is a roll, so it is not sent at all
            // when one of those saves was not kept.
            const params = attackParams();
            const response = await sendAfterKeptSaves(
                () => postWithCsrf(CONFIG.attackUrl, csrfToken(), params),
            );
            const data = await response.json();
            if (!response.ok || !data.success) {
                uiNotify(data.error || WORDS.resolve_failed);
                return;
            }
            renderAttack(data.attack);
            appendToCombatLog(data.combat_log_entry_html);
            // The swing's dice joined the character's dice log (issue #147):
            // character-edit.js's painter, when the sheet has loaded it.
            if (typeof paintSheet === 'function') paintSheet(data);
        } catch (error) {
            uiNotify(whyNotSent(error)
                || filledWords(WORDS.resolve_failed_because, { error: error.message }));
        } finally {
            resolveButton.disabled = false;
        }
    }

    resolveButton.addEventListener('click', resolveAttack);
})();
