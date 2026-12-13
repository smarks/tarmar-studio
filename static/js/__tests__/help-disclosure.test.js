/**
 * Unit tests for help-disclosure.js — the (?) helps a redraw carries open
 * (tarmar-studio #333, #335).
 */

const helpDisclosure = require('../help-disclosure.js');

/** A help as templates/_help_disclosure.html draws it. */
function help(key, { open = false } = {}) {
    return `<details class="help" data-help="${key}"${open ? ' open' : ''}>`
        + `<summary aria-label="Help for ${key}">?</summary>`
        + `<div class="help-body">About ${key}</div></details>`;
}

describe('keepOpenHelps', () => {
    test('a help open before a replacing swap is open after it, on the same key', () => {
        document.body.innerHTML = `<div id="panel">${help('seed', { open: true })}${help('name')}</div>`;
        const before = document.getElementById('panel');
        const fresh = document.createElement('div');
        fresh.id = 'panel';
        fresh.innerHTML = help('seed') + help('name');

        const returned = helpDisclosure.keepOpenHelps(before, () => {
            before.replaceWith(fresh);
            return fresh;
        });

        expect(returned).toBe(fresh);
        expect(fresh.querySelector('[data-help="seed"]').open).toBe(true);
        expect(fresh.querySelector('[data-help="name"]').open).toBe(false);
    });

    test('a swap in place restores onto the same element, and its button keeps the focus', () => {
        document.body.innerHTML = `<div id="panel">${help('roster', { open: true })}</div>`;
        const panel = document.getElementById('panel');
        panel.querySelector('summary').focus();

        helpDisclosure.keepOpenHelps(panel, () => {
            panel.innerHTML = help('roster');
        });

        const redrawn = panel.querySelector('[data-help="roster"]');
        expect(redrawn.open).toBe(true);
        expect(document.activeElement).toBe(redrawn.querySelector('summary'));
    });

    test('helps of one key are told apart by their place', () => {
        document.body.innerHTML = `<div id="panel">${help('entry_team')}${help('entry_team', { open: true })}</div>`;
        const panel = document.getElementById('panel');

        helpDisclosure.keepOpenHelps(panel, () => {
            panel.innerHTML = help('entry_team') + help('entry_team');
        });

        const [first, second] = panel.querySelectorAll('[data-help="entry_team"]');
        expect(first.open).toBe(false);
        expect(second.open).toBe(true);
    });

    test('a help gone from the redraw is simply not there, and focus elsewhere is left alone', () => {
        document.body.innerHTML = `<button id="outside">x</button><div id="panel">${help('seed', { open: true })}</div>`;
        const panel = document.getElementById('panel');
        const outside = document.getElementById('outside');
        outside.focus();

        helpDisclosure.keepOpenHelps(panel, () => {
            panel.innerHTML = '<p>nothing to help with</p>';
        });

        expect(panel.querySelector('details.help')).toBeNull();
        expect(document.activeElement).toBe(outside);
    });

    test('a help that is itself the block redrawn is carried too', () => {
        document.body.innerHTML = help('seed', { open: true });
        const before = document.querySelector('details.help');
        const holder = document.createElement('template');
        holder.innerHTML = help('seed');
        const fresh = holder.content.firstElementChild;

        helpDisclosure.keepOpenHelps(before, () => {
            before.replaceWith(fresh);
            return fresh;
        });

        expect(fresh.open).toBe(true);
    });

    test('the focus inside an opened help\'s text goes back to its button', () => {
        document.body.innerHTML = `<div id="panel">${help('seed', { open: true })}</div>`;
        const panel = document.getElementById('panel');
        const body = panel.querySelector('.help-body');
        body.setAttribute('tabindex', '-1');
        body.focus();

        helpDisclosure.keepOpenHelps(panel, () => {
            panel.innerHTML = help('seed');
        });

        expect(document.activeElement).toBe(panel.querySelector('summary'));
    });

    test('the module puts itself on the global object for the page\'s scripts', () => {
        expect(window.helpDisclosure).toBe(helpDisclosure);
    });
});
