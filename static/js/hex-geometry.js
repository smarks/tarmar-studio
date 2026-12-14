/**
 * Where a battle's hexes sit on the page (tarmar-studio #339).
 *
 * The one statement of the arena's geometry: how big a hex is, which way up
 * it sits, and where an axial (q, r) hex's centre and corners fall. battle.js
 * draws the arena with it, and the end-to-end spec that checks the drawn
 * arena against the engine (e2e/battle-live-against-engine.spec.js) works out
 * where each marker belongs with it, so the page and the check cannot drift
 * apart.
 *
 * The orientation names are the server's (battle.viewmodel's POINTY and
 * FLAT): the Tarmar arena is pointy-top, the classic Melee map flat-top (the
 * orientation the printed map uses). It is a layout parameter, not a second
 * renderer.
 *
 * The battle page and the Game Master page load this before battle.js; Node
 * (Jest, Playwright) has no shared script scope, so a script that uses it
 * requires it there, and either way ``hexGeometry`` ends up on the global
 * object. It touches no DOM, so it loads under Node as it is.
 */
(function (root) {
    /** SVG units per hex circumradius. */
    const HEX_SIZE = 10;
    const SQRT3 = Math.sqrt(3);

    /** The server's name for a flat-top map (battle.viewmodel.FLAT). */
    const FLAT = 'flat';

    /**
     * Axial (q, r) to pixel centre, in the given orientation.
     *
     * Both profiles' coordinates reach the page as axial (q, r) — the server
     * converts classic's 1-based offset col/row through the arena's own
     * layout — so this is the one place hexes become pixels.
     * @param {number} q
     * @param {number} r
     * @param {string} orientation - the view's orientation name
     * @returns {{x: number, y: number}}
     */
    function axialToPixel(q, r, orientation) {
        if (orientation === FLAT) {
            return {
                x: HEX_SIZE * 1.5 * q,
                y: HEX_SIZE * SQRT3 * (r + q / 2),
            };
        }
        return {
            x: HEX_SIZE * (SQRT3 * q + (SQRT3 / 2) * r),
            y: HEX_SIZE * 1.5 * r,
        };
    }

    /**
     * The six corner points of a hex centred on (cx, cy), in orientation, as
     * an SVG polygon's ``points``.
     * @returns {string}
     */
    function hexCorners(cx, cy, size, orientation) {
        const skew = orientation === FLAT ? 0 : -30;
        const points = [];
        for (let corner = 0; corner < 6; corner += 1) {
            const angle = (Math.PI / 180) * (60 * corner + skew);
            points.push(
                `${(cx + size * Math.cos(angle)).toFixed(2)},${(cy + size * Math.sin(angle)).toFixed(2)}`
            );
        }
        return points.join(' ');
    }

    /**
     * Half the width and height of one hex, so a viewBox can clear its edges.
     * @param {string} orientation
     * @returns {{x: number, y: number}}
     */
    function hexHalfSize(orientation) {
        return orientation === FLAT
            ? { x: HEX_SIZE, y: (HEX_SIZE * SQRT3) / 2 }
            : { x: (HEX_SIZE * SQRT3) / 2, y: HEX_SIZE };
    }

    const api = { HEX_SIZE, SQRT3, FLAT, axialToPixel, hexCorners, hexHalfSize };
    root.hexGeometry = api;

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    }
})(typeof window !== 'undefined' ? window : globalThis);
