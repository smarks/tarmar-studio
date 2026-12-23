/**
 * The arena's labels never collide (tarmar-studio #400, #362): two figures
 * in neighbouring hexes, in any of the six directions and on both maps,
 * keep every mark of one clear of every mark of the other — names, state
 * words, pool bars, tokens and facing wedges — however long the names.
 */

const hexGeometry = require('../hex-geometry.js');

const { axialToPixel, FLAT } = hexGeometry;
const POINTY = 'pointy';

/** The six axial steps to a neighbouring hex. */
const NEIGHBOURS = [[1, 0], [1, -1], [0, -1], [-1, 0], [-1, 1], [0, 1]];

/** Drawn widths reckoned from the length: a wide face, for long names. */
const WIDE_LETTER = 2.2;
const measure = (text) => text.length * WIDE_LETTER;

const LONG_NAMES = ['Ileth Hawkridge', 'Brana Duskmere of the Long Road', 'Wwwwwwwwwwwwwwwwwwww'];

let battle;

beforeEach(() => {
    jest.resetModules();
    battle = require('../battle.js');
});

/** Whether two boxes share any area. */
function overlap(one, other) {
    return one.left < other.right && other.left < one.right
        && one.top < other.bottom && other.top < one.bottom;
}

/** Every box a figure draws, its words given the room labelRooms leaves. */
function boxesOf(centre, room, name, angle, down) {
    const width = (text) => {
        const fitted = battle.fittedLabel(text, room, measure);
        return fitted.squeezeTo === null ? measure(fitted.text) : fitted.squeezeTo;
    };
    const marks = battle.figureMarks(centre.x, centre.y, {
        nameWidth: width(name),
        stateWidth: down ? width('Unconscious') : 0,
        bars: 2,
        angle,
    });
    return [
        ['token', marks.token.box],
        ['name', marks.name.box],
        ...(marks.state ? [['state', marks.state.box]] : []),
        ...marks.bars.map((bar, index) => [`bar ${index}`, bar.box]),
        ['wedge', marks.wedge.box],
    ];
}

/** The pixel direction from a hex to each of its neighbours. */
function facings(orientation) {
    const origin = axialToPixel(0, 0, orientation);
    return NEIGHBOURS.map(([q, r]) => {
        const step = axialToPixel(q, r, orientation);
        return Math.atan2(step.y - origin.y, step.x - origin.x);
    });
}

describe.each([POINTY, FLAT])('two neighbours on a %s map', (orientation) => {
    test.each(NEIGHBOURS)('one step of (%i, %i): no mark of one touches the other', (q, r) => {
        const here = { id: 'a', ...axialToPixel(0, 0, orientation) };
        const there = { id: 'b', ...axialToPixel(q, r, orientation) };
        const rooms = battle.labelRooms([here, there]);
        const clashes = [];
        LONG_NAMES.forEach((name) => {
            facings(orientation).forEach((ownAngle) => {
                facings(orientation).forEach((otherAngle) => {
                    [false, true].forEach((down) => {
                        const mine = boxesOf(here, rooms.get('a'), name, ownAngle, down);
                        const theirs = boxesOf(there, rooms.get('b'), name, otherAngle, down);
                        mine.forEach(([ownMark, ownBox]) => {
                            theirs.forEach(([otherMark, otherBox]) => {
                                // Two wedges may cross between the hexes;
                                // neither is a word or a gauge.
                                if (ownMark === 'wedge' && otherMark === 'wedge') { return; }
                                if (overlap(ownBox, otherBox)) {
                                    clashes.push(`${name}: ${ownMark} / ${otherMark}`);
                                }
                            });
                        });
                    });
                });
            });
        });
        expect(clashes).toEqual([]);
    });

    test('a whole ring of six neighbours leaves every pair clear', () => {
        const centres = [[0, 0], ...NEIGHBOURS].map(([q, r], index) => (
            { id: String(index), ...axialToPixel(q, r, orientation) }
        ));
        const rooms = battle.labelRooms(centres);
        const drawn = centres.map((centre) => boxesOf(
            centre, rooms.get(centre.id), LONG_NAMES[1], 0, true,
        ).filter(([mark]) => mark !== 'wedge'));
        const clashes = [];
        drawn.forEach((mine, one) => {
            drawn.slice(one + 1).forEach((theirs, offset) => {
                mine.forEach(([ownMark, ownBox]) => theirs.forEach(([otherMark, otherBox]) => {
                    if (overlap(ownBox, otherBox)) {
                        clashes.push(`${one}.${ownMark} / ${one + offset + 1}.${otherMark}`);
                    }
                }));
            });
        });
        expect(clashes).toEqual([]);
    });
});

