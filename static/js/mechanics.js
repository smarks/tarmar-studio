/**
 * The sheet's rules controls (issues #753, #756, #757, #774, #18): tying a
 * Weapon skill to its weapon, the skill check, a Game Master's coin and mana,
 * learning a spell, and casting one outside a battle.
 *
 * Every control is a `[data-mechanics-form]` block naming the URL key it
 * posts to. The module reads the block's named inputs, posts them, and then
 * either reloads the page (a change to the record, which the server renders)
 * or writes the server's check into the block's result element, which stays
 * until the next roll replaces it. A refusal is written beside the control
 * and stays until the next attempt; nothing here dismisses itself.
 *
 * Every post waits on the page's autosave queue (issue #255). A block that
 * rolls or picks (a check, a cast, a school, a spell, a Weapon skill's
 * weapon) carries `data-needs-earlier-saves`, and is not posted at all when
 * a save or another change made before it was not kept; a Game Master's coin
 * and mana do not. A block that reloads changes the record, so the queue
 * records whether the server kept it: a pick, the coin, the mana. A check
 * and a cast are rolls, and a refused one holds back nothing.
 *
 * It computes nothing: every die, modifier and total is the server's.
 * Clicks are delegated from the document, so a skill row the add-years
 * response inserts later works without re-binding.
 *
 * postWithCsrf/csrfToken come from api.js, which base.html loads in <head>.
 */
if (typeof module !== 'undefined' && module.exports) {
    require('./api.js');
}

(function () {
    const configBlock = document.getElementById('mechanics-config');
    if (!configBlock) return;
    const CONFIG = JSON.parse(configBlock.textContent);

    /** The block's named controls as a request body; blanks are left out. */
    function formBody(block) {
        const body = {};
        block.querySelectorAll('[name]').forEach(function (control) {
            if (control.value !== '') body[control.name] = control.value;
        });
        return body;
    }

    function showError(block, message) {
        const slot = block.querySelector('.mechanics-error');
        if (!slot) return;
        slot.textContent = message;
        slot.hidden = !message;
    }

    /** One line for the check, from the server's numbers only. */
    function checkText(check) {
        const dice = check.stated
            ? filledWords(CONFIG.statedDice, { dice: check.dice, total: check.dice_total })
            : check.dice + ' [' + check.faces.join(', ') + '] = ' + check.dice_total;
        let text = check.skill + ': ' + dice + ' ' + formatSigned(check.attribute_modifier) +
            ' ' + check.attribute.slice(0, 3).toUpperCase() + ' (' + check.attribute_score + ') ' +
            formatSigned(check.level) + ' level' +
            // A focused Knowledge field (#808), then the injury table's -1/-2
            // (#840), each named only when it counts, so the line adds up.
            (check.focus_bonus ? ' ' + formatSigned(check.focus_bonus) + ' focus' : '') +
            (check.injury_penalty ? ' ' + formatSigned(check.injury_penalty) + ' injured' : '') +
            ' = ' + check.total;
        // A player's roll carries no difficulty (the Game Master sets it) and
        // so no outcome; a natural is named either way.
        if (check.difficulty !== null) text += ' vs ' + check.difficulty;
        if (check.outcome) text += ': ' + check.outcome;
        if (check.natural) text += ' (' + check.natural + ')';
        // What a Game Master called the check past (#863, #840 review), in
        // the server's configured words (#85): empty when nothing was.
        return text + (check.game_master_call_note || '');
    }

    async function submit(block, button) {
        const url = CONFIG[block.dataset.mechanicsForm];
        if (!url) return;
        button.disabled = true;
        showError(block, '');
        try {
            // After the sheet's own saves (issue #255): a check is judged
            // against attributes and skills a save may be changing, so it
            // waits on the page's queue. A roll or a pick (its block says
            // data-needs-earlier-saves) is not sent at all when one of those
            // saves was not kept. A block that reloads changes the record (a
            // pick, the coin, the mana), so the queue records whether it was
            // kept; a check and a cast are rolls, and are not recorded.
            const body = formBody(block);
            const send = () => postWithCsrf(url, csrfToken(), body);
            const changesTheRecord = block.dataset.reload === 'true';
            const sendThroughQueue = 'needsEarlierSaves' in block.dataset
                ? (changesTheRecord ? sendPickAfterKeptSaves : sendAfterKeptSaves)
                : (changesTheRecord ? sendChangeAfterPageSaves : sendAfterPageSaves);
            const response = await sendThroughQueue(send);
            const data = await response.json();
            if (!response.ok || !data.success) {
                showError(block, data.error || 'That was refused.');
                return;
            }
            if (block.dataset.reload === 'true') {
                pageNavigation.reload();
                return;
            }
            // The change's history line joins Recent Changes (issue #792):
            // character-edit.js's painter, when the sheet has loaded it.
            if (typeof paintSheet === 'function') paintSheet(data);
            const result = document.getElementById(block.dataset.result);
            if (result && data.check) {
                result.textContent = checkText(data.check);
                result.className = 'skill-check-result ' + (data.check.outcome || 'rolled');
                result.hidden = false;
            }
            // A cast in the story (issue #18): the server's own history
            // line, which stays until the next cast replaces it.
            if (result && data.cast) {
                result.textContent = data.cast.line;
                result.className = 'cast-spell-result ' + (data.cast.succeeded ? 'success' : 'failure');
                result.hidden = false;
                // A Game Master's total from the table was for that cast only.
                const stated = block.querySelector('[name="total"]');
                if (stated) stated.value = '';
            }
        } catch (error) {
            showError(block, whyNotSent(error) || 'Could not reach the server: ' + error.message);
        } finally {
            button.disabled = false;
        }
    }

    document.addEventListener('click', function (event) {
        const button = event.target.closest('.mechanics-submit');
        if (!button) return;
        const block = button.closest('[data-mechanics-form]');
        if (!block) return;
        event.preventDefault();
        submit(block, button);
    });

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = { checkText: checkText, formBody: formBody };
    }
})();
