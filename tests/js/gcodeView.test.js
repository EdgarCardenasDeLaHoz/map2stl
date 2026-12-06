import { describe, it, expect } from 'vitest';
import {
    parseGcode, typeId, TYPE_NAMES, TYPE_COLORS, formatPrintTime, formatFilament, layerText,
    COLOR_MODES, lineWidth, flowMm3s, segmentValues, percentileRange, rampColor, rampCss, legendText, TRAVEL_COLOR,
} from '../../app/client/static/js/modules/export/gcode-view.js';

const START = ['G28', 'M82', 'G1 X5 Y5 E5 F600', 'G92 E0', ';LAYER_COUNT:2'].join('\n');

describe('parseGcode layers', () => {
    const g = [
        START,
        ';LAYER:0', ';TYPE:WALL-OUTER', 'G0 X10 Y10 Z0.2', 'G1 X20 Y10 E1', 'G1 X20 Y20 E2',
        ';LAYER:1', ';TYPE:FILL', 'G0 X30 Y30 Z0.4', 'G1 X40 Y30 E3',
    ].join('\n');
    const r = parseGcode(g);

    it('splits on ;LAYER and ignores start-gcode extrusion', () => {
        expect(r.layerCount).toBe(2);
        expect(r.layers[0].z).toBeCloseTo(0.2);
        expect(r.layers[1].z).toBeCloseTo(0.4);
        expect(r.segments).toBe(3);
    });

    it('separates travel from extrusion', () => {
        expect(r.layers[0].extrude.length).toBe(12);   // two corners, not merged
        expect(r.layers[0].travel.length).toBe(6);      // the G0 move
        const t = r.layers[0].travel;
        expect([t[3], t[4]]).toEqual([10, 10]);
        expect(t[5]).toBeCloseTo(0.2);
    });

    it('maps TYPE comments', () => {
        expect(Array.from(r.layers[0].types)).toEqual([0, 0]);
        expect(Array.from(r.layers[1].types)).toEqual([3]);
        expect(typeId('SKIRT')).toBe(6);
        expect(typeId('SUPPORT')).toBe(4);
        expect(typeId('SUPPORT-INTERFACE')).toBe(5);
        expect(typeId('MYSTERY')).toBe(TYPE_NAMES.length - 1);
        expect(typeId('WALL-INNER')).toBe(1);
        expect(typeId('SKIN')).toBe(2);
        expect(TYPE_NAMES.length).toBe(TYPE_COLORS.length);
    });

    it('bounds cover extruded moves only', () => {
        expect(r.bounds.min).toEqual([10, 10, 0.2]);
        expect(r.bounds.max[0]).toBe(40);
        expect(r.bounds.max[1]).toBe(30);
    });

    it('empty text gives no layers', () => {
        const e = parseGcode('');
        expect(e.layerCount).toBe(0);
        expect(e.bounds).toBeNull();
    });
});

describe('extrusion detection', () => {
    it('G92 E0 resets the absolute extruder', () => {
        const r = parseGcode([';LAYER:0', 'G1 X0 Y0 Z0.2', 'G1 X10 Y0 E5', 'G92 E0', 'G1 X20 Y0 E1'].join('\n'),
            { minSegMm: 0 });
        expect(r.segments).toBe(2);
        expect(r.layers[0].travel.length).toBe(6);   // first move has no E
    });

    it('retraction and unretract are not extrusion', () => {
        const r = parseGcode([';LAYER:0', 'G1 X0 Y0 Z0.2', 'G92 E10', 'G1 E8', 'G0 X5 Y5', 'G1 E10',
            'G1 X9 Y5 E11'].join('\n'));
        expect(r.segments).toBe(1);
    });

    it('M83 relative E', () => {
        const r = parseGcode([';LAYER:0', 'M83', 'G0 X0 Y0 Z0.2', 'G1 X5 Y0 E0.3', 'G1 X10 Y0 E-1'].join('\n'));
        expect(r.segments).toBe(1);
    });

    it('without layer comments a rising Z starts a layer', () => {
        const r = parseGcode(['G1 X0 Y0 Z0.2 F100', 'G1 X10 Y0 Z0.2 E1', 'G1 X10 Y10 Z0.4 E2'].join('\n'));
        expect(r.layerCount).toBe(2);
    });
});

describe('segment merge', () => {
    it('merges a collinear run of the same type', () => {
        const lines = [';LAYER:0', ';TYPE:SKIN', 'G0 X0 Y0 Z0.2'];
        for (let i = 1; i <= 10; i++) lines.push(`G1 X${i * 2} Y0 E${i}`);
        const r = parseGcode(lines.join('\n'));
        expect(r.layers[0].extrude.length).toBe(6);
        expect(r.layers[0].extrude[3]).toBe(20);
    });

    it('does not merge across a type change or a corner', () => {
        const r = parseGcode([';LAYER:0', 'G0 X0 Y0 Z0.2', ';TYPE:SKIN', 'G1 X10 Y0 E1',
            ';TYPE:FILL', 'G1 X20 Y0 E2', 'G1 X20 Y10 E3'].join('\n'));
        expect(r.layers[0].extrude.length).toBe(18);
    });

    it('folds short segments into the previous one', () => {
        const lines = [';LAYER:0', 'G0 X0 Y0 Z0.2'];
        for (let i = 1; i <= 8; i++) lines.push(`G1 X${i * 0.05} Y${(i % 2) * 0.05} E${i * 0.01}`);
        const r = parseGcode(lines.join('\n'), { minSegMm: 0.2 });
        expect(r.layers[0].extrude.length / 6).toBeLessThan(4);
    });
});