describe('labelRooms', () => {
    test('a figure alone, or with nobody in its rows, keeps its whole name', () => {
        const alone = battle.labelRooms([{ id: 'a', x: 0, y: 0 }]);
        expect(alone.get('a')).toBe(Infinity);
        const rows = battle.labelRooms([
            { id: 'a', ...axialToPixel(0, 0, POINTY) },
            { id: 'b', ...axialToPixel(0, -1, POINTY) },
        ]);
        expect(rows.get('a')).toBe(Infinity);
        expect(rows.get('b')).toBe(Infinity);
    });

    test('side by side, each has the space between them less the gap', () => {
        const here = axialToPixel(0, 0, POINTY);
        const there = axialToPixel(1, 0, POINTY);
        const rooms = battle.labelRooms([{ id: 'a', ...here }, { id: 'b', ...there }]);
        expect(rooms.get('a')).toBeCloseTo(there.x - here.x - 1);
        expect(rooms.get('b')).toBe(rooms.get('a'));
    });

    test('two sharing a hex take no room from each other', () => {
        const rooms = battle.labelRooms([{ id: 'a', x: 5, y: 5 }, { id: 'b', x: 5, y: 5 }]);
        expect(rooms.get('a')).toBe(Infinity);
    });
});

describe('fittedLabel', () => {
    test('a name that fits is drawn whole', () => {
        expect(battle.fittedLabel('Ileth Hawkridge', 100, measure))
            .toEqual({ text: 'Ileth Hawkridge', squeezeTo: null });
    });

    test('a long name gives way to its first word', () => {
        expect(battle.fittedLabel('Ileth Hawkridge', 16, measure))
            .toEqual({ text: 'Ileth', squeezeTo: null });
    });

    test('a first word with no letter in it is not a name: the whole is squeezed', () => {
        expect(battle.fittedLabel('3 Armoured Fighter', 16, measure))
            .toEqual({ text: '3 Armoured Fighter', squeezeTo: 16 });
    });

    test('a first word still too long is squeezed to the room', () => {
        expect(battle.fittedLabel('Wwwwwwwwwwww Hawkridge', 16, measure))
            .toEqual({ text: 'Wwwwwwwwwwww', squeezeTo: 16 });
        expect(battle.fittedLabel('Unconscious', 16, measure))
            .toEqual({ text: 'Unconscious', squeezeTo: 16 });
    });
});

describe('the arena draws its labels fitted', () => {
    const figure = (overrides) => Object.assign({
        combatant_id: 1, name: 'Ileth Hawkridge', q: 0, r: 0,
        footprint: [[0, 0]], facing_vector: [1, 0], alive: true, conscious: true,
        is_beast: false, fatal_chain: [],
        pools: [
            { key: 'fatigue', label: 'fatigue', current: 20, maximum: 40 },
            { key: 'body', label: 'body', current: 27, maximum: 27 },
        ],
    }, overrides);
    const view = (combatants) => ({
        profile: 'tarmar', turn: 1, next_sequence: 1,
        arena: { orientation: POINTY, cells: [[0, 0], [1, 0], [0, 1]] },
        combatants,
    });
    const nameOf = (svg, id) => svg.querySelector(
        `.arena-combatant[data-combatant="${id}"] .arena-name`,
    );

    test('a lone figure keeps its whole name; side by side each gives way, and keeps it as a title', () => {
        document.body.innerHTML = '<svg id="arena"></svg>';
        const svg = document.getElementById('arena');
        battle.renderArena(svg, view([figure({})]));
        expect(nameOf(svg, 1).textContent).toBe('Ileth Hawkridge');

        battle.renderArena(svg, view([
            figure({}),
            figure({ combatant_id: 2, name: 'Brana Duskmere', q: 1 }),
        ]));
        expect(nameOf(svg, 1).textContent).toBe('Ileth');
        expect(nameOf(svg, 2).textContent).toBe('Brana');
        expect(svg.querySelector('.arena-combatant[data-combatant="2"] title').textContent)
            .toBe('Brana Duskmere');
    });

    test('a state word too wide for the room is squeezed to it', () => {
        document.body.innerHTML = '<svg id="arena"></svg>';
        const svg = document.getElementById('arena');
        battle.renderArena(svg, view([
            figure({}),
            figure({ combatant_id: 2, q: 1, conscious: false, status: 'Unconscious now and long' }),
        ]));
        const state = svg.querySelector('.arena-state');
        const room = battle.labelRooms([
            { id: '1', ...axialToPixel(0, 0, POINTY) },
            { id: '2', ...axialToPixel(1, 0, POINTY) },
        ]).get('2');
        expect(state.textContent).toBe('Unconscious');
        expect(Number(state.getAttribute('textLength'))).toBeCloseTo(room, 1);
        expect(state.getAttribute('lengthAdjust')).toBe('spacingAndGlyphs');
    });
});

