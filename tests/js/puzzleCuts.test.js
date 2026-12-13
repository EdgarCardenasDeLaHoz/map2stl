/**
 * puzzleCuts.test.js — draggable puzzle cut positions
 * (app/client/static/js/modules/export/puzzle-cuts.js).
 *
 * The edges go to the server as col_edges_mm / row_edges_mm, which
 * numpy2stl's validate_edges requires to be [0, ..., size], strictly increasing.
 */
import { describe, it, expect } from 'vitest';
import {
    cutPolyline, evenEdges, gridKey, isCustom, jigsawCuts, knobFits, knobSize, minPieceMm,
    moveEdge, nearestEdge, roundEdges, tabCentres, tonguePath, TWO_TABS_MIN_MM,
} from '../../app/client/static/js/modules/export/puzzle-cuts.js';

describe('evenEdges', () => {
    it('splits the size into n equal pieces, ending exactly at the size', () => {
        expect(evenEdges(300, 3)).toEqual([0, 100, 200, 300]);
        expect(evenEdges(149, 1)).toEqual([0, 149]);
        const e = evenEdges(100, 3);
        expect(e[3]).toBe(100);
        expect(e).toHaveLength(4);
    });
});

describe('nearestEdge', () => {
    const e = [0, 100, 200, 300];
    it('finds the interior edge within the tolerance', () => {
        expect(nearestEdge(e, 104, 5)).toBe(1);
        expect(nearestEdge(e, 197, 5)).toBe(2);
    });
    it('never picks the model boundary, or anything out of reach', () => {
        expect(nearestEdge(e, 1, 5)).toBe(-1);
        expect(nearestEdge(e, 299, 5)).toBe(-1);
        expect(nearestEdge(e, 150, 5)).toBe(-1);
    });
});

describe('moveEdge', () => {
    const e = [0, 100, 200, 300];
    it('moves an interior edge and leaves the rest', () => {
        expect(moveEdge(e, 1, 130)).toEqual([0, 130, 200, 300]);
        expect(e).toEqual([0, 100, 200, 300]);
    });
    it('keeps the minimum piece size from both neighbours', () => {
        expect(moveEdge(e, 1, 190, 40)).toEqual([0, 160, 200, 300]);
        expect(moveEdge(e, 2, 5, 40)).toEqual([0, 100, 140, 300]);
    });
    it('ignores the boundary edges', () => {
        expect(moveEdge(e, 0, 50)).toEqual(e);
        expect(moveEdge(e, 3, 250)).toEqual(e);
    });
});

describe('helpers', () => {
    it('minPieceMm matches the server knob rule', () => {
        // knob 20 x 8, clearance 0.3: 8 + 10 + 0.6 < piece / 2  ->  piece > 37.2
        expect(minPieceMm(20, 8, 0.3)).toBeCloseTo(38.2);
    });
    it('isCustom only for moved edges', () => {
        expect(isCustom(evenEdges(300, 3))).toBe(false);
        expect(isCustom([0, 120, 200, 300])).toBe(true);
    });
    it('gridKey changes with the grid and size', () => {
        expect(gridKey(3, 2, 300, 200)).not.toBe(gridKey(3, 3, 300, 200));
        expect(gridKey(3, 2, 300, 200)).toBe('3x2@300.0x200.0');
    });
    it('roundEdges rounds to 0.1 mm', () => {
        expect(roundEdges([0, 33.333, 66.66, 100])).toEqual([0, 33.3, 66.7, 100]);
    });
});

// The outline the preview draws must be the one numpy2stl's jigsaw_outlines
// cuts: same tongue shapes, same fit rule, same checkerboard direction.
describe('tonguePath', () => {
    it('rectangular is the plain tab', () => {
        expect(tonguePath('rectangular', 10, 8)).toEqual([[0, -10], [8, -10], [8, 10], [0, 10]]);
    });
    it('dovetail widens from 0.75x at the cut to the full width at the tip', () => {
        expect(tonguePath('dovetail', 10, 8)).toEqual([[0, -7.5], [8, -10], [8, 10], [0, 7.5]]);
    });
    it('notched is the plain tab too (it only differs in size)', () => {
        expect(tonguePath('notched', 10, 8)).toEqual(tonguePath('rectangular', 10, 8));
        expect(tonguePath('legacy', 10, 8)).toEqual(tonguePath('rectangular', 10, 8));
    });
    it('classic is a neck at half width and a head the full width', () => {
        const p = tonguePath('classic', 10, 8, 16);
        expect(p[0]).toEqual([0, -5]);
        expect(p[p.length - 1]).toEqual([0, 5]);
        expect(Math.max(...p.map(q => q[0]))).toBeCloseTo(8, 6);        // tip at u = depth
        const widest = Math.max(...p.map(q => Math.abs(q[1])));
        expect(widest).toBeLessThanOrEqual(10);        // sampled arc, so just short of k2
        expect(widest).toBeGreaterThan(9.9);
        expect(Math.min(...p.map(q => q[0]))).toBe(0);                 // never behind the cut
    });
    it('rejects an unknown shape', () => {
        expect(() => tonguePath('star', 10, 8)).toThrow(/unknown knob shape/);
    });
});

