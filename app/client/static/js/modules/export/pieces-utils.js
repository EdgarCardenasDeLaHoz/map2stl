/**
 * modules/export/pieces-utils.js — pure helpers of the Pieces view (F-VIEWMODES phase B).
 *
 * Palette, piece keys ("r2c3" = row 2, column 3, 1-based), explode offsets, stale check.
 * No DOM, no THREE: model-viewer.js, export-handlers.js and ModelContainer.vue use them and
 * tests/js/piecesUtils.test.js exercises them directly.
 */

/** Distinct piece colours, in order of the pieces; wraps after the last. */
export const PIECE_PALETTE = [
    '#e6194b', '#3cb44b', '#4363d8', '#f58231', '#911eb4', '#42d4f4',
    '#f032e6', '#bfef45', '#fabed4', '#469990', '#dcbeff', '#9a6324',
];

/** @param {number} i piece index */
export function pieceColor(i) {
    const n = PIECE_PALETTE.length;
    return PIECE_PALETTE[((Math.trunc(i) % n) + n) % n];
}

/** "r2c3" -> {row: 2, col: 3}; null when the name is not a grid key. */
export function parsePieceKey(key) {
    const m = /^r(\d+)c(\d+)$/i.exec(String(key ?? '').trim());
    return m ? { row: Number(m[1]), col: Number(m[2]) } : null;
}

/**
 * Grid size from the keys: {cols, rows} counted from the smallest to the largest index seen
 * (0 for no keys), plus that smallest index. The server's keys are 0-based (r0c0); counting
 * from the minimum keeps 1-based keys working too.
 */
export function gridOf(keys) {
    let c0 = Infinity, c1 = -Infinity, r0 = Infinity, r1 = -Infinity;
    for (const k of keys) {
        const p = parsePieceKey(k);
        if (!p) continue;
        c0 = Math.min(c0, p.col); c1 = Math.max(c1, p.col);
        r0 = Math.min(r0, p.row); r1 = Math.max(r1, p.row);
    }
    if (c1 < c0) return { cols: 0, rows: 0, col0: 0, row0: 0 };
    return { cols: c1 - c0 + 1, rows: r1 - r0 + 1, col0: c0, row0: r0 };
}

/**
 * Explode offsets in mm: each piece moves outward from the grid centre by `mm` per grid step,
 * x by its column, z by its row. `signs` ({colSign, rowSign}, +-1) flips an axis whose rows or
 * columns run against the viewer's x / z (see orientationSigns). Keys that are not grid keys
 * stay put.
 * @returns {Object<string, {dx: number, dz: number}>}
 */
export function explodeOffsets(keys, mm, signs = {}) {
    const { cols, rows, col0, row0 } = gridOf(keys);
    const cs = signs.colSign === -1 ? -1 : 1, rs = signs.rowSign === -1 ? -1 : 1;
    const out = {};
    for (const k of keys) {
        const p = parsePieceKey(k);
        out[k] = p
            ? { dx: cs * (p.col - col0 - (cols - 1) / 2) * mm, dz: rs * (p.row - row0 - (rows - 1) / 2) * mm }
            : { dx: 0, dz: 0 };
    }
    return out;
}

/**
 * Do increasing columns / rows run toward +x / +z in the viewer frame? Sign of the covariance
 * between the grid index and the piece centre. Zero or too few pieces count as +1.
 * @param {{col: number, row: number, x: number, z: number}[]} items
 */
export function orientationSigns(items) {
    const n = items.length;
    if (!n) return { colSign: 1, rowSign: 1 };
    const mean = (f) => items.reduce((s, it) => s + f(it), 0) / n;
    const mc = mean((i) => i.col), mr = mean((i) => i.row), mx = mean((i) => i.x), mz = mean((i) => i.z);
    const cov = (a, ma, b, mb) => items.reduce((s, it) => s + (a(it) - ma) * (b(it) - mb), 0);
    return {
        colSign: cov((i) => i.col, mc, (i) => i.x, mx) < 0 ? -1 : 1,
        rowSign: cov((i) => i.row, mr, (i) => i.z, mz) < 0 ? -1 : 1,
    };
}

/** Pieces loaded for `loadedKey` are stale once the export body (`currentKey`) differs. */
export function piecesStale(loadedKey, currentKey) {
    return !!loadedKey && loadedKey !== currentKey;
}

/** Short stable key for a long export body (FNV-1a, hex), so Vue need not hold the body. */
export function bodyHash(text) {
    let h = 0x811c9dc5;
    for (let i = 0; i < text.length; i++) {
        h ^= text.charCodeAt(i);
        h = Math.imul(h, 0x01000193) >>> 0;
    }
    return h.toString(16).padStart(8, '0') + ':' + text.length;
}

/** "120×98×14 mm" from a [w, d, h] box in mm. */
export function sizeText(box) {
    if (!box || box.length < 3) return '';
    return box.map((v) => Math.round(Number(v) || 0)).join('×') + ' mm';
}