describe('the arena draws each mark where figureMarks puts it', () => {
    test('token, words, bars and wedge carry figureMarks\' own numbers', () => {
        document.body.innerHTML = '<svg id="arena"></svg>';
        const svg = document.getElementById('arena');
        const combatant = {
            combatant_id: 1, name: 'Ileth', q: 1, r: 0,
            footprint: [[1, 0]], facing_vector: [0, -1], alive: true, conscious: false,
            status: 'Down', is_beast: false, fatal_chain: [],
            pools: [
                { key: 'fatigue', label: 'fatigue', current: 40, maximum: 40 },
                { key: 'body', label: 'body', current: 27, maximum: 27 },
            ],
        };
        battle.renderArena(svg, {
            profile: 'tarmar', turn: 1, next_sequence: 1,
            arena: { orientation: POINTY, cells: [[0, 0], [1, 0], [1, -1]] },
            combatants: [combatant],
        });
        const { x, y } = axialToPixel(1, 0, POINTY);
        const faced = axialToPixel(1, -1, POINTY);
        const marks = battle.figureMarks(x, y, {
            nameWidth: 1, stateWidth: 1, bars: 2,
            angle: Math.atan2(faced.y - y, faced.x - x),
        });
        const group = svg.querySelector('.arena-combatant');
        const numbers = (node, names) => names.map((name) => Number(node.getAttribute(name)));

        const token = group.querySelector('circle');
        expect(numbers(token, ['cx', 'cy', 'r'])).toEqual([marks.token.cx, marks.token.cy, marks.token.r]);
        const name = group.querySelector('.arena-name');
        expect(numbers(name, ['x', 'y'])).toEqual([marks.name.x, marks.name.y]);
        const state = group.querySelector('.arena-state');
        expect(numbers(state, ['x', 'y'])).toEqual([marks.state.x, marks.state.y]);
        const bars = [...group.querySelectorAll('rect')];
        expect(bars).toHaveLength(2);
        bars.forEach((bar, index) => {
            const placed = marks.bars[index];
            // Full pools: each bar is drawn its whole width.
            expect(numbers(bar, ['x', 'y', 'height'])).toEqual([placed.x, placed.y, placed.height]);
            expect(Number(bar.getAttribute('width'))).toBeCloseTo(placed.width, 2);
        });
        const corners = group.querySelector('.facing-wedge').getAttribute('points')
            .split(' ').map((pair) => pair.split(',').map(Number));
        expect(corners).toHaveLength(marks.wedge.points.length);
        corners.forEach(([cornerX, cornerY], index) => {
            expect(cornerX).toBeCloseTo(marks.wedge.points[index].x, 2);
            expect(cornerY).toBeCloseTo(marks.wedge.points[index].y, 2);
        });
    });
});