describe('knobFits', () => {
    it('is the server rule: depth + width / 2 + 2 * clearance < min piece / 2', () => {
        expect(knobFits(20, 8, 0.3, 40, 40)).toBe(true);     // 18.6 < 20
        expect(knobFits(20, 8, 0.3, 37, 40)).toBe(false);    // 18.6 > 18.5
        expect(knobFits(0, 8, 0.3, 100, 100)).toBe(false);   // no knob at all
    });
});

describe('knobSize', () => {
    const e100 = evenEdges(300, 3);
    it('is 0.3x and 0.15x the smallest piece when unset', () => {
        expect(knobSize(e100, e100, 0, 0, 'dovetail')).toEqual({ knobWidth: 30, knobDepth: 15, tabsPerEdge: 1 });
        expect(knobSize([0, 40, 300], e100, 0, 0, 'dovetail'))
            .toEqual({ knobWidth: 12, knobDepth: 6, tabsPerEdge: 1 });
    });
    it('keeps a smaller request and caps a larger one', () => {
        expect(knobSize(e100, e100, 20, 8, 'dovetail')).toEqual({ knobWidth: 20, knobDepth: 8, tabsPerEdge: 1 });
        expect(knobSize(e100, e100, 50, 40, 'dovetail'))
            .toEqual({ knobWidth: 30, knobDepth: 15, tabsPerEdge: 1 });
    });
    it('defaults to the notched tab', () => {
        expect(knobSize(e100, e100)).toEqual(knobSize(e100, e100, 0, 0, 'notched'));
    });
    it('holds cell + tab within the piece limit, never under 10 mm (server fit_depth)', () => {
        const e200 = evenEdges(600, 3);
        const { knobWidth, knobDepth } = knobSize(e200, e200, 0, 0, 'notched', 0.45, 50, 215);
        expect(knobDepth).toBe(15);
        expect(knobWidth).toBe(50);   // two tabs: 58.2 allowed, capped at 100 / 2
        expect(knobSize(evenEdges(420, 2), evenEdges(420, 2), 0, 0, 'dovetail', 0, 50, 215).knobDepth)
            .toBe(10);
        // over the limit already: no fit cap, only the 15 mm automatic cap; legacy keeps 10 mm
        expect(knobSize(evenEdges(500, 2), evenEdges(500, 2), 0, 0, 'dovetail', 0, 50, 215).knobDepth)
            .toBe(15);
        expect(knobSize(e200, e200, 0, 0, 'legacy', 0.4, 50, 205).knobDepth).toBe(10);
        expect(knobSize(e200, e200, 0, 0, 'notched').knobDepth).toBe(15);   // automatic cap
        expect(knobSize(e200, e200, 0, 25, 'notched').knobDepth).toBe(25);  // typed depth may go deeper
        // Granada: 177 mm cells, clearance 0.3, two tabs ~48 mm wide, 15 deep
        const g = knobSize(evenEdges(530, 3), evenEdges(553, 3), 0, 0, 'notched', 0.3, 50, 215);
        expect(g.knobDepth).toBe(15);
        expect(g.knobWidth).toBeCloseTo(0.9 * 530 / 3 / 2 - 30 - 1.2, 6);
    });
    it('sizes a legacy notch by a fixed 50 mm corner margin, like the April 2026 prints', () => {
        const e200 = evenEdges(400, 2);
        const e180 = evenEdges(360, 2);
        expect(knobSize(e200, e200, 0, 0, 'legacy', 0.4)).toEqual({ knobWidth: 100, knobDepth: 10, tabsPerEdge: 1 });
        // knob width ignored, margin and depth honoured
        expect(knobSize(e200, e200, 30, 12, 'legacy', 0.4, 60)).toEqual({ knobWidth: 80, knobDepth: 12, tabsPerEdge: 1 });
        expect(knobSize(e200, e180, 0, 0, 'legacy', 0.4)).toEqual({ knobWidth: 80, knobDepth: 10, tabsPerEdge: 1 });
        expect(knobSize(evenEdges(200, 2), evenEdges(200, 2), 0, 0, 'legacy').knobWidth).toBe(50);
        // each cut follows its own edge: vertical cuts span rows (180), horizontal columns (200)
        const { polylines, knobs } = jigsawCuts(e200, e180, { shape: 'legacy', clearance: 0.4 });
        expect(knobs).toBe(true);
        const across = (pl, axis) => Math.max(...pl.slice(1, -1).map(p => p[1 - axis]))
            - Math.min(...pl.slice(1, -1).map(p => p[1 - axis]));
        expect(across(polylines[0], 0)).toBeCloseTo(80, 9);
        expect(across(polylines[polylines.length - 1], 1)).toBeCloseTo(100, 9);
    });
    it('makes a notched tab as wide as the fit rule allows, less a 5 % margin', () => {
        const { knobWidth, knobDepth } = knobSize(e100, e100, 0, 0, 'notched', 0.3);
        expect(knobDepth).toBe(15);
        expect(knobWidth).toBeCloseTo(100 * 0.9 - 30 - 1.2, 9);          // 58.8
        expect(knobFits(knobWidth, knobDepth, 0.3, 100, 100)).toBe(true);
    });
});

