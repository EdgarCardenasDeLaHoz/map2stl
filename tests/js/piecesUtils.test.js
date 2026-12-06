import { describe, it, expect } from 'vitest';
import {
    PIECE_PALETTE, pieceColor, parsePieceKey, gridOf, explodeOffsets, orientationSigns,
    piecesStale, bodyHash, sizeText,
} from '../../app/client/static/js/modules/export/pieces-utils.js';
import { topSurfaceRange } from '../../app/client/static/js/modules/export/top-range.js';

describe('piece keys', () => {
    it('parses rXcY', () => {
        expect(parsePieceKey('r2c3')).toEqual({ row: 2, col: 3 });
        expect(parsePieceKey('terrain')).toBeNull();
        expect(parsePieceKey(null)).toBeNull();
    });
    it('grid from keys', () => {
        expect(gridOf(['r1c1', 'r1c2', 'r3c1'])).toEqual({ cols: 2, rows: 3, col0: 1, row0: 1 });
        expect(gridOf(['r0c0', 'r0c2', 'r1c1'])).toEqual({ cols: 3, rows: 2, col0: 0, row0: 0 });
        expect(gridOf([])).toEqual({ cols: 0, rows: 0, col0: 0, row0: 0 });
    });
});

describe('palette', () => {
    it('is distinct and wraps', () => {
        expect(new Set(PIECE_PALETTE).size).toBe(PIECE_PALETTE.length);
        expect(pieceColor(PIECE_PALETTE.length)).toBe(PIECE_PALETTE[0]);
        expect(pieceColor(-1)).toBe(PIECE_PALETTE[PIECE_PALETTE.length - 1]);
    });
});

describe('explodeOffsets', () => {
    const keys = ['r1c1', 'r1c2', 'r2c1', 'r2c2'];
    it('moves corners outward, symmetric about the centre', () => {
        const o = explodeOffsets(keys, 10);
        expect(o.r1c1).toEqual({ dx: -5, dz: -5 });
        expect(o.r2c2).toEqual({ dx: 5, dz: 5 });
    });
    it('middle piece of an odd grid stays', () => {
        const k = ['r1c1', 'r1c2', 'r1c3'];
        expect(explodeOffsets(k, 10).r1c2.dx).toBeCloseTo(0);
    });
    it('0 mm is no move; signs flip an axis; unknown keys stay', () => {
        expect(explodeOffsets(keys, 0).r1c1).toEqual({ dx: -0, dz: -0 });
        expect(explodeOffsets(keys, 10, { rowSign: -1 }).r1c1.dz).toBe(5);
        expect(explodeOffsets(['x'], 10).x).toEqual({ dx: 0, dz: 0 });
    });
});

describe('orientationSigns', () => {
    it('detects rows running toward -z', () => {
        const items = [
            { col: 1, row: 1, x: 0, z: 10 }, { col: 2, row: 1, x: 10, z: 10 },
            { col: 1, row: 2, x: 0, z: 0 }, { col: 2, row: 2, x: 10, z: 0 },
        ];
        expect(orientationSigns(items)).toEqual({ colSign: 1, rowSign: -1 });
    });
    it('defaults to +1', () => {
        expect(orientationSigns([])).toEqual({ colSign: 1, rowSign: 1 });
    });
});

describe('stale / hash / size', () => {
    it('stale only when a loaded key differs', () => {
        expect(piecesStale('', 'a')).toBe(false);
        expect(piecesStale('a', 'a')).toBe(false);
        expect(piecesStale('a', 'b')).toBe(true);
    });
    it('hash differs for different bodies', () => {
        expect(bodyHash('{"a":1}')).not.toBe(bodyHash('{"a":2}'));
        expect(bodyHash('x')).toBe(bodyHash('x'));
    });
    it('sizeText rounds', () => {
        expect(sizeText([120.4, 97.6, 14])).toBe('120×98×14 mm');
        expect(sizeText(null)).toBe('');
    });
});

describe('topSurfaceRange', () => {
    const pos = [0, 0, 0, 1, 10, 1, 2, 87, 2, 3, 0, 3];
    it('ignores the floor', () => {
        expect(topSurfaceRange(pos, 0.001)).toEqual({ min: 10, max: 87 });
    });
    it('falls back when all is floor', () => {
        expect(topSurfaceRange([0, 0, 0, 1, 0, 1], 0.001)).toEqual({ min: 0, max: 0 });
    });
});
