/**
 * Unit tests for hex-geometry.js — where a battle's hexes sit on the page
 * (tarmar-studio #339), which battle.js draws with and the end-to-end check
 * of the drawn arena reads.
 */

const hexGeometry = require('../hex-geometry.js');

describe('hex geometry', () => {
    test('axialToPixel maps the origin to (0, 0)', () => {
        expect(hexGeometry.axialToPixel(0, 0, 'pointy')).toEqual({ x: 0, y: 0 });
        expect(hexGeometry.axialToPixel(0, 0, 'flat')).toEqual({ x: 0, y: 0 });
    });

    test('axialToPixel moves right along +q in both orientations', () => {
        const pointy = hexGeometry.axialToPixel(2, 0, 'pointy');
        expect(pointy.x).toBeGreaterThan(0);
        expect(pointy.y).toBe(0);
        const flat = hexGeometry.axialToPixel(2, 0, 'flat');
        expect(flat.x).toBeGreaterThan(0);
    });

    test('a flat-top column steps down, a pointy-top row steps across', () => {
        // The one thing orientation changes: which axis the offset runs on.
        expect(hexGeometry.axialToPixel(0, 1, 'flat').x).toBe(0);
        expect(hexGeometry.axialToPixel(0, 1, 'pointy').x).toBeGreaterThan(0);
    });

    test('hexCorners returns six points in either orientation', () => {
        expect(hexGeometry.hexCorners(0, 0, 10, 'pointy').split(' ')).toHaveLength(6);
        expect(hexGeometry.hexCorners(0, 0, 10, 'flat').split(' ')).toHaveLength(6);
    });

    test('a pointy hex is wider than tall and a flat one taller than wide', () => {
        expect(hexGeometry.hexHalfSize('pointy').x)
            .toBeLessThan(hexGeometry.hexHalfSize('pointy').y);
        expect(hexGeometry.hexHalfSize('flat').x)
            .toBeGreaterThan(hexGeometry.hexHalfSize('flat').y);
    });


    test('a hex centre is exact at a known spot in each orientation', () => {
        // The numbers the arena is drawn at: one step along +q, flat-top,
        // is a hex and a half across and half a column down.
        const { HEX_SIZE, SQRT3 } = hexGeometry;
        expect(hexGeometry.axialToPixel(1, 0, hexGeometry.FLAT))
            .toEqual({ x: HEX_SIZE * 1.5, y: (HEX_SIZE * SQRT3) / 2 });
        expect(hexGeometry.axialToPixel(0, 2, 'pointy'))
            .toEqual({ x: HEX_SIZE * SQRT3, y: HEX_SIZE * 3 });
    });

    test('a corner of a flat-top hex lies a radius to its right', () => {
        const [first] = hexGeometry.hexCorners(0, 0, 10, hexGeometry.FLAT).split(' ');
        expect(first).toBe('10.00,0.00');
    });

    test('it is published on the global object for the page scripts', () => {
        expect(globalThis.hexGeometry).toBe(hexGeometry);
    });
});
