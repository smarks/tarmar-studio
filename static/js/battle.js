/**
 * Battle detail page: SVG hex arena + per-turn event log + Advance turn.
 *
 * State-driven per house rules: the arena and roster render entirely from the
 * server's view model (embedded via json_script on load, returned by the
 * advance endpoint thereafter), so a full reload reproduces exactly what
 * incremental updates showed. The view model is profile-neutral (#251) — the
 * server converts a classic Melee battle's rectangular offset field and its
 * ST pool into the same shape a Tarmar battle answers in, so this file draws
 * both without knowing which rules produced them. The event log is
 * server-rendered for existing turns, and new turns arrive from the endpoints
 * already rendered by the same battle/_turn_group.html partial (#504), which
 * insertTurns() inserts. Nothing is transient: every roll and decision stays
 * on the page until the user navigates away.
 *
 * postJson/postForSuccess/bindCommitKeys/uiNotify and the inline field-error
 * pair come from api.js, which base.html loads in <head>. Node/Jest has no shared script
 * scope, so require it there; either way the names end up on the global
 * object.
 */
if (typeof module !== 'undefined' && module.exports) {
    require('./api.js');
    require('./help-disclosure.js');
    require('./hex-geometry.js');
}

(function (root) {
    // The arena's geometry is hex-geometry.js's (#339): the page and the
    // end-to-end check of the drawn arena read the one statement of it.
    const {
        HEX_SIZE, SQRT3, FLAT, axialToPixel, hexCorners, hexHalfSize,
    } = root.hexGeometry;

    /**
     * A candidate's score at the width its rationale was written to.
     *
     * The engine sends score_text so the number beside an option matches the
     * "... = 0.500" its rationale ends in (#301); a bare float renders at
     * whatever width repr chose. Battles logged before that field existed
     * fall back to the raw score.
     */
    function scoreText(candidate) {
        return candidate.score_text === undefined
            ? candidate.score
            : candidate.score_text;
    }

    /**
     * The viewBox that frames these cells with a hex of margin.
     *
     * Derived from the cells the server sent rather than from an arena
     * radius, because the two profiles' fields are different shapes: a disc
     * centred on the origin, and a rectangle running away from it.
     */
    function arenaViewBox(cells, orientation) {
        if (!cells.length) { return '0 0 100 100'; }
        const half = hexHalfSize(orientation);
        let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
        cells.forEach(([q, r]) => {
            const { x, y } = axialToPixel(q, r, orientation);
            minX = Math.min(minX, x - half.x);
            maxX = Math.max(maxX, x + half.x);
            minY = Math.min(minY, y - half.y);
            maxY = Math.max(maxY, y + half.y);
        });
        const margin = HEX_SIZE;
        return [
            (minX - margin).toFixed(2),
            (minY - margin).toFixed(2),
            (maxX - minX + 2 * margin).toFixed(2),
            (maxY - minY + 2 * margin).toFixed(2),
        ].join(' ');
    }

    function svgElement(tag, attributes) {
        const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
        Object.entries(attributes).forEach(([name, value]) => {
            node.setAttribute(name, value);
        });
        return node;
    }

    /** Fraction of a pool remaining, clamped to [0, 1] for the bar width. */
    function poolFraction(current, maximum) {
        if (!maximum || maximum <= 0) { return 0; }
        return Math.max(0, Math.min(1, current / maximum));
    }

    // Pool bar colours by the server's pool key. Unknown pools still draw,
    // in the neutral tone, rather than vanishing.
    // The death, fatigue and gold tones are base.css tokens (#338 item 12),
    // read from the page so the stylesheet stays their one definition.
    function cssToken(name) {
        return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    }
    const POOL_COLOURS = {
        fatigue: cssToken('--colour-pool-fatigue'),
        body: cssToken('--colour-pool-death'),
        st: cssToken('--colour-pool-death'),
    };
    const DEFAULT_POOL_COLOUR = '#5a6270';

    // Team tints (#275): mid-lightness, well-separated hues that read on
    // both the light and dark themes, assigned by order of first appearance
    // in the view's roster and repeating past six teams. Deliberately away
    // from the character blue (#4a6da7) and beast brown (#8a5a2b) so a
    // free-for-all marker never masquerades as a team.
    const TEAM_TINTS = [
        '#c96f2a', // orange
        '#7d5bbe', // violet
        '#1f8a70', // teal
        '#c25588', // magenta
        '#6b8e23', // olive
        '#3f7cac', // steel blue
    ];

    // The viewer's own figures in a fight with no teams (#399): away from the
    // character blue, the beast brown and every team tint above.
    const OWN_COLOUR = '#b3202a';
    const CHARACTER_COLOUR = '#4a6da7';
    const BEAST_COLOUR = '#8a5a2b';
    const FALLEN_COLOUR = '#777';

    /**
     * Whether the viewer plays this figure: the seat they hold, which the AI
     * may be playing for them (#252), or a figure they are asked about by
     * hand. Whoever runs the battle *would* decide for an automatic figure if
     * it went manual, which is not the same as playing it.
     *
     * @param {object|undefined} seat - the figure's seat summary
     * @returns {boolean}
     */
    function viewerPlays(seat) {
        return Boolean(seat) && Boolean(
            seat.is_you || (seat.you_decide && seat.control_mode === 'manual')
        );
    }

    /**
     * The figures the board marks as the viewer's (#399).
     *
     * @param {Array<object>} seats - the seat summaries
     * @param {object|null} pending - the pause, if the battle waits on a move
     * @returns {{ids: Set<string>, moving: string|null}} their ids, and the
     *     one whose move it is, if the viewer makes it
     */
    function viewersFigures(seats, pending) {
        return {
            ids: new Set((seats || []).filter(viewerPlays)
                .map((seat) => String(seat.combatant_id))),
            moving: pending && pending.is_you ? String(pending.combatant_id) : null,
        };
    }

    /** Whether a figure is dead or unconscious. */
    const isFallen = (combatant) => !combatant.alive || !combatant.conscious;

    /**
     * A figure's colour: grey once it has fallen, and until then its team's,
     * or else whose or what it is.
     */
    function figureColour(teamOrder, combatant, isYours) {
        if (isFallen(combatant)) { return FALLEN_COLOUR; }
        return teamTint(teamOrder, combatant.team)
            || (isYours && OWN_COLOUR)
            || (combatant.is_beast ? BEAST_COLOUR : CHARACTER_COLOUR);
    }

    /** Teams in this view, in order of first appearance in the roster. */
    function teamOrderOf(view) {
        const order = [];
        (view.combatants || []).forEach((combatant) => {
            if (combatant.team && !order.includes(combatant.team)) {
                order.push(combatant.team);
            }
        });
        return order;
    }

    /** The tint for one team, or null for the free-for-all (no team). */
    function teamTint(teamOrder, team) {
        const index = teamOrder.indexOf(team);
        if (index === -1) { return null; }
        return TEAM_TINTS[index % TEAM_TINTS.length];
    }

    /*
     * Where a figure's marks sit around its centre (#400, #362), in SVG
     * units: the token, its name above, its state word across it, its pool
     * bars below, and its facing wedge. Every mark but the words lies in one
     * band, BLOCK_TOP to BLOCK_BOTTOM, narrower than the height between two
     * rows of hexes; so figures whose bands do not share a row never touch,
     * whatever their direction, and the words of figures that do are held to
     * the room between them (labelRooms). renderArena draws from
     * figureMarks, and the tests check figureMarks, so the rule is stated
     * once.
     */
    const TOKEN_RADIUS = HEX_SIZE * 0.42;
    /**
     * The words' size, and the share of it a browser's box for them takes
     * above and below the baseline: the system faces measure up to 0.98 and
     * 0.23 of it, and Verdana 1.02 (#400).
     */
    const LABEL_FONT_SIZE = 3.2;
    const FONT_ASCENT = 1.05;
    const FONT_DESCENT = 0.25;
    const NAME_BASELINE = -(TOKEN_RADIUS + 0.6);
    const STATE_BASELINE = HEX_SIZE * 0.1;
    const BAR_WIDTH = HEX_SIZE * 1.4;
    const BAR_TOP = TOKEN_RADIUS + 0.3;
    const BAR_HEIGHT = 0.8;
    const BAR_STEP = 0.95;
    /** The most bars a figure carries: a Tarmar figure's fatigue and body. */
    const MOST_BARS = 2;
    /**
     * The wedge's tip and shoulders, from the centre, and its half-angle.
     * A tip pointing up or down is drawn short enough to stay in the band.
     */
    const WEDGE_TIP = HEX_SIZE * 0.88;
    const WEDGE_SHOULDER = HEX_SIZE * 0.55;
    const WEDGE_SPREAD = 0.5;
    const BLOCK_TOP = NAME_BASELINE - LABEL_FONT_SIZE * FONT_ASCENT;
    const BLOCK_BOTTOM = BAR_TOP + (MOST_BARS - 1) * BAR_STEP + BAR_HEIGHT;
    /** The space kept between one figure's words and the next figure. */
    const LABEL_GAP = 1;
    /**
     * The widest letter, as a share of the words' size: a W in Verdana is
     * about 1.0 of it. Where nothing is laid out to measure the words, each
     * letter is reckoned this wide, so a guessed width is never too narrow
     * (#400).
     */
    const WIDEST_LETTER = 1.0;

    /**
     * How wide each figure's words may be (#400): the horizontal distance
     * to the nearest other figure whose band shares rows with its own, less
     * LABEL_GAP, or Infinity when no figure does. Each of two such
     * figures' words, centred, then keeps to its half of the space between
     * them, clear of the other's words, token and bars.
     * @param {Array<{id: string, x: number, y: number}>} centres
     * @returns {Map<string, number>} room by id
     */
    function labelRooms(centres) {
        const rooms = new Map();
        centres.forEach((figure) => {
            let room = Infinity;
            centres.forEach((other) => {
                // Two figures share a hex: one standing where another fell,
                // or two living in a classic hand-to-hand, where the
                // attacker takes the defender's hex (the engine's
                // _link_hth). No room between them parts the two; their
                // overlap is #454's.
                if (other.x === figure.x && other.y === figure.y) { return; }
                if (Math.abs(other.y - figure.y) >= BLOCK_BOTTOM - BLOCK_TOP) { return; }
                room = Math.min(room, Math.abs(other.x - figure.x) - LABEL_GAP);
            });
            rooms.set(figure.id, room);
        });
        return rooms;
    }

    /**
     * The words to draw in ``room``, and the width to squeeze them to: the
     * whole text when it fits; else its first word, when the text has more
     * than one and the first has a letter in it ("Brana" for "Brana
     * Duskmere", never "3" for "3 Archer"); else the shorter of those
     * squeezed to the room. The whole text stays the figure's title.
     * @param {string} text
     * @param {number} room
     * @param {(text: string) => number} measure - drawn width of a text
     * @returns {{text: string, squeezeTo: number|null}}
     */
    function fittedLabel(text, room, measure) {
        if (measure(text) <= room) { return { text, squeezeTo: null }; }
        const words = text.trim().split(/\s+/);
        const first = words.length > 1 && /\p{L}/u.test(words[0]) ? words[0] : null;
        if (first && measure(first) <= room) { return { text: first, squeezeTo: null }; }
        return { text: first || text, squeezeTo: room };
    }

    /**
     * Each of a figure's marks around (x, y) as figureMarks places them,
     * with the words ``nameWidth`` and ``stateWidth`` wide (0: none) and
     * the wedge facing ``angle``. Every mark carries its bounding box.
     * @returns {{token: object, name: object|null, state: object|null,
     *     bars: object[], wedge: object}}
     */
    function figureMarks(x, y, { nameWidth = 0, stateWidth = 0, bars = 0, angle = 0 } = {}) {
        const words = (width, baseline) => (width ? {
            x, y: y + baseline, width,
            box: {
                left: x - width / 2, right: x + width / 2,
                top: y + baseline - LABEL_FONT_SIZE * FONT_ASCENT,
                bottom: y + baseline + LABEL_FONT_SIZE * FONT_DESCENT,
            },
        } : null);
        const point = (reach, turn) => ({
            x: x + Math.cos(angle + turn) * reach,
            y: y + Math.sin(angle + turn) * reach,
        });
        const upright = Math.sin(angle);
        const bandEdge = upright > 0 ? BLOCK_BOTTOM : -BLOCK_TOP;
        const tip = upright === 0
            ? WEDGE_TIP
            : Math.min(WEDGE_TIP, bandEdge / Math.abs(upright));
        const wedgePoints = [
            point(tip, 0),
            point(WEDGE_SHOULDER, WEDGE_SPREAD),
            point(WEDGE_SHOULDER, -WEDGE_SPREAD),
        ];
        return {
            token: {
                cx: x, cy: y, r: TOKEN_RADIUS,
                box: {
                    left: x - TOKEN_RADIUS, right: x + TOKEN_RADIUS,
                    top: y - TOKEN_RADIUS, bottom: y + TOKEN_RADIUS,
                },
            },
            name: words(nameWidth, NAME_BASELINE),
            state: words(stateWidth, STATE_BASELINE),
            bars: Array.from({ length: bars }, (_unused, index) => {
                const top = y + BAR_TOP + index * BAR_STEP;
                return {
                    x: x - BAR_WIDTH / 2, y: top, width: BAR_WIDTH, height: BAR_HEIGHT,
                    box: {
                        left: x - BAR_WIDTH / 2, right: x + BAR_WIDTH / 2,
                        top, bottom: top + BAR_HEIGHT,
                    },
                };
            }),
            wedge: {
                points: wedgePoints,
                box: {
                    left: Math.min(...wedgePoints.map((corner) => corner.x)),
                    right: Math.max(...wedgePoints.map((corner) => corner.x)),
                    top: Math.min(...wedgePoints.map((corner) => corner.y)),
                    bottom: Math.max(...wedgePoints.map((corner) => corner.y)),
                },
            },
        };
    }

    /**
     * The drawn width of an SVG text, in the arena's units. A browser
     * measures it; where nothing is laid out (an arena in a hidden tab, such
     * as the Game Master's Battle tab redrawn by a poll, measures 0, and
     * Node's DOM has no layout at all) every letter is reckoned as wide as
     * the widest, and ``guessed.any`` is set for the words to be fitted
     * again once they can be measured.
     * @param {SVGTextElement} node - the text, in the arena, to measure in
     * @param {{any: boolean}} guessed - set when a width was reckoned
     * @returns {(text: string) => number}
     */
    function textMeasure(node, guessed) {
        return (text) => {
            node.textContent = text;
            const measured = typeof node.getComputedTextLength === 'function'
                ? node.getComputedTextLength()
                : 0;
            if (measured || !text) { return measured; }
            guessed.any = true;
            return text.length * LABEL_FONT_SIZE * WIDEST_LETTER;
        };
    }

    /**
     * Draw ``text`` in the text ``node``, fitted to ``room`` (#400). Any
     * squeeze an earlier fitting left is dropped before the words are
     * measured: a browser measures a squeezed text at its squeezed width,
     * so a refit would otherwise take the old squeeze for a fit.
     * @returns {boolean} whether every width it took was measured
     */
    function fitLabel(node, text, room) {
        node.removeAttribute('textLength');
        node.removeAttribute('lengthAdjust');
        const guessed = { any: false };
        const fitted = fittedLabel(text, room, textMeasure(node, guessed));
        node.textContent = fitted.text;
        if (fitted.squeezeTo !== null) {
            node.setAttribute('textLength', fitted.squeezeTo.toFixed(2));
            node.setAttribute('lengthAdjust', 'spacingAndGlyphs');
        }
        return !guessed.any;
    }

    /** Fit every label; whether every width was measured. */
    function fitLabels(labels) {
        return labels
            .map(([node, text, room]) => fitLabel(node, text, room))
            .every(Boolean);
    }

    /** Stop waiting to refit an arena's labels, as a redraw replaces them. */
    function forgetRefit(svg) {
        if (svg.labelRefit) {
            svg.labelRefit.disconnect();
            svg.labelRefit = null;
        }
    }

    /**
     * Fit the arena's labels, and where any width had to be reckoned (the
     * arena is hidden), mark the arena to fit them again when it is shown:
     * an IntersectionObserver hears it come into view, and the labels are
     * fitted to what the browser then measures (#400).
     * @param {SVGSVGElement} svg - the arena
     * @param {Array<[SVGTextElement, string, number]>} labels
     */
    function fitLabelsWhenShown(svg, labels) {
        forgetRefit(svg);
        if (fitLabels(labels) || typeof root.IntersectionObserver !== 'function') { return; }
        const refit = new root.IntersectionObserver(() => {
            if (fitLabels(labels)) { forgetRefit(svg); }
        });
        svg.labelRefit = refit;
        refit.observe(svg);
    }

    /**
     * Render the hex arena from the server's view model: the cells it sent,
     * then one marker per living combatant — a facing wedge, a body circle,
     * the name, and a bar per pool.
     *
     * Every piece of geometry here arrives computed: which hexes make the
     * field, which hexes a figure covers, and which way it faces. The page
     * turns those into pixels and paints; it works out nothing about the
     * rules, which is what lets one renderer draw both profiles.
     *
     * ``picker`` (optional) is the hex picker for a selected option that
     * places the figure (#819, #866): ``{hexes, chosen, onPick, label}``,
     * every hex the server listed for the option, drawn on top so each is a
     * button named by ``label(hex)``, the chosen one marked.
     *
     * A figure that is down says so in words on its token (#366), since its
     * gauges may still be long. The dead leave the board while the fight goes
     * on, whose living may stand where they fell; ``showDead`` draws them, under
     * the living, once it is over and the board is its result.
     *
     * ``aim`` (optional) is the aiming of an open spell (#365, #368), as
     * :func:`renderAim` reads it. With both, one of the two is ``marksOnly``:
     * what is chosen of it shows, and nothing of it can be pressed or focused.
     */
    function renderArena(svg, view, picker, showDead = false, aim = null, yours = null) {
        forgetRefit(svg);
        svg.textContent = '';
        // A picture has no parts to a screen reader, so a board with
        // buttons on it is a group.
        svg.setAttribute('role', picker || aim ? 'group' : 'img');
        const arena = view.arena || {};
        const orientation = arena.orientation;
        const cells = arena.cells || [];
        svg.setAttribute('viewBox', arenaViewBox(cells, orientation));

        cells.forEach(([q, r]) => {
            const { x, y } = axialToPixel(q, r, orientation);
            svg.appendChild(svgElement('polygon', {
                points: hexCorners(x, y, HEX_SIZE - 0.4, orientation),
                fill: 'none',
                stroke: 'currentColor',
                'stroke-opacity': '0.15',
                'stroke-width': '0.5',
            }));
        });

        const teamOrder = teamOrderOf(view);
        const combatants = view.combatants || [];
        const dead = combatants.filter((combatant) => !combatant.alive);
        const living = combatants.filter((combatant) => combatant.alive);
        const drawn = (showDead ? dead : []).concat(living);
        const rooms = labelRooms(drawn.map((combatant) => ({
            id: String(combatant.combatant_id),
            ...axialToPixel(combatant.q, combatant.r, orientation),
        })));
        const labels = [];
        drawn.forEach((combatant) => {
            const isDown = isFallen(combatant);
            const { x, y } = axialToPixel(combatant.q, combatant.r, orientation);
            const figureId = String(combatant.combatant_id);
            const isYours = Boolean(yours && yours.ids.has(figureId));
            const bodyColour = figureColour(teamOrder, combatant, isYours);
            const group = svgElement('g', {
                class: `arena-combatant${isDown ? ' is-down' : ''}`
                    + (combatant.is_beast ? ' is-beast' : '')
                    + (isYours ? ' is-yours' : '')
                    // Only a figure this viewer may read is offered as a
                    // target for the click that opens its panel (#302).
                    + (combatant.detail ? ' is-selectable' : ''),
                'data-combatant': combatant.combatant_id,
                'data-team': combatant.team || '',
            });
            // Multi-hex figures paint their whole footprint under the marker.
            const footprint = combatant.footprint || [];
            if (footprint.length > 1) {
                footprint.forEach(([hq, hr]) => {
                    const centre = axialToPixel(hq, hr, orientation);
                    group.appendChild(svgElement('polygon', {
                        class: 'footprint-hex',
                        points: hexCorners(
                            centre.x, centre.y, HEX_SIZE - 0.6, orientation
                        ),
                        fill: bodyColour,
                        'fill-opacity': '0.3',
                        stroke: bodyColour,
                        'stroke-width': '0.5',
                    }));
                });
            }
            // Facing wedge: a small triangle pointing at the faced hex. The
            // server sends the step to that hex, so the angle is the pixel
            // direction of the step — no direction table on this side.
            const [stepQ, stepR] = combatant.facing_vector || [1, 0];
            const faced = axialToPixel(
                combatant.q + stepQ, combatant.r + stepR, orientation
            );
            const marks = figureMarks(x, y, {
                bars: (combatant.pools || []).length,
                angle: Math.atan2(faced.y - y, faced.x - x),
            });
            group.appendChild(svgElement('polygon', {
                class: 'facing-wedge',
                points: marks.wedge.points
                    .map((corner) => `${corner.x.toFixed(2)},${corner.y.toFixed(2)}`)
                    .join(' '),
                fill: cssToken('--colour-accent-gold'),
            }));
            group.appendChild(svgElement('circle', {
                cx: marks.token.cx, cy: marks.token.cy, r: marks.token.r,
                fill: bodyColour,
                stroke: '#222', 'stroke-width': '0.5',
            }));
            // Yours wear a white ring, whatever the colour says (#399), and
            // the one whose move it is has its centre filled.
            if (isYours) {
                group.appendChild(svgElement('circle', {
                    class: 'own-ring',
                    cx: x, cy: y, r: HEX_SIZE * 0.34,
                    fill: 'none', stroke: '#fff', 'stroke-width': '0.9',
                }));
            }
            if (yours && yours.moving === figureId) {
                group.appendChild(svgElement('circle', {
                    class: 'own-turn',
                    cx: x, cy: y, r: HEX_SIZE * 0.17, fill: '#fff',
                }));
            }
            // The whole name, whatever the board has room to print (#400).
            const name = shortName(combatant.name);
            group.appendChild(Object.assign(svgElement('title', {}), { textContent: name }));
            const nameNode = svgElement('text', {
                class: 'arena-name',
                x, y: y + NAME_BASELINE,
                'text-anchor': 'middle',
                'font-size': String(LABEL_FONT_SIZE),
                fill: 'currentColor',
            });
            group.appendChild(nameNode);
            labels.push([nameNode, name, rooms.get(figureId)]);
            // One bar per pool, stacked under the token — two for a Tarmar
            // combatant (fatigue, body), one for a classic figure (ST).
            (combatant.pools || []).forEach((pool, index) => {
                const bar = marks.bars[index];
                group.appendChild(svgElement('rect', {
                    class: `pool-${pool.key}`,
                    x: bar.x,
                    y: bar.y,
                    width: (bar.width * poolFraction(pool.current, pool.maximum)).toFixed(2),
                    height: bar.height,
                    fill: POOL_COLOURS[pool.key] || DEFAULT_POOL_COLOUR,
                }));
            });
            if (isDown) {
                // The roster card's own word: the server's, for both rules.
                const stateNode = svgElement('text', {
                    class: 'arena-state',
                    x, y: y + STATE_BASELINE,
                    'text-anchor': 'middle',
                    'font-size': String(LABEL_FONT_SIZE),
                });
                group.appendChild(stateNode);
                labels.push([stateNode, combatant.status, rooms.get(figureId)]);
            }
            svg.appendChild(group);
        });
        // Fitted once they are in the arena, where a browser can measure
        // them, and again when a hidden arena is shown.
        fitLabelsWhenShown(svg, labels);
        renderGroundWeapons(svg, view, orientation);
        // What takes the press is drawn last, over the other's marks.
        const drawPicker = () => {
            if (picker) { renderDestinationPicker(svg, picker, orientation); }
        };
        const drawAim = () => { if (aim) { renderAim(svg, view, aim, orientation); } };
        (aim && aim.marksOnly ? [drawAim, drawPicker] : [drawPicker, drawAim])
            .forEach((draw) => draw());
    }

    /** Do two hexes, as ``[q, r]`` pairs, name the same cell? */
    function sameHex(one, other) {
        return Boolean(one && other) && one[0] === other[0] && one[1] === other[1];
    }

    /**
     * Where one of the selected option's hexes lies from the figure, as the
     * engine names a far hex ("3 hexes north-east"; tarmar-engine #97): the
     * server sends each listed hex's bearing beside it, in the same order.
     * A hex the server did not list, or listed without a bearing, is a
     * fault in the payload, and says so rather than naming a wrong hex.
     */
    function hexBearing(selected, hex) {
        const index = (selected.destinations || []).findIndex((cell) => sameHex(cell, hex));
        const bearing = index < 0 ? undefined : (selected.destination_bearings || [])[index];
        if (bearing === undefined) {
            throw new Error(`no bearing for hex ${hex} among the option's destinations (#97)`);
        }
        return bearing;
    }

    /**
     * The picker ``renderArena`` draws for the selected option, or null when
     * the option places no hex: every hex the server listed for it, the one
     * chosen, and each named to a screen reader by the panel's own words
     * (``move_hex``) with its bearing from the figure (tarmar-engine #97).
     */
    function destinationPicker(selected, chosen, words, onPick) {
        const hexes = (selected && selected.destinations) || [];
        if (!hexes.length) { return null; }
        return {
            hexes,
            chosen,
            onPick,
            boardLabel: filledWords(words.move_board),
            label: (hex) => filledWords(words.move_hex, {
                bearing: hexBearing(selected, hex),
            }),
        };
    }

    /**
     * The hex picker (#819, #866): one button per hex the server listed for
     * the selected option, from the engine's own rule, so nothing it offers
     * is a hex the engine would refuse on this board. The chosen hex is
     * marked; the picker holds no state of its own, so a repaint draws
     * exactly the selection. The AI's own hex is not marked: it names one
     * only for the MOVE and DODGE of a figure with no weapon in hand, which
     * make for a weapon on the ground (tarmar-engine #115); the option's line
     * says so, and the server keeps that hex when no hex is picked here.
     *
     * ``picker.marksOnly`` draws the hexes and no buttons, and
     * ``picker.onLeave``, where there is one, is what Escape does.
     */
    function renderDestinationPicker(svg, picker, orientation) {
        const layer = svgElement('g', {
            class: 'arena-destinations' + (picker.marksOnly ? ` ${MARKS_ONLY_CLASS}` : ''),
            ...(picker.marksOnly ? { 'aria-hidden': 'true' }
                : { role: 'group', 'aria-label': picker.boardLabel }),
        });
        (picker.hexes || []).forEach((hex) => {
            const { x, y } = axialToPixel(hex[0], hex[1], orientation);
            const chosen = sameHex(hex, picker.chosen);
            const cell = svgElement('polygon', {
                class: 'arena-destination' + (chosen ? ' is-chosen' : ''),
                points: hexCorners(x, y, HEX_SIZE - 1.2, orientation),
                'data-hex': hexKey(hex),
                ...(picker.marksOnly ? {} : {
                    role: 'button',
                    tabindex: '0',
                    'aria-pressed': chosen ? 'true' : 'false',
                    'aria-label': picker.label(hex),
                }),
            });
            if (!picker.marksOnly) {
                const pick = () => { if (picker.onPick) { picker.onPick(hex); } };
                cell.addEventListener('click', pick);
                cell.addEventListener('keydown', (event) => {
                    if (isPress(event)) {
                        event.preventDefault();
                        // Held down on the button that led here, it picks nothing.
                        if (!event.repeat) { pick(); }
                    } else if (event.key === 'Escape' && picker.onLeave) {
                        event.preventDefault();
                        picker.onLeave();
                    }
                });
            }
            layer.appendChild(cell);
            if (chosen) {
                layer.appendChild(svgElement('circle', {
                    class: 'arena-destination-mark',
                    cx: x, cy: y, r: HEX_SIZE * 0.25,
                    'pointer-events': 'none',
                }));
            }
        });
        svg.appendChild(layer);
    }

    /** The class of a layer of the board that shows and takes no press. */
    const MARKS_ONLY_CLASS = 'is-marks-only';

    /** The id of the hatching of the hexes that take a share of a burst. */
    const AIM_HATCH_ID = 'arena-aim-hatch';

    /** How far apart the hatching's lines are, in SVG units. */
    const AIM_HATCH_GAP = 2.4;

    /** The mark of a hex, as ``data-hex`` and the payload's maps write it. */
    const hexKey = ([q, r]) => `${q},${r}`;

    /** Whether the keyboard presses what it is on. */
    const isPress = (event) => event.key === 'Enter' || event.key === ' ';

    /**
     * The hex an arrow key moves the aim to: along a row by left and right,
     * and to the row above or below by up and down, where two hexes touch
     * this one and the rows take them in turn, so that two presses go
     * straight up the board. The board aimed on is pointy-top
     * (hex-geometry.js): no classic spell is aimed at a hex.
     *
     * @param {Map<string, object>} cells - the hexes to aim at, by hexKey
     * @param {number[]} from - the hex the aim is on
     * @param {string} key - the key pressed
     * @returns {number[]|null} the hex, or null at the board's edge and for
     *     a key that is no arrow
     */
    function hexByArrow(cells, from, key) {
        const [q, r] = from;
        const odd = Math.abs(r) % 2;
        const onward = {
            ArrowLeft: [[q - 1, r]],
            ArrowRight: [[q + 1, r]],
            ArrowUp: [[q + 1 - odd, r - 1], [q + odd, r - 1]],
            ArrowDown: [[q - odd, r + 1], [q - 1 + odd, r + 1]],
        }[key] || [];
        return onward.find((cell) => cells.has(hexKey(cell))) || null;
    }

    /**
     * The board while a spell is aimed (#365, #368): every hex that may be
     * aimed at is a button, named by who is there and where it lies, and
     * what a spell landing there would strike is drawn over the board: the
     * hex it lands in solid, the hexes that take a share of it hatched, and
     * everyone inside ringed, the caster and friends included.
     *
     * Pointing at a hex shows what it would strike, and pressing it aims.
     * The hexes are one stop of the Tab key, not one each: the arrow keys
     * move between them, Enter aims, and Escape goes back to the targets.
     *
     * @param {SVGElement} svg
     * @param {object} view - the server's view model
     * @param {{entries: object[], isAimed: function, cursor: number[],
     *     landing: object|null, landingAt: function, label: function,
     *     boardLabel: string, onAim: function, onLeave: function, marksOnly:
     *     boolean, shifted: {id: number, hex: number[]}|null}} aim - the
     *     hexes to aim at; whether the spell is aimed at an entry, or at the
     *     enemy there; the hex the aim moves on from; what the spell would
     *     strike as aimed (:func:`landingAt`), and for any entry; each hex's
     *     words; what aiming and leaving do; whether to draw what is aimed
     *     at and no buttons; and the caster and the hex they would Shift to
     *     first, for the ring around them
     * @param {string} orientation
     */
    function renderAim(svg, view, aim, orientation) {
        const layer = svgElement('g', {
            class: 'arena-aim' + (aim.marksOnly ? ` ${MARKS_ONLY_CLASS}` : ''),
            ...(aim.marksOnly ? { 'aria-hidden': 'true' }
                : { role: 'group', 'aria-label': aim.boardLabel }),
        });
        const pattern = svgElement('pattern', {
            id: AIM_HATCH_ID,
            width: AIM_HATCH_GAP,
            height: AIM_HATCH_GAP,
            patternUnits: 'userSpaceOnUse',
            patternTransform: 'rotate(45)',
        });
        pattern.appendChild(svgElement('line', {
            class: 'arena-aim-hatch-line', x1: 0, y1: 0, x2: 0, y2: AIM_HATCH_GAP,
        }));
        layer.appendChild(pattern);
        const struck = svgElement('g', { class: 'arena-struck' });
        layer.appendChild(struck);
        const show = (landing) => paintLanding(
            struck, view, landing, orientation, aim.shifted
        );
        show(aim.landing);
        const outline = ({ hex }, aimedAt) => {
            const { x, y } = axialToPixel(hex[0], hex[1], orientation);
            return svgElement('polygon', {
                class: 'arena-aim-hex' + (aimedAt ? ' is-aimed' : ''),
                points: hexCorners(x, y, HEX_SIZE - 0.8, orientation),
                'data-hex': hexKey(hex),
            });
        };
        if (aim.marksOnly) {
            aim.entries.filter(aim.isAimed)
                .forEach((entry) => layer.appendChild(outline(entry, true)));
            svg.appendChild(layer);
            return;
        }

        const cells = new Map();
        const buttons = new Map();
        /** Make ``hex`` the one the Tab key stops at. */
        const stopAt = (hex) => buttons.forEach((button, key) => {
            button.setAttribute('tabindex', key === hexKey(hex) ? '0' : '-1');
        });
        aim.entries.forEach((entry) => {
            const aimedAt = aim.isAimed(entry);
            const button = outline(entry, aimedAt);
            button.setAttribute('role', 'button');
            button.setAttribute('aria-pressed', aimedAt ? 'true' : 'false');
            button.setAttribute('aria-label', aim.label(entry));
            button.addEventListener('click', () => aim.onAim(entry));
            // A finger has no pointing to show; its tap is the aim.
            button.addEventListener('pointerenter', (event) => {
                if (event.pointerType !== 'touch') { show(aim.landingAt(entry)); }
            });
            button.addEventListener('focus', () => {
                stopAt(entry.hex);
                show(aim.landingAt(entry));
            });
            button.addEventListener('keydown', (event) => {
                // Alt and an arrow is the browser's Back, and so on.
                if (event.altKey || event.ctrlKey || event.metaKey) { return; }
                const next = hexByArrow(cells, entry.hex, event.key);
                if (next) {
                    buttons.get(hexKey(next)).focus();
                } else if (isPress(event)) {
                    // Held down on the button that led here, it aims at nothing.
                    if (!event.repeat) { aim.onAim(entry); }
                } else if (event.key === 'Escape') {
                    aim.onLeave();
                } else if (!event.key.startsWith('Arrow')) {
                    return;
                }
                event.preventDefault();
            });
            cells.set(hexKey(entry.hex), entry.hex);
            buttons.set(hexKey(entry.hex), button);
            layer.appendChild(button);
        });
        stopAt(aim.cursor);
        layer.addEventListener('pointerleave', () => show(aim.landing));
        layer.addEventListener('focusout', (event) => {
            if (!layer.contains(event.relatedTarget)) { show(aim.landing); }
        });
        svg.appendChild(layer);
    }

    /**
     * Draw what a spell would strike, in place of what ``group`` showed.
     * @param {SVGElement} group
     * @param {object} view - the server's view model
     * @param {{hex: number[], edge: number[][], full: number[], share:
     *     number[]}|null} landing - as :func:`landingAt` reads it, or null to
     *     show nothing
     * @param {string} orientation
     * @param {{id: number, hex: number[]}|null} [shifted] - a figure who
     *     would be struck in another hex than they stand in, and the hex
     */
    function paintLanding(group, view, landing, orientation, shifted = null) {
        group.textContent = '';
        if (!landing) { return; }
        const cells = new Set(((view.arena || {}).cells || []).map(hexKey));
        const shade = (hex, className, more = {}) => {
            if (!cells.has(hexKey(hex))) { return; }
            const { x, y } = axialToPixel(hex[0], hex[1], orientation);
            group.appendChild(svgElement('polygon', {
                class: className,
                points: hexCorners(x, y, HEX_SIZE - 0.6, orientation),
                ...more,
            }));
        };
        // Named here, beside the pattern: from a stylesheet's own file a
        // browser may look for it in that file.
        landing.edge.forEach((hex) => shade(
            hex, 'arena-struck-edge', { fill: `url(#${AIM_HATCH_ID})` }
        ));
        shade(landing.hex, 'arena-struck-full');
        (view.combatants || []).filter((figure) => figure.alive).forEach((figure) => {
            const isFull = landing.full.includes(figure.combatant_id);
            if (!isFull && !landing.share.includes(figure.combatant_id)) { return; }
            const [q, r] = shifted && shifted.id === figure.combatant_id
                ? shifted.hex : [figure.q, figure.r];
            const { x, y } = axialToPixel(q, r, orientation);
            group.appendChild(svgElement('circle', {
                class: 'arena-struck-figure' + (isFull ? '' : ' is-share'),
                cx: x, cy: y, r: HEX_SIZE * 0.66,
                'data-struck': figure.combatant_id,
            }));
        });
    }

    /**
     * What a hex's lying weapons are called, for its tooltip and its label.
     *
     * @param {{weapons: string[]}} entry - one of the view's ground_weapons
     * @returns {string} e.g. "Lying here: Broadsword, Dagger"
     */
    function groundWeaponLabel(entry) {
        return `Lying here: ${(entry.weapons || []).join(', ')}`;
    }

    /**
     * Draw the weapons lying on the field (issue #878): a small blade in the
     * hex's left-hand corner, clear of a figure standing on it, named in the
     * hex's tooltip. PICK UP WEAPON (q) takes one from the figure's own hex
     * or the next, so where each lies is what a player needs to see. Drawn
     * over the figures, so a figure's marker never hides the tooltip.
     */
    function renderGroundWeapons(svg, view, orientation) {
        (view.ground_weapons || []).forEach((entry) => {
            const { x, y } = axialToPixel(entry.q, entry.r, orientation);
            const label = groundWeaponLabel(entry);
            const group = svgElement('g', {
                class: 'arena-ground-weapon',
                'data-q': entry.q,
                'data-r': entry.r,
                role: 'img',
                'aria-label': label,
            });
            group.appendChild(Object.assign(
                svgElement('title', {}), { textContent: label }
            ));
            const centreX = x - HEX_SIZE * 0.62;
            const centreY = y + HEX_SIZE * 0.1;
            const reach = HEX_SIZE * 0.2;
            // The blade, hilt low-left and point up-right, and its crossguard.
            group.appendChild(svgElement('line', {
                class: 'ground-weapon-blade',
                x1: (centreX - reach).toFixed(2), y1: (centreY + reach).toFixed(2),
                x2: (centreX + reach).toFixed(2), y2: (centreY - reach).toFixed(2),
                stroke: 'currentColor', 'stroke-width': '0.9',
                'stroke-linecap': 'round',
            }));
            group.appendChild(svgElement('line', {
                class: 'ground-weapon-guard',
                x1: (centreX - reach * 0.9).toFixed(2), y1: (centreY - reach * 0.1).toFixed(2),
                x2: (centreX - reach * 0.1).toFixed(2), y2: (centreY + reach * 0.9).toFixed(2),
                stroke: 'currentColor', 'stroke-width': '0.7',
                'stroke-linecap': 'round',
            }));
            if ((entry.weapons || []).length > 1) {
                group.appendChild(Object.assign(svgElement('text', {
                    class: 'ground-weapon-count',
                    x: (centreX + reach).toFixed(2),
                    y: (centreY + reach * 1.6).toFixed(2),
                    'font-size': '2.4',
                    fill: 'currentColor',
                }), { textContent: String(entry.weapons.length) }));
            }
            svg.appendChild(group);
        });
    }

    /** "Arena Duel 3 Archer" -> "3 Archer" (drop the battle-name prefix). */
    function shortName(name) {
        const match = /(\d+ .*)$/.exec(name);
        return match ? match[1] : name;
    }

    /**
     * The rules' letter for a menu entry, for the badge a player reads: the
     * server's ``rules_letter`` (``battle.turn_menu.rules_letter``), which
     * names a variant of a lettered option by its row ("sprint" is MOVE, a;
     * "charge_hth" is CHARGE ATTACK, b) and a yielded copy by its option's
     * letter. The key itself is still what the choice submits. The server
     * adds it to every entry as it serves the menu
     * (``battle.turn_menu.stored_menu``), so an entry without one is a
     * fault in the payload, and says so rather than show a wrong letter.
     */
    function optionLetter(candidate) {
        const letter = candidate.rules_letter;
        if (letter === undefined) {
            throw new Error(`no rules letter for menu key ${candidate.letter}`);
        }
        return letter;
    }

    /** Terminal statuses: the battle can advance no further (#289). */
    const TERMINAL_STATUSES = ['finished', 'stalemate'];

    /**
     * Status chip text for a server status code. ``labels`` is the model's
     * STATUS_CHOICES, which the page embeds as #battle-status-labels
     * (#338 item 20) rather than this file restating them; a code missing
     * from it still reads, capitalised.
     */
    function statusLabel(status, labels) {
        return (labels && labels[status])
            || status.charAt(0).toUpperCase() + status.slice(1);
    }

    /** Map a battle_state/advance response's seats list by combatant id. */
    function seatsById(seats) {
        const map = {};
        (seats || []).forEach((seat) => { map[seat.combatant_id] = seat; });
        return map;
    }

    // What a rename could not do -- the server refused the name, the
    // network failed, or the figure could no longer be renamed when the
    // roster was redrawn under the edit -- is roster state, not a span hung
    // on a card (issue #16). The roster repaints every couple of seconds, and
    // a note written into a card went with the card; a refusal that arrived
    // after a repaint was written into a card no longer on the page. Each
    // roster keeps its notes by figure, with what was typed, and paints them
    // after every draw: in the figure's card, or above the roster for a
    // figure no longer in it. A note stays until it is dismissed or the
    // figure is renamed again. The span wears autosave.js's class
    // (showFieldError), so the two refusals still look alike.
    //
    // What is NOT shared with autosave.js is the rest of the rename:
    // initAutosave binds fields that are already in the page, keyed by
    // data-field, posting {field, value} to one URL. A rename creates its
    // input by swapping out a heading on a roster that repaints, and posts
    // {combatant_id, name}. Running one through the other would couple two
    // different lifecycles for the sake of a six-line keyboard contract.
    const rosterNotes = new WeakMap();

    /** A roster's notes, by combatant id (registering the roster). */
    function notesOf(roster) {
        let notes = rosterNotes.get(roster);
        if (!notes) {
            notes = new Map();
            rosterNotes.set(roster, notes);
        }
        return notes;
    }

    /** The roster ``element`` is drawn in, or null once it has left it. */
    function rosterOf(element) {
        for (let node = element; node; node = node.parentElement) {
            if (rosterNotes.has(node)) { return node; }
        }
        return null;
    }

    /**
     * Keep a note for one figure and paint the roster's notes again.
     * @param {Element|null} roster
     * @param {number|string} combatantId
     * @param {string} message
     * @param {string} typed - What the person had typed, kept with the note.
     */
    function noteRename(roster, combatantId, message, typed) {
        if (!roster) { return; }
        notesOf(roster).set(String(combatantId), { message, typed, announce: true });
        keepRosterFocus(roster, () => { paintNotes(roster); });
    }

    /** Drop a figure's note: it is being renamed again. */
    function forgetRenameNote(roster, combatantId) {
        if (roster && notesOf(roster).delete(String(combatantId))) {
            keepRosterFocus(roster, () => { paintNotes(roster); });
        }
    }

    /** Give the roster itself the focus, when what had it is gone. */
    function focusRoster(roster) {
        if (!roster.hasAttribute('tabindex')) { roster.setAttribute('tabindex', '-1'); }
        roster.focus({ preventScroll: true });
    }

    /**
     * Run ``redraw`` and put the keyboard focus back where it was in the
     * roster (issue #16): a redraw empties it, and the focus fell to the
     * page on every applied poll. Every control a card draws carries a
     * data-focus-key (its figure's name, a seat hand-off, the attributes
     * summary, a fatal-roll link, a note's Dismiss), the convention of the
     * turn panel (#646) and the GM side panel's tabs, and the focus goes to
     * the control of the same key, or to the roster when it has gone. A
     * redraw that left the focus in the roster (a rename carried through
     * it) is left alone, and focus elsewhere on the page is never taken.
     * @param {Element} roster
     * @param {function(): void} redraw
     */
    function keepRosterFocus(roster, redraw) {
        const active = document.activeElement;
        const held = Boolean(active) && active !== roster && roster.contains(active);
        const key = held ? active.dataset.focusKey || '' : '';
        redraw();
        if (!held) { return; }
        const now = document.activeElement;
        if (now && now !== roster && roster.contains(now)) { return; }
        const target = key ? elementByFocusKey(roster, key) : null;
        if (target) { target.focus({ preventScroll: true }); }
        if (document.activeElement !== target) { focusRoster(roster); }
    }

    /**
     * Draw the roster's notes: each in its figure's card, or in a block
     * above the roster for a figure no longer in it. Read out once, when
     * the note is new, not on every repaint.
     */
    function paintNotes(roster) {
        roster.querySelectorAll('.roster-rename-note, .roster-notes')
            .forEach((node) => { node.remove(); });
        const notes = notesOf(roster);
        let index = 0;
        notes.forEach((note, combatantId) => {
            const place = index;
            index += 1;
            const line = document.createElement('span');
            line.className = 'autosave-error roster-rename-note';
            line.dataset.renameNote = combatantId;
            if (note.announce) { line.setAttribute('role', 'alert'); }
            note.announce = false;
            const words = document.createElement('span');
            words.textContent = note.typed
                ? `${note.message} What you typed: "${note.typed}".`
                : note.message;
            const dismiss = document.createElement('button');
            dismiss.type = 'button';
            dismiss.className = 'battle-button battle-button-outline roster-note-dismiss';
            dismiss.dataset.focusKey = `note-dismiss-${combatantId}`;
            dismiss.textContent = 'Dismiss';
            dismiss.addEventListener('click', () => {
                notes.delete(combatantId);
                paintNotes(roster);
                // Onto the Dismiss that took this one's place, the last one
                // left, or the roster once none are.
                const left = roster.querySelectorAll('.roster-note-dismiss');
                const next = left[Math.min(place, left.length - 1)];
                if (next) {
                    next.focus();
                    return;
                }
                focusRoster(roster);
            });
            line.append(words, ' ', dismiss);
            const card = roster.querySelector(`[data-combatant="${combatantId}"]`);
            if (card) {
                card.appendChild(line);
                return;
            }
            let block = roster.querySelector(':scope > .roster-notes');
            if (!block) {
                block = document.createElement('div');
                block.className = 'roster-notes';
                roster.prepend(block);
            }
            block.appendChild(line);
        });
    }

    /**
     * Swap a roster name for an editable field. Blur/Enter saves through the
     * rename endpoint, Escape cancels; a refused save reverts the name and
     * leaves a note on the roster that stays until dismissed (no modals, no
     * transient UI).
     *
     * ``draft`` is a rename the roster was redrawn under (takeRename): the
     * field opens holding what was typed, the caret where it was. If the
     * figure's name changed meanwhile -- another seat renamed it -- a note
     * under the field says what to, so saving does not replace that name
     * unawares. It goes when the edit ends.
     */
    function startRename(card, title, combatant, options, draft) {
        const roster = rosterOf(card);
        const input = document.createElement('input');
        input.type = 'text';
        input.className = 'combatant-rename-input';
        input.value = draft ? draft.value : combatant.name;
        // The name the edit started from, carried through redraws.
        input.dataset.base = draft ? draft.base : combatant.name;
        let cancelled = false;
        title.replaceWith(input);
        let changed = null;
        if (draft && combatant.name !== draft.base) {
            changed = document.createElement('span');
            changed.className = 'rename-changed-note';
            if (!draft.noted) { changed.setAttribute('role', 'status'); }
            changed.textContent = `Renamed meanwhile to "${combatant.name}".`;
            input.after(changed);
        }
        input.focus();
        if (draft) {
            putCaret(input, draft.caret);
        } else {
            input.select();
        }
        const revert = () => {
            if (changed) { changed.remove(); }
            if (input.isConnected) { input.replaceWith(title); }
        };
        bindCommitKeys(input, { onCancel: () => { cancelled = true; } });
        input.addEventListener('blur', () => {
            // Removed by a redraw mid-edit: the browser blurs a focused field
            // it removes, and this used to save the half-typed name. The edit
            // goes on in the redrawn card instead (issue #16).
            if (input.dataset.carried) { return; }
            input.dataset.finished = 'true';
            const value = input.value.trim();
            if (cancelled || !value || value === combatant.name) {
                revert();
                return;
            }
            postForSuccess(options.url, {
                combatant_id: combatant.combatant_id,
                name: value,
            })
            .then(({ succeeded, data }) => {
                if (succeeded) {
                    // The server's state is the single source of truth; the
                    // caller re-renders roster and arena from it.
                    options.onRenamed(data);
                } else {
                    revert();
                    // The roster the card was drawn in, whether or not a
                    // repaint has replaced the card since the save went out.
                    noteRename(
                        roster, combatant.combatant_id,
                        data && data.error ? data.error : 'Rename failed', value
                    );
                }
            })
            .catch(() => {
                revert();
                noteRename(roster, combatant.combatant_id, FIELD_NETWORK_ERROR, value);
            });
        });
    }

    /**
     * One roster card per combatant, dead ones linking their fatal rolls.
     * Reads the server's view model, so a classic figure's single ST bar and
     * a Tarmar combatant's fatigue/body pair render through the same loop.
     * With ``renameOptions`` ({url, csrf, onRenamed}) the names become
     * click-to-edit fields saved through the rename endpoint. ``seatMap``
     * (combatant id -> seat summary) tags player-controlled combatants
     * with who plays them. ``openDetail`` is the Set of combatant ids whose
     * attribute panel the reader has opened (#302) — carried across
     * re-renders, because the poll repaints this list every couple of
     * seconds and a panel that closed itself would be a transient popup by
     * another name. A rename being typed is carried the same way, and the
     * roster's rename notes are painted again (issue #16).
     *
     * The lobby page takes the other way with its poll (lobbyEditing): it
     * holds the poll off while the viewer is mid-edit, because its answer is
     * a reload of the whole document. The roster redraws in place, so the
     * edit is carried through the redraw instead of the redraw waiting.
     *
     * ``panelWords`` are the turn panel's words (#94), which the page carries
     * once: a card's seat hand-off buttons take theirs from it
     * (tarmar-studio #334), so the poll's seats need not carry them.
     */
    function renderRoster(container, view, renameOptions, seatMap, openDetail, panelWords) {
        notesOf(container);
        keepRosterFocus(container, () => {
            const renaming = takeRename(container);
            drawRoster(container, view, renameOptions, seatMap, openDetail, panelWords);
            if (renaming) { resumeRename(container, view, renameOptions, renaming); }
            paintNotes(container);
        });
    }

    /**
     * The rename being typed in ``container``, if one is, taken before a
     * redraw (issue #16): which figure, what was typed, the name it started
     * from, and where the caret was. A field whose edit has finished (it
     * blurred, and is saving or reverting) is not taken. The field is marked
     * so its own blur, which the redraw's removal fires, does not save it.
     * @param {Element} container - The roster.
     * @returns {{combatantId: string, value: string, base: string, noted: boolean, caret: object|null}|null}
     */
    function takeRename(container) {
        const input = container.querySelector('.combatant-rename-input:not([data-finished])');
        const card = input && input.closest('[data-combatant]');
        if (!card) { return null; }
        input.dataset.carried = 'true';
        return {
            combatantId: card.dataset.combatant,
            value: input.value,
            base: input.dataset.base,
            noted: Boolean(card.querySelector('.rename-changed-note')),
            caret: readCaret(input),
        };
    }

    /**
     * Open the taken rename again on the redrawn card of the same figure. A
     * figure this viewer may no longer rename, or one gone from the fight,
     * gets a note with what was typed rather than having it dropped.
     */
    function resumeRename(container, view, renameOptions, renaming) {
        const card = container.querySelector(`[data-combatant="${renaming.combatantId}"]`);
        const title = card && card.querySelector('.combatant-name');
        const combatant = (view.combatants || []).find(
            (each) => String(each.combatant_id) === renaming.combatantId
        );
        if (title && combatant && renameOptions) {
            startRename(card, title, combatant, renameOptions, renaming);
            return;
        }
        const message = card
            ? 'Not renamed: this figure can no longer be renamed here.'
            : `Not renamed: ${renaming.base} is no longer in this fight.`;
        notesOf(container).set(
            renaming.combatantId, { message, typed: renaming.value, announce: true }
        );
    }

    /** Draw the roster's cards into ``container`` (see renderRoster). */
    function drawRoster(container, view, renameOptions, seatMap, openDetail, panelWords) {
        container.textContent = '';
        const teamOrder = teamOrderOf(view);
        const cardOf = (combatant) => combatantCard(
            combatant, renameOptions, seatMap, openDetail, panelWords,
            figureColour(teamOrder, combatant, true)
        );
        if (!teamOrder.length) {
            // Free-for-all: the flat roster, exactly as before teams.
            (view.combatants || []).forEach((combatant) => {
                container.appendChild(cardOf(combatant));
            });
            return;
        }
        // Teamed battle (#275): one group per team in appearance order,
        // headed and tinted, then whoever fights alone under their own head.
        const grouped = teamOrder.map((team) => ({
            team,
            tint: teamTint(teamOrder, team),
            combatants: (view.combatants || []).filter(
                (combatant) => combatant.team === team
            ),
        }));
        const free = (view.combatants || []).filter(
            (combatant) => !combatant.team
        );
        if (free.length) {
            // Named in the page's words (tarmar-studio #334), as the setup
            // names the same group.
            if (!panelWords) {
                throw new Error('a free-for-all group is drawn with no turn panel words (#94)');
            }
            grouped.push({ team: panelWords.free_for_all, tint: null, combatants: free });
        }
        grouped.forEach((group) => {
            const head = document.createElement('div');
            head.className = 'roster-team-head';
            if (group.tint) {
                const swatch = document.createElement('span');
                swatch.className = 'roster-team-swatch';
                swatch.style.backgroundColor = group.tint;
                head.appendChild(swatch);
            }
            head.appendChild(document.createTextNode(group.team));
            container.appendChild(head);
            group.combatants.forEach((combatant) => {
                container.appendChild(cardOf(combatant));
            });
        });
    }

    /**
     * The attribute panel inside a roster card (#302).
     *
     * Everything in it was computed and formatted server-side (see
     * battle/viewmodel.py) — this walks groups and rows and knows nothing
     * about either rules profile's vocabulary. A <details>, not a popup:
     * it opens on the reader's click and stays open until they close it,
     * which is why the open ids live in ``openDetail`` rather than in the
     * element the next poll throws away.
     */
    function detailPanel(combatant, openDetail) {
        const panel = document.createElement('details');
        panel.className = 'combatant-detail';
        panel.open = Boolean(openDetail && openDetail.has(combatant.combatant_id));
        const summary = document.createElement('summary');
        summary.textContent = 'Full attributes';
        summary.dataset.focusKey = `detail-${combatant.combatant_id}`;
        panel.appendChild(summary);
        (combatant.detail.groups || []).forEach((group) => {
            const section = document.createElement('section');
            section.className = 'detail-group';
            const heading = document.createElement('h4');
            heading.textContent = group.label;
            section.appendChild(heading);
            const rows = document.createElement('dl');
            rows.className = 'detail-rows';
            (group.rows || []).forEach((row) => {
                const term = document.createElement('dt');
                term.textContent = row.label;
                const value = document.createElement('dd');
                const figure = document.createElement('span');
                figure.className = 'detail-value';
                figure.textContent = row.value;
                value.appendChild(figure);
                if (row.note) {
                    const note = document.createElement('small');
                    note.className = 'detail-note';
                    note.textContent = row.note;
                    value.appendChild(note);
                }
                rows.appendChild(term);
                rows.appendChild(value);
            });
            section.appendChild(rows);
            panel.appendChild(section);
        });
        if (openDetail) {
            panel.addEventListener('toggle', () => {
                if (panel.open) {
                    openDetail.add(combatant.combatant_id);
                } else {
                    openDetail.delete(combatant.combatant_id);
                }
            });
        }
        return panel;
    }

    /**
     * The kinds of magic that may stand on a figure, in the order its roster
     * card draws their lines: each is the view's key for the figure's
     * (``battle.viewmodel``) and the end of its line's class
     * (``combatant-runaway`` and so on, static/css/battle.css).
     */
    const STANDING_MAGIC = ['runaway', 'contest', 'crafting'];

    /**
     * One roster card (see renderRoster, which owns the grouping).
     * ``ownColour`` is the figure's on the board if the viewer plays it.
     */
    function combatantCard(
        combatant, renameOptions, seatMap, openDetail, panelWords, ownColour
    ) {
        const card = document.createElement('div');
        card.className = 'combatant-card'
            + (combatant.alive && combatant.conscious ? '' : ' is-down');
        card.dataset.combatant = combatant.combatant_id;

        const title = document.createElement('strong');
        title.textContent = shortName(combatant.name);
        title.dataset.focusKey = `name-${combatant.combatant_id}`;
        // Only the figures the server says this viewer may rename (#762): in
        // a Games Master session's fight the foes are not the player's.
        const seatFacts = (seatMap || {})[combatant.combatant_id];
        if (renameOptions && !(seatFacts && seatFacts.can_rename === false)) {
            title.classList.add('combatant-name');
            title.title = 'Click to rename';
            title.setAttribute('role', 'button');
            title.tabIndex = 0;
            const beginEdit = () => {
                forgetRenameNote(rosterOf(card), combatant.combatant_id);
                startRename(card, title, combatant, renameOptions);
            };
            title.addEventListener('click', beginEdit);
            title.addEventListener('keydown', (event) => {
                if (event.key === 'Enter') {
                    event.preventDefault();
                    beginEdit();
                }
            });
        }
        card.appendChild(title);

        // The line the server wrote: each profile says what a standing
        // combatant *is* in its own vocabulary, and both say Dead and
        // Unconscious the same way.
        const status = document.createElement('div');
        status.className = 'combatant-status';
        status.textContent = combatant.status;
        card.appendChild(status);

        // Who plays this figure (#308, #337). The sentence is the
        // server's (battle.control.mode_line) — the browser shows the
        // answer rather than deriving it. "Played by you" survives as the
        // friendlier wording for your own seat.
        const seat = (seatMap || {})[combatant.combatant_id];
        if (seat && (seat.control_line || seat.player)) {
            const controller = document.createElement('div');
            controller.className = 'combatant-controller';
            controller.dataset.mode = seat.control_mode || '';
            if (!seat.control_line) {
                // A payload from before control modes: say what it knows.
                controller.textContent = seat.is_you
                    ? 'Played by you'
                    : `Played by ${seat.player}`;
            } else if (viewerPlays(seat)) {
                // "You" only where it is true. The server's words for it
                // (issue #136); a payload from before them shows the line
                // it carries.
                controller.textContent = seat.own_control_line || seat.control_line;
            } else {
                controller.textContent = seat.control_line;
            }
            if (viewerPlays(seat)) {
                // The mark the figure wears on the board (#399), which the
                // line beside it says in words.
                const mark = document.createElement('span');
                mark.className = 'own-mark';
                mark.setAttribute('aria-hidden', 'true');
                mark.style.color = ownColour;
                controller.prepend(mark);
            }
            card.appendChild(controller);
        }
        // Who plays a saved character (#853): its owner, unless a Game
        // Master plays it while the owner is absent, and its owner takes up
        // one nobody plays (#316). The server says which of the hand-offs
        // this viewer may make; the buttons' words are the turn panel's
        // (tarmar-studio #334). initBattlePage posts them.
        if (seat) {
            [
                ['take_seat_url', 'take_for_owner', 'taking_over', 'take'],
                ['return_seat_url', 'give_back', 'giving_back', 'return'],
                // A character nobody plays, taken up by its owner or handed
                // to them by the fight's Game Master (#316).
                ['take_up_url', 'take_up', 'taking_up', 'take-up'],
                ['hand_over_url', 'hand_over', 'handing_over', 'hand-over'],
            ].forEach(([key, labelKey, actionKey, kind]) => {
                if (!seat[key]) { return; }
                if (!panelWords) {
                    throw new Error('a seat hand-off is offered with no turn panel words (#94)');
                }
                const handOff = document.createElement('button');
                handOff.type = 'button';
                handOff.className = 'battle-button battle-button-outline seat-hand-off';
                handOff.dataset.seatUrl = seat[key];
                handOff.dataset.seatHandOff = kind;
                handOff.dataset.seatAction = panelWords[actionKey];
                handOff.dataset.focusKey = `hand-off-${kind}-${combatant.combatant_id}`;
                handOff.textContent = panelWords[labelKey];
                card.appendChild(handOff);
            });
        }

        (combatant.pools || []).forEach((pool) => {
            const label = document.createElement('div');
            label.className = 'pool-label';
            label.textContent = `${pool.label} ${pool.current}/${pool.maximum}`;
            card.appendChild(label);
            const bar = document.createElement('div');
            bar.className = `pool-bar ${pool.key}`;
            const fill = document.createElement('span');
            fill.style.width = `${poolFraction(pool.current, pool.maximum) * 100}%`;
            bar.appendChild(fill);
            card.appendChild(bar);
        });

        // The magic that stands on this figure, each the server's sentence
        // from the engine's state, drawn until the state says it is over: a
        // spell running away from it (tarmar-engine #30, by the canon's
        // rules; battle.viewmodel._tarmar_runaway), a spell of its own that
        // stands countered (tarmar-engine #31, _tarmar_contest), and a
        // working it is crafting (tarmar-engine #77, _tarmar_craft).
        STANDING_MAGIC.forEach((kind) => {
            const standing = combatant[kind];
            if (!standing) { return; }
            const line = document.createElement('div');
            line.className = `combatant-${kind}`;
            line.dataset.spell = standing.spell_key;
            line.textContent = standing.line;
            card.appendChild(line);
        });

        if (!combatant.alive && combatant.fatal_chain
                && combatant.fatal_chain.length) {
            const chain = document.createElement('div');
            chain.className = 'fatal-chain';
            chain.appendChild(document.createTextNode('Fatal rolls: '));
            combatant.fatal_chain.forEach((sequence, index) => {
                if (index) { chain.appendChild(document.createTextNode(', ')); }
                const link = document.createElement('a');
                link.href = `#event-${sequence}`;
                link.dataset.focusKey = `fatal-${combatant.combatant_id}-${sequence}`;
                link.textContent = `#${sequence}`;
                chain.appendChild(link);
            });
            card.appendChild(chain);
        }
        // Last in the card: the condition gauges stay the thing you read at
        // a glance, and the sheet is what you open when you need it.
        if (combatant.detail) {
            card.appendChild(detailPanel(combatant, openDetail));
        }
        return card;
    }

    /**
     * The AI's favorite among a pending menu.
     *
     * The server marks it (``ai_choice``, #775): a player's menu also holds
     * each attack aimed at every other target, and one of those may score
     * above the AI's own pick. A menu stored before the mark falls back to
     * the highest score, first wins ties — the pick max() made server-side.
     */
    function topCandidateIndex(candidates) {
        const marked = (candidates || []).findIndex((candidate) => candidate.ai_choice);
        if (marked !== -1) { return marked; }
        let best = 0;
        (candidates || []).forEach((candidate, index) => {
            if (candidate.score > candidates[best].score) { best = index; }
        });
        return best;
    }

    /**
     * The castings of one kind on a menu, before any is filed: the casts
     * paid from the pool with nothing pushed, and their pushed and borrowing
     * copies under their cast's key (:func:`castKey`).
     * @returns {{casts: Array, pushes: Map, borrows: Map}}
     */
    function emptyCastings() {
        return { casts: [], pushes: new Map(), borrows: new Map() };
    }

    /**
     * Every menu entry of one kind of casting: its casts and every pushed
     * and borrowing copy of them.
     * @param {{casts: Array, pushes: Map, borrows: Map}} castings
     * @returns {Array<{candidate: object, index: number}>}
     */
    function everyCasting(castings) {
        return castings.casts.concat(
            Array.from(castings.pushes.values()).flat(),
            Array.from(castings.borrows.values()).flat()
        );
    }

    /**
     * The keys of the workings a True mage's stage names (tarmar-studio
     * #208): the craft that stands, and each working the menu offers to
     * begin. A menu option is a craft action when its ``spell_key`` is one of
     * these, which are the server's (``pending.magic.craft``, read off the
     * menu itself), so this file spells no letter of the engine's.
     * @param {object|null} magic - the pending payload's ``magic``
     * @returns {{standing: string|null, begun: Set<string>}}
     */
    function craftKeysOf(magic) {
        const craft = (magic && magic.craft) || {};
        return {
            standing: craft.standing ? craft.standing.key : null,
            begun: new Set((craft.workings || []).map((row) => row.key)),
        };
    }

    /**
     * The cast candidates on a menu (one per castable spell), their pushed
     * copies, and the rest. Casting collapses into a single CAST SPELL
     * option so a wizard's spells do not flood the action list — the spells
     * live in the cast stage the option opens.
     *
     * A pushed copy (#960) is the same cast with ``push_mana`` more mana in
     * it: the engine offers one per amount it allows. It is not a spell of
     * its own, so it does not count as a cast; ``pushes`` holds the copies
     * under their cast's key (:func:`castKey`), smallest push first, for the
     * stage's push control. The amounts are the menu's, never the page's.
     *
     * A borrowing copy (tarmar-engine #28) carries ``borrow``: the same cast,
     * plain or pushed, paid partly with mana the caster lacks. ``borrows``
     * holds those under their cast's key the same way, for the borrowing
     * control; a spell the caster cannot afford has borrowing copies and no
     * plain cast at all.
     *
     * A counter (tarmar-engine #31) carries ``counter_mana``: one per
     * commitment the engine allows against each enemy caster. ``counters``
     * holds them under the caster's id (``target_id``), least first, for
     * that caster's counter control; the amounts are the menu's.
     *
     * A True mage's menu holds three kinds of casting (tarmar-engine #77,
     * tarmar-studio #208), each kept apart with its own pushed and borrowing
     * copies, so none is mistaken for another of the same spell: the recipe
     * casts (``casts``, ``pushes``, ``borrows``, as for any caster), the True
     * casts (``trueCasts``, the options marked ``true_cast``), and the
     * workings it may begin to craft (``crafts``, :func:`craftKeysOf`).
     * While a craft stands the menu holds its continuation instead, once per
     * figure it may name: ``continuation``, in the menu's order.
     *
     * @param {Array<object>} candidates - the pending menu's options
     * @param {object|null} [magic] - the pending payload's ``magic``
     */
    function splitCastCandidates(candidates, magic) {
        const plain = [];
        const recipe = emptyCastings();
        const trueCasts = emptyCastings();
        const crafts = emptyCastings();
        const continuation = [];
        const counters = new Map();
        const craftKeys = craftKeysOf(magic);
        (candidates || []).forEach((candidate, index) => {
            if (candidate.counter_mana != null) {
                const caster = String(candidate.target_id);
                if (!counters.has(caster)) { counters.set(caster, []); }
                counters.get(caster).push({ candidate, index });
                return;
            }
            if (!candidate.spell_key) {
                plain.push({ candidate, index });
                return;
            }
            if (!candidate.true_cast && candidate.spell_key === craftKeys.standing) {
                continuation.push({ candidate, index });
                return;
            }
            let castings = recipe;
            if (candidate.true_cast) {
                castings = trueCasts;
            } else if (craftKeys.begun.has(candidate.spell_key)) {
                castings = crafts;
            }
            if (candidate.borrow || candidate.push_mana) {
                const copies = candidate.borrow ? castings.borrows : castings.pushes;
                const key = castKey(candidate.spell_key, candidate.target_id);
                if (!copies.has(key)) { copies.set(key, []); }
                copies.get(key).push({ candidate, index });
            } else {
                castings.casts.push({ candidate, index });
            }
        });
        [recipe, trueCasts, crafts].forEach((castings) => {
            [castings.pushes, castings.borrows].forEach((byCast) => byCast.forEach((copies) => {
                copies.sort((first, second) => (first.candidate.push_mana || 0)
                    - (second.candidate.push_mana || 0));
            }));
        });
        counters.forEach((copies) => {
            copies.sort((first, second) => first.candidate.counter_mana
                - second.candidate.counter_mana);
        });
        return {
            plain, counters, ...recipe, trueCasts, crafts, continuation,
        };
    }

    /**
     * Render the turn panel from the pending decision (state-driven: the
     * whole panel re-renders from data on every change, and a reload shows
     * exactly the same thing from the server-embedded copy).
     *
     * Three shapes: hidden (nothing pending), the awaited player's action
     * menu (candidates with the policy's scores as advice; click to select,
     * confirm to send), or a waiting notice naming who the battle waits on
     * (with the DM's let-the-AI-choose escape hatch).
     *
     * The cast flow (#250, melee's gate ported to this command bar): every
     * cast candidate collapses into one CAST SPELL option, and declaring it
     * opens a spell stage in place — never a modal, nothing transient. The
     * stage lists the caster's whole hand from ``pending.magic``, the
     * unavailable ones disabled with the server's reason, and NOTHING is
     * pre-selected: a declared cast owes an explicit spell pick before the
     * confirm ungates, or an explicit stand-down back to the plain menu.
     * The AI's favourite is tagged as advice, never as a selection.
     *
     * A True mage's menu adds three things (tarmar-engine #77, tarmar-studio
     * #208). Its True casts are rows of the stage beside the recipe casts,
     * each marked. The workings it may begin sit in the stage's craft
     * control (:func:`buildCraftControl`), whose open tier is the selected
     * craft's or, with nothing selected, ``craftPick``. And a craft that
     * stands is one option of the menu itself (:func:`buildContinuation`),
     * or, where the menu withholds it, a line saying why.
     *
     * ``options``: { isDm, selectedIndex, castOpen, castPick, castLost,
     * craftPick, showScoring, busy, onSelect(index), onCastPick(pick, index),
     * onGoToBoard(), onCraftPick(pick, index), onCastOpen(), onCastClose(),
     * onToggleScoring(), onConfirm(candidate), onAiChoose() }.
     */
    /**
     * The empty pool a stage falls back to when the server published no
     * magic for the awaited caster — a wizard's hand is never guessed at.
     * The pool is named as the server names the battle's (``pool_label``,
     * the configured words, #145): Mana for Tarmar, ST for classic.
     */
    function emptyMagic(pending) {
        return { pool_label: pending.pool_label, pool: 0, max_pool: 0, casts: [] };
    }

    /**
     * The key that pairs a published spell row with its menu candidate:
     * the spell AND the figure it is aimed at (#263). The spell alone is
     * not enough — the classic profile offers one cast per (spell, target)
     * pair, so keying by spell would collapse a wizard's targets to
     * whichever came last and cast at the wrong figure.
     */
    function castKey(spellKey, targetId) {
        return `${spellKey}\u0000${figureKey(targetId)}`;
    }

    /**
     * The figure an option or a stage row names, as text: its id, or ''
     * for one that names nobody.
     * @param {number|string|null|undefined} targetId
     * @returns {string}
     */
    function figureKey(targetId) {
        return (targetId === null || targetId === undefined) ? '' : String(targetId);
    }

    /**
     * Which control inside the turn panel keyboard focus should land on
     * after the panel is rebuilt (#646).
     *
     * Every selection empties the panel and builds every button again, so
     * the button the person just activated leaves the document and focus
     * falls back to <body> — putting a keyboard user back at the top of a
     * regenerated menu on every keystroke that changes anything. Each
     * control carries a ``data-focus-key`` that survives the rebuild, and
     * the panel remembers the last one, so an action in flight (which
     * disables the confirm button and therefore drops focus) still lands
     * the person back where they were once it answers.
     *
     * Focus elsewhere on the page is left alone: this only claims it back
     * when it was in the panel, or when nothing holds it at all.
     *
     * @param {HTMLElement} panel
     * @returns {string} The key to restore, or '' to leave focus alone.
     */
    function focusKeyToRestore(panel) {
        const active = document.activeElement;
        if (active && panel.contains(active) && active.dataset.focusKey) {
            return active.dataset.focusKey;
        }
        if (!active || active === document.body) {
            return panel.dataset.lastFocusKey || '';
        }
        return '';
    }

    /**
     * The focus-key prefixes of the cast stage's rows, of an open spell's
     * targets (#365) and of the craft control's tiers and figures
     * (tarmar-studio #208), each followed by what the control stands for; and
     * the keys of an open spell's two hexes, and of the choice of what a
     * press on the board does.
     */
    const SPELL_FOCUS = 'spell-';
    const CAST_TARGET_FOCUS = 'cast-target-';
    const CAST_HEX_FOCUS = 'cast-hex';
    const PRESSED_HEX_FOCUS = 'cast-hex-pressed';
    const BOARD_FOCUS = 'board-';
    const BOARD_SHIFTS_FOCUS = `${BOARD_FOCUS}shifts`;
    const CRAFT_TIER_FOCUS = 'craft-tier-';
    const CRAFT_FIGURE_FOCUS = 'craft-target-';

    /**
     * The focus keys of the controls that live in the cast stage, by their
     * prefixes: a spell row, its targets and hexes, the board's, a push or borrowing
     * amount (a copy control's kind, :func:`buildCopyControl`), and the craft
     * control's.
     */
    const STAGE_FOCUS_PREFIXES = [
        SPELL_FOCUS, CAST_TARGET_FOCUS, CAST_HEX_FOCUS, BOARD_FOCUS, 'push-', 'borrow-',
        CRAFT_TIER_FOCUS, CRAFT_FIGURE_FOCUS,
    ];

    /**
     * The class of the control the way to the menu has led to (#359). A
     * press of a mouse or a finger leaves the browser's own focus ring off,
     * and battle.css draws this one to say where the press led.
     */
    const LED_TO_CLASS = 'is-led-to';

    /**
     * Focus the rebuilt control that ``key`` names, or the nearest thing
     * that still makes sense. A spell row and the stand-down button both
     * disappear when the cast stage closes; their reader belongs on the
     * CAST SPELL option that opened it, not at the top of the menu.
     *
     * A control put back where it was on the same menu takes focus without
     * scrolling (#359): the reader may have scrolled on to the log since,
     * and a poll's repaint is no reason to take them back.
     *
     * @param {HTMLElement} panel
     * @param {string} key
     * @param {{sameMenu: boolean, ledTo: boolean}} before - whether the
     *     panel was rebuilt for the menu it already showed, and whether the
     *     focus it held was one the page had led to, whose ring stays
     */
    function restoreTurnPanelFocus(panel, key, { sameMenu, ledTo }) {
        if (!key) { return; }
        panel.dataset.lastFocusKey = key;
        const byKey = (wanted) => elementByFocusKey(panel, wanted);
        const itself = byKey(key);
        let target = itself;
        if ((!target || target.disabled)
                && (STAGE_FOCUS_PREFIXES.some((prefix) => key.startsWith(prefix))
                    || key === 'cast-standdown')) {
            target = byKey('cast');
        }
        if (target && !target.disabled) {
            target.classList.toggle(LED_TO_CLASS, ledTo && target === itself);
            target.focus({ preventScroll: sameMenu && target === itself });
        }
    }

    /**
     * One row of pressable choices, each selecting one menu candidate: the
     * shape the push control (#960), the borrowing control (tarmar-engine
     * #28) and the counter control (tarmar-engine #31) share. Every word is the caller's from the server's
     * data; the selected copy's cost is the server's own line.
     *
     * @param {Object<string, string>} words - the panel's words, the page's
     *     #battle-turn-panel-words (#94)
     * @param {string} kind - ``push``, ``borrow`` or ``counter``: the class
     *     and focus-key
     *     prefix (``turn-push``, ``turn-push-amount``, ``turn-push-cost``)
     * @param {string} labelText - the words before the choices
     * @param {string} ariaLabel - the group's accessible name
     * @param {Array<{entry: {candidate: object, index: number}, text: string}>}
     *     choices - each button's candidate and words, in order
     * @param {Array<{candidate: object, index: number}>} copies - the copies
     *     whose cost the control prints when one is selected
     * @param {number} aiPick - the AI's pick on the menu
     * @param {object} opts - the panel's options (``selectedIndex``,
     *     ``onSelect``)
     */
    function buildCopyControl(words, kind, labelText, ariaLabel, choices, copies, aiPick, opts) {
        const control = document.createElement('div');
        control.className = `turn-${kind}`;
        control.setAttribute('role', 'group');
        control.setAttribute('aria-label', ariaLabel);

        const label = document.createElement('span');
        label.className = `turn-${kind}-label`;
        label.textContent = labelText;
        control.appendChild(label);

        choices.forEach((choice) => {
            const candidate = choice.entry.candidate;
            const button = document.createElement('button');
            button.type = 'button';
            button.className = `turn-${kind}-amount`;
            button.dataset.focusKey = `${kind}-${choice.entry.index}`;
            if (candidate.counter_mana != null) {
                button.dataset.counterMana = String(candidate.counter_mana);
            } else {
                button.dataset.pushMana = String(candidate.push_mana || 0);
            }
            if (candidate.borrow) {
                button.dataset.borrowed = String(candidate.borrowed || 0);
            }
            button.setAttribute(
                'aria-pressed',
                choice.entry.index === opts.selectedIndex ? 'true' : 'false'
            );
            button.textContent = choice.text;
            if (choice.entry.index === aiPick) {
                button.appendChild(aiPickTag(words));
            }
            button.addEventListener('click', () => {
                if (opts.onSelect && choice.entry.index !== opts.selectedIndex) {
                    opts.onSelect(choice.entry.index);
                }
            });
            control.appendChild(button);
        });

        const selected = copies.find((copy) => copy.index === opts.selectedIndex);
        if (selected && selected.candidate.cost) {
            const cost = document.createElement('span');
            cost.className = `turn-${kind}-cost`;
            cost.textContent = filledWords(words.costs, { cost: selected.candidate.cost });
            control.appendChild(cost);
        }
        return control;
    }

    /**
     * The push control beside a cast the engine offers pushed copies of
     * (#960): no push, or one of the amounts the menu holds, each a
     * pressable button that selects that copy. Nothing is pushed unless the
     * player picks an amount. The words under it are the server's: the
     * selected copy's cost, and the spell's Channel when the rules give one.
     *
     * @param {Object<string, string>} words - the panel's words (#94)
     * @param {object} spell - the stage row (``name``, ``channel``)
     * @param {{candidate: object, index: number}} entry - the plain cast
     * @param {Array<{candidate: object, index: number}>} copies - its pushed
     *     copies, smallest first
     * @param {number} aiPick - the AI's pick on the menu
     * @param {object} opts - the panel's options (``selectedIndex``,
     *     ``onSelect``)
     */
    function buildPushControl(words, spell, entry, copies, aiPick, opts) {
        const label = (spell.channel === null || spell.channel === undefined)
            ? filledWords(words.push_label)
            : filledWords(words.push_label_channel, { channel: spell.channel });
        const choices = [{ entry, text: filledWords(words.push_none) }].concat(copies.map((copy) => ({
            entry: copy,
            text: filledWords(words.push_amount, { mana: formatSigned(copy.candidate.push_mana) }),
        })));
        return buildCopyControl(
            words, 'push', label, filledWords(words.push_group, { spell: spell.name }),
            choices, copies, aiPick, opts
        );
    }

    /**
     * The borrowing control beside a cast the engine offers borrowing copies
     * of (tarmar-engine #28): one button per copy the menu holds, naming the
     * mana it borrows (the server's ``borrowed``) and, for a pushed copy, the
     * mana it pushes. Nothing is borrowed unless the player picks one; the
     * selected copy's cost, debt roll and all, is the server's line.
     *
     * @param {Object<string, string>} words - the panel's words (#94)
     * @param {object} spell - the stage row (``name``)
     * @param {Array<{candidate: object, index: number}>} copies - its
     *     borrowing copies, smallest push first
     * @param {number} aiPick - the AI's pick on the menu
     * @param {object} opts - the panel's options (``selectedIndex``,
     *     ``onSelect``)
     */
    function buildBorrowControl(words, spell, copies, aiPick, opts) {
        const choices = copies.map((copy) => ({
            entry: copy,
            text: copy.candidate.push_mana
                ? filledWords(words.borrow_pushed, {
                    pushed: formatSigned(copy.candidate.push_mana),
                    borrowed: copy.candidate.borrowed,
                })
                : filledWords(words.borrow_amount, { borrowed: copy.candidate.borrowed }),
        }));
        return buildCopyControl(
            words, 'borrow', filledWords(words.borrow_label),
            filledWords(words.borrow_group, { spell: spell.name }),
            choices, copies, aiPick, opts
        );
    }

    /**
     * The counter control for one enemy caster (tarmar-engine #31): one
     * button per commitment the menu holds against that caster, least
     * first. Nothing is countered unless the player picks an amount; the
     * selected commitment's cost is the server's line, and the bonus it buys
     * is in the engine's rationale behind the scoring switch.
     *
     * @param {Object<string, string>} words - the panel's words (#94)
     * @param {Array<{candidate: object, index: number}>} copies - the
     *     counters against one caster, least commitment first
     * @param {number} aiPick - the AI's pick on the menu
     * @param {object} opts - the panel's options (``selectedIndex``,
     *     ``onSelect``)
     */
    function buildCounterControl(words, copies, aiPick, opts) {
        const caster = copies[0].candidate.target_name || filledWords(words.the_caster);
        const choices = copies.map((copy) => ({
            entry: copy,
            text: filledWords(words.counter_amount, { mana: copy.candidate.counter_mana }),
        }));
        const control = buildCopyControl(
            words, 'counter', filledWords(words.counter_label, { caster }),
            filledWords(words.counter_group, { caster }),
            choices, copies, aiPick, opts
        );
        control.dataset.caster = String(copies[0].candidate.target_id);
        return control;
    }

    /**
     * The caster's pool in the panel's words: "Mana 3 of 10", and what is
     * owed when ``owing`` and the caster owes any (tarmar-engine #28).
     * @param {Object<string, string>} words - the panel's words (#94)
     * @param {object} magic - the pending payload's ``magic``
     * @param {{owing: boolean}} shown - whether to name a debt
     * @returns {string}
     */
    function poolWords(words, magic, shown) {
        const figures = {
            pool_label: magic.pool_label, pool: magic.pool, max_pool: magic.max_pool,
        };
        if (shown.owing && magic.owed) {
            return filledWords(words.pool_owing, { ...figures, owed: magic.owed });
        }
        return filledWords(words.pool, figures);
    }

    /**
     * The 'AI pick' tag for a control that stands for the AI's own choice.
     * @param {Object<string, string>} words - the panel's words (#94)
     * @returns {HTMLSpanElement}
     */
    function aiPickTag(words) {
        const tag = document.createElement('span');
        tag.className = 'turn-option-ai-pick';
        tag.textContent = filledWords(words.ai_pick);
        return tag;
    }

    /**
     * What a cast stage's row opens with, a spell's and a working's tier
     * alike: its name, then its cost in the server's words (#263).
     * @param {HTMLElement} button - the row
     * @param {string} name - the row's name
     * @param {string} cost - the server's cost line
     */
    function appendNameAndCost(button, name, cost) {
        [['turn-spell-name', name], ['turn-spell-cost', cost]].forEach(([className, text]) => {
            const part = document.createElement('span');
            part.className = className;
            part.textContent = text;
            button.appendChild(part);
        });
    }

    /**
     * What a cast stage's row closes with: the server's note for a row that
     * may be taken, and, for one that may not, the server's reason or the
     * panel's words for none given, marked as blocked.
     * @param {Object<string, string>} words - the panel's words (#94)
     * @param {object} row - the stage row (``note``, ``reason``)
     * @param {boolean} blocked - whether the row may not be taken as it stands
     * @returns {HTMLSpanElement}
     */
    function stageRowNote(words, row, blocked) {
        const note = document.createElement('span');
        note.className = 'turn-spell-note';
        if (blocked) {
            note.textContent = row.reason || filledWords(words.not_castable);
            note.classList.add('is-blocked');
        } else {
            note.textContent = row.note;
        }
        return note;
    }

    /**
     * The key of one row of the cast stage: a spell, its recipe cast apart
     * from its True cast (tarmar-studio #208).
     * @param {string} spellKey
     * @param {boolean} trueCast
     * @returns {string}
     */
    const castRowKey = (spellKey, trueCast) => `${trueCast ? 'true' : 'recipe'}-${spellKey}`;

    /**
     * The cast stage's rows (#365): each spell the server lists, with what
     * the menu offers at each of its targets.
     *
     * @param {object|null} magic - the pending payload's ``magic``
     * @param {object} split - the menu's castings (:func:`splitCastCandidates`)
     * @returns {Array<{key: string, spell: object, offers: Array<{key: string,
     *     target: object, leftBehind: boolean, plain: object|undefined,
     *     pushes: object[], borrows: object[], entries: object[],
     *     onMenu: object|undefined}>}>}
     *     each target's cast paid from the pool, if the menu has one, its
     *     pushed and borrowing copies, and all of them; and one the menu has
     *     at that target, though the Shift picked may leave them behind
     */
    function castRows(magic, split) {
        const recipe = castingsByKey(split);
        const trueCasts = castingsByKey(split.trueCasts);
        return ((magic && magic.casts) || []).map((spell) => ({
            key: castRowKey(spell.key, spell.true_cast),
            spell,
            offers: spell.targets.map((listed) => {
                const castings = spell.true_cast ? trueCasts : recipe;
                const key = castKey(spell.key, listed.target_id);
                const allBorrows = castings.borrows.get(key) || [];
                const onMenu = castings.casts.get(key) || allBorrows[0];
                // Nobody the Shift leaves behind may be named, however it is
                // paid for (:func:`pauseFrom`). One the menu does not offer
                // has its own reason, which stands whatever the Shift.
                const leftBehind = Boolean(onMenu && listed.left_behind);
                const target = leftBehind
                    ? { ...listed, castable: false, reason: listed.left_behind } : listed;
                const plain = target.castable ? castings.casts.get(key) : undefined;
                // Pushed copies are the plain cast's; a spell the caster
                // cannot afford has borrowing copies alone (tarmar-engine #28).
                const pushes = (plain && castings.pushes.get(key)) || [];
                const borrows = leftBehind ? [] : allBorrows;
                return {
                    key, target, leftBehind, plain, pushes, borrows, onMenu,
                    entries: (plain ? [plain] : []).concat(pushes, borrows),
                };
            }),
        }));
    }

    /**
     * The spell the cast stage has open and where it goes: ``row``, its key;
     * ``target``, the key of the target named (:func:`castKey`); or ``hex``,
     * the hex aimed at in place of one; ``at``, the hex that was pressed to
     * name the target, for the aim to move on from; and ``byHex``, whether
     * the reader has chosen to aim at hexes, so that a press on an enemy
     * aims at the hex under it, and a burst can go off on the far side of a
     * body that covers several.
     */
    const NO_CAST_PICK = Object.freeze({
        row: null, target: null, hex: null, at: null, byHex: false,
    });

    /**
     * What the cast stage has open: the selected option's spell and target,
     * or the reader's own pick of a spell whose target is still to be named,
     * or whose mana is still to be borrowed. A cast aimed at a hex is one of
     * the menu's casts of the spell with the hex in its target's place.
     *
     * @param {Array} rows - :func:`castRows`
     * @param {{selectedIndex: number|null, castPick: object|null}} opts
     * @returns {{row: string|null, target: string|null, hex: number[]|null,
     *     at: number[]|null, byHex: boolean}}
     */
    function castPickOf(rows, opts) {
        const held = opts.castPick || NO_CAST_PICK;
        if (opts.selectedIndex == null) { return held; }
        for (const row of rows) {
            const offer = row.offers.find(({ entries }) => entries
                .some(({ index }) => index === opts.selectedIndex));
            if (offer) {
                const sameRow = held.row === row.key;
                if (sameRow && held.hex) { return held; }
                return {
                    ...NO_CAST_PICK,
                    row: row.key,
                    target: offer.key,
                    at: sameRow && held.target === offer.key ? held.at : null,
                };
            }
        }
        return NO_CAST_PICK;
    }

    /**
     * An option as it reads from the hex picked for its Shift (#382): the
     * server's line, cost and scoring of it from there, since the Shift comes
     * before the blow. The option itself with no hex picked, or for a hex it
     * has no reading of, as the log prices it there.
     *
     * @param {object} candidate - a menu option
     * @param {number[]|null} destination - the hex picked, or null
     * @returns {object}
     */
    function readFrom(candidate, destination) {
        const readings = candidate.shift_readings;
        const reading = destination && readings ? readings[hexKey(destination)] : undefined;
        return reading ? { ...candidate, ...reading } : candidate;
    }

    /**
     * The pause as it reads with the caster casting from the hex they would
     * Shift to first (#365): the server's reading of the aim from there, and
     * no target in a friend it leaves behind, with the server's reason.
     *
     * @param {object|null} pause - the pending payload
     * @param {number[]|null} destination - the hex the open spell's Shift
     *     goes to, or null for none
     * @returns {object|null} ``pause`` itself with no Shift
     */
    function pauseFrom(pause, destination) {
        const shifts = (pause && pause.magic && pause.magic.shifts) || {};
        const shift = destination ? shifts[hexKey(destination)] : undefined;
        if (!shift) { return pause; }
        const { magic } = pause;
        const casts = magic.casts.map((spell) => ({
            ...spell,
            targets: spell.targets.map((target) => ({
                ...target, left_behind: shift.left_behind[target.target_id],
            })),
        }));
        return { ...pause, magic: { ...magic, casts, aim: shift.aim } };
    }

    /** The targets of a cast row the menu offers anything at. */
    const openOffers = (row) => row.offers.filter(({ entries }) => entries.length);

    /**
     * The hexes a spell's caster may Shift to first. A spell put on a friend
     * may go only with a Shift to a hex beside them, so they are the named
     * target's own; with none named, they are every target's, those the Shift
     * already picked leaves behind included, so that another may be picked in
     * its place.
     *
     * @param {object|undefined} row - one of :func:`castRows`
     * @param {object} pick - :func:`castPickOf`
     * @returns {{destinations: number[][], destination_bearings: string[]}|null}
     *     as an option of the menu lists them, or null where there are none
     */
    function shiftsOf(row, pick) {
        if (!row) { return null; }
        const named = openOffers(row).filter(({ key }) => key === pick.target);
        const bearings = new Map();
        (named.length ? named : row.offers).filter(({ onMenu }) => onMenu)
            .forEach(({ onMenu: { candidate } }) => {
                (candidate.destinations || []).forEach((hex) => {
                    bearings.set(hexKey(hex), [hex, hexBearing(candidate, hex)]);
                });
            });
        const hexes = Array.from(bearings.values());
        return hexes.length ? {
            destinations: hexes.map(([hex]) => hex),
            destination_bearings: hexes.map(([, bearing]) => bearing),
        } : null;
    }

    /**
     * The offer a pick's options are read from: the target it names, or, for
     * a spell aimed at a hex, the first the menu offers, since the menu's
     * casts of one spell differ only in whom they name.
     */
    function offerOf(row, pick) {
        return pick.hex
            ? openOffers(row)[0] : row.offers.find(({ key }) => key === pick.target);
    }

    /**
     * The option that puts as much mana into ``offer`` as the one selected,
     * borrowed or not, so that moving the aim keeps the push; its plain cast
     * when nothing of this spell is selected; and null where only borrowing
     * pays for it and no amount is picked.
     * @param {object} row - the spell's row
     * @param {object} offer - the target picked
     * @param {number|null} selectedIndex
     * @returns {number|null}
     */
    function sameMana(row, offer, selectedIndex) {
        const selected = row.offers.flatMap(({ entries }) => entries)
            .find(({ index }) => index === selectedIndex);
        const entry = (selected && paidAlike(offer, selected.candidate)) || offer.plain;
        return entry ? entry.index : null;
    }

    /** The option of an offer that puts in what another cast did, if any. */
    const paidAlike = (offer, cast) => offer.entries.find(({ candidate }) => (
        (candidate.push_mana || 0) === (cast.push_mana || 0)
        && Boolean(candidate.borrow) === Boolean(cast.borrow)
    ));

    /**
     * The spell a pause's cast stage has open, with all the reader has
     * settled about it, to be looked for on the menu of a later one (#365).
     *
     * @param {object|null} pause - the pending payload
     * @param {object} stage - the panel's ``castOpen``, ``castPick``,
     *     ``selectedIndex``, ``destination`` and ``pickingShift``
     * @returns {{combatantId: number, pick: object, spell: string, name:
     *     string, cast: object|null, destination: number[]|null,
     *     pickingShift: boolean}|null} whose it is, what is picked
     *     (:func:`castPickOf`), the spell's and its target's names, the
     *     option selected, the hex of the Shift before it, and whether the
     *     board was turned to that; null when no spell is open, or it is nobody's the
     *     viewer plays
     */
    function heldCast(pause, stage) {
        if (!pause || !pause.is_you || !stage.castOpen) { return null; }
        const rows = castRows(
            pause.magic, splitCastCandidates(pause.candidates, pause.magic)
        );
        const pick = castPickOf(rows, stage);
        const row = rows.find(({ key }) => key === pick.row);
        if (!row) { return null; }
        const offer = pick.target && offerOf(row, pick);
        return {
            combatantId: pause.combatant_id,
            pick,
            spell: row.spell.name,
            name: offer ? offer.target.target_name : '',
            cast: stage.selectedIndex === null ? null : pause.candidates[stage.selectedIndex],
            destination: stage.destination,
            pickingShift: stage.pickingShift,
        };
    }

    /**
     * The held spell on the menu as it now is: what of it may still be had,
     * and, when some of it may not, a sentence that says so (#365). Nothing
     * is put in the place of what is lost, so nobody casts at a figure or a
     * hex they did not choose.
     *
     * @param {Object<string, string>} words - the panel's words (#94)
     * @param {object} pause - the pending payload
     * @param {object} held - :func:`heldCast`
     * @returns {{castPick: object|null, selectedIndex: number|null, castLost:
     *     string, destination: number[]|null, pickingShift: boolean}} for the
     *     panel, ``castLost`` empty when all of it holds
     */
    function castStillHeld(words, pause, held) {
        const { magic, candidates } = pause;
        const { destination: wanted = null, pick } = held;
        const option = shiftsOf(castRows(
            magic, splitCastCandidates(candidates, magic)
        ).find(({ key }) => key === pick.row), pick);
        const destination = wanted && option
            && option.destinations.some((hex) => sameHex(hex, wanted)) ? wanted : null;
        const still = aimStillHeld(
            words, pauseFrom(pause, destination), held, Boolean(destination)
        );
        if (!still.castPick) { return { ...still, destination: null, pickingShift: false }; }
        return {
            ...still,
            destination,
            pickingShift: Boolean(held.pickingShift && option),
            castLost: [wanted && !destination ? filledWords(words.shift_gone) : '', still.castLost]
                .filter(Boolean).join(' '),
        };
    }

    /**
     * The same for all but the Shift, which comes before the cast.
     * @param {Object<string, string>} words - the panel's words (#94)
     * @param {object} pause - the pending payload, read from the hex the spell
     *     would be cast from (:func:`pauseFrom`)
     * @param {object} held - :func:`heldCast`
     * @param {boolean} shifted - whether that is the hex of a Shift, which may
     *     be what loses the aim
     * @returns {{castPick: object|null, selectedIndex: number|null, castLost:
     *     string}}
     */
    function aimStillHeld(words, pause, { pick, spell, name, cast }, shifted) {
        const { magic, candidates } = pause;
        const rows = castRows(magic, splitCastCandidates(candidates, magic));
        const row = rows.find(({ key }) => key === pick.row);
        if (!row || !openOffers(row).length) {
            return {
                castPick: null, selectedIndex: null,
                castLost: filledWords(words.cast_lost, { spell }),
            };
        }
        const unaimed = { ...NO_CAST_PICK, row: row.key };
        const { aim } = magic;
        const takesHex = Boolean(aim) && row.spell.area !== null;
        if (pick.hex && !(takesHex && aim.hexes.some(({ hex }) => sameHex(hex, pick.hex)))) {
            return {
                castPick: unaimed, selectedIndex: null,
                castLost: filledWords(
                    shifted ? words.shift_hex_lost : words.hex_lost, { spell }
                ),
            };
        }
        const offer = pick.hex || pick.target ? offerOf(row, pick) : null;
        if (pick.target && !(offer && offer.entries.length)) {
            return {
                castPick: unaimed, selectedIndex: null,
                castLost: filledWords(
                    offer && offer.leftBehind
                        ? words.shift_target_lost : words.target_lost,
                    { spell, name }
                ),
            };
        }
        // Where the figure was pressed, only while it still stands there.
        const at = offer && pick.at && takesHex && aim.hexes.some((entry) => (
            sameHex(entry.hex, pick.at) && entry.target_id === offer.target.target_id
        )) ? pick.at : null;
        const castPick = { ...pick, at };
        if (!cast) {
            // Aimed, and waiting for its mana to be borrowed: if the pool now
            // pays for it, it is chosen, as naming the target would choose it.
            const paid = offer && offer.plain;
            return { castPick, selectedIndex: paid ? paid.index : null, castLost: '' };
        }
        const entry = paidAlike(offer, cast);
        return {
            castPick,
            selectedIndex: entry ? entry.index : null,
            castLost: entry ? '' : filledWords(words.mana_lost, { spell }),
        };
    }

    /**
     * What a spell would strike landing where it is aimed, as the server
     * worked it out for the board as it stands (#368).
     *
     * @param {object} aim - the payload's ``magic.aim``
     * @param {object} spell - the stage's spell, its ``area`` in ``aim``
     * @param {{enemy: number}|{hex: number[]}} aimed - the enemy named, whom
     *     the spell follows, or the hex
     * @returns {{hex: number[], edge: number[][], full: number[], share:
     *     number[], line: string, own: boolean}} where it lands, the hexes
     *     that take a share, the figures struck in full and by a share, the
     *     server's sentence, empty for a spell that strikes only the enemy
     *     named, and whether the caster's own side is struck
     */
    function landingAt(aim, spell, aimed) {
        const area = aim.areas[spell.area];
        const struck = aimed.hex
            ? { hex: aimed.hex, ...area.struck[hexKey(aimed.hex)] }
            : area.followed[aimed.enemy];
        const { hex, full = [], edge: share = [], line = area.nobody, own = false } = struck;
        return {
            hex, full, share, line, own,
            edge: area.edge.map(([q, r]) => [hex[0] + q, hex[1] + r]),
        };
    }

    /**
     * The aiming of the spell the cast stage has open, or null when none is
     * open or it takes no hex.
     *
     * @param {object|null} magic - the pending payload's ``magic``
     * @param {Array} rows - :func:`castRows`
     * @param {object} pick - :func:`castPickOf`
     * @returns {{aim: object, row: object, pick: object, offer: object|undefined,
     *     entry: object|undefined, landing: object|null, cursor: number[],
     *     names: function, landingOn: function}|null} the spell's row and
     *     pick; the target or the hex's entry it is aimed at; what it would
     *     strike there; the hex the aim moves on from; the offer a press on
     *     an entry names, if any; and what the spell would strike after one
     */
    function aimingOf(magic, rows, pick) {
        const row = rows.find(({ key }) => key === pick.row);
        if (!row || row.spell.area === null || !magic.aim) { return null; }
        const { aim } = magic;
        const offer = pick.hex ? undefined : offerOf(row, pick);
        const entry = pick.hex
            ? aim.hexes.find(({ hex }) => sameHex(hex, pick.hex)) : undefined;
        const landingOf = (aimed) => landingAt(aim, row.spell, aimed);
        const landing = (named, { hex }) => landingOf(
            named ? { enemy: named.target.target_id } : { hex }
        );
        const names = ({ target_id: id }) => (pick.byHex || id === null
            ? undefined : openOffers(row).find(({ target }) => target.target_id === id));
        const landed = offer || entry ? landing(offer, entry || {}) : null;
        const firstFoe = aim.hexes.find(({ target_id: id }) => id !== null);
        return {
            aim, row, pick, offer, entry, names, landingOf,
            landing: landed,
            landingOn: (at) => landing(names(at), at),
            cursor: pick.at || (landed && landed.hex) || (firstFoe || aim.hexes[0]).hex,
        };
    }

    /**
     * The pick a press on one of the board's hexes makes: the enemy there,
     * whom the spell then follows, or else the hex.
     * @param {object} aiming - :func:`aimingOf`
     * @param {object} entry - one of the payload's ``aim.hexes``
     * @param {object|undefined} named - the offer the press names, if any
     * @returns {object} as :func:`castPickOf` writes it
     */
    function pickAt({ row, pick: { byHex } }, entry, named) {
        return named
            ? { ...NO_CAST_PICK, row: row.key, target: named.key, at: entry.hex }
            : { ...NO_CAST_PICK, row: row.key, hex: entry.hex, byHex };
    }

    /**
     * What the open spell still needs, or where it is aimed and whom it would
     * strike there, for the line before the button that takes it (#365,
     * #368). Who it strikes is the server's sentence, for the board as it
     * stands.
     *
     * @param {Object<string, string>} words - the panel's words (#94)
     * @param {Array} rows - :func:`castRows`
     * @param {object} pick - :func:`castPickOf`
     * @param {object|null} aiming - :func:`aimingOf`
     * @param {boolean} pickingShift - whether the board is turned to the
     *     Shift, so that no hex on it can be aimed at
     * @returns {{text: string, own: boolean}|null} null for a spell that is
     *     open at the one figure it may go on, or at a friend
     */
    function castNoteOf(words, rows, pick, aiming, pickingShift) {
        if (!pick.row) { return null; }
        if (!pick.target && !pick.hex) {
            return {
                text: filledWords(
                    aiming && !pickingShift ? words.pick_aim : words.pick_target
                ),
                own: false,
            };
        }
        if (!aiming || !aiming.landing) { return null; }
        const { landing, offer, entry } = aiming;
        return {
            text: entry
                ? hexNote(words, entry, landing) : figureNote(words, offer, landing),
            own: landing.own,
        };
    }

    /** Where a spell aimed at a hex goes, and whom it would strike there. */
    const hexNote = (words, entry, { line: strikes }) => (
        filledWords(words.aimed_hex, { at: entry.at, strikes })
    );

    /** The same for one that follows a figure. */
    function figureNote(words, offer, { line: strikes }) {
        const name = offer.target.target_name;
        return strikes
            ? filledWords(words.aimed_figure_burst, { name, strikes })
            : filledWords(words.aimed_figure, { name });
    }

    /** How many of a spell's longest lines are tried for the room they take. */
    const LONGEST_NOTES = 6;

    /**
     * The longest lines the open spell could have, wherever it were aimed:
     * the room kept for the one it has (:func:`castWords`), so that an aim
     * moves neither the board nor the buttons from under the pointer.
     *
     * @param {Object<string, string>} words - the panel's words (#94)
     * @param {object|null} aiming - :func:`aimingOf`
     * @returns {string[]} none for a spell that is not aimed
     */
    function longestNotes(words, aiming) {
        if (!aiming) { return []; }
        const { aim, row, landingOf } = aiming;
        const lines = aim.hexes
            .map((entry) => hexNote(words, entry, landingOf({ hex: entry.hex })))
            .concat(openOffers(row).map((offer) => figureNote(
                words, offer, landingOf({ enemy: offer.target.target_id })
            )));
        return Array.from(new Set(lines))
            .sort((one, other) => other.length - one.length)
            .slice(0, LONGEST_NOTES);
    }

    /**
     * One spell on the cast stage: cast by its recipe, or as a True cast
     * (tarmar-studio #208), which wears the panel's mark for one. Every word
     * of the row is the server's (#263).
     *
     * Pressing it opens it (#365): whom it goes on or at, a button each, with
     * the push and borrowing controls the menu gives that target. A spell
     * with one target the caster can pay for has it named already. One that
     * may be aimed at a hex has a button for that besides, which leads to the
     * board; the board takes the aim whether it is pressed or not.
     *
     * @param {Object<string, string>} words - the panel's words (#94)
     * @param {object} row - :func:`castRows`
     * @param {object} pick - :func:`castPickOf`
     * @param {object|null} aim - the payload's ``magic.aim``
     * @param {number} aiPick - the AI's pick on the menu
     * @param {object} opts - the panel's options (``selectedIndex``,
     *     ``onSelect``, ``onCastPick``, ``onGoToBoard``, ``pickingShift``,
     *     ``onBoardAims``, ``onGoToShifts``)
     * @returns {HTMLElement} the row's button, or, open, the group holding it
     *     and its controls
     */
    function buildCastRow(words, row, pick, aim, aiPick, opts) {
        const { spell } = row;
        const open = openOffers(row);
        const opened = pick.row === row.key;
        // What the caster pays and needs is the same at most targets: the row
        // says the first it may go at, and a target that differs its own.
        // With the whole spell closed by the Shift picked, that is the reason
        // to give, whatever keeps the spell off anyone else.
        const closedByShift = open.length ? undefined
            : row.offers.find(({ leftBehind }) => leftBehind);
        const { target: typical } = open[0] || closedByShift || row.offers[0];
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'turn-spell';
        button.dataset.focusKey = `${SPELL_FOCUS}${row.key}`;
        button.disabled = !open.length;
        // A row with nothing to choose under it is the choice itself.
        const takesHex = Boolean(aim) && spell.area !== null;
        const hasChoices = row.offers.length > 1 || takesHex
            || open.some(({ pushes, borrows }) => pushes.length || borrows.length);
        button.setAttribute(
            hasChoices ? 'aria-expanded' : 'aria-pressed', opened ? 'true' : 'false'
        );
        appendNameAndCost(button, spell.name, typical.cost);

        if (spell.true_cast) {
            button.classList.add('turn-true-cast');
            const mark = document.createElement('span');
            mark.className = 'turn-spell-true';
            mark.textContent = filledWords(words.true_cast_tag);
            button.appendChild(mark);
        }
        const isAiPick = ({ entries }) => entries.some(({ index }) => index === aiPick);
        if (open.some(isAiPick)) { button.appendChild(aiPickTag(words)); }

        // A cast pressing a countered spell again (tarmar-engine #31): the
        // engine marks every copy of it, and the server's line says so. One
        // countered at a hex is pressed there (#365), which no copy names.
        const pressingAt = (offer) => offer.entries
            .find(({ candidate }) => candidate.escalate);
        const pressing = open.map(pressingAt).find(Boolean);
        const pressedHex = aim && spell.area !== null && aim.pressed
            && aim.pressed.key === spell.key
            ? aim.hexes.find(({ hex }) => sameHex(hex, aim.pressed.hex)) : undefined;
        if (pressing || pressedHex) {
            button.classList.add('is-escalation');
            const escalation = document.createElement('span');
            escalation.className = 'turn-spell-escalate';
            escalation.textContent = (pressing && pressing.candidate.plain)
                || filledWords(words.presses_again);
            button.appendChild(escalation);
        }
        button.appendChild(stageRowNote(words, closedByShift
            ? { ...typical, reason: filledWords(words.shift_closes) } : typical,
        !typical.castable));
        const take = (wanted) => opts.onCastPick(
            wanted, sameMana(row, offerOf(row, wanted), opts.selectedIndex)
        );
        const named = (offer) => ({ ...NO_CAST_PICK, row: row.key, target: offer.key });
        button.addEventListener('click', () => {
            if (opened) {
                opts.onCastPick(null, null);
            } else if (open.length === 1) {
                take(named(open[0]));
            } else {
                opts.onCastPick({ ...NO_CAST_PICK, row: row.key }, null);
            }
        });
        if (!opened) { return button; }

        const controls = document.createElement('div');
        controls.className = 'turn-spell-controls';
        if (row.offers.length > 1 || takesHex) {
            const choices = row.offers.map((offer) => {
                const { target } = offer;
                const blocked = !offer.entries.length;
                const details = ['cost', 'note']
                    .filter((part) => !blocked && target[part] !== typical[part])
                    .map((part) => target[part]);
                if (blocked) {
                    details.push(target.reason || filledWords(words.not_castable));
                } else if (pressingAt(offer)) {
                    details.push(filledWords(words.presses_again));
                }
                return {
                    focusKey: `${CAST_TARGET_FOCUS}${offer.key}`,
                    candidate: target,
                    pressed: !pick.hex && pick.target === offer.key,
                    aiPicked: isAiPick(offer),
                    disabled: blocked,
                    details,
                    onPick: () => take(named(offer)),
                };
            });
            const targets = buildFigureChoices(words, choices, {
                label: filledWords(words.cast_target_label),
                group: filledWords(words.cast_target_group, { spell: spell.name }),
            });
            if (takesHex) {
                appendHexChoices(targets, words, {
                    aimedAt: pick.hex
                        ? aim.hexes.find(({ hex }) => sameHex(hex, pick.hex)) : undefined,
                    pressedHex,
                    byHex: pick.byHex,
                    pickingShift: Boolean(opts.pickingShift),
                    onPress: () => take({ ...NO_CAST_PICK, row: row.key, hex: pressedHex.hex }),
                    onGoToBoard: () => { if (opts.onGoToBoard) { opts.onGoToBoard(); } },
                });
            }
            controls.appendChild(targets);
        }
        if (takesHex && shiftsOf(row, pick)) {
            controls.appendChild(buildBoardControl(words, spell, opts));
        }
        const offer = offerOf(row, pick);
        if (offer) {
            // The AI picked a figure; a hex in its place is the player's own.
            const tagged = pick.hex ? -1 : aiPick;
            // With no amount picked, as when the one picked is gone from the
            // menu, the control is there to pick even if "None" is all it has.
            if (offer.pushes.length || (offer.plain && opts.selectedIndex == null)) {
                controls.appendChild(buildPushControl(
                    words, { name: spell.name, channel: offer.target.channel },
                    offer.plain, offer.pushes, tagged, opts
                ));
            }
            if (offer.borrows.length) {
                controls.appendChild(buildBorrowControl(
                    words, spell, offer.borrows, tagged, opts
                ));
            }
        }
        const group = document.createElement('div');
        group.className = 'turn-spell-group';
        group.appendChild(button);
        if (controls.childElementCount) { group.appendChild(controls); }
        return group;
    }

    /**
     * The choices after a spell's targets: the hex its countered cast stands
     * at (tarmar-engine #31), and the hex aimed at, which reads "A hex" until
     * one is and leads to the board either way. Once that is pressed the
     * board aims at hexes alone, and a line says so.
     *
     * @param {HTMLElement} targets - the targets' group
     * @param {Object<string, string>} words - the panel's words (#94)
     * @param {{aimedAt: object|undefined, pressedHex: object|undefined,
     *     byHex: boolean, pickingShift: boolean, onPress: function,
     *     onGoToBoard: function}} hexes - the payload's entries for the two
     *     hexes, whether the board aims at hexes alone, whether it is turned
     *     to the Shift and aims at nothing, and what each button does
     */
    function appendHexChoices(
        targets, words, { aimedAt, pressedHex, byHex, pickingShift, onPress, onGoToBoard }
    ) {
        const add = (focusKey, text, pressed, onPick) => {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'turn-craft-target-figure turn-cast-hex';
            button.dataset.focusKey = focusKey;
            button.setAttribute('aria-pressed', pressed ? 'true' : 'false');
            button.textContent = text;
            button.addEventListener('click', onPick);
            targets.appendChild(button);
            return button;
        };
        const atPressed = Boolean(pressedHex) && aimedAt === pressedHex;
        if (pressedHex) {
            const again = add(
                PRESSED_HEX_FOCUS, pressedHex.name, atPressed, onPress
            );
            appendDetail(again, filledWords(words.presses_again));
        }
        const elsewhere = aimedAt && !atPressed ? aimedAt : null;
        add(
            CAST_HEX_FOCUS,
            elsewhere ? elsewhere.name : filledWords(words.cast_hex),
            Boolean(elsewhere) || (byHex && !aimedAt), onGoToBoard
        );
        if (byHex && !pickingShift) {
            const note = document.createElement('span');
            note.className = 'turn-cast-hex-only';
            note.textContent = filledWords(words.cast_hex_only);
            targets.appendChild(note);
        }
    }

    /**
     * What a press on the board does while the open spell has both an aim and
     * a Shift to choose (#365): it aims, as it opens, or picks the hex the
     * caster moves to first, which leads to the board.
     *
     * @param {Object<string, string>} words - the panel's words (#94)
     * @param {object} spell - the stage's spell
     * @param {object} opts - the panel's ``pickingShift``, ``onBoardAims`` and
     *     ``onGoToShifts``
     * @returns {HTMLDivElement}
     */
    function buildBoardControl(words, spell, opts) {
        const control = document.createElement('div');
        control.className = 'turn-board-press';
        control.setAttribute('role', 'group');
        control.setAttribute('aria-label', filledWords(words.board_press));
        const label = document.createElement('span');
        label.className = 'turn-board-press-label';
        label.textContent = filledWords(words.board_press);
        control.appendChild(label);
        const add = (focusKey, text, pressed, onPick) => {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'turn-board-press-choice';
            button.dataset.focusKey = focusKey;
            button.setAttribute('aria-pressed', pressed ? 'true' : 'false');
            button.textContent = text;
            button.addEventListener('click', () => { if (onPick) { onPick(); } });
            control.appendChild(button);
        };
        const picking = Boolean(opts.pickingShift);
        add(
            `${BOARD_FOCUS}aims`, filledWords(words.board_aims, { spell: spell.name }),
            !picking, opts.onBoardAims
        );
        add(BOARD_SHIFTS_FOCUS, filledWords(words.board_shifts), picking, opts.onGoToShifts);
        return control;
    }

    /** A target's own words under its name: what it costs, or why it is out. */
    function appendDetail(button, text) {
        const detail = document.createElement('span');
        detail.className = 'turn-target-detail';
        detail.textContent = text;
        // The space keeps the two apart in the button's name.
        button.append(' ', detail);
    }

    /**
     * The figures a choice may name, one pressable button each: for a craft
     * action (tarmar-engine #77), of a working about to be begun and of the
     * craft that stands, and for a spell (#365). A craft action that names
     * nobody says so in the panel's words.
     *
     * @param {Object<string, string>} words - the panel's words (#94)
     * @param {Array<{focusKey: string, candidate: object, pressed: boolean,
     *     aiPicked: boolean, disabled: (boolean|undefined), details:
     *     (string[]|undefined), onPick: function}>} choices - each figure's
     *     button: the menu option (or stage row) whose ``target_id`` and
     *     ``target_name`` it reads, whether it is the one named now, whether
     *     the AI would name it, whether it may not be named, what else it
     *     says, and what pressing it does
     * @param {{label: string, group: string}} [said] - the words before the
     *     buttons and the group's accessible name, a craft action's unless
     *     given
     * @returns {HTMLDivElement}
     */
    function buildFigureChoices(words, choices, said = {
        label: filledWords(words.craft_target_label),
        group: filledWords(words.craft_target_group),
    }) {
        const targets = document.createElement('div');
        targets.className = 'turn-craft-target';
        targets.setAttribute('role', 'group');
        targets.setAttribute('aria-label', said.group);
        const label = document.createElement('span');
        label.className = 'turn-craft-target-label';
        label.textContent = said.label;
        targets.appendChild(label);
        choices.forEach((choice) => {
            const figure = document.createElement('button');
            figure.type = 'button';
            figure.className = 'turn-craft-target-figure';
            figure.dataset.target = figureKey(choice.candidate.target_id);
            figure.dataset.focusKey = choice.focusKey;
            figure.setAttribute('aria-pressed', choice.pressed ? 'true' : 'false');
            figure.textContent = choice.candidate.target_name
                || filledWords(words.craft_no_figure);
            figure.disabled = Boolean(choice.disabled);
            if (choice.aiPicked) { figure.append(' ', aiPickTag(words)); }
            (choice.details || []).forEach((detail) => appendDetail(figure, detail));
            figure.addEventListener('click', () => {
                if (!choice.pressed) { choice.onPick(); }
            });
            targets.appendChild(figure);
        });
        return targets;
    }

    /**
     * The continuation of the craft that stands on the figure choosing
     * (tarmar-engine #77, tarmar-studio #208): one option of the menu,
     * naming the working and which of its turns this is, in the server's
     * words (``magic.craft.standing``).
     *
     * Each craft action names the working's figure anew, so the menu holds
     * the continuation once per figure it may name. Pressing the option
     * takes the one naming the figure the craft's latest action named, or
     * the menu's first when that figure is no longer offered; with several
     * to name, each has a button beneath, the one named pressed.
     *
     * @param {object} standing - the pending payload's
     *     ``magic.craft.standing``
     * @param {Array<{candidate: object, index: number}>} continuation - the
     *     menu's continuations, one per figure (:func:`splitCastCandidates`)
     * @param {number} aiPick - the AI's pick on the menu
     * @param {object} opts - the panel's options (``words``,
     *     ``selectedIndex``, ``onSelect``)
     * @param {{buildOption: function, tagAiPick: function}} rows - the turn
     *     panel's own row builders
     * @returns {HTMLElement} the option, or the group holding it and its
     *     figures
     */
    function buildContinuation(standing, continuation, aiPick, opts, rows) {
        const words = opts.words;
        const selected = continuation.find((entry) => entry.index === opts.selectedIndex);
        const shown = selected
            || continuation.find(({ candidate }) => figureKey(candidate.target_id)
                === figureKey(standing.target_id))
            || continuation[0];
        const several = continuation.length > 1;
        const option = rows.buildOption(
            shown.candidate,
            shown.candidate.name,
            filledWords(words.advice, {
                score: scoreText(shown.candidate), rationale: shown.candidate.rationale,
            }),
            Boolean(selected),
            'craft-continue',
            // With one figure to name the menu's own line names it; with
            // several the craft's line stands, and the figures are beneath.
            {
                plain: several ? standing.line : (shown.candidate.plain || standing.line),
                cost: shown.candidate.cost,
            }
        );
        option.classList.add('turn-option-craft');
        option.dataset.working = standing.key;
        if (continuation.some(({ index }) => index === aiPick)) { rows.tagAiPick(option); }
        option.addEventListener('click', () => {
            if (opts.onSelect) { opts.onSelect(shown.index); }
        });
        if (!several) { return option; }
        const group = document.createElement('div');
        group.className = 'turn-craft-continuation';
        group.appendChild(option);
        group.appendChild(buildFigureChoices(words, continuation.map((entry) => ({
            focusKey: `continue-target-${entry.index}`,
            candidate: entry.candidate,
            pressed: entry.index === opts.selectedIndex,
            aiPicked: entry.index === aiPick,
            onPick: () => { if (opts.onSelect) { opts.onSelect(entry.index); } },
        }))));
        return group;
    }

    /**
     * The menu's castings of one kind with the casts keyed as the stage's
     * rows are (:func:`castKey`).
     * @param {{casts: Array, pushes: Map, borrows: Map}} castings
     * @returns {{casts: Map, pushes: Map, borrows: Map}}
     */
    function castingsByKey(castings) {
        return {
            casts: new Map(castings.casts.map((entry) => [
                castKey(entry.candidate.spell_key, entry.candidate.target_id),
                entry,
            ])),
            pushes: castings.pushes,
            borrows: castings.borrows,
        };
    }

    /**
     * Which working the craft control has open, and which of its rows (the
     * working at one figure): the selected option's, while that is a craft
     * the menu offers to begin; the reader's own pick of a tier whose figure
     * is still to be named (``opts.craftPick``), while nothing is selected;
     * and none while anything else is.
     *
     * @param {Array<{candidate: object, index: number}>} craftEntries - every
     *     craft the menu offers to begin, its copies included
     * @param {object} opts - the panel's options (``selectedIndex``,
     *     ``craftPick``)
     * @returns {{working: string|null, row: string|null}}
     */
    function craftPickOf(craftEntries, opts) {
        if (opts.selectedIndex == null) {
            return opts.craftPick || { working: null, row: null };
        }
        const selected = craftEntries.find((entry) => entry.index === opts.selectedIndex);
        if (!selected) { return { working: null, row: null }; }
        return {
            working: selected.candidate.spell_key,
            row: castKey(selected.candidate.spell_key, selected.candidate.target_id),
        };
    }

    /**
     * The craft control on a True mage's cast stage (tarmar-engine #77,
     * tarmar-studio #208): each effect the menu offers a working of, a card
     * per tier with the mana, the turns and the drain the server wrote for
     * it, and, for the tier picked, the figure it names and the push and
     * borrowing controls the menu gives it. Every working here is one the
     * menu offers this figure, a working a Game Master granted it included
     * and marked; a grant that waits on Channel has no card, and says so in
     * the server's sentence, which is all the control draws when the menu
     * offers no working to begin.
     *
     * A tier of a working that names one figure, or none, is one option of
     * the menu, so picking it selects that option. A tier that may name
     * several is picked first and its figure after: nothing is selected, and
     * the confirm stays gated, until the reader names one.
     *
     * @param {Object<string, string>} words - the panel's words (#94)
     * @param {object} craft - the pending payload's ``magic.craft``
     * @param {{casts: Array, pushes: Map, borrows: Map}} crafts - the crafts
     *     the menu offers to begin
     * @param {number} aiPick - the AI's pick on the menu
     * @param {object} opts - the panel's options (``selectedIndex``,
     *     ``craftPick``, ``onSelect``, ``onCraftPick``)
     * @returns {HTMLElement|null} the control, or null with nothing to draw
     */
    function buildCraftControl(words, craft, crafts, aiPick, opts) {
        const rows = craft.workings || [];
        const waiting = (craft.granted || []).filter((grant) => grant.waits_on_channel);
        if (!rows.length && !waiting.length) { return null; }
        const offered = castingsByKey(crafts);
        const craftEntries = everyCasting(crafts);
        const pick = craftPickOf(craftEntries, opts);
        const granted = new Set((craft.granted || []).map((grant) => grant.key));

        const control = document.createElement('div');
        control.className = 'turn-craft';
        control.setAttribute('role', 'group');
        control.setAttribute('aria-label', filledWords(words.craft_group));
        // The label stands over the tiers. With none to begin (a craft
        // stands, or the caster can pay for none) and a grant waiting, the
        // control is the waiting note alone.
        if (rows.length) {
            const label = document.createElement('span');
            label.className = 'turn-craft-label';
            label.textContent = (craft.tier_cap === null || craft.tier_cap === undefined)
                ? filledWords(words.craft_label_uncapped, { skill: craft.skill })
                : filledWords(
                    words.craft_label, { skill: craft.skill, tier_cap: craft.tier_cap }
                );
            control.appendChild(label);
        }

        // The rows by effect and then by working, each in the menu's order.
        const effects = new Map();
        rows.forEach((row) => {
            if (!effects.has(row.effect)) {
                effects.set(row.effect, { label: row.effect_label, workings: new Map() });
            }
            const workings = effects.get(row.effect).workings;
            if (!workings.has(row.key)) { workings.set(row.key, []); }
            workings.get(row.key).push(row);
        });
        /** The row's craft paid from the pool, nothing pushed, if the menu holds one. */
        const plainOf = (row) => offered.casts.get(castKey(row.key, row.target_id));

        /**
         * What the tier picked opens, beneath its effect's tiers: the figure
         * it names, wherever it names any; what the craft costs as the server
         * wrote it for the option selected, its mana, its turns and its
         * drain; and the push and the borrowing the menu gives it.
         */
        function buildPicked(pickedRows) {
            const opened = document.createElement('div');
            opened.className = 'turn-craft-picked';
            if (pickedRows.some((row) => figureKey(row.target_id) !== '')) {
                opened.appendChild(buildFigureChoices(words, pickedRows.map((row) => {
                    const rowKey = castKey(row.key, row.target_id);
                    const plain = plainOf(row);
                    // Whichever of the row's options the menu holds names its figure.
                    const offer = [plain].concat(
                        crafts.pushes.get(rowKey) || [], crafts.borrows.get(rowKey) || []
                    ).find(Boolean);
                    return {
                        focusKey: `${CRAFT_FIGURE_FOCUS}${rowKey}`,
                        candidate: offer ? offer.candidate : row,
                        pressed: pick.row === rowKey,
                        aiPicked: craftEntries.some(({ candidate, index }) => index === aiPick
                            && castKey(candidate.spell_key, candidate.target_id) === rowKey),
                        onPick: () => {
                            if (opts.onCraftPick) {
                                opts.onCraftPick(
                                    { working: row.key, row: rowKey }, plain ? plain.index : null
                                );
                            }
                        },
                    };
                })));
            }
            const pickedRow = pickedRows.find(
                (row) => castKey(row.key, row.target_id) === pick.row
            );
            if (pickedRow) {
                const plain = plainOf(pickedRow);
                const copies = (plain && crafts.pushes.get(pick.row)) || [];
                const borrowing = crafts.borrows.get(pick.row) || [];
                if (plain && plain.index === opts.selectedIndex && plain.candidate.cost) {
                    const cost = document.createElement('span');
                    cost.className = 'turn-craft-cost';
                    cost.textContent = filledWords(words.costs, { cost: plain.candidate.cost });
                    opened.appendChild(cost);
                }
                if (copies.length) {
                    opened.appendChild(buildPushControl(
                        words, pickedRow, plain, copies, aiPick, opts
                    ));
                }
                if (borrowing.length) {
                    opened.appendChild(buildBorrowControl(
                        words, pickedRow, borrowing, aiPick, opts
                    ));
                }
            }
            return opened;
        }

        effects.forEach((effect, effectKey) => {
            const line = document.createElement('div');
            line.className = 'turn-craft-effect';
            line.dataset.effect = effectKey;
            line.setAttribute('role', 'group');
            line.setAttribute('aria-label', effect.label);
            const effectName = document.createElement('span');
            effectName.className = 'turn-craft-effect-name';
            effectName.textContent = effect.label;
            line.appendChild(effectName);
            effect.workings.forEach((workingRows, workingKey) => {
                // What a tier costs is its caster's to pay, whoever it names.
                const row = workingRows[0];
                const picked = pick.working === workingKey;
                const tier = document.createElement('button');
                tier.type = 'button';
                tier.className = 'turn-craft-tier';
                tier.dataset.working = workingKey;
                tier.dataset.focusKey = `${CRAFT_TIER_FOCUS}${workingKey}`;
                tier.setAttribute('aria-pressed', picked ? 'true' : 'false');
                appendNameAndCost(
                    tier, filledWords(words.craft_tier, { tier: row.tier }), row.cost
                );
                if (granted.has(workingKey)) {
                    const mark = document.createElement('span');
                    mark.className = 'turn-craft-granted';
                    mark.textContent = filledWords(words.craft_granted);
                    tier.appendChild(mark);
                }
                if (craftEntries.some(({ candidate, index }) => index === aiPick
                        && candidate.spell_key === workingKey)) {
                    tier.appendChild(aiPickTag(words));
                }
                // A tier only borrowing pays for says what it lacks.
                tier.appendChild(stageRowNote(words, row, !row.castable));
                tier.addEventListener('click', () => {
                    if (!opts.onCraftPick) { return; }
                    if (picked) {
                        opts.onCraftPick(null, null);
                    } else if (workingRows.length === 1) {
                        const only = plainOf(row);
                        opts.onCraftPick(
                            { working: workingKey, row: castKey(row.key, row.target_id) },
                            only ? only.index : null
                        );
                    } else {
                        opts.onCraftPick({ working: workingKey, row: null }, null);
                    }
                });
                line.appendChild(tier);
            });
            const pickedRows = effect.workings.get(pick.working);
            if (pickedRows) { line.appendChild(buildPicked(pickedRows)); }
            control.appendChild(line);
        });

        waiting.forEach((grant) => {
            const waits = document.createElement('p');
            waits.className = 'turn-craft-waits';
            waits.dataset.working = grant.key;
            waits.textContent = grant.note;
            control.appendChild(waits);
        });
        return control;
    }

    /**
     * The spell stage a declared cast opens: the caster's pool, then their
     * whole known hand. A spell the server marked uncastable renders
     * disabled with its reason, so a wizard sees why Lightning Bolt is out
     * of reach instead of wondering where it went. The stand-down button
     * ends the declaration without spending the turn.
     *
     * Every word of a row comes from the server (#263): its name, what the
     * cast costs, and what it needs to land. The page knows only that a
     * caster has a named pool and some rows — which is what lets one stage
     * serve Tarmar's mana and classic's ST without printing either
     * profile's numbers under the other's label.
     *
     * Each spell is one row, whomever it may go at (#365), and the one
     * pressed opens to ask (:func:`buildCastRow`). A True mage's stage goes
     * on (tarmar-studio #208): a row for each True cast the menu offers,
     * built as a recipe row is, and the craft control
     * (:func:`buildCraftControl`).
     *
     * @param {object} pending - the pending payload
     * @param {object} split - the menu's castings (:func:`splitCastCandidates`)
     * @param {{rows: Array, pick: object}} casting - the stage's rows
     *     (:func:`castRows`) and what it has open (:func:`castPickOf`)
     * @param {number} aiPick - the AI's pick on the menu
     * @param {object} opts - the panel's options
     */
    function buildCastStage(pending, split, { rows, pick }, aiPick, opts) {
        const words = opts.words;
        const stage = document.createElement('div');
        stage.className = 'turn-cast-stage';
        stage.setAttribute('role', 'group');
        stage.setAttribute('aria-label', filledWords(words.spells_group));

        const magic = pending.magic || emptyMagic(pending);
        const pool = document.createElement('p');
        pool.className = 'turn-cast-pool';
        // Mana borrowed and not paid back (tarmar-engine #28), as published.
        pool.textContent = filledWords(words.stage_pool, {
            pool: poolWords(words, magic, { owing: true }),
        });
        stage.appendChild(pool);

        rows.forEach((row) => {
            stage.appendChild(buildCastRow(words, row, pick, magic.aim, aiPick, opts));
        });
        const craftControl = magic.craft
            ? buildCraftControl(words, magic.craft, split.crafts, aiPick, opts) : null;
        if (craftControl) { stage.appendChild(craftControl); }

        const standDown = document.createElement('button');
        standDown.type = 'button';
        standDown.className = 'battle-button battle-button-quiet turn-cast-standdown';
        standDown.dataset.focusKey = 'cast-standdown';
        standDown.textContent = filledWords(words.stand_down);
        standDown.addEventListener('click', () => {
            if (opts.onCastClose) { opts.onCastClose(); }
        });
        stage.appendChild(standDown);
        return stage;
    }

    /**
     * The line an open spell has before the button that takes it
     * (:func:`castNoteOf`), marked when it would hurt the caster's own side.
     * @param {{text: string, own: boolean}} note
     * @returns {HTMLParagraphElement}
     */
    function castNoteLine(note) {
        const line = document.createElement('p');
        line.className = 'turn-cast-note' + (note.own ? ' is-own-side' : '');
        line.textContent = note.text;
        return line;
    }

    /**
     * What "Take this action" waits for while it cannot be pressed (#401), in
     * every case the open spell's own line (:func:`castNoteOf`) leaves out.
     * While a move is on its way the button says so itself.
     *
     * With the action chosen the line is met: unseen and unread, it keeps its
     * room, so that choosing does not move what is under the pointer.
     *
     * @param {Object<string, string>} words - the panel's words (#94)
     * @param {{rows: Array, pick: object}} casting - :func:`castRows` and
     *     :func:`castPickOf`
     * @param {object} crafts - the menu's workings (:func:`splitCastCandidates`)
     * @param {boolean} staged - whether the spells are open
     * @param {object} opts - the panel's options
     * @returns {{text: string, met: boolean}}
     */
    function needsOf(words, { rows, pick }, crafts, staged, opts) {
        const met = opts.selectedIndex != null;
        const line = (text) => ({ text, met });
        const toBorrow = (copies) => line(filledWords(words.needs_mana, {
            owed: Math.min(...copies.map(({ candidate }) => candidate.borrowed)),
        }));
        const row = staged && rows.find(({ key }) => key === pick.row);
        const offer = row && (pick.target || pick.hex) ? offerOf(row, pick) : undefined;
        if (offer && offer.plain) { return line(filledWords(words.needs_push)); }
        if (offer && offer.borrows.length) { return toBorrow(offer.borrows); }
        const craft = craftPickOf(everyCasting(crafts), opts);
        if (staged && craft.working) {
            const copies = (craft.row && crafts.borrows.get(craft.row)) || [];
            return copies.length
                ? toBorrow(copies) : line(filledWords(words.needs_target));
        }
        return line(filledWords(staged ? words.needs_spell : words.needs_action));
    }

    /** What of a half-made cast no longer holds (:func:`castStillHeld`). */
    function castLostLine(lost) {
        const line = document.createElement('p');
        line.className = 'turn-cast-lost';
        line.textContent = lost;
        return line;
    }

    /**
     * What is said of the open spell: what of it was lost, and where it is
     * aimed or what it still needs. The longest lines it could have are laid out in the same place, unseen and
     * unread (battle.css), so it has their room from the moment it opens.
     *
     * @param {string} lost - as :func:`castStillHeld` says it, or ""
     * @param {object|null} note - :func:`castNoteOf`
     * @param {string[]} longest - :func:`longestNotes`
     * @returns {HTMLElement|null} null when there is nothing to say
     */
    function castWords(lost, note, longest) {
        if (!lost && !note) { return null; }
        const room = document.createElement('div');
        room.className = 'turn-cast-room';
        longest.forEach((line) => {
            const unseen = document.createElement('span');
            unseen.className = 'turn-cast-unseen';
            unseen.setAttribute('aria-hidden', 'true');
            unseen.dataset.line = line;
            room.appendChild(unseen);
        });
        const said = document.createElement('div');
        said.className = 'turn-cast-said';
        if (lost) { said.appendChild(castLostLine(lost)); }
        if (note) { said.appendChild(castNoteLine(note)); }
        room.appendChild(said);
        return room;
    }

    /** The id of the line beneath the aim's steps that says why one is dimmed. */
    const AIM_CLOSED_ID = 'arena-aim-closed';

    /**
     * Beneath the board while a spell is aimed (#365), for a screen that has
     * no room for the board and the menu at once and a finger wider than a
     * hex: the line the menu has before its button, and a button to move the
     * aim one hex each way.
     *
     * @param {HTMLElement} bar - #arena-aim-bar
     * @param {Object<string, string>} words - the panel's words (#94)
     * @param {string} lost - what of the aim no longer holds
     *     (:func:`castStillHeld`), said here too, where it was being aimed
     * @param {{note: object, aiming: object, orientation: string, onAim:
     *     function}|null} aimed - the line (:func:`castNoteOf`), the aiming
     *     (:func:`aimingOf`) and what moving it to a hex does, or null when
     *     no spell is being aimed
     */
    function renderAimBar(bar, words, lost, aimed) {
        const active = document.activeElement;
        const held = bar.contains(active) ? active.dataset.focusKey : '';
        bar.textContent = '';
        bar.hidden = !aimed && !lost;
        const said = castWords(
            lost, aimed && aimed.note, longestNotes(words, aimed && aimed.aiming)
        );
        if (said) { bar.appendChild(said); }
        if (!aimed) { return; }
        const { aiming, orientation, onAim } = aimed;
        const steps = document.createElement('div');
        steps.className = 'arena-aim-steps';
        const [fromQ, fromR] = aiming.landing ? aiming.landing.hex : aiming.cursor;
        aiming.aim.steps.forEach(({ step: [q, r], name }) => {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'arena-aim-step';
            button.dataset.focusKey = `aim-step-${name}`;
            button.setAttribute(
                'aria-label', filledWords(words.aim_step, { direction: name })
            );
            const { x, y } = axialToPixel(q, r, orientation);
            const arrow = document.createElement('span');
            arrow.className = 'arena-aim-arrow';
            arrow.style.transform = `rotate(${Math.atan2(y, x).toFixed(3)}rad)`;
            arrow.textContent = '\u2192';
            button.appendChild(arrow);
            const next = [fromQ + q, fromR + r];
            const entry = aiming.aim.hexes.find(({ hex }) => sameHex(hex, next));
            // At the board's edge it keeps the keyboard, which it would lose
            // if it were disabled, and is described by the line that says why
            // it moves nothing (#405).
            if (entry) {
                button.addEventListener('click', () => onAim(entry));
            } else {
                button.setAttribute('aria-disabled', 'true');
                button.setAttribute('aria-describedby', AIM_CLOSED_ID);
            }
            steps.appendChild(button);
        });
        bar.appendChild(steps);
        if (steps.querySelector('[aria-disabled="true"]')) {
            const closed = document.createElement('p');
            closed.className = 'arena-aim-closed';
            closed.id = AIM_CLOSED_ID;
            closed.textContent = filledWords(words.aim_step_closed);
            bar.appendChild(closed);
        }
        const again = held ? elementByFocusKey(bar, held) : null;
        if (again) { again.focus({ preventScroll: true }); }
    }

    /**
     * What the selected option does with a hex (#819, #866): pick one on
     * the board, or leave it and the option makes its own move. The words
     * and which hexes are legal are both the server's (#94).
     */
    function buildDestinationNote(selected, opts) {
        const words = opts.words;
        const note = document.createElement('div');
        note.className = 'turn-destination';
        const line = document.createElement('p');
        line.className = 'turn-destination-line';
        if (opts.destination) {
            line.textContent = filledWords(words.moving_to, {
                bearing: hexBearing(selected, opts.destination),
            });
        } else {
            line.textContent = filledWords(words.pick_hex, {
                count: selected.destinations.length,
            });
        }
        note.appendChild(line);
        if (opts.destination) {
            const clear = document.createElement('button');
            clear.type = 'button';
            clear.className = 'battle-button battle-button-quiet turn-destination-clear';
            clear.dataset.focusKey = 'destination-clear';
            clear.textContent = filledWords(words.leave_hex);
            clear.addEventListener('click', () => {
                if (opts.onClearDestination) { opts.onClearDestination(); }
            });
            note.appendChild(clear);
        }
        return note;
    }

    /**
     * The engine's refusals of a hex this viewer picked (#819, #866), as
     * notices: the log keeps every refusal on the page for good, and the
     * notice stays until dismissed, so the person who picked the hex sees
     * why the figure did not go there without reading the whole turn.
     *
     * @param {Array} events - the events a response carried
     * @param {Array} seats - the seat summaries, ``you_decide`` marking the
     *     figures this viewer chooses for
     * @returns {string[]} one message per refused hex of this viewer's figures
     */
    function refusedMoveNotices(events, seats) {
        const mine = new Set(
            (seats || []).filter((seat) => seat.you_decide)
                .map((seat) => seat.display_name)
        );
        return (events || [])
            .filter((event) => event.payload && event.payload.destination_refused
                && mine.has(event.actor))
            .map((event) => event.message);
    }

    /** The class of the part of the turn panel that scrolls where it is pinned. */
    const CHOICES_CLASS = 'turn-choices';

    /** The cast stage and what is in it. */
    const STAGE_SELECTOR = '.turn-cast-stage';

    /**
     * What the choices showed, for a panel about to be rebuilt (#359).
     *
     * Pinned, the choices scroll inside the panel (battle.css), and every
     * selection and poll builds them again at their top. The same figure's
     * menu on the same turn is put back as the reader had it, by a control
     * that was on view and how far down it stood: a distance scrolled would
     * not do, since showing the scoring makes every option above it taller.
     * A control of the open cast stage is the one held to, where any is on
     * view, as that is where the choice is being made.
     *
     * @param {HTMLElement} panel - as last drawn
     * @param {boolean} sameMenu - whether it is about to be drawn for the
     *     figure and turn it shows
     * @returns {{key: string, down: number, stageWasOpen: boolean, spell:
     *     {key: string, height: number}}} the control's focus key ('' for
     *     none, a menu to show from its top), its distance below the choices'
     *     top edge, and the spell the stage had open (:func:`openSpellOf`)
     */
    function choicesOnView(panel, sameMenu) {
        const choices = panel.querySelector(`.${CHOICES_CLASS}`);
        if (!choices || !sameMenu) {
            return { key: '', down: 0, stageWasOpen: false, spell: NO_OPEN_SPELL };
        }
        const { top, bottom } = choices.getBoundingClientRect();
        const shown = Array.from(choices.querySelectorAll('[data-focus-key]'))
            .map((control) => ({ control, at: control.getBoundingClientRect() }))
            .filter(({ at }) => at.bottom > top && at.top < bottom);
        const held = shown.find(({ control }) => control.closest(STAGE_SELECTOR)) || shown[0];
        return {
            key: choices.scrollTop && held ? held.control.dataset.focusKey : '',
            down: held ? held.at.top - top : 0,
            stageWasOpen: Boolean(choices.querySelector(STAGE_SELECTOR)),
            spell: openSpellOf(choices),
        };
    }

    /** The spell a stage with none open has open. */
    const NO_OPEN_SPELL = Object.freeze({ key: '', height: 0 });

    /**
     * The spell the stage has open (#365): its row's focus key, and how tall
     * it stands with its targets and the mana for it.
     * @param {HTMLElement} choices
     * @returns {{key: string, height: number}}
     */
    function openSpellOf(choices) {
        const group = choices.querySelector('.turn-spell-group');
        return group ? {
            key: group.querySelector('.turn-spell').dataset.focusKey,
            height: group.offsetHeight,
        } : NO_OPEN_SPELL;
    }

    /**
     * Bring the whole of a spell just opened, or grown, into the choices: its
     * targets and its mana are what the reader needs next, and pinned they
     * would be under the box's edge. One that stands as it did is left where
     * the reader has it.
     * @param {HTMLElement} choices
     * @param {{key: string, height: number}} before - :func:`openSpellOf`, as
     *     last drawn
     */
    function showOpenSpell(choices, before) {
        const now = openSpellOf(choices);
        if (!now.key || (now.key === before.key && now.height <= before.height)) { return; }
        const group = choices.querySelector('.turn-spell-group').getBoundingClientRect();
        const { top, bottom } = choices.getBoundingClientRect();
        const below = Math.min(group.bottom - bottom, group.top - top);
        if (below > 0) { choices.scrollTop += below; }
    }

    /**
     * Scroll ``choices`` so ``control`` stands ``down`` below its top edge.
     * @param {HTMLElement} choices
     * @param {HTMLElement} control
     * @param {number} down
     */
    function scrollChoicesTo(choices, control, down) {
        choices.scrollTop += control.getBoundingClientRect().top
            - choices.getBoundingClientRect().top - down;
    }

    /**
     * The turn panel's words for one pause: the panel's own, with the ones
     * the server sends with the pause in their place. A figure asked whether
     * it pushes an enemy back (#385) is asked in words of its own.
     */
    function wordsFor(panelWords, pending) {
        return pending && pending.panel_words
            ? { ...panelWords, ...pending.panel_words } : panelWords;
    }

    /** Which menu a pause shows: whose, on which turn, and whether it is the
     * figure's action or its push (#385), one after the other in a turn. */
    function menuName(pending) {
        if (!pending) { return ''; }
        const asked = pending.panel_words ? '-push' : '';
        return `${pending.combatant_id}-${pending.turn}${asked}`;
    }

    function renderTurnPanel(panel, pending, options) {
        const focusKey = focusKeyToRestore(panel);
        const menuOf = menuName(pending);
        const sameMenu = panel.dataset.menuOf === menuOf;
        const onView = choicesOnView(panel, sameMenu);
        const before = {
            sameMenu,
            ledTo: Boolean(panel.querySelector(`.${LED_TO_CLASS}:focus`)),
        };
        panel.dataset.menuOf = menuOf;
        panel.textContent = '';
        if (!pending) {
            panel.hidden = true;
            delete panel.dataset.lastFocusKey;
            return;
        }
        panel.hidden = false;
        const opts = options || {};
        // The panel's own words (#94): #battle-turn-panel-words, the server's.
        const words = opts.words;

        if (!pending.is_you) {
            const notice = document.createElement('p');
            notice.className = 'turn-waiting';
            const who = document.createElement('strong');
            who.textContent = pending.display_name;
            if (pending.player) {
                appendFilledWords(notice, words.waiting_played, {
                    name: who, player: pending.player,
                });
            } else {
                appendFilledWords(notice, words.waiting, { name: who });
            }
            panel.appendChild(notice);
            if (opts.isDm) {
                const aiButton = document.createElement('button');
                aiButton.type = 'button';
                aiButton.className = 'battle-button battle-button-outline turn-ai-choose';
                aiButton.dataset.focusKey = 'ai-choose';
                // While its choice is on its way it says so, as "Take this
                // action" does (#401, #405).
                aiButton.textContent = filledWords(
                    opts.busy ? words.ai_choose_busy : words.ai_choose
                );
                aiButton.disabled = Boolean(opts.busy);
                aiButton.addEventListener('click', () => {
                    if (opts.onAiChoose) { opts.onAiChoose(); }
                });
                panel.appendChild(aiButton);
            }
            restoreTurnPanelFocus(panel, focusKey, before);
            return;
        }

        const heading = document.createElement('p');
        heading.className = 'turn-prompt';
        const name = document.createElement('strong');
        name.textContent = pending.display_name;
        appendFilledWords(heading, words.your_move, { name, turn: pending.turn });
        panel.appendChild(heading);
        // Who engages the figure, which is why its menu offers no run
        // (tarmar-studio #360): the server's line, said over the options and
        // describing them.
        if (pending.engaged) {
            const engaged = document.createElement('p');
            engaged.className = 'turn-engaged';
            engaged.id = ENGAGED_ID;
            engaged.textContent = pending.engaged;
            panel.appendChild(engaged);
        }
        // What there is to choose from, and the footer that takes it: where
        // the panel is pinned the first scrolls and the second never does,
        // so "Take this action" is always on the screen (#359).
        const choices = document.createElement('div');
        choices.className = `${CHOICES_CLASS} scroll-cue-down`;
        panel.appendChild(choices);
        const footer = document.createElement('div');
        footer.className = 'turn-footer';

        const menu = document.createElement('div');
        menu.className = 'turn-options';
        menu.setAttribute('role', 'group');
        menu.setAttribute('aria-label', filledWords(words.options_group));
        if (pending.engaged) { menu.setAttribute('aria-describedby', ENGAGED_ID); }
        const aiPick = topCandidateIndex(pending.candidates);
        const split = splitCastCandidates(pending.candidates, pending.magic);
        const {
            plain, casts, pushes, borrows, counters, trueCasts, crafts, continuation,
        } = split;
        // Every cast on the menu that only borrowing pays for, a True cast
        // included (tarmar-studio #208).
        const borrowingCopies = Array.from(borrows.values()).flat()
            .concat(Array.from(trueCasts.borrows.values()).flat());
        // The casts paid from the pool, by their recipe and as True casts,
        // and the workings the menu offers to begin.
        const readyCasts = casts.concat(trueCasts.casts);
        const craftEntries = everyCasting(crafts);
        const castable = readyCasts.length || borrowingCopies.length || craftEntries.length;
        const castingRows = castRows(pending.magic, split);
        const casting = { rows: castingRows, pick: castPickOf(castingRows, opts) };

        /**
         * One menu row: letter, rules name, an optional AI-pick tag, then
         * what a player weighs (#788) — the plain line and what it costs,
         * both the server's words — and the AI's scoring when the reader
         * has asked to see it. A row the server wrote no plain line for (a
         * classic figure's) keeps the scoring as its line, as it always had.
         */
        function buildOption(candidate, name, advice, pressed, focusKeyOfOption, described) {
            const option = document.createElement('button');
            option.type = 'button';
            option.className = 'turn-option';
            option.dataset.focusKey = focusKeyOfOption;
            option.setAttribute('aria-pressed', pressed ? 'true' : 'false');
            const letterNode = document.createElement('span');
            letterNode.className = 'turn-option-letter';
            letterNode.textContent = optionLetter(candidate);
            // The rules give a push's answers no letter (#385).
            if (letterNode.textContent) { option.appendChild(letterNode); }
            const label = document.createElement('span');
            label.className = 'turn-option-name';
            if (described && described.strikes) {
                // Two attacks of one name are told apart by whom each is
                // aimed at (#415); a row that opens others names nobody. The
                // figure's name is a piece of its own: it may break where the
                // action's is read whole.
                const struck = document.createElement('span');
                struck.className = 'turn-option-struck';
                struck.textContent = described.strikes;
                appendFilledWords(label, words.option_aimed, { option: name, aimed: struck });
            } else {
                label.textContent = name;
            }
            option.appendChild(label);
            const plainLine = described && described.plain;
            if (plainLine) {
                const plainNode = document.createElement('span');
                plainNode.className = 'turn-option-plain';
                plainNode.textContent = plainLine;
                option.appendChild(plainNode);
                const costNode = document.createElement('span');
                costNode.className = 'turn-option-cost';
                costNode.textContent = described.cost
                    ? filledWords(words.costs, { cost: described.cost })
                    : filledWords(words.costs_nothing);
                option.appendChild(costNode);
            }
            if (!plainLine || opts.showScoring) {
                const adviceNode = document.createElement('span');
                adviceNode.className = 'turn-option-advice';
                adviceNode.textContent = advice;
                option.appendChild(adviceNode);
            }
            return option;
        }

        /** The 'AI pick' tag, placed right after the option's name. */
        function tagAiPick(option) {
            option.insertBefore(
                aiPickTag(words), option.querySelector('.turn-option-name').nextSibling
            );
        }

        plain.forEach(({ candidate, index }) => {
            const selected = index === opts.selectedIndex;
            const shown = selected ? readFrom(candidate, opts.destination) : candidate;
            // An option that Shifts first carries its readings (#382), and
            // at a hex with none reads as offered, as the log then prices
            // it; for a move to a picked hex the AI's score is for its own
            // move (#367).
            const ownMove = selected && opts.destination && !candidate.shift_readings;
            const option = buildOption(
                candidate,
                candidate.name,
                ownMove
                    ? filledWords(words.advice_own_move, { score: scoreText(candidate) })
                    : filledWords(words.advice, {
                        score: scoreText(shown), rationale: shown.rationale,
                    }),
                selected,
                `option-${index}`,
                shown
            );
            if (index === aiPick) { tagAiPick(option); }
            // An anchor (tarmar-engine #30) is a plain row like any other:
            // the server wrote its line and cost from the Runaway it names.
            if (candidate.anchor_target != null) {
                option.classList.add('turn-option-anchor');
            }
            option.addEventListener('click', () => {
                if (opts.onSelect) { opts.onSelect(index); }
            });
            menu.appendChild(option);
        });

        // A counter control per enemy caster (tarmar-engine #31), with the
        // commitments the menu offers against it.
        counters.forEach((copies) => {
            menu.appendChild(buildCounterControl(words, copies, aiPick, opts));
        });

        // The craft that stands (tarmar-engine #77): its continuation is
        // one option, whichever figure it names, and a continuation the menu
        // withholds says why.
        const standing = pending.magic && pending.magic.craft
            && pending.magic.craft.standing;
        if (standing && continuation.length) {
            menu.appendChild(buildContinuation(standing, continuation, aiPick, opts, {
                buildOption, tagAiPick,
            }));
        } else if (standing && !standing.offered) {
            const withheld = document.createElement('p');
            withheld.className = 'turn-craft-withheld';
            withheld.dataset.working = standing.key;
            withheld.textContent = filledWords(words.craft_withheld, { line: standing.line });
            menu.appendChild(withheld);
        }

        if (castable) {
            const magic = pending.magic || emptyMagic(pending);
            // Counted as the stage's rows are: a spell once, whomever it may
            // go at (#365), and apart from its True cast (tarmar-studio
            // #208). A cast only borrowing pays for, with no plain cast on
            // the menu at any target, is counted apart (#28). A working is
            // crafted over turns, and is named apart, or alone.
            const rowsOf = (entries) => new Set(entries.map(
                ({ candidate }) => castRowKey(candidate.spell_key, candidate.true_cast)
            ));
            const readyRows = rowsOf(readyCasts);
            const borrowingOnly = Array.from(rowsOf(borrowingCopies))
                .filter((key) => !readyRows.has(key)).length;
            const castsReady = readyRows.size === 1
                ? filledWords(words.casts_ready_one)
                : filledWords(words.casts_ready, { count: readyRows.size });
            const paidOrBorrowed = borrowingOnly
                ? filledWords(words.ready_borrowing, { ready: castsReady, count: borrowingOnly })
                : castsReady;
            // A caster with no cast to make, ready or by borrowing, and
            // workings to begin reads of the workings alone.
            let ready = paidOrBorrowed;
            if (craftEntries.length) {
                ready = (readyCasts.length || borrowingOnly)
                    ? filledWords(words.ready_crafting, { ready: paidOrBorrowed })
                    : filledWords(words.ready_crafting_only);
            }
            const castOption = buildOption(
                (readyCasts[0] || borrowingCopies[0] || craftEntries[0]).candidate,
                filledWords(words.cast_option),
                filledWords(words.cast_advice, {
                    pool: poolWords(words, magic, { owing: false }), ready,
                }),
                Boolean(opts.castOpen),
                'cast'
            );
            castOption.classList.add('turn-option-cast');
            castOption.removeAttribute('aria-pressed');
            castOption.setAttribute('aria-expanded', opts.castOpen ? 'true' : 'false');
            const pushedCopies = Array.from(pushes.values()).flat()
                .concat(Array.from(trueCasts.pushes.values()).flat());
            if (readyCasts.concat(pushedCopies, borrowingCopies, craftEntries)
                .some(({ index }) => index === aiPick)) {
                tagAiPick(castOption);
            }
            castOption.addEventListener('click', () => {
                if (opts.onCastOpen) { opts.onCastOpen(); }
            });
            menu.appendChild(castOption);
        }
        choices.appendChild(menu);
        if (castable && opts.castOpen) {
            choices.appendChild(buildCastStage(pending, split, casting, aiPick, opts));
        }

        const confirm = document.createElement('button');
        confirm.type = 'button';
        confirm.className = 'battle-button battle-button-primary turn-confirm';
        confirm.dataset.focusKey = 'confirm';
        confirm.textContent = filledWords(opts.busy ? words.confirm_busy : words.confirm);
        confirm.disabled = opts.selectedIndex == null || Boolean(opts.busy);
        confirm.addEventListener('click', () => {
            if (opts.onConfirm && opts.selectedIndex != null) {
                opts.onConfirm(pending.candidates[opts.selectedIndex]);
            }
        });

        // What the option does with a hex comes before the button that takes
        // it, to be read first (#359); battle.css keeps the button first in
        // the row, so it does not move when the instruction arrives.
        // A spell's Shift may be picked before its target. While the board
        // aims instead, no marked hex on it can be pressed, and the line
        // speaks of none.
        const aiming = opts.castOpen
            ? aimingOf(pending.magic, casting.rows, casting.pick) : null;
        const castNote = opts.castOpen
            ? castNoteOf(words, casting.rows, casting.pick, aiming, opts.pickingShift)
            : null;
        const openRow = opts.castOpen
            ? casting.rows.find(({ key }) => key === casting.pick.row) : undefined;
        const selected = opts.selectedIndex == null
            ? null : pending.candidates[opts.selectedIndex];
        const placing = openRow ? shiftsOf(openRow, casting.pick) : selected;
        const placed = Boolean(placing && (placing.destinations || []).length
            && (opts.destination || !aiming || opts.pickingShift));
        if (placed) {
            footer.appendChild(buildDestinationNote(placing, opts));
        }
        const said = castWords(
            opts.castLost || '', castNote, longestNotes(words, aiming)
        );
        const describedBy = [];
        if (said) {
            said.lastChild.id = CAST_SAID_ID;
            describedBy.push(CAST_SAID_ID);
            footer.appendChild(said);
        }
        // The open spell's line says what it needs until it has a target, and
        // an option's instruction takes the met line's room.
        const needs = castNote && opts.selectedIndex == null
            && !casting.pick.target && !casting.pick.hex ? null
            : needsOf(words, casting, crafts, Boolean(castable && opts.castOpen), opts);
        if (needs && !(needs.met && (placed || said))) {
            const line = document.createElement('p');
            line.className = 'turn-needs' + (needs.met ? ' is-met' : '');
            line.id = NEEDS_ID;
            line.textContent = needs.text;
            if (needs.met) {
                line.setAttribute('aria-hidden', 'true');
            } else {
                describedBy.push(NEEDS_ID);
            }
            footer.appendChild(line);
        }
        if (describedBy.length) {
            confirm.setAttribute('aria-describedby', describedBy.join(' '));
        }
        footer.appendChild(confirm);

        // The AI's scoring behind a switch the reader holds (#788): every
        // number is still on the page for anyone who wants the working, but
        // no longer the first thing a player reads. It stays as set, across
        // repaints and reloads, until the reader changes it.
        if (plain.some(({ candidate }) => candidate.plain)) {
            const scoring = document.createElement('button');
            scoring.type = 'button';
            scoring.className = 'battle-button battle-button-quiet turn-scoring-toggle';
            scoring.dataset.focusKey = 'scoring';
            scoring.setAttribute('aria-pressed', opts.showScoring ? 'true' : 'false');
            scoring.textContent = filledWords(
                opts.showScoring ? words.hide_scoring : words.show_scoring
            );
            scoring.addEventListener('click', () => {
                if (opts.onToggleScoring) { opts.onToggleScoring(); }
            });
            footer.appendChild(scoring);
        }
        panel.appendChild(footer);

        // The spells open under the option that opens them, which is the
        // menu's last: brought to the top, it shows as many as there is
        // room for.
        const opening = castable && opts.castOpen && !onView.stageWasOpen;
        const held = elementByFocusKey(panel, opening ? 'cast' : onView.key);
        if (held) { scrollChoicesTo(choices, held, opening ? 0 : onView.down); }
        showOpenSpell(choices, onView.spell);
        restoreTurnPanelFocus(panel, focusKey, before);
    }

    /**
     * The id of the turn so far's section (battle/_turn_so_far.html,
     * tarmar-studio #330).
     */
    const TURN_SO_FAR_ID = 'battle-turn-so-far';

    /**
     * The id of what is said of the open spell in the turn panel, which
     * describes the button that takes it.
     */
    const CAST_SAID_ID = 'turn-cast-said';
    /** And of the line that says what the choice still waits for (#401). */
    const NEEDS_ID = 'turn-needs';
    /** And of the line that names who engages the figure (#360). */
    const ENGAGED_ID = 'turn-engaged';

    /** The id of the no-turns notice (battle/_log_empty.html). */
    const LOG_EMPTY_ID = 'battle-log-empty';

    /** Which turn a section of the log is of, as a number to order it by. */
    const turnOf = (section) => Number(section.dataset.turn);

    /** What a line of the log offers the keyboard. */
    const LINE_CONTROLS = 'summary, a[href]';

    /**
     * Put a turn's section in place of the one the log holds, with what the
     * reader was doing in it: a line whose working they had opened stays
     * open, and the keyboard's focus stays on the line it was on.
     */
    function replaceTurn(existing, incoming) {
        existing.querySelectorAll('.battle-event[id] > details[open]')
            .forEach(({ parentElement: { id } }) => {
                incoming.querySelector(`#${id} > details`).open = true;
            });
        const active = document.activeElement;
        const line = existing.contains(active) && active.closest('.battle-event[id]');
        const focused = line
            ? Array.from(line.querySelectorAll(LINE_CONTROLS)).indexOf(active) : -1;
        existing.replaceWith(incoming);
        if (focused >= 0) {
            incoming.querySelector(`#${line.id}`)
                .querySelectorAll(LINE_CONTROLS)[focused].focus({ preventScroll: true });
        }
    }

    /**
     * Put the turn sections the server rendered (#504) in their places.
     *
     * Each entry is ``{turn, html}``: one battle/_turn_group.html section
     * holding the whole of a turn that has something new, the same partial
     * the page renders, so this file writes no event markup of its own. The
     * log reads newest first (tarmar-studio #364): a turn not yet on the page
     * goes above the turns before it, beneath the turn so far (#330), which
     * heads the log. A turn already there (a ruling filed after it was
     * drawn) is replaced (replaceTurn), so each turn keeps one section and
     * the server's numbering.
     */
    function insertTurns(log, turns) {
        const emptyNotice = log.querySelector(`#${LOG_EMPTY_ID}`);
        if (emptyNotice && turns.length) { emptyNotice.remove(); }
        turns.forEach(({ turn, html }) => {
            const fragment = document.createElement('template');
            fragment.innerHTML = html.trim();
            const incoming = fragment.content.querySelector('.turn-group');
            if (!incoming) { return; }
            const existing = log.querySelector(`.turn-group[data-turn="${turn}"]`);
            if (existing) {
                replaceTurn(existing, incoming);
                return;
            }
            const earlier = Array.from(log.querySelectorAll('.turn-group'))
                .find((group) => turnOf(group) < turnOf(incoming));
            log.insertBefore(incoming, earlier || null);
        });
    }

    /**
     * Put the turn so far (tarmar-studio #330) in place: what the turn did
     * before the pause, while the battle waits on a player. ``html`` is a
     * response's ``turn_so_far_html``, rendered from
     * battle/_turn_so_far.html; it replaces the section the log holds, at
     * the log's top above the saved turns, and "" takes that section away,
     * as when the turn finishes and its saved lines arrive in its place. A
     * response without the key leaves the section as it is. The section's
     * lines carry no event ids, so nothing anchors to them or polls after
     * them.
     *
     * A log with no saved turn yet holds the no-turns notice; it is hidden
     * while a turn so far shows above it, which would contradict it, and
     * shown again if the section goes with no saved turn arriving
     * (insertTurns removes it when one does). The page renders it hidden
     * in the same case (battle/_log_empty.html).
     *
     * @param {Element} log - #battle-log
     * @param {string|undefined} html
     */
    function renderTurnSoFar(log, html) {
        if (typeof html !== 'string') { return; }
        const current = log.querySelector(`#${TURN_SO_FAR_ID}`);
        if (current) { current.remove(); }
        const incoming = turnSoFarSection(html);
        if (incoming) { log.prepend(incoming); }
        const emptyNotice = log.querySelector(`#${LOG_EMPTY_ID}`);
        if (emptyNotice) { emptyNotice.hidden = Boolean(incoming); }
    }

    /** The turn so far's section in ``html``, not yet on the page, or null. */
    function turnSoFarSection(html) {
        const fragment = document.createElement('template');
        fragment.innerHTML = html.trim();
        return fragment.content.querySelector(`#${TURN_SO_FAR_ID}`);
    }

    /**
     * A turn so far as the browser writes it out (#330): the section in
     * ``html`` (a response's ``turn_so_far_html``, or the page's own first
     * render), or "" for none. Two renders of the one section read the same
     * whatever whitespace surrounds them.
     *
     * @param {string} html
     * @returns {string}
     */
    function turnSoFarKey(html) {
        const section = turnSoFarSection(html);
        return section ? section.outerHTML : '';
    }

    /**
     * Whether ``html``, a response's ``turn_so_far_html``, brings another
     * turn so far than the one the page last received (#330), ``lastKey``
     * (:func:`turnSoFarKey` of it). Compared with what was received, never
     * with the section on the page, which the reader changes: a line whose
     * working is opened under the scoring switch carries ``open``, and a
     * poll that counted that as news would replace the section and shut it
     * every two seconds (as the stale notice's record decides its change,
     * #134). A response without the key brings no news.
     *
     * @param {string} lastKey
     * @param {string|undefined} html
     * @returns {boolean}
     */
    function turnSoFarChanged(lastKey, html) {
        if (typeof html !== 'string') { return false; }
        return turnSoFarKey(html) !== lastKey;
    }

    /** What the battle page keeps at the top of the window as it scrolls. */
    const PINNED_BLOCK = '.battle-pinned';

    /**
     * How far down the window the pinned block covers the page: its foot
     * while it is pinned, 0 on a page without one or a screen too narrow to
     * pin it.
     */
    function pinnedFoot() {
        const block = document.querySelector(PINNED_BLOCK);
        if (!block || !sticks(block)) { return 0; }
        return Math.max(0, block.getBoundingClientRect().bottom);
    }

    /**
     * The most the block can cover once the page has moved: its height, where
     * it still stands some way down the window, since a page scrolled on takes
     * it up to the top.
     */
    function pinnedFootAtTop() {
        const foot = pinnedFoot();
        return foot && Math.min(
            foot, document.querySelector(PINNED_BLOCK).getBoundingClientRect().height
        );
    }

    /** The map's panel, and the row it shares with the log (_arena.html). */
    const BOARD_PANEL = '.battle-arena-panel';
    const BOARD = '#battle-arena';
    const BOARD_ROW = '.battle-layout';

    /**
     * How high in the window what a reader at the log's top has in front of
     * them can begin, with the page where it is: the log's own heading, or the
     * board beside it where that is higher. The board sticks under the pinned
     * block only as far down as the row it shares with the log goes.
     *
     * @param {Element} log - #battle-log
     * @returns {number}
     */
    function topBesideLog(log) {
        const heading = log.parentElement.getBoundingClientRect().top;
        const row = log.closest(BOARD_ROW);
        const panel = row && row.querySelector(BOARD_PANEL);
        const board = panel && panel.querySelector(BOARD);
        if (!board || !sticks(panel)) { return heading; }
        const reach = panel.getBoundingClientRect().bottom - board.getBoundingClientRect().top;
        return Math.min(heading, row.getBoundingClientRect().bottom - reach);
    }

    /**
     * The line each log's reader was last left on, with how far the log and
     * the page were scrolled then: while neither has moved, they are still on
     * it, whatever else has come on the screen above it since.
     */
    const leftOn = new WeakMap();

    /** The line the reader was left on, if they have not scrolled since. */
    function stillOn(log, page) {
        const left = leftOn.get(log);
        return left && left.logScroll === log.scrollTop && left.pageScroll === page.scrollTop
            ? lineById(log, left.id) : null;
    }

    /**
     * Where a reader partway down the log is, to be kept while it changes
     * (tarmar-studio #364). New lines go in at the top, above whoever is
     * reading further down, and must not push what they are reading away. A
     * reader whose screen still holds the log's first heading is at the top,
     * there for the newest, and gets it.
     *
     * The log scrolls in a box of its own on a wide page and in the Game
     * Master page's panel, and with the page itself on a phone, so a reader
     * may be down it by either: the box is put back first, and whatever the
     * page then lacks is made up by scrolling the page, only if the log's top
     * had already gone off it.
     *
     * Where the battle page pins its block (#359), see keepClearOfTheBlock.
     *
     * @param {Element} log - #battle-log, before it changes
     * @returns {function(): void} puts the reader back, once it has changed
     */
    function holdReadersPlace(log) {
        const page = scrollerOf(log);
        const wholePage = page === document.scrollingElement
            || page === document.documentElement;
        const foot = wholePage ? pinnedFoot() : 0;
        const frame = wholePage
            ? { top: foot, bottom: root.innerHeight } : page.getBoundingClientRect();
        const box = log.getBoundingClientRect();
        const topGone = box.top < frame.top;
        const onScreen = (element) => {
            const { top, bottom, height } = element.getBoundingClientRect();
            return height > 0
                && bottom > Math.max(box.top, frame.top)
                && top < Math.min(box.bottom, frame.bottom);
        };
        const firstHeading = log.querySelector('h3');
        if (!firstHeading) { return () => {}; }
        const left = stillOn(log, page);
        const held = left && onScreen(left) ? left : null;
        leftOn.delete(log);
        const notYetDown = log.scrollTop <= 0 && !topGone;
        const atTop = !held && (notYetDown || onScreen(firstHeading));
        // A page nobody has scrolled is left to grow down from its top.
        if (atTop && (page.scrollTop <= 0 || !onScreen(log))) { return () => {}; }
        const { id, find, edge } = atTop
            ? { find: () => log, edge: 'top' } : readersPlace(log, onScreen, held);
        const place = () => find().getBoundingClientRect()[edge];
        const before = place();
        const beforeInLog = before - box.top;
        const shown = {
            top: Math.max(box.top, frame.top), bottom: Math.min(box.bottom, frame.bottom),
        };
        // A line held is in sight from its top, or from where that is cut off.
        const read = held ? Math.max(before, shown.top) : shown.top;
        const atHeading = atTop && log.parentElement.getBoundingClientRect().top >= foot;
        const boardClear = atHeading && topBesideLog(log) >= foot;
        return () => {
            // Gone altogether, as when a restart empties the log: there is
            // no place left to keep.
            if (!find()) { return; }
            const footNow = wholePage ? pinnedFootAtTop() : 0;
            const pinned = foot || footNow;
            // The browser holds a page with no pinned block still by itself.
            if (atTop && !pinned) { return; }
            log.scrollTop += place() - log.getBoundingClientRect().top - beforeInLog;
            if (pinned && shown.top < shown.bottom) {
                keepClearOfTheBlock(
                    log, page, footNow, { read, shown, before, place, atHeading, boardClear }
                );
            } else if (topGone) {
                page.scrollTop += place() - before - Math.max(0, footNow - foot);
            }
            if (id) {
                leftOn.set(log, { id, logScroll: log.scrollTop, pageScroll: page.scrollTop });
            }
        };
    }

    /**
     * Leave the reader of a log under the pinned block on what they were
     * reading, after the log, the block and so the log's own box have changed
     * their heights: at the same place in the window, or, where the block has
     * come down over that, lower by as much as brings it out.
     *
     * A reader at the log's top with its heading clear of the block keeps it
     * so, and the board beside it (topBesideLog) if that was clear too, or a
     * block one line taller, for the next figure's longer name, would cover
     * the board's edge. Where either must come out, both do. One further down
     * the log keeps their line instead.
     *
     * The page is moved as little as keeps the log's box around the lines that
     * were on the screen, and the box is scrolled to put them where they were.
     * The browser's own way of holding a page still is off here (battle.css):
     * it knows nothing of the block, and would hold a line behind it.
     *
     * @param {Element} log
     * @param {Element} page - what scrolls the log's box
     * @param {number} foot - how far down the window the block now reaches
     * @param {{read: number, shown: {top: number, bottom: number},
     *     before: number, place: function(): number, atHeading: boolean,
     *     boardClear: boolean}} reader - as it all stood before: where what
     *     must stay in sight began and the part of the window the log showed
     *     in; the line held, where it was and where it is; whether they were
     *     at the log's top with its heading clear of the block; and whether
     *     the board was clear of it then too
     */
    function keepClearOfTheBlock(
        log, page, foot, { read, shown, before, place, atHeading, boardClear }
    ) {
        const { top, height } = log.getBoundingClientRect();
        // How far above the log's box its heading begins, and the higher of
        // that and the board.
        const heading = top - log.parentElement.getBoundingClientRect().top;
        const beside = atHeading ? top - topBesideLog(log) : heading;
        let keptAbove = 0;
        if (atHeading) { keptAbove = boardClear ? beside : heading; }
        // Brought out from behind the block, the log keeps its heading and
        // switches in sight if it had to move that far anyway.
        const clear = Math.max(
            foot, Math.min(top, foot + beside + (atHeading ? CLEARANCE : 0))
        );
        const covered = read - keptAbove < foot;
        const lower = covered ? Math.max(0, clear - read) : 0;
        const first = read + lower;
        const last = Math.min(shown.bottom + lower, first + height, root.innerHeight);
        const boxTop = Math.min(first, Math.max(top, last - height));
        page.scrollTop += top - boxTop;
        log.scrollTop += place() - before - lower;
        page.scrollTop += place() - before - lower;
    }

    /** The saved line of the log with this element id, if it is there. */
    const lineById = (log, id) => log.querySelector(`#${id}`);

    /**
     * What a reader of the log is looking at, as something to measure before
     * the log changes and find again after it.
     *
     * A saved line is found by its id. The turn so far's lines have none, and
     * the saved turn that replaces them opens with more at its top and ends in
     * the same lines, so a reader among those is held by the section's foot.
     * A reader below the log altogether is held by the log's own.
     *
     * @param {Element} log - #battle-log
     * @param {function(Element): boolean} onScreen - whether any of an
     *     element is in the part of the log on screen
     * @param {Element|null} held - the saved line they are known to be on
     * @returns {{id: string|undefined, find: function(): Element|null,
     *     edge: string}} the element, looked up afresh, which of its edges to
     *     hold still, and a saved line's id
     */
    function readersPlace(log, onScreen, held) {
        const line = held
            || Array.from(log.querySelectorAll('.battle-event[id]')).find(onScreen);
        if (line) {
            const { id } = line;
            return { id, find: () => lineById(log, id), edge: 'top' };
        }
        const soFar = log.querySelector(`#${TURN_SO_FAR_ID}`);
        if (soFar && onScreen(soFar)) {
            const { turn } = soFar.dataset;
            return { find: () => log.querySelector(`[data-turn="${turn}"]`), edge: 'bottom' };
        }
        return { find: () => log, edge: 'bottom' };
    }

    /**
     * Empty the log back to its no-turns-yet state — what a restart leaves
     * behind. ``emptyHtml`` is the restart response's ``empty_log_html``,
     * rendered from battle/_log_empty.html, the partial the page itself
     * renders for a battle with no turns, so this file writes no notice of
     * its own (#508).
     */
    function resetLog(log, emptyHtml) {
        log.textContent = '';
        const fragment = document.createElement('template');
        fragment.innerHTML = (emptyHtml || '').trim();
        log.appendChild(fragment.content);
    }

    /**
     * Poll cadence for lobby seats and awaited player turns. The polls run
     * on api.js's startPagePoll, and one that reloads the page does it once,
     * through reloadFromPoll (#210).
     */
    const POLL_INTERVAL_MS = 2000;

    /**
     * What an arena's poll announces, on the arena, when the battle has gone
     * back under it: a restart made elsewhere (#9). Cancellable: a page that
     * can draw the arena again in place (the GM chat's Battle tab, #89)
     * cancels it and does, so the rest of that page stays as it is; a page
     * where nothing cancels it reloads for the server's clean slate.
     */
    const REWOUND_EVENT = 'battle-rewound';

    /** Wire the page up. No-op on pages without the battle detail markup. */
    /**
     * Wire the "Show every die roll" checkbox to the log's own class.
     *
     * The roll events are always written by the engine and always rendered
     * into the DOM; this only decides whether they are on screen (#301). The
     * choice is remembered per reader in localStorage, so it survives a
     * reload the way any other setting would, and the control itself is
     * always present -- nothing appears or vanishes on its own.
     */
    const DICE_PREFERENCE_KEY = 'battle.showDiceRolls';

    /**
     * Whether this reader has asked to see the AI's scoring on the turn
     * menu (#788), remembered per reader like the dice switch above. Off
     * until asked for: the plain lines lead.
     */
    const SCORING_PREFERENCE_KEY = 'battle.showScoring';

    function scoringPreference() {
        try {
            return window.localStorage.getItem(SCORING_PREFERENCE_KEY) === 'shown';
        } catch (error) {
            return false; // private browsing, blocked storage: the default
        }
    }

    function rememberScoringPreference(shown) {
        try {
            window.localStorage.setItem(SCORING_PREFERENCE_KEY, shown ? 'shown' : 'hidden');
        } catch (error) {
            // Nothing to remember it with; the switch still holds for this page.
        }
    }

    function initDiceToggle(log, scope) {
        const toggle = (scope || document).querySelector('#battle-log-dice');
        if (!toggle || !log) { return; }
        let stored = null;
        try {
            stored = window.localStorage.getItem(DICE_PREFERENCE_KEY);
        } catch (error) {
            stored = null; // private browsing, blocked storage: use the default
        }
        const apply = (shown) => {
            toggle.checked = shown;
            log.classList.toggle('dice-hidden', !shown);
        };
        apply(stored !== 'hidden');
        toggle.addEventListener('change', () => {
            apply(toggle.checked);
            try {
                window.localStorage.setItem(
                    DICE_PREFERENCE_KEY, toggle.checked ? 'shown' : 'hidden'
                );
            } catch (error) {
                // Nothing to remember it with; the class still applies now.
            }
        });
    }

    /**
     * Wire the log's scoring switch (tarmar-studio #205) to the log's own
     * class: the AI's working under each decision, and each phase banner's
     * detail (``.event-working``), are on screen only while it is checked. It is the turn menu's scoring
     * switch too, one remembered preference (SCORING_PREFERENCE_KEY), off
     * until a reader asks; the working stays in the DOM either way.
     *
     * @param {Element|null} log - #battle-log
     * @param {ParentNode} [scope]
     * @param {function(boolean): void} [onChange] - told when the reader
     *     flips this switch, so the turn menu follows it
     * @returns {function(boolean): void} shows or hides the working without
     *     remembering, for the turn menu's own switch to keep this one in step
     */
    function initScoringToggle(log, scope, onChange) {
        const toggle = (scope || document).querySelector('#battle-log-scoring');
        const apply = (shown) => {
            if (toggle) { toggle.checked = shown; }
            if (log) { log.classList.toggle('scoring-hidden', !shown); }
        };
        apply(scoringPreference());
        if (toggle) {
            toggle.addEventListener('change', () => {
                apply(toggle.checked);
                rememberScoringPreference(toggle.checked);
                if (onChange) { onChange(toggle.checked); }
            });
        }
        return apply;
    }

    /**
     * The Surrender buttons (#411), from a response: the command bar's, the
     * server's rendering or ``""`` for none, and each figure's row's, hidden
     * once its figure may no longer surrender. A button for the same figure
     * and question keeps its nodes, so it is not replaced under the pointer.
     * @param {string|undefined} html - the command bar's button, rendered
     * @param {Array} seats - the seat summaries, whose ``surrender`` is null
     *     where the viewer may not
     * @param {string} backTo - this page, which the form returns to
     * @param {ParentNode} scope - the battle page, or the GM chat's tab
     */
    function repaintSurrender(html, seats, backTo, scope) {
        const bySeat = seatsById(seats);
        scope.querySelectorAll('.control-combatant .battle-surrender-form').forEach((form) => {
            const seat = bySeat[form.dataset.combatant];
            form.hidden = !(seat && seat.surrender);
            if (!form.hidden) { form.dataset.confirm = seat.surrender.question; }
        });
        const slot = scope.querySelector('#battle-surrender');
        if (!slot || typeof html !== 'string') { return; }
        const holder = document.createElement('template');
        holder.innerHTML = html.trim();
        const fresh = holder.content.querySelector('form');
        const shown = slot.querySelector('form');
        if (fresh && shown && fresh.dataset.combatant === shown.dataset.combatant
            && fresh.dataset.confirm === shown.dataset.confirm) { return; }
        if (fresh) { fresh.elements.next.value = backTo; }
        slot.replaceChildren(holder.content);
    }

    /**
     * The address of the page the board is on, which its forms come back to:
     * the battle page's own, as its turn panel carries it, since the window's
     * is the endpoint's on a page answering a refused post (tarmar-studio
     * #573); else the window's (the GM chat).
     *
     * @param {HTMLElement|null} panel - the turn panel
     * @returns {string}
     */
    function pageAddress(panel) {
        return (panel && panel.dataset.pageUrl)
            || `${window.location.pathname}${window.location.search}`;
    }

    /**
     * The stale-pools notice's record within ``container`` (#134): its
     * ``data-record``, or null when there is no notice.
     *
     * @param {ParentNode} container
     * @returns {string|null}
     */
    function staleRecord(container) {
        const notice = container.querySelector('#battle-stale-pools');
        return notice ? (notice.dataset.record || '') : null;
    }

    /**
     * The ruling panels a payload's ``rulings_html`` changes (#867, #37).
     *
     * The server renders each Game Master's ruling panel with its own
     * partial and keys it by the panel's element id (views.ruling_panels_html);
     * a panel counts as changed when its ``data-record`` (the stored ruling
     * and the figures it offers, tarmar-studio #412) differs from the one on
     * the page, so the CSRF token a fresh render
     * carries never counts. An empty string means the battle shows no such
     * panel. Panels are looked up by id within ``scope``, as everything
     * ``initBattlePage`` wires is; panels it does not carry are left alone.
     *
     * @param {Object<string, string>} htmlById
     * @param {ParentNode} [scope] - defaults to the document
     * @returns {{current: Element, fresh: Element|null}[]}
     */
    function rulingPanelChanges(htmlById, scope) {
        const container = scope || document;
        const changes = [];
        Object.entries(htmlById || {}).forEach(([panelId, html]) => {
            const current = container.querySelector(`#${panelId}`);
            if (!current) { return; }
            const holder = document.createElement('template');
            holder.innerHTML = (html || '').trim();
            const fresh = holder.content.firstElementChild;
            if (fresh && fresh.dataset.record === current.dataset.record) {
                return;
            }
            changes.push({ current, fresh });
        });
        return changes;
    }

    /**
     * Put the server's ruling panels in place of the changed ones (#867, #37).
     * Each form's ``next`` is pointed at ``backTo`` (this page), since the
     * server rendered it under the endpoint that answered.
     *
     * @param {Object<string, string>} htmlById
     * @param {string} backTo
     * @param {ParentNode} [scope] - defaults to the document
     * @returns {number} How many panels were repainted.
     */
    function repaintRulings(htmlById, backTo, scope) {
        const changes = rulingPanelChanges(htmlById, scope);
        changes.forEach(({ current, fresh }) => {
            if (!fresh) {
                current.remove();
                return;
            }
            fresh.querySelectorAll('input[name="next"]').forEach((input) => {
                input.value = backTo;
            });
            // An open (?) stays open, and its button keeps the focus, across
            // the swap (tarmar-studio #335).
            root.helpDisclosure.keepOpenHelps(current, () => {
                current.replaceWith(fresh);
                return fresh;
            });
            // local-time.js writes a timestamp in the viewer's zone; a panel
            // painted after load is asked for explicitly (#62).
            if (typeof window.applyLocalTimes === 'function') window.applyLocalTimes(fresh);
        });
        return changes.length;
    }

    /**
     * The height of the battle page's pinned block, for battle.css: the
     * arena sticks below it (#359).
     */
    const PINNED_HEIGHT_PROPERTY = '--battle-pinned-height';

    /** The class battle.css pins the block by, where the window allows it. */
    const MAY_PIN_CLASS = 'may-pin';

    /** The share of the window the pinned block may take, as battle.css caps it. */
    const PINNED_SHARE = 0.5;

    /**
     * How many times the choices' least height there must be room for before
     * the block is pinned: about a row of options. Once pinned over a menu it
     * stays while the least height fits, so the instruction an option brings
     * to the footer does not unpin it under the person reading it.
     */
    const ROOM_TO_PIN = 1.75;

    /** Whether ``element`` sticks to the window's edge, as battle.css has it. */
    const sticks = (element) => getComputedStyle(element).position === 'sticky';

    /** A difference in position that is the browser's rounding, in pixels. */
    const ROUNDING = 1;

    /**
     * Whether the whole of ``control`` is in the window's height.
     * @param {Element} control
     * @returns {boolean}
     */
    function inWindow(control) {
        const { top, bottom } = control.getBoundingClientRect();
        return top >= -ROUNDING && bottom <= window.innerHeight + ROUNDING;
    }

    /**
     * Whether the pinned block fits in its share of the window with ``room``
     * times their least height for the choices. Measured as it stands pinned,
     * at its full height, whatever it was before, so the answer depends on
     * the window and the block's contents alone and cannot swing between two.
     * @param {HTMLElement} block - with MAY_PIN_CLASS on
     * @param {number} room
     * @returns {boolean}
     */
    function fitsPinned(block, room) {
        const choices = block.querySelector(`.${CHOICES_CLASS}`);
        const scrolled = choices ? choices.scrollTop : 0;
        block.style.maxHeight = 'none';
        let height = block.offsetHeight;
        if (choices) {
            const least = parseFloat(getComputedStyle(choices).minHeight) || 0;
            height -= Math.max(0, choices.offsetHeight - least * room);
        }
        block.style.maxHeight = '';
        if (choices) { choices.scrollTop = scrolled; }
        return height <= window.innerHeight * PINNED_SHARE;
    }

    /**
     * Keep the block pinned only while it fits its share of the window
     * (#359): a window the stylesheet pins it in may still be too short for a
     * long name, a notice in the bar or larger text, and the menu would run
     * out of the block over the board, "Take this action" with it.
     *
     * @param {HTMLElement} block - #battle-pinned
     * @param {function(): void} [decided] - run after every decision, for
     *     what depends on where the menu now stands
     * @returns {{decide: function(): void, hold: function(): void, release:
     *     function(): void}} ``decide`` decides afresh and publishes the
     *     height, for the caller to run when it has changed what the block
     *     holds; ``hold`` keeps the height as it is through that, the choices
     *     taking up the difference, while the reader is pointing at the board
     *     beneath; and ``release`` ends it, as a change of the window does
     */
    function keepToItsHalf(block, decided = () => {}) {
        let pinnedOver = null;
        let held = false;
        const release = () => {
            held = false;
            block.style.height = '';
        };
        const hold = () => {
            if (held || !block.classList.contains(MAY_PIN_CLASS)) { return; }
            held = true;
            block.style.height = `${block.getBoundingClientRect().height}px`;
        };
        const decide = () => {
            if (held) {
                decided();
                return;
            }
            const panel = block.querySelector('#turn-panel');
            const menuOf = (panel && panel.dataset.menuOf) || '';
            const { scrollX, scrollY } = window;
            block.classList.add(MAY_PIN_CLASS);
            const pinned = sticks(block)
                && fitsPinned(block, pinnedOver === menuOf ? 1 : ROOM_TO_PIN);
            block.classList.toggle(MAY_PIN_CLASS, pinned);
            pinnedOver = pinned ? menuOf : null;
            document.documentElement.style.setProperty(
                PINNED_HEIGHT_PROPERTY, `${pinned ? block.offsetHeight : 0}px`
            );
            // Trying it pinned may have made the page too short for where
            // the reader was.
            if (window.scrollY !== scrollY) { window.scrollTo(scrollX, scrollY); }
            decided();
        };
        decide();
        window.addEventListener('resize', () => {
            release();
            decide();
        });
        // Whatever else changes its height: a font that arrives, a notice in
        // the bar. Its parts as well, since the block itself stops at its cap.
        const observer = new ResizeObserver(decide);
        [block, ...block.children].forEach((part) => observer.observe(part));
        return { decide, hold, release };
    }

    /** The room left between a control and what would cover it, in pixels. */
    const CLEARANCE = 12;

    /**
     * Scroll the page so nothing that sticks to the window's edge lies over
     * ``element`` (#359): the browser brings what the keyboard reaches into
     * the window, and counts the window's whole height as free.
     *
     * @param {Element} element
     * @param {Array<{node: (Element|null), edge: string}>} covers - what may
     *     stick, and whether to the window's 'top' or 'bottom'; it covers
     *     nothing where battle.css leaves it in its place on the page or
     *     gives it no box of its own, nor what is inside it
     */
    function uncover(element, covers) {
        covers.forEach(({ node, edge }) => {
            if (!node || node.hidden || node.contains(element) || !sticks(node)) {
                return;
            }
            const at = element.getBoundingClientRect();
            const cover = node.getBoundingClientRect();
            if (cover.bottom <= cover.top
                    || at.top >= cover.bottom || at.bottom <= cover.top) { return; }
            window.scrollBy(0, edge === 'top'
                ? at.top - cover.bottom - CLEARANCE
                : at.bottom - cover.top + CLEARANCE);
        });
    }

    /**
     * Wire a started battle's arena: the map, roster, log, turn panel, the
     * Advance and Restart buttons, and the poll.
     *
     * ``scope`` is the element holding the arena markup
     * (battle/_arena.html plus its controls); it defaults to the document,
     * which is what the battle page needs. The GM chat embeds the same
     * partial in its side panel (#345): the load-time call below finds it
     * there just the same, and a container built after load is wired by
     * calling this with that container. Every lookup is by id within the
     * scope, so a page carries one arena. Wiring twice is a no-op.
     * @param {ParentNode} [scope]
     */
    function initBattlePage(scope) {
        const root = scope || document;
        const byId = (id) => root.querySelector(`#${id}`);
        const viewScript = byId('battle-view');
        const arena = byId('battle-arena');
        const pinned = root.querySelector(PINNED_BLOCK);
        if (!viewScript || !arena) {
            // The lobby has the bar alone.
            if (pinned) { keepToItsHalf(pinned); }
            return;
        }
        if (arena.dataset.wired) { return; }
        arena.dataset.wired = 'true';
        const roster = byId('battle-roster');
        const log = byId('battle-log');
        const button = byId('advance-turn');
        const statusChip = byId('battle-status');
        const turnLabel = byId('battle-turn');
        const panel = byId('turn-panel');
        const seatsScript = byId('battle-seats');
        const labelsScript = byId('battle-status-labels');
        const statusLabels = labelsScript ? JSON.parse(labelsScript.textContent) : {};
        const pendingScript = byId('battle-pending');
        // The turn panel's own words (#94), the server's, once per page.
        const panelWordsScript = byId('battle-turn-panel-words');
        if ((panel || button || byId('restart-group')) && !panelWordsScript) {
            // battle/_arena.html renders it beside the panel; a page that
            // lost it would fail at the first word, with no name for why.
            // Advance and Restart say their requests in its words (#405).
            throw new Error('the turn panel has no #battle-turn-panel-words block (#94)');
        }
        const panelWords = panelWordsScript ? JSON.parse(panelWordsScript.textContent) : null;
        const isDm = Boolean(panel && panel.dataset.isDm);
        const staleSlot = byId('battle-stale-slot');
        const resultSlot = byId('battle-result');
        const playersLede = byId('battle-players-lede');
        const menuReturn = byId('menu-return');
        const aimBar = byId('arena-aim-bar');
        const castStatus = byId('cast-status');
        // Set once the panel is first drawn: see keepToItsHalf.
        let pinnedHeight = { decide() {}, hold() {}, release() {} };
        // What the Advance button last said, as the server drew it.
        let advance = button ? {
            label: button.textContent.trim(),
            enabled: !button.disabled,
            waiting_on: button.dataset.waitingOn || '',
        } : null;

        /**
         * Whether ``html``, a stale-pools notice the server rendered (or
         * ``""`` for none), differs from the one in the slot. A poll that
         * brings a new one -- the records moved while a player's move is
         * awaited -- counts as a change (#892); the notice's data-record
         * (views.advance_control's stale_record) decides it, never the HTML,
         * whose CSRF token is masked afresh on every render, so the Game
         * Master's control is not replaced under the pointer each poll (#134).
         */
        function staleChanged(html) {
            if (!staleSlot || typeof html !== 'string') { return false; }
            return staleRecord(staleFragment(html)) !== staleRecord(staleSlot);
        }

        /** The notice ``html`` as nodes, not yet on the page. */
        function staleFragment(html) {
            const holder = document.createElement('template');
            holder.innerHTML = html.trim();
            return holder.content;
        }

        /**
         * Show the stale-pools notice the server rendered, or clear it (#842).
         * A notice whose record is the one shown keeps its nodes, so the
         * Game Master's control is not replaced under the pointer (#134),
         * and takes the fresh render's hidden fields: its CSRF token is the
         * newest, should the Game Master have signed in again elsewhere and
         * the secret turned over. The server renders it from the advance
         * endpoint or a poll, whose own path the Game Master's form would
         * otherwise return to, so the form is pointed back at this page (the
         * battle's or the GM chat's).
         */
        function renderStale(html) {
            if (!staleSlot || typeof html !== 'string') { return; }
            const fresh = staleFragment(html);
            if (staleRecord(fresh) === staleRecord(staleSlot)) {
                fresh.querySelectorAll('input[type="hidden"][name]').forEach((input) => {
                    const kept = staleSlot.querySelector(
                        `input[type="hidden"][name="${input.name}"]`
                    );
                    if (kept) { kept.value = input.value; }
                });
            } else {
                staleSlot.replaceChildren(fresh);
            }
            const back = staleSlot.querySelector('input[name="next"]');
            if (back) {
                back.value = pageAddress(panel);
            }
        }

        /**
         * Say how the battle came out, from the server's rendering, and take
         * away the count of who it waits for; a restart, whose rendering is
         * empty, puts both back (#366).
         */
        function renderResult(html) {
            if (resultSlot && typeof html === 'string') {
                resultSlot.innerHTML = html;
                resultSlot.hidden = !html;
            }
            if (playersLede) {
                playersLede.hidden = TERMINAL_STATUSES.includes(currentStatus);
            }
        }

        /**
         * Render a refusal of stale pools (#842) from the 409 that carries
         * the notice and the Game Master's control; they stay in the slot
         * until a reload or an advance clears them. The Advance button and a
         * player's choice reach the same refusal and are answered alike
         * (#112). True when the refusal was rendered here; anything else is
         * left to the caller's notice.
         */
        function showStale(data, status) {
            if (status !== 409 || !staleSlot || !data || !data.stale_html) {
                return false;
            }
            renderStale(data.stale_html);
            if (data.advance) { paintAdvance(data.advance); }
            return true;
        }

        /** Whether the battle waits on a figure this viewer plays. */
        function yourMove() {
            return Boolean(pending && pending.is_you);
        }

        /**
         * Whether the Advance button is the way to the menu (#359): it says
         * the battle waits on a figure, and the menu that settles it is this
         * viewer's. For anyone else it stays the disabled statement it was.
         */
        function advanceGoesToMenu() {
            return Boolean(advance.waiting_on) && yourMove();
        }

        /**
         * Whether there is a result to lead to (#366): the battle is over,
         * and how it came out is said above the board, which a reader down
         * the log has scrolled past. The Advance button does, for whoever
         * runs the battle, and #menu-return for anyone.
         */
        function resultToSee() {
            return TERMINAL_STATUSES.includes(currentStatus)
                && Boolean(resultSlot) && !resultSlot.hidden;
        }

        /**
         * The Advance button, from the server's readout
         * (views.advance_control), whose move it is and whether it is over.
         * @param {{label: string, enabled: boolean, waiting_on: string}} readout
         */
        function paintAdvance(readout) {
            if (!button) { return; }
            advance = readout;
            const toMenu = advanceGoesToMenu();
            const toResult = resultToSee();
            button.textContent = advance.label;
            button.dataset.waitingOn = advance.waiting_on;
            button.disabled = !advance.enabled && !toMenu && !toResult;
            button.classList.toggle('is-way-to-menu', toMenu);
            button.classList.toggle('is-way-to-result', toResult);
            if (toMenu) {
                button.title = filledWords(
                    wordsFor(panelWords, pending).to_menu, { name: pending.display_name }
                );
            } else if (toResult) {
                button.title = panelWords.to_result;
            } else {
                button.removeAttribute('title');
            }
        }

        /**
         * What is chosen on the menu, or open to choose in: the open spell,
         * the craft's tier, or else the option; null when nothing is.
         * @returns {{control: HTMLElement, opened: HTMLElement}|null} its own
         *     button, and what it opened, which may hold the button
         */
        function chosenOnMenu() {
            const spell = panel.querySelector('.turn-spell-group');
            if (spell) { return { control: spell.querySelector('.turn-spell'), opened: spell }; }
            const tier = panel.querySelector('.turn-craft-tier[aria-pressed="true"]');
            if (tier) {
                return {
                    control: tier,
                    opened: tier.parentElement.querySelector('.turn-craft-picked') || tier,
                };
            }
            const option = panel.querySelector(
                '.turn-option[aria-pressed="true"], .turn-option[aria-expanded="true"]'
            );
            return option && { control: option, opened: option };
        }

        /**
         * CAST SPELL and the spells it opened beneath it, while they are
         * open (tarmar-studio #391); null while they are shut.
         * @returns {{control: HTMLElement, opened: HTMLElement}|null}
         */
        function castOpened() {
            const control = panel.querySelector('.turn-option-cast[aria-expanded="true"]');
            const stage = control && panel.querySelector(STAGE_SELECTOR);
            return stage ? { control, opened: stage } : null;
        }

        /**
         * Scroll what is chosen on the menu into sight with what it opened,
         * above what keeps to the bottom edge there: its own button first,
         * where there is not the room for both. What is in sight stays put.
         * @param {{control: HTMLElement, opened: HTMLElement}} chosen
         * @param {HTMLElement} [held] - the control in it that was pressed,
         *     which comes first instead where there is not the room
         */
        function showChosen({ control, opened }, held = control) {
            const scroller = scrollerOf(control);
            const box = scroller === scrollerOf(document.body)
                ? { top: 0, bottom: window.innerHeight } : scroller.getBoundingClientRect();
            // Where the footer comes to rest once the menu runs on beneath
            // it, wherever it stands now.
            const kept = Array.from(panel.querySelectorAll('.turn-footer, .turn-confirm'))
                .filter(sticks)
                .map((node) => ({
                    height: node.getBoundingClientRect().height,
                    inset: parseFloat(getComputedStyle(node).bottom) || 0,
                }))
                .filter(({ height }) => height > 0)
                .map(({ height, inset }) => height + inset);
            const foot = box.bottom - Math.max(0, ...kept);
            const { top, bottom } = control.getBoundingClientRect();
            const end = Math.max(bottom, opened.getBoundingClientRect().bottom);
            if (held !== control && end - top > foot - box.top) {
                showChosen({ control: held, opened: held });
                return;
            }
            const spare = Math.max(0, (foot - box.top) - (end - top));
            let by = 0;
            if (top < box.top) {
                by = top - box.top - Math.min(CLEARANCE, spare);
            } else if (end > foot) {
                by = Math.min(end - foot + Math.min(CLEARANCE, spare), top - box.top);
            }
            // Down to a whole pixel, which is all a browser scrolls by, or
            // the top edge could be part of one out of sight.
            if (by) { scroller.scrollTop += Math.floor(by); }
        }

        /**
         * The focus key of the control last pressed on the menu. Read from
         * the press, since Safari gives a pressed button no focus.
         */
        let pressedKey = '';
        if (panel) {
            panel.addEventListener('click', ({ target }) => {
                const control = target.closest('[data-focus-key]');
                pressedKey = control ? control.dataset.focusKey : '';
            }, true);
        }

        /**
         * Make the choice a press on the menu asks for and keep it in sight
         * (#365): what it opens, and what the footer then says of it, may
         * push it off a phone or cover it. What was pressed stays under the
         * finger while a row above it closes, as far as there is room.
         * Pinned, the choices keep their own place (:func:`showOpenSpell`).
         * @param {function} choose
         * @param {function(): ?{control: HTMLElement, opened: HTMLElement}}
         *     [chosenAfter] - what the press chose, read once it is made
         */
        function keepingTheChoice(choose, chosenAfter = chosenOnMenu) {
            const pressed = () => elementByFocusKey(panel, pressedKey);
            const before = pressed();
            const was = before && before.getBoundingClientRect().top;
            choose();
            if (pinned && sticks(pinned)) { return; }
            const held = pressed();
            if (before && held) {
                scrollerOf(panel).scrollTop += held.getBoundingClientRect().top - was;
            }
            const chosen = chosenAfter();
            if (!chosen) { return; }
            // With a spell closed again nothing is chosen but to cast one,
            // and the reader is among the spells. CAST SPELL pressed itself
            // asks for :func:`castOpened` instead.
            if (chosenAfter === chosenOnMenu && chosen.control.matches('.turn-option-cast')) {
                return;
            }
            showChosen(chosen, held && chosen.opened.contains(held) ? held : chosen.control);
        }

        /**
         * Bring the menu on screen, with what is chosen on it, and put focus
         * on it (#359, #365).
         */
        function goToMenu() {
            const { top } = panel.getBoundingClientRect();
            if (top < 0 || top > window.innerHeight / 2) {
                panel.scrollIntoView({ block: 'start' });
            }
            const chosen = chosenOnMenu();
            const control = (castReady() && panel.querySelector('.turn-confirm'))
                || (chosen && chosen.control)
                || panel.querySelector('.turn-option:not(:disabled)')
                || panel.querySelector('.turn-ai-choose');
            if (!control) { return; }
            control.classList.add(LED_TO_CLASS);
            control.focus();
            uncover(control, covers());
            if (chosen) { showChosen(chosen); }
            // Whom the spell would strike is read with the button that casts
            // it. With large text in a small window it is not kept beside it.
            const said = castReady() && panel.querySelector('.turn-cast-said');
            if (said && !inWindow(said)) { said.scrollIntoView({ block: 'start' }); }
        }

        /** Bring how the battle came out on screen and put focus on it (#366). */
        function goToResult() {
            resultSlot.scrollIntoView({ block: 'nearest' });
            resultSlot.focus({ preventScroll: true });
            uncover(resultSlot, covers());
        }

        /** What battle.css may stick over the page: see uncover. */
        function covers() {
            return [
                { node: pinned, edge: 'top' },
                { node: panel && panel.querySelector('.turn-footer'), edge: 'bottom' },
                { node: panel && panel.querySelector('.turn-confirm'), edge: 'bottom' },
                { node: menuReturn, edge: 'bottom' },
            ];
        }

        /** What the way back says as it stands, or null before it says any. */
        let wayBackSays = null;

        /**
         * Write what the way back says, where it says something else now. It
         * is painted at every scroll, and a press begun on words that are
         * taken away under it, even for the same ones, is not heard.
         * @param {string} words
         * @param {string} [warning] - what is said under them
         */
        function sayOnWayBack(words, warning = '') {
            const says = JSON.stringify([words, warning]);
            if (says === wayBackSays) { return; }
            wayBackSays = says;
            menuReturn.textContent = words;
            if (!warning) { return; }
            const line = document.createElement('span');
            line.className = 'battle-menu-return-warning';
            line.textContent = warning;
            menuReturn.append(' ', line);
        }

        /**
         * The way back to a choice that cannot be taken from here (#359): it
         * shows while the control that takes it, the awaited player's "Take
         * this action" or a runner's "Have the AI choose", is not wholly in
         * the window, whatever else of the menu is. With a spell ready to
         * cast it says so, and whether that would strike the caster's own
         * side (#365). Once the battle is over it says that and
         * leads to the result (#366), while who won is out of sight and no
         * Advance button in the window says the same.
         */
        function paintMenuReturn() {
            if (!menuReturn) { return; }
            if (resultToSee()) {
                sayOnWayBack(menuReturn.dataset[currentStatus]);
                menuReturn.title = panelWords.to_result;
                const { top } = resultSlot.getBoundingClientRect();
                menuReturn.hidden = Boolean(button && inWindow(button))
                    || (top >= pinnedFoot() - ROUNDING
                        && inWindow(resultSlot.firstElementChild || resultSlot));
                return;
            }
            menuReturn.removeAttribute('title');
            const takes = panel.querySelector('.turn-confirm, .turn-ai-choose');
            menuReturn.hidden = !takes || inWindow(takes);
            if (takes) {
                const ready = castReady();
                const { landing } = (ready && openCasting().aiming) || {};
                sayOnWayBack(
                    ready
                        ? filledWords(panelWords.to_cast, { spell: ready.name })
                        : filledWords(
                            yourMove() ? wordsFor(panelWords, pending).to_menu
                                : panelWords.to_ai_choice,
                            { name: pending.display_name }
                        ),
                    landing && landing.own ? filledWords(panelWords.to_cast_own_side) : ''
                );
            }
        }

        initDiceToggle(log, root);
        // The log's scoring switch and the turn menu's are one (#205): each
        // keeps the other in step.
        const showLogScoring = initScoringToggle(log, root, (shown) => {
            showScoring = shown;
            renderPanel();
        });

        // What to draw, not the rules state: the server computes this per
        // profile (see battle/viewmodel.py).
        let view = JSON.parse(viewScript.textContent);
        let seats = seatsScript ? JSON.parse(seatsScript.textContent) : [];
        let pending = pendingScript ? JSON.parse(pendingScript.textContent) : null;
        let currentStatus = null;
        let currentTurn = null;
        let selectedIndex = null;
        // The cast stage is open when the player has declared a cast and
        // not yet picked a spell or stood down (#250's cast gate).
        let castOpen = false;
        // The spell the cast stage has open, whom it names or the hex it is
        // aimed at (#365), or null: as castPickOf reads it.
        let castPick = null;
        // A spell left half made when the battle moved on (heldCast), until
        // its figure's menu has all of it, or null; and what that menu does
        // not have of it (castStillHeld), which stays in words until the
        // reader chooses something else.
        let halfMade = null;
        let castLost = '';
        // The tier the reader has picked in the craft control while the
        // figure it names is still to be chosen (tarmar-studio #208), or
        // null: {working, row}, as craftPickOf reads it.
        let craftPick = null;
        // The hex picked for the selected option (#819, #866), or for the
        // open spell's Shift, which may be picked before its target (#365);
        // or null.
        let destination = null;
        // Whether a press on the board picks that Shift, and does not aim.
        let pickingShift = false;
        let showScoring = scoringPreference();
        let actionBusy = false;
        // Battle-global sequence high-water mark, for incremental polling.
        let lastSequence = (view.next_sequence || 1) - 1;
        // Who is awaited and who sits where, as last drawn. A pause that
        // moves from one seated figure to the next writes no event and
        // keeps the turn and the status (the partial turn rolls back), so
        // this is the only thing a poll can see change (#9).
        const seatsAndPause = (seatList, pause) => JSON.stringify(
            { seats: seatList, pending: pause }
        );
        let lastSeatsAndPause = seatsAndPause(seats, pending);
        // The turn so far the page last received (#330), as turnSoFarKey
        // writes it: the first render's, read before the reader can touch
        // it, then each applied response's.
        const shownSoFar = log ? log.querySelector(`#${TURN_SO_FAR_ID}`) : null;
        let lastTurnSoFar = shownSoFar ? shownSoFar.outerHTML : '';
        // The menu a selection was made on: the figure, the turn and its
        // options. A Game Master's ruling rebuilds the awaited figure's menu
        // in place (tarmar-studio #215), the same figure and turn with other
        // options, so a selection made on the old menu goes with it rather
        // than landing on whatever option now sits at its place.
        const awaitedMenu = (pause) => (pause ? JSON.stringify([
            pause.combatant_id, pause.turn, pause.candidates, pause.magic,
        ]) : '');
        // Counts every response the page applies. A poll asked before an
        // act or an advance was answered may describe the battle before
        // it: applied after it, that would redraw the earlier pause, or
        // read a turn that went backwards as a restart and reload (#9).
        let appliedCount = 0;
        // Which combatants' attribute panels the reader has open (#302).
        // The poll repaints the roster every couple of seconds; this is
        // what keeps an opened panel open across those repaints.
        const openDetail = new Set();

        // Click-to-rename options for roster cards, when the template
        // supplies the endpoint. A saved rename answers with the whole
        // battle payload, applied as a poll's is (state-driven, house
        // rules): a rename while the battle waits rewrites the pause's menu
        // and turn so far as well as the board (tarmar-studio #340).
        const renameOptions = roster.dataset.renameUrl ? {
            url: roster.dataset.renameUrl,
            onRenamed: (data) => applyBattleResponse(data),
        } : undefined;

        /** The selected option, while the awaited figure is this viewer's. */
        function selectedCandidate() {
            if (!pending || !pending.is_you || selectedIndex == null) { return null; }
            return (pending.candidates || [])[selectedIndex] || null;
        }

        /**
         * The arena, with the hex picker while a placing option is selected.
         *
         * A repaint replaces every hex, so the one keyboard focus was on
         * (or ``focusOn``, the hex just picked) takes focus back afterwards,
         * as the turn panel's controls do (#646): a person picking hexes by
         * keyboard stays on the board rather than landing on the option.
         */
        function drawArena(focusOn) {
            const active = document.activeElement;
            const onAim = Boolean(active && active.closest('.arena-aim'));
            const held = focusOn ? hexKey(focusOn)
                : (active && arena.contains(active) && active.getAttribute('data-hex'));
            const aim = drawnAim();
            renderArena(
                arena, view, drawnPicker(Boolean(aim)),
                TERMINAL_STATUSES.includes(currentStatus), aim,
                viewersFigures(seats, pending)
            );
            if (!held) { return; }
            // A hex the Shift was picked from is also one to aim at: the
            // keyboard goes on to where the aim is, or a second press there
            // would aim at the caster's own hex.
            const again = aim && !aim.marksOnly && !onAim && !focusOn
                ? arena.querySelector(AIM_STOP)
                : arena.querySelector(`[role="button"][data-hex="${held}"]`);
            if (again) { again.focus({ preventScroll: true }); }
        }

        /** The button of the board the Tab key stops at while it aims. */
        const AIM_STOP = '.arena-aim-hex[tabindex="0"]';

        /**
         * The hex picker ``renderArena`` draws: for the open spell's Shift,
         * or else for the option selected; null when neither moves the figure.
         * @param {boolean} aims - whether the spell is aimed on the board too
         */
        function drawnPicker(aims) {
            const picker = destinationPicker(
                openRow() ? openShifts() : selectedCandidate(), destination,
                wordsFor(panelWords, pending),
                (hex) => {
                    const picked = sameHex(hex, destination) ? null : hex;
                    if (aims) {
                        keepingTheBoard(() => shiftTo(picked));
                        return;
                    }
                    shiftTo(picked, hex);
                },
            );
            if (!picker || !aims) { return picker; }
            return {
                ...picker,
                marksOnly: !pickingShift,
                onLeave: () => {
                    boardAims();
                    elementByFocusKey(panel, BOARD_SHIFTS_FOCUS).focus();
                },
            };
        }

        /** The row of the spell the cast stage has open, or null. */
        function openRow() {
            const casting = openCasting();
            const row = casting && casting.rows.find(({ key }) => key === casting.pick.row);
            return row || null;
        }

        /** The hexes the open spell's caster may Shift to first, or null. */
        function openShifts() {
            const casting = openCasting();
            return casting && shiftsOf(openRow(), casting.pick);
        }

        /**
         * The pause as the menu shows it: read from the hex of the open
         * spell's Shift, which comes before the cast (#365).
         */
        function pauseShown() {
            return castOpen && castPick && castPick.row
                ? pauseFrom(pending, destination) : pending;
        }

        /**
         * Pick the hex to move to, or none, and go back to aiming. A spell is
         * aimed again as it was from the hex it would now be cast from, and
         * what of that may not be is said (:func:`takeUpCast`).
         * @param {number[]|null} hex
         * @param {number[]} [focusOn] - the hex the keyboard stays on
         */
        function shiftTo(hex, focusOn) {
            const held = (castLost && halfMade) || heldCast(pauseShown(), {
                selectedIndex, castOpen, castPick, destination, pickingShift,
            });
            destination = hex;
            pickingShift = false;
            if (held) {
                halfMade = { ...held, destination, pickingShift };
                takeUpCast();
            }
            renderPanel();
            drawArena(focusOn);
        }

        /** Turn the board back to aiming. */
        function boardAims() {
            pickingShift = false;
            renderPanel();
            drawArena();
        }

        /**
         * Change the menu and keep the board where it is in the window, for
         * the hand that is on it.
         * @param {function} change
         */
        function keepingTheBoard(change) {
            const { top } = arena.getBoundingClientRect();
            pinnedHeight.hold();
            change();
            // Where the menu is above the board and not pinned, it may have
            // changed its height. Browsers scroll by whole pixels, and draw
            // the board on whole pixels too: the part of one left over could
            // show as one, so the board's own margin takes it. Never above 0,
            // where it would be lost in the margin of the heading above.
            arena.style.marginTop = '';
            const moved = arena.getBoundingClientRect().top - top;
            const scrolled = Math.floor(moved);
            scrollerOf(arena).scrollTop += scrolled;
            arena.style.marginTop = `${scrolled - moved}px`;
        }

        /**
         * The menu's castings as the cast stage lists them, what it has open
         * and the aiming of that, while the stage is open and the awaited
         * figure is this viewer's; null otherwise.
         */
        function openCasting() {
            if (!castOpen || !yourMove()) { return null; }
            const { candidates, magic } = pauseShown();
            const rows = castRows(magic, splitCastCandidates(candidates, magic));
            const pick = castPickOf(rows, { selectedIndex, castPick });
            return { rows, pick, aiming: aimingOf(magic, rows, pick) };
        }

        /** The spell that only has to be confirmed (#365), or null. */
        function castReady() {
            const casting = selectedIndex === null ? null : openCasting();
            const row = casting && casting.rows.find(({ key }) => key === casting.pick.row);
            return row ? row.spell : null;
        }

        /** Hold a pick of the open spell, with the mana put into it kept. */
        function takeAim(row, pick) {
            castPick = pick;
            pickingShift = false;
            letGoOfLost();
            const offer = offerOf(row, pick);
            selectedIndex = offer ? sameMana(row, offer, selectedIndex) : null;
            renderPanel();
        }

        /**
         * Aim the open spell at the enemy in one of the board's hexes, or,
         * without one ``named``, at the hex.
         */
        function aimAt(aiming, entry, named) {
            keepingTheBoard(() => {
                takeAim(aiming.row, pickAt(aiming, entry, named));
                drawArena(arena.contains(document.activeElement) ? entry.hex : null);
            });
        }

        /**
         * The aiming ``renderArena`` draws for the open spell (#365), or null
         * when none is aimed; and, beside it, the bar beneath the board.
         */
        function drawnAim() {
            const casting = openCasting();
            const aiming = casting && casting.aiming;
            if (aimBar) {
                renderAimBar(aimBar, panelWords, yourMove() ? castLost : '', aiming ? {
                    note: castNoteOf(
                        panelWords, casting.rows, casting.pick, aiming, pickingShift
                    ),
                    aiming,
                    orientation: view.arena.orientation,
                    onAim: (entry) => aimAt(aiming, entry),
                } : null);
            }
            if (!aiming) { return null; }
            return {
                marksOnly: pickingShift,
                shifted: destination && { id: pending.combatant_id, hex: destination },
                entries: aiming.aim.hexes,
                isAimed: (entry) => (aiming.offer
                    ? aiming.names(entry) === aiming.offer : entry === aiming.entry),
                cursor: aiming.cursor,
                landing: aiming.landing,
                landingAt: aiming.landingOn,
                boardLabel: filledWords(panelWords.aim_board, {
                    spell: aiming.row.spell.name,
                }),
                label: (entry) => {
                    const named = aiming.names(entry);
                    const { line: strikes } = aiming.landingOn(entry);
                    return named
                        ? filledWords(panelWords.aim_figure, {
                            name: named.target.target_name, hex: entry.name, strikes,
                        }).trim()
                        : filledWords(panelWords.aim_hex, { at: entry.at, strikes });
                },
                onAim: (entry) => aimAt(aiming, entry, aiming.names(entry)),
                onLeave: () => {
                    const back = panel.querySelector(
                        '.turn-spell-controls [aria-pressed="true"]'
                    ) || elementByFocusKey(panel, CAST_HEX_FOCUS);
                    back.focus();
                },
            };
        }

        /**
         * Lead from the menu to the board to aim the open spell at a hex
         * (#365): from here a press on an enemy aims at the hex under it, and
         * a spell that followed one goes at the hex it would have landed in.
         * The board comes onto the screen where the menu had pushed it off,
         * as on a phone, and the keyboard goes to the hex the aim is on.
         */
        function goToBoard() {
            const { aiming } = openCasting();
            takeAim(aiming.row, {
                ...NO_CAST_PICK,
                row: aiming.row.key,
                hex: aiming.landing ? aiming.landing.hex : null,
                byHex: true,
            });
            drawArena();
            comeToBoard(arena.querySelector(AIM_STOP));
        }

        /** Lead from the menu to the board to pick the open spell's Shift. */
        function goToShifts() {
            pickingShift = true;
            renderPanel();
            drawArena();
            comeToBoard(arena.querySelector('.arena-destination.is-chosen')
                || arena.querySelector('.arena-destination'));
        }

        /**
         * Bring the board onto the screen, where the menu had pushed it off,
         * and the keyboard to one of its hexes.
         * @param {SVGElement} hex
         */
        function comeToBoard(hex) {
            if (!inWindow(arena)) { arena.scrollIntoView({ block: 'start' }); }
            uncover(arena, covers().filter(({ edge }) => edge === 'top'));
            hex.focus({ preventScroll: true });
            // The board may be taller than the room there is for it.
            if (!inWindow(hex)) { hex.scrollIntoView({ block: 'center' }); }
            uncover(hex, covers());
        }

        /**
         * A cast selection is dropped whenever the stage closes, and a tier
         * picked in its craft control with it. The continuation of a craft
         * that stands is an option of the menu, not of the stage
         * (tarmar-studio #208), and stays selected.
         */
        function closeCastStage() {
            pickingShift = false;
            castOpen = false;
            letGoOfLost();
            castPick = null;
            craftPick = null;
            if (!pending || selectedIndex == null) { return; }
            const { continuation } = splitCastCandidates(pending.candidates, pending.magic);
            const selected = (pending.candidates || [])[selectedIndex];
            if (selected && selected.spell_key
                    && !continuation.some(({ index }) => index === selectedIndex)) {
                selectedIndex = null;
            }
        }

        /**
         * Have a screen reader say what the menu now says of the open spell
         * (#365): wherever it was aimed from, the line by the button is drawn
         * anew each time, and only an element that stays is listened to.
         */
        function announceCast() {
            if (!castStatus) { return; }
            const lines = `#${CAST_SAID_ID} > p`
                + (openRow() ? `, #${NEEDS_ID}:not(.is-met)` : '');
            const said = Array.from(
                panel.querySelectorAll(lines), (line) => line.textContent
            ).join(' ');
            if (castStatus.textContent !== said) { castStatus.textContent = said; }
        }

        function renderPanel() {
            if (!panel) { return; }
            // The pause these buttons are being built for. Held here rather
            // than read from `pending` when a button is pressed, so the body
            // names the menu the person actually looked at even if the poll
            // has moved the battle on since (#644). The server refuses the
            // mismatch and the arena shows why.
            const answering = pending;
            // The hex of a spell's Shift goes with the spell, whomever it
            // names and whatever mana goes in; any other option's with the
            // option.
            const keepShift = (wasOpen) => {
                const option = wasOpen && openShifts();
                if (!destination || !option
                        || !option.destinations.some((hex) => sameHex(hex, destination))) {
                    destination = null;
                }
                pickingShift = false;
            };
            renderTurnPanel(panel, pauseShown(), {
                words: wordsFor(panelWords, answering),
                isDm,
                selectedIndex,
                castOpen,
                castPick,
                castLost,
                craftPick,
                showScoring,
                busy: actionBusy,
                destination,
                pickingShift,
                onClearDestination: () => shiftTo(null),
                onBoardAims: boardAims,
                onGoToShifts: goToShifts,
                onToggleScoring: () => {
                    showScoring = !showScoring;
                    rememberScoringPreference(showScoring);
                    showLogScoring(showScoring);
                    renderPanel();
                },
                onSelect: (index) => {
                    const wasOpen = Boolean(openRow());
                    letGoOfLost();
                    selectedIndex = index === selectedIndex ? null : index;
                    if (selectedIndex != null) {
                        // The spell and the craft control stay open on the
                        // option selected, and close for any other
                        // (tarmar-studio #208, #365).
                        const split = splitCastCandidates(
                            answering.candidates, answering.magic
                        );
                        const pick = craftPickOf(everyCasting(split.crafts), { selectedIndex });
                        craftPick = pick.working ? pick : null;
                        const cast = castPickOf(
                            castRows(answering.magic, split), { selectedIndex, castPick }
                        );
                        castPick = cast.row ? cast : null;
                    }
                    keepShift(wasOpen);
                    keepingTheChoice(() => {
                        drawArena();
                        renderPanel();
                    });
                },
                // A spell of the stage, and whom it names (#365): what the
                // stage has open, and the option that casts it, when nothing
                // is left to choose.
                onCastPick: (pick, index) => {
                    const wasOpen = Boolean(openRow());
                    castPick = pick;
                    letGoOfLost();
                    craftPick = null;
                    selectedIndex = index;
                    keepShift(wasOpen);
                    keepingTheChoice(() => {
                        drawArena();
                        renderPanel();
                    });
                },
                onGoToBoard: goToBoard,
                // The craft control's tier and figure (tarmar-studio #208):
                // what it has open, and the option that names, when the menu
                // holds one for it; picking an open tier again closes it.
                onCraftPick: (pick, index) => {
                    craftPick = pick;
                    letGoOfLost();
                    castPick = null;
                    selectedIndex = index;
                    destination = null;
                    pickingShift = false;
                    keepingTheChoice(() => {
                        drawArena();
                        renderPanel();
                    });
                },
                // The spells come clear of the footer with CAST SPELL, as a
                // spell pressed does with what it opened (#365, #391).
                onCastOpen: () => {
                    keepingTheChoice(() => {
                        if (castOpen) { closeCastStage(); } else { castOpen = true; }
                        drawArena();
                        renderPanel();
                    }, castOpened);
                },
                onCastClose: () => {
                    closeCastStage();
                    drawArena();
                    renderPanel();
                },
                onConfirm: (candidate) => submitAction(Object.assign({
                    combatant_id: answering.combatant_id,
                    turn: answering.turn,
                    // The menu the choice was made on (#215 review): a ruling
                    // can rebuild it for the same figure and turn.
                    menu: answering.menu,
                    letter: candidate.letter,
                    spell_key: candidate.spell_key || '',
                // The mana a pushed copy pushes (#960), and that a borrowing
                // copy borrows (tarmar-engine #28), only for such a copy: the
                // server takes neither as the plain cast. Whose Runaway an
                // anchor takes back (tarmar-engine #30), only for an anchor.
                // The mana a counter commits against the caster its target
                // names (tarmar-engine #31), only for a counter.
                // That a cast is a True cast (tarmar-engine #77), only for
                // one: the menu holds the same spell's recipe cast beside it,
                // and the server takes a choice without the mark as that.
                // The hex only when one was picked (#819, #866): with none
                // the option makes its own move, as it always has.
                // A spell aimed at a hex (#365) names no figure.
                }, castPick && castPick.hex
                    ? { target_hex: castPick.hex } : { target_id: candidate.target_id },
                candidate.push_mana ? { push_mana: candidate.push_mana } : {},
                candidate.borrow ? { borrow: true } : {},
                candidate.true_cast ? { true_cast: true } : {},
                candidate.anchor_target != null
                    ? { anchor_target: candidate.anchor_target } : {},
                candidate.counter_mana != null
                    ? { counter_mana: candidate.counter_mana } : {},
                destination ? { destination } : {})),
                onAiChoose: () => submitAction({
                    combatant_id: answering.combatant_id,
                    turn: answering.turn,
                    menu: answering.menu,
                    ai: true,
                }),
            });
            pinnedHeight.decide();
            announceCast();
        }

        /** Forget what was chosen on the menu before. */
        function dropChoice() {
            selectedIndex = null;
            castOpen = false;
            castPick = null;
            castLost = '';
            craftPick = null;
            destination = null;
            pickingShift = false;
        }

        /**
         * Open the spell left half made on its figure's new menu, aimed as it
         * was wherever that still may be (#365), with its Shift where that
         * may still be made. While some of it may not, it is looked for again
         * on every menu after, as it first was.
         */
        function takeUpCast() {
            // A push's menu (#385) has no spell on it: the cast waits.
            if (!halfMade || !yourMove() || pending.panel_words
                    || pending.combatant_id !== halfMade.combatantId) { return; }
            castOpen = true;
            ({
                castPick, selectedIndex, castLost, destination, pickingShift,
            } = castStillHeld(panelWords, pending, halfMade));
            if (!castLost) { halfMade = null; }
        }

        /** The reader has chosen something else than what was lost. */
        function letGoOfLost() {
            if (!castLost) { return; }
            castLost = '';
            halfMade = null;
        }

        // Advance, restart, act, and the state poll all answer in the same
        // shape — status, turn, view, events, seats, pending — so one
        // function applies any of them to the page.
        function applyBattleResponse(data) {
            const keepPlace = holdReadersPlace(log);
            view = data.view;
            seats = data.seats || seats;
            insertTurns(log, data.turns_html || []);
            renderTurnSoFar(log, data.turn_so_far_html);
            if (typeof data.turn_so_far_html === 'string') {
                lastTurnSoFar = turnSoFarKey(data.turn_so_far_html);
            }
            renderRoster(
                roster, view, renameOptions, seatsById(seats), openDetail, panelWords
            );
            statusChip.textContent = statusLabel(data.status, statusLabels);
            turnLabel.textContent = data.turn;
            currentStatus = data.status;
            currentTurn = data.turn;
            lastSequence = (view.next_sequence || 1) - 1;
            appliedCount += 1;
            const before = pending;
            pending = data.pending || null;
            lastSeatsAndPause = seatsAndPause(seats, pending);
            if (!pending || awaitedMenu(pending) !== awaitedMenu(before)) {
                pinnedHeight.release();
                if (!castLost) {
                    halfMade = heldCast(pauseFrom(before, destination), {
                        selectedIndex, castOpen, castPick, destination, pickingShift,
                    }) || halfMade;
                }
                dropChoice();
                takeUpCast();
            }
            renderResult(data.result_html);
            repaintSurrender(
                data.surrender_html,
                seats,
                pageAddress(panel),
                root
            );
            const onTheBoard = [arena, aimBar]
                .some((part) => part && part.contains(document.activeElement));
            drawArena();
            renderPanel();
            if (onTheBoard && document.activeElement === document.body) {
                // What the keyboard was on went with the aim: to the menu,
                // which says why.
                const option = panel && panel.querySelector('.turn-option:not(:disabled)');
                if (option) { option.focus({ preventScroll: true }); }
            }
            refusedMoveNotices(data.events || [], seats).forEach(
                (message) => uiNotify(message)
            );
            // The board has changed, and in a fight that writes to records
            // so has each saved character's record (#750, #751): anything on
            // the page drawn from those records -- the GM chat's Characters
            // tab -- refetches on this rather than waiting for a chat frame.
            document.dispatchEvent(
                new CustomEvent('battle-applied', {
                    detail: {
                        status: data.status,
                        live: data.live,
                        bareHanded: data.bare_handed,
                    },
                })
            );
            // Every response says whether the records moved under the fight,
            // a poll while a player's move is awaited included (#842).
            if (Object.prototype.hasOwnProperty.call(data, 'stale_html')) {
                renderStale(data.stale_html);
            }
            // The Game Master's rulings, repainted from the records (#867, #37).
            repaintRulings(
                data.rulings_html,
                pageAddress(panel),
                root
            );
            if (button) {
                // The label and the disabled state are the server's
                // (views.advance_control): in a mixed battle the button
                // has to name whose move it stopped for, and that answer
                // belongs beside the rule that produces it. Older payloads
                // carry no readout, so the status rule stays as the
                // fallback rather than blanking the button.
                paintAdvance(data.advance || {
                    label: button.textContent,
                    enabled: !TERMINAL_STATUSES.includes(data.status)
                        && data.status !== 'awaiting',
                    waiting_on: '',
                });
            }
            pinnedHeight.decide();
            // Last, once everything above the log has its new height too.
            keepPlace();
            // Where that left the reader says whether they need a way back.
            paintMenuReturn();
        }

        /**
         * Grey ``button`` while its request is on its way, saying so on it
         * (#405), as "Take this action" says "Sending your move" (#401).
         * @param {HTMLButtonElement} button
         * @param {string} busy - what the button says meanwhile
         * @returns {function(): void} puts back what the button said
         */
        function sayBusy(button, busy) {
            const said = button.textContent;
            button.disabled = true;
            button.textContent = busy;
            return () => { button.textContent = said; };
        }

        /**
         * POST an action endpoint and hand the parsed body back, or null
         * after leaving a persistent notice describing the failure, in the
         * turn panel's ``action_failed`` words (the #405 review).
         * ``action`` names the attempt in that notice ("Advancing the turn").
         */
        async function postAction(url, action, body, onRefused) {
            const failed = (detail) => uiNotify(
                filledWords(panelWords.action_failed, { action, detail })
            );
            try {
                const { ok, status, data, parseError } = await postJson(url, body);
                if (!ok && onRefused && onRefused(data, status)) {
                    // The caller rendered the refusal from state it was sent.
                    return null;
                }
                if (!ok) {
                    // A non-JSON error page leaves data empty: the status line
                    // is all there is to say.
                    const detail = data.error
                        ? `HTTP ${status}: ${data.error}`
                        : `HTTP ${status}`;
                    failed(detail);
                    return null;
                }
                if (parseError) {
                    // Accepted, but with nothing readable to render from.
                    throw parseError;
                }
                return data;
            } catch (error) {
                failed(error.message);
                return null;
            }
        }

        async function submitAction(body) {
            if (!panel || actionBusy) { return; }
            actionBusy = true;
            renderPanel();
            const data = await postAction(
                panel.dataset.actUrl, panelWords.sending_action, body, showStale
            );
            actionBusy = false;
            if (!data) {
                renderPanel();
                return;
            }
            // Taken, so there is nothing half made to keep.
            dropChoice();
            halfMade = null;
            applyBattleResponse(data);
        }

        /**
         * Follow the battle from the poll endpoint while someone else can
         * move it: players follow the whole battle; the DM only needs the
         * poll while a player's choice is being awaited. A turn counter or
         * sequence going backwards means a restart happened elsewhere: the
         * page shows the clean server-rendered slate, in place where it can
         * (REWOUND_EVENT). An arena the page has since drawn again in its
         * place stops polling: the arena that replaced it polls for itself.
         */
        async function pollOnce() {
            if (!arena.isConnected) {
                stopPagePoll(pollId);
                return;
            }
            const shouldPoll = !TERMINAL_STATUSES.includes(currentStatus)
                && (!isDm || currentStatus === 'awaiting');
            if (!panel || !shouldPoll) { return; }
            const appliedWhenAsked = appliedCount;
            let response;
            try {
                response = await fetch(
                    `${panel.dataset.stateUrl}?after=${lastSequence}`
                );
            } catch (error) {
                return; // transient network trouble; the next tick retries
            }
            if (!response.ok) { return; }
            const data = await response.json();
            // Drawn again in its place while this was on its way: the answer
            // is the new arena's to read, and a rewind seen here would reach
            // no page that draws in place, and reload it (#89).
            if (!arena.isConnected) {
                stopPagePoll(pollId);
                return;
            }
            // A reload is already under way (#210).
            if (!pollRunning(pollId)) { return; }
            // Something newer was applied while this was in flight: drop
            // it, and let the next tick ask again.
            if (appliedCount !== appliedWhenAsked) { return; }
            const nextSequence = (data.view.next_sequence || 1) - 1;
            if (data.turn < currentTurn || nextSequence < lastSequence) {
                const rewound = new CustomEvent(
                    REWOUND_EVENT, { bubbles: true, cancelable: true }
                );
                if (arena.dispatchEvent(rewound)) {
                    reloadFromPoll(pollId, panel.dataset.pageUrl);
                }
                return;
            }
            const changed = data.status !== currentStatus
                || data.turn !== currentTurn
                || nextSequence !== lastSequence
                || (data.events || []).length > 0
                || seatsAndPause(data.seats || seats, data.pending || null)
                    !== lastSeatsAndPause
                || staleChanged(data.stale_html)
                || turnSoFarChanged(lastTurnSoFar, data.turn_so_far_html)
                || rulingPanelChanges(data.rulings_html, root).length > 0;
            if (changed) {
                applyBattleResponse(data);
            } else {
                // Nothing to repaint, but the notice's form takes the fresh
                // token (#134 review).
                renderStale(data.stale_html);
            }
        }

        currentStatus = statusChip.textContent.trim().toLowerCase();
        currentStatus = Object.keys(statusLabels).find(
            (key) => statusLabels[key].toLowerCase() === currentStatus
        ) || currentStatus;
        currentTurn = Number(turnLabel.textContent) || 0;
        drawArena();
        renderRoster(roster, view, renameOptions, seatsById(seats), openDetail, panelWords);

        // Selecting a figure on the map opens that combatant's panel in the
        // roster and brings the card into view (#302). Delegated, so it
        // survives the re-render the poll does; and it opens the one panel
        // the card already owns rather than floating a second copy over the
        // map, which would be the transient popup the house rule forbids.
        arena.addEventListener('click', (event) => {
            const marker = event.target.closest
                && event.target.closest('[data-combatant]');
            if (!marker) { return; }
            const combatantId = Number(marker.dataset.combatant);
            const card = roster.querySelector(
                `[data-combatant="${combatantId}"]`
            );
            const detail = card && card.querySelector('.combatant-detail');
            if (!detail) { return; }
            openDetail.add(combatantId);
            detail.open = true;
            card.scrollIntoView({ block: 'nearest' });
            uncover(card, covers());
        });

        renderPanel();
        if (button) { paintAdvance(advance); }
        if (pinned) {
            pinnedHeight = keepToItsHalf(pinned, paintMenuReturn);
            // A press in the menu has the pointer there, not on the board.
            if (panel) {
                panel.addEventListener('click', () => pinnedHeight.release(), true);
            }
            // Reached by the keyboard, not pressed: moving the page under a
            // pointer would take the press off its target.
            document.addEventListener('focusin', (event) => {
                if (event.target.matches(':focus-visible')) {
                    uncover(event.target, covers());
                }
            });
            // A log line another links to by its number (battle/_event.html),
            // which the browser has just scrolled to: the first time its link
            // is followed, again with the number already in the address, and
            // when the page is opened at it. A scroll-margin on the lines
            // would be taken by the log's own box, where it has one, and put
            // the line out of that.
            const uncoverLinkedLine = () => requestAnimationFrame(() => {
                const line = document.querySelector('.battle-event:target');
                if (line) { uncover(line, covers()); }
            });
            window.addEventListener('hashchange', uncoverLinkedLine);
            document.addEventListener('click', (event) => {
                const link = event.target.closest('a[href^="#"]');
                if (link && link.hash === window.location.hash) { uncoverLinkedLine(); }
            });
            window.addEventListener('load', uncoverLinkedLine);
        }
        if (menuReturn) {
            menuReturn.addEventListener('click', () => (
                resultToSee() ? goToResult() : goToMenu()
            ));
            paintMenuReturn();
            // Heard before the frame that shows the scroll, so the button is
            // never drawn over a menu in plain sight.
            window.addEventListener('scroll', paintMenuReturn, { passive: true });
        }
        // The poll's id, so an arena drawn again in this one's place stops
        // this one's poll (#89).
        let pollId = null;
        if (panel && panel.dataset.stateUrl) {
            pollId = startPagePoll(pollOnce, POLL_INTERVAL_MS);
        }

        if (button) {
            let refusedAsStale = false;
            button.addEventListener('click', async () => {
                if (advanceGoesToMenu()) {
                    goToMenu();
                    return;
                }
                if (resultToSee()) {
                    goToResult();
                    return;
                }
                sayBusy(button, panelWords.advancing);
                refusedAsStale = false;
                const data = await postAction(
                    button.dataset.url, panelWords.advancing, undefined,
                    (body, status) => {
                        refusedAsStale = showStale(body, status);
                        return refusedAsStale;
                    }
                );
                // What it says is the readout's again, which a refusal may
                // have changed meanwhile (showStale).
                paintAdvance(advance);
                if (!data) {
                    button.disabled = refusedAsStale;
                    return;
                }
                applyBattleResponse(data);
            });
        }

        // A seat hand-off (#853): delegated, because the roster repaints on
        // every poll. The answer is the battle payload, so the roster that
        // comes back says who plays the figure now.
        roster.addEventListener('click', async (event) => {
            const handOff = event.target.closest
                && event.target.closest('[data-seat-url]');
            if (!handOff) { return; }
            const unsay = sayBusy(handOff, handOff.dataset.seatAction);
            const data = await postAction(
                handOff.dataset.seatUrl, handOff.dataset.seatAction
            );
            if (!data) {
                unsay();
                handOff.disabled = false;
                return;
            }
            applyBattleResponse(data);
        });

        // Restart confirms in place: the button swaps for a confirm/cancel
        // pair (no modal — state-driven UI, house rule), and confirming
        // clears the log the server has already emptied.
        const restartGroup = byId('restart-group');
        const restartButton = byId('restart-battle');
        const restartConfirm = byId('restart-confirm');
        const restartCancel = byId('restart-cancel');
        if (restartGroup && restartButton && restartConfirm && restartCancel) {
            const setConfirming = (confirming) => {
                restartGroup.dataset.confirming = confirming ? 'true' : 'false';
            };
            restartButton.addEventListener('click', () => {
                setConfirming(true);
                restartConfirm.focus();
            });
            restartCancel.addEventListener('click', () => {
                setConfirming(false);
                restartButton.focus();
            });
            restartConfirm.addEventListener('click', async () => {
                const unsay = sayBusy(restartConfirm, panelWords.restarting);
                const data = await postAction(
                    restartButton.dataset.url, panelWords.restarting
                );
                unsay();
                restartConfirm.disabled = false;
                setConfirming(false);
                if (!data) { return; }
                resetLog(log, data.empty_log_html);
                applyBattleResponse(data);
            });
        }
    }

    /**
     * True while the viewer is mid-interaction in the lobby (a claim form
     * open, a control focused): reloading then would throw away their
     * keystrokes, so the poll holds off until they settle.
     */
    function lobbyEditing(lobby, activeElement) {
        if (lobby.querySelector('details[open]')) { return true; }
        return Boolean(activeElement) && lobby.contains(activeElement)
            && ['INPUT', 'SELECT', 'TEXTAREA', 'BUTTON'].includes(
                activeElement.tagName
            );
    }

    /**
     * Wire the lobby page: poll the state endpoint and reload whenever the
     * seats change under the viewer or the battle starts. The reload lands
     * on the server-rendered truth — same state-driven idiom as the battle
     * page, with the whole document as the render target.
     */
    function initLobbyPage() {
        const lobby = document.getElementById('battle-lobby');
        const seatsScript = document.getElementById('battle-seats');
        if (!lobby || !seatsScript || !lobby.dataset.stateUrl) { return; }
        let baseline = JSON.stringify(JSON.parse(seatsScript.textContent));
        const lobbyPollId = startPagePoll(async () => {
            if (lobbyEditing(lobby, document.activeElement)) { return; }
            let response;
            try {
                response = await fetch(lobby.dataset.stateUrl);
            } catch (error) {
                return; // transient network trouble; the next tick retries
            }
            if (!response.ok) { return; }
            const data = await response.json();
            // An earlier tick's answer has already reloaded the page (#210).
            if (!pollRunning(lobbyPollId)) { return; }
            if (data.status !== 'lobby'
                    || JSON.stringify(data.seats) !== baseline) {
                reloadFromPoll(lobbyPollId, lobby.dataset.pageUrl);
            }
        }, POLL_INTERVAL_MS);
    }

    if (typeof document !== 'undefined') {
        initBattlePage();
        initLobbyPage();
    }

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = {
            PINNED_BLOCK,
            arenaViewBox,
            poolFraction,
            shortName,
            labelRooms,
            fittedLabel,
            figureMarks,
            LABEL_FONT_SIZE,
            WIDEST_LETTER,
            groundWeaponLabel,
            optionLetter,
            statusLabel,
            seatsById,
            topCandidateIndex,
            refusedMoveNotices,
            sameHex,
            hexBearing,
            readFrom,
            destinationPicker,
            castStillHeld,
            teamOrderOf,
            teamTint,
            OWN_COLOUR,
            viewersFigures,
            renderArena,
            renderRoster,
            detailPanel,
            renderTurnPanel,
            insertTurns,
            holdReadersPlace,
            renderTurnSoFar,
            turnSoFarChanged,
            turnSoFarKey,
            resetLog,
            rulingPanelChanges,
            repaintRulings,
            repaintSurrender,
            lobbyEditing,
            initDiceToggle,
            initScoringToggle,
            initBattlePage,
            initLobbyPage,
            POLL_INTERVAL_MS,
            REWOUND_EVENT,
        };
    }
    root.battlePage = { initBattlePage, initLobbyPage, REWOUND_EVENT, POLL_INTERVAL_MS };
}(typeof window !== 'undefined' ? window : globalThis));
