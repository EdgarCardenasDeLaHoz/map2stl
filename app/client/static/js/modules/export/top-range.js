/**
 * modules/export/top-range.js — height range of a terrain's top surface, pure.
 *
 * The solid preview includes the base floor at height 0 (and wall bottoms); colouring and the
 * Model view's colour bar must span the TOP surface only, or the bar reads 0 mm at the bottom.
 */

/**
 * @param {ArrayLike<number>} positions xyz triples, y up (display units)
 * @param {number} floorEps vertices with y <= floorEps are the floor and are ignored
 * @returns {{min: number, max: number}} falls back to every vertex when nothing is above the floor
 */
export function topSurfaceRange(positions, floorEps = 0) {
    let min = Infinity, max = -Infinity, aMin = Infinity, aMax = -Infinity;
    for (let i = 1; i < positions.length; i += 3) {
        const y = positions[i];
        if (y < aMin) aMin = y;
        if (y > aMax) aMax = y;
        if (y <= floorEps) continue;
        if (y < min) min = y;
        if (y > max) max = y;
    }
    return min <= max ? { min, max } : { min: aMin, max: aMax };
}