describe('two tabs per edge', () => {
    const e = evenEdges(600, 3);
    it('is 2 for notched cells of 120 mm or more, 1 below and for other shapes', () => {
        expect(TWO_TABS_MIN_MM).toBe(120);
        const big = knobSize(e, e, 0, 0, 'notched', 0.45, 50, 215);
        expect(big.tabsPerEdge).toBe(2);
        expect(big.knobDepth).toBe(15);
        expect(big.knobWidth).toBe(50);
        expect(knobSize(evenEdges(300, 3), evenEdges(300, 3)).tabsPerEdge).toBe(1);
        expect(knobSize(evenEdges(600, 3), evenEdges(600, 3), 0, 0, 'dovetail').tabsPerEdge).toBe(1);
        expect(knobSize(e, e, 0, 0, 'legacy').tabsPerEdge).toBe(1);
    });
    it('honours an explicit tabsPerEdge for notched only', () => {
        expect(knobSize(evenEdges(300, 3), evenEdges(300, 3), 0, 0, 'notched', 0, 50, 0, 3)
            .tabsPerEdge).toBe(3);
        expect(knobSize(e, e, 0, 0, 'notched', 0, 50, 0, 1).tabsPerEdge).toBe(1);
        expect(knobSize(e, e, 0, 0, 'dovetail', 0, 50, 0, 3).tabsPerEdge).toBe(1);
    });
    it('draws two knobs on each interior edge', () => {
        const opts = { shape: 'notched', clearance: 0.45, limitMm: 215 };
        const two = jigsawCuts(evenEdges(400, 2), evenEdges(400, 2), opts).polylines[0];
        const one = jigsawCuts(evenEdges(400, 2), evenEdges(400, 2),
            { ...opts, tabsPerEdge: 1 }).polylines[0];
        const tipSide = (pl) => pl.filter(q => q[0] > 200).length;
        expect(tipSide(two)).toBe(2 * tipSide(one));
        // knobs spaced evenly (tabCentres) on the 200 mm edge
        const size = knobSize(evenEdges(400, 2), evenEdges(400, 2), 0, 0, 'notched', 0.45, 50, 215);
        const cs = tabCentres(0, 200, 2, size.knobWidth, size.knobDepth, 0.45);
        const ys = two.filter(q => q[0] > 200).map(q => q[1]);
        const first = ys.filter(y => y < 100);
        expect((Math.min(...first) + Math.max(...first)) / 2).toBeCloseTo(cs[0], 6);
    });
    it('spaces tabs so corner necks equal the gap between grooves', () => {
        const [w, d, c] = [48, 15, 0.3];
        const cs = tabCentres(0, 177, 2, w, d, c);
        const slot = w + 2 * c;
        const reach = d + 2 * c;
        const corner = cs[0] - slot / 2 - reach;
        const between = cs[1] - cs[0] - slot;
        expect(corner).toBeCloseTo(between, 9);
        expect(177 - reach - (cs[1] + slot / 2)).toBeCloseTo(corner, 9);
        expect(corner).toBeGreaterThan(15);
        expect(tabCentres(0, 177, 1, w, d, c)).toEqual([88.5]);
    });
});