describe('words that cannot be measured', () => {
    const figure = (overrides) => Object.assign({
        combatant_id: 1, name: 'Mmmmmmmm Wolf', q: 0, r: 0,
        footprint: [[0, 0]], facing_vector: [1, 0], alive: true, conscious: true,
        is_beast: false, fatal_chain: [], pools: [],
    }, overrides);
    const pair = () => ({
        profile: 'tarmar', turn: 1, next_sequence: 1,
        arena: { orientation: POINTY, cells: [[0, 0], [1, 0]] },
        combatants: [figure({}), figure({ combatant_id: 2, q: 1, name: 'Ileth Hawkridge' })],
    });
    const room = () => battle.labelRooms([
        { id: '1', ...axialToPixel(0, 0, POINTY) },
        { id: '2', ...axialToPixel(1, 0, POINTY) },
    ]).get('1');
    const nameOf = (svg, id) => svg.querySelector(
        `.arena-combatant[data-combatant="${id}"] .arena-name`,
    );
    let observers;
    let measuring;

    beforeEach(() => {
        observers = [];
        // A browser that lays nothing out yet: every text measures 0. Once
        // it does, a squeezed text measures at its squeeze, as Chromium's
        // getComputedTextLength gives the adjusted length.
        measuring = jest.fn(() => 0);
        window.SVGElement.prototype.getComputedTextLength = function () {
            const laidOut = measuring(this.textContent);
            const squeeze = this.getAttribute('textLength');
            return laidOut && squeeze !== null ? Number(squeeze) : laidOut;
        };
        window.IntersectionObserver = class {
            constructor(callback) {
                this.callback = callback;
                this.watched = [];
                this.disconnected = false;
                observers.push(this);
            }

            observe(node) { this.watched.push(node); }

            disconnect() { this.disconnected = true; }
        };
        document.body.innerHTML = '<svg id="arena"></svg>';
    });

    afterEach(() => {
        delete window.SVGElement.prototype.getComputedTextLength;
        delete window.IntersectionObserver;
    });

    test('are reckoned with every letter as wide as the widest, never narrower', () => {
        const svg = document.getElementById('arena');
        battle.renderArena(svg, pair());
        // Eight wide letters a hex's room would hold at an average letter's
        // width, but not at the widest: squeezed to the room, not left to run
        // over the neighbour.
        const first = 'Mmmmmmmm';
        expect(first.length * battle.LABEL_FONT_SIZE * battle.WIDEST_LETTER).toBeGreaterThan(room());
        expect(nameOf(svg, 1).textContent).toBe(first);
        expect(Number(nameOf(svg, 1).getAttribute('textLength'))).toBeCloseTo(room(), 1);
    });

    test('are fitted again once the arena is shown and they can be measured', () => {
        const svg = document.getElementById('arena');
        battle.renderArena(svg, pair());
        expect(observers).toHaveLength(1);
        const [refit] = observers;
        expect(refit.watched).toEqual([svg]);
        // Still hidden: nothing changes, and it keeps watching.
        refit.callback([]);
        expect(refit.disconnected).toBe(false);
        // Shown: the browser measures a narrow face, the whole name fits.
        measuring.mockImplementation((text) => text.length * 0.9);
        refit.callback([]);
        expect(nameOf(svg, 1).textContent).toBe('Mmmmmmmm Wolf');
        expect(nameOf(svg, 1).hasAttribute('textLength')).toBe(false);
        expect(nameOf(svg, 1).hasAttribute('lengthAdjust')).toBe(false);
        expect(refit.disconnected).toBe(true);
    });

    test('a squeeze from the hidden draw is not taken for a fit once shown', () => {
        const svg = document.getElementById('arena');
        battle.renderArena(svg, pair());
        const squeezed = Number(nameOf(svg, 1).getAttribute('textLength'));
        expect(squeezed).toBeCloseTo(room(), 1);
        // Shown: the browser measures a face as wide as the reckoned one,
        // so the first word still overruns the room and keeps its squeeze.
        measuring.mockImplementation(
            (text) => text.length * battle.LABEL_FONT_SIZE * battle.WIDEST_LETTER,
        );
        observers[0].callback([]);
        expect(nameOf(svg, 1).textContent).toBe('Mmmmmmmm');
        expect(Number(nameOf(svg, 1).getAttribute('textLength'))).toBeCloseTo(room(), 1);
        expect(nameOf(svg, 1).getAttribute('lengthAdjust')).toBe('spacingAndGlyphs');
    });

    test('a redraw drops the wait for the labels it replaces', () => {
        const svg = document.getElementById('arena');
        battle.renderArena(svg, pair());
        battle.renderArena(svg, pair());
        expect(observers).toHaveLength(2);
        expect(observers[0].disconnected).toBe(true);
        expect(observers[1].disconnected).toBe(false);
    });

    test('words a browser measures are fitted once, with nothing left to watch', () => {
        measuring.mockImplementation((text) => text.length * 0.9);
        const svg = document.getElementById('arena');
        battle.renderArena(svg, pair());
        expect(observers).toHaveLength(0);
        expect(nameOf(svg, 1).textContent).toBe('Mmmmmmmm Wolf');
    });
});