describe('formatting', () => {
    it('print time', () => {
        expect(formatPrintTime(12240)).toBe('3 h 24 min');
        expect(formatPrintTime(2700)).toBe('45 min');
        expect(formatPrintTime(20)).toBe('< 1 min');
        expect(formatPrintTime(null)).toBe('—');
        expect(formatPrintTime(7200)).toBe('2 h 0 min');
    });
    it('filament', () => {
        expect(formatFilament(3200, 9.55)).toBe('3.2 m · 9.6 g');
        expect(formatFilament(0, 0)).toBe('—');
    });
    it('layer text', () => {
        expect(layerText(12, 80, 2.4)).toBe('Layer 12 / 80 · z 2.40 mm');
        expect(layerText(1, 2, undefined)).toBe('Layer 1 / 2');
    });
});

describe('Cura palette', () => {
    it('uses Cura 5 line-type colours', () => {
        expect(TYPE_COLORS[typeId('WALL-OUTER')]).toBe('#e60000');
        expect(TYPE_COLORS[typeId('WALL-INNER')]).toBe('#00e600');
        expect(TYPE_COLORS[typeId('SKIN')]).toBe('#e6e600');
        expect(TYPE_COLORS[typeId('FILL')]).toBe('#e67300');
        expect(TYPE_COLORS[typeId('SUPPORT-INTERFACE')]).toBe('#3f7fff');
        expect(TRAVEL_COLOR).toBe('#0000ff');
    });
});

describe('per-segment parameters', () => {
    // 0.4 wide, 0.2 high bead, 10 mm long at 50 mm/s: E = 0.4*0.2*10 / (pi*0.875^2).
    const e = 0.4 * 0.2 * 10 / (Math.PI * 0.875 ** 2);
    const g = [';LAYER:0', ';TYPE:WALL-OUTER', 'G0 X0 Y0 Z0.2 F6000', `G1 X10 Y0 E${e} F3000`,
        ';LAYER:1', 'G0 X0 Y0 Z0.4', `G1 X10 Y0 E${e} F1800`, `G1 X10 Y10 E${2 * e}`].join('\n');
    const r = parseGcode(g);
    it('speed from F in mm/s', () => {
        expect(r.layers[0].speed[0]).toBeCloseTo(50, 3);
        expect(r.layers[1].speed[0]).toBeCloseTo(30, 3);
    });
    it('width from E, layer height from the z step', () => {
        expect(r.layers[0].height).toBeCloseTo(0.2, 6);
        expect(r.layers[1].height).toBeCloseTo(0.2, 6);
        expect(r.layers[0].width[0]).toBeCloseTo(0.4, 3);
    });
    it('relative E (M83) and G92 resets give the same width', () => {
        const rel = parseGcode(['M83', ';LAYER:0', 'G0 X0 Y0 Z0.2', `G1 X10 Y0 E${e} F3000`].join('\n'));
        expect(rel.layers[0].width[0]).toBeCloseTo(0.4, 3);
        const rs = parseGcode([';LAYER:0', 'G0 X0 Y0 Z0.2', 'G92 E100', `G1 X10 Y0 E${100 + e} F3000`].join('\n'));
        expect(rs.layers[0].width[0]).toBeCloseTo(0.4, 3);
    });
    it('merged collinear runs keep length-weighted values', () => {
        const m = parseGcode([';LAYER:0', 'G0 X0 Y0 Z0.2', `G1 X5 Y0 E${e / 2} F3000`, `G1 X10 Y0 E${e} F3000`].join('\n'));
        expect(m.layers[0].types.length).toBe(1);
        expect(m.layers[0].width[0]).toBeCloseTo(0.4, 3);
        expect(m.layers[0].speed[0]).toBeCloseTo(50, 3);
    });
    it('math helpers', () => {
        expect(lineWidth(0.8, 10, 0.2)).toBeCloseTo(0.4);
        expect(lineWidth(1, 0, 0.2)).toBe(0);
        expect(flowMm3s(0.4, 0.2, 50)).toBeCloseTo(4);
    });
    it('segmentValues per mode', () => {
        const L = r.layers[0];
        expect(segmentValues(L, 'speed')[0]).toBeCloseTo(50, 3);
        expect(segmentValues(L, 'height')[0]).toBeCloseTo(0.2, 6);
        expect(segmentValues(L, 'flow')[0]).toBeCloseTo(0.4 * 0.2 * 50, 2);
        expect(COLOR_MODES.map(m => m.id)).toEqual(['type', 'speed', 'width', 'height', 'flow']);
    });
});

describe('ramp and percentile range', () => {
    it('percentile range ignores outliers', () => {
        const v = new Float32Array(1000).map((_, i) => i);
        v[0] = -1e6; v[999] = 1e6;
        const [lo, hi] = percentileRange(v);
        expect(lo).toBeGreaterThanOrEqual(0);
        expect(hi).toBeLessThan(1000);
        expect(percentileRange(new Float32Array(0))).toBeNull();
        expect(percentileRange([NaN, 4])).toEqual([4, 4]);
    });
    it('ramp runs blue, green, yellow, red', () => {
        expect(rampColor(0)).toEqual([0, 0, 1]);
        expect(rampColor(1 / 3)[1]).toBeCloseTo(1);
        expect(rampColor(2 / 3)).toEqual([1, 1, 0]);
        expect(rampColor(1)).toEqual([1, 0, 0]);
        expect(rampColor(5)).toEqual([1, 0, 0]);
        expect(rampCss()).toMatch(/^linear-gradient\(to right, rgb\(0,0,255\) 0%/);
    });
    it('legend text', () => {
        expect(legendText(0.4)).toBe('0.40');
        expect(legendText(45.67)).toBe('45.7');
        expect(legendText(NaN)).toBe('—');
    });
});
