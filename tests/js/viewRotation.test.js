/**
 * viewRotation.test.js — pure helpers of the Edit view rotation
 * (app/client/static/js/modules/layers/view-rotation.js).
 */
import { describe, it, expect } from 'vitest';
import {
    normalizeAngle, snapAngle, fitScale, rotationCss, unrotateClientPoint, angleFromPointer,
    ROTATE_SNAP_DEG,
} from '../../app/client/static/js/modules/layers/view-rotation.js';

// Forward model: where a stack point lands on screen under rotate(deg) scale(fit) about the centre.
function toScreen(px, py, left, top, w, h, deg) {
    const r = (deg * Math.PI) / 180;
    const k = fitScale(w, h, deg);
    const dx = (px - w / 2) * k, dy = (py - h / 2) * k;
    return {
        x: left + w / 2 + dx * Math.cos(r) - dy * Math.sin(r),
        y: top + h / 2 + dx * Math.sin(r) + dy * Math.cos(r),
    };
}
// AABB of the rotated box, as getBoundingClientRect reports it.
function aabbOf(left, top, w, h, deg) {
    const xs = [], ys = [];
    for (const [px, py] of [[0, 0], [w, 0], [0, h], [w, h]]) {
        const p = toScreen(px, py, left, top, w, h, deg);
        xs.push(p.x); ys.push(p.y);
    }
    const l = Math.min(...xs), t = Math.min(...ys);
    return { left: l, top: t, width: Math.max(...xs) - l, height: Math.max(...ys) - t };
}

describe('normalizeAngle', () => {
    it('folds into (-180, 180]', () => {
        expect(normalizeAngle(190)).toBe(-170);
        expect(normalizeAngle(-190)).toBe(170);
        expect(normalizeAngle(180)).toBe(180);
        expect(normalizeAngle(-180)).toBe(180);
        expect(normalizeAngle(720)).toBe(0);
        expect(Object.is(normalizeAngle(-360), 0)).toBe(true);
    });
    it('treats junk as north', () => {
        expect(normalizeAngle(NaN)).toBe(0);
        expect(normalizeAngle(undefined)).toBe(0);
    });
});

describe('snapAngle', () => {
    it('snaps to 15 degrees by default', () => {
        expect(ROTATE_SNAP_DEG).toBe(15);
        expect(snapAngle(7)).toBe(0);
        expect(snapAngle(8)).toBe(15);
        expect(snapAngle(-52)).toBe(-45);
        expect(snapAngle(173)).toBe(180);
        expect(snapAngle(188)).toBe(-165);
    });
    it('is free (whole degrees) when Shift is held', () => {
        expect(snapAngle(7.4, true)).toBe(7);
        expect(snapAngle(-52.6, true)).toBe(-53);
    });
});

describe('fitScale / rotationCss', () => {
    it('is 1 at 0 and 180, and shrinks a wide box at 90', () => {
        expect(fitScale(800, 400, 0)).toBeCloseTo(1);
        expect(fitScale(800, 400, 180)).toBeCloseTo(1);
        expect(fitScale(800, 400, 90)).toBeCloseTo(0.5);
    });
    it('keeps the rotated box inside the original footprint', () => {
        for (const deg of [15, 30, 45, 60, 100, -75]) {
            const a = aabbOf(0, 0, 800, 400, deg);
            expect(a.width).toBeLessThanOrEqual(800 + 1e-6);
            expect(a.height).toBeLessThanOrEqual(400 + 1e-6);
        }
    });
    it('emits no transform at 0', () => {
        expect(rotationCss(0, 800, 400)).toBe('');
        expect(rotationCss(30, 800, 400)).toMatch(/^rotate\(30deg\) scale\(/);
    });
});

describe('unrotateClientPoint', () => {
    it('equals the plain offset at 0 degrees', () => {
        const p = unrotateClientPoint(150, 90, { left: 100, top: 50, width: 800, height: 400 }, 800, 400, 0);
        expect(p.x).toBeCloseTo(50);
        expect(p.y).toBeCloseTo(40);
    });
    it('round-trips every angle, including the corners', () => {
        const w = 800, h = 400, left = 120, top = 60;
        for (const deg of [-180, -135, -90, -45, -15, 15, 30, 45, 90, 135, 180]) {
            const aabb = aabbOf(left, top, w, h, deg);
            for (const [px, py] of [[0, 0], [w, h], [w / 2, h / 2], [123, 321], [700, 20]]) {
                const s = toScreen(px, py, left, top, w, h, deg);
                const back = unrotateClientPoint(s.x, s.y, aabb, w, h, deg);
                expect(back.x).toBeCloseTo(px, 6);
                expect(back.y).toBeCloseTo(py, 6);
            }
        }
    });
    it('maps the screen centre to the stack centre', () => {
        const aabb = aabbOf(0, 0, 600, 300, 37);
        const p = unrotateClientPoint(aabb.left + aabb.width / 2, aabb.top + aabb.height / 2, aabb, 600, 300, 37);
        expect(p.x).toBeCloseTo(300);
        expect(p.y).toBeCloseTo(150);
    });
});

describe('angleFromPointer', () => {
    it('is clockwise from up', () => {
        expect(angleFromPointer(0, -10)).toBeCloseTo(0);
        expect(angleFromPointer(10, 0)).toBeCloseTo(90);
        expect(angleFromPointer(0, 10)).toBeCloseTo(180);
        expect(angleFromPointer(-10, 0)).toBeCloseTo(-90);
    });
});