describe('cutPolyline', () => {
    it('runs along the edge and crosses it with the tongue', () => {
        const p = cutPolyline({ axis: 0, at: 100, lo: 0, hi: 60, centre: 30, sign: 1,
            shape: 'rectangular', halfWidth: 10, depth: 8 });
        expect(p[0]).toEqual([100, 0]);
        expect(p[p.length - 1]).toEqual([100, 60]);
        expect(p).toContainEqual([108, 20]);                 // tongue into the +x piece
        expect(Math.min(...p.map(q => q[0]))).toBe(100);
    });
    it('points the other way for sign -1, and across x on axis 1', () => {
        const v = cutPolyline({ axis: 0, at: 100, lo: 0, hi: 60, centre: 30, sign: -1,
            shape: 'rectangular', halfWidth: 10, depth: 8 });
        expect(Math.min(...v.map(q => q[0]))).toBe(92);
        const h = cutPolyline({ axis: 1, at: 50, lo: 0, hi: 60, centre: 30, sign: 1,
            shape: 'rectangular', halfWidth: 10, depth: 8 });
        expect(h[0]).toEqual([0, 50]);
        expect(h).toContainEqual([20, 58]);
    });
    it('is the straight edge without a knob', () => {
        expect(cutPolyline({ axis: 1, at: 50, lo: 0, hi: 60, centre: 30, sign: 1 }))
            .toEqual([[0, 50], [60, 50]]);
    });
});

describe('jigsawCuts', () => {
    const cols = evenEdges(300, 3);
    const rows = evenEdges(200, 2);
    const knob = { shape: 'rectangular', knobWidth: 20, knobDepth: 8, clearance: 0.3 };

    it('draws every interior cut once', () => {
        const { polylines, knobs } = jigsawCuts(cols, rows, knob);
        expect(knobs).toBe(true);
        expect(polylines).toHaveLength(2 * (3 - 1) + 3 * (2 - 1));   // 4 vertical, 3 horizontal
    });
    it('alternates the tongue like a checkerboard', () => {
        const { polylines } = jigsawCuts(cols, rows, knob);
        const vertical = polylines.slice(0, 4);                       // rows 0, 0, 1, 1
        const beyond = (p, at) => p.some(q => q[0] > at) && !p.some(q => q[0] < at);
        expect(beyond(vertical[0], 100)).toBe(true);                  // row 0: +x
        expect(beyond(vertical[2], 100)).toBe(false);                 // row 1: -x
        const horizontal = polylines.slice(4);                        // columns 0, 1, 2
        const above = (p, at) => p.some(q => q[1] > at) && !p.some(q => q[1] < at);
        expect(above(horizontal[0], 100)).toBe(true);                 // column 0: +y
        expect(above(horizontal[1], 100)).toBe(false);                // column 1: -y
    });
    it('falls back to straight cuts when the knob does not fit', () => {
        // 20 mm pieces cap the knob at 6 x 3 mm; 2 mm of clearance leaves no room.
        const loose = { ...knob, clearance: 2 };
        const { polylines, knobs } = jigsawCuts(evenEdges(60, 3), evenEdges(60, 3), loose);
        expect(knobs).toBe(false);
        expect(polylines.every(p => p.length === 2)).toBe(true);
    });
    it('follows dragged edges, shrinking the knob to the smallest piece', () => {
        const { polylines, knobs } = jigsawCuts([0, 40, 300], rows, knob);
        expect(knobs).toBe(true);                                     // capped to 12 x 6 mm
        expect(polylines.slice(0, 2).every(p => p[0][0] === 40)).toBe(true);
        // A 30 mm piece still keeps a 9 x 4.5 mm knob: 4.5 + 4.5 + 0.6 < 15.
        const tip = jigsawCuts([0, 30, 300], rows, knob).polylines[0];
        expect(Math.max(...tip.map(q => q[0]))).toBeCloseTo(34.5, 9);
    });
});
