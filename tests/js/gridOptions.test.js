import { describe, it, expect } from 'vitest';
import {
    readGridSettings, explicitStepDeg, capStep, autoDegreeStep, withAlpha, opacityFraction,
    normalizeSpacingMode, parsePixelSpacing, GRID_DEFAULTS, KM_PER_DEG,
} from '../../app/client/static/js/modules/dem/grid-options.js';

const doc = (vals = {}) => ({
    getElementById: (id) => (id in vals ? (typeof vals[id] === 'boolean' ? { checked: vals[id] } : { value: vals[id] }) : null),
});

describe('grid-options', () => {
    it('defaults match the old visible behaviour', () => {
        const g = readGridSettings(doc());
        expect(g.pixel.spacing).toBe(100);
        expect(g.straight.count).toBe(10);
        expect(g.straight.mode).toBe('auto');
        expect(g.straight.alpha).toBeCloseTo(0.2);
        expect(g.real.mode).toBe('auto');
        expect(g.pixel.alpha).toBe(1);
    });
    it('reads km preset, custom km and degrees', () => {
        expect(readGridSettings(doc({ gridUnitMode: 'km', gridMetersSpacing: '25' })).straight.value).toBe(25);
        expect(readGridSettings(doc({ gridUnitMode: 'km', gridMetersSpacing: 'custom', gridSpacingValue: '3.5' })).straight.value).toBe(3.5);
        expect(readGridSettings(doc({ gridUnitMode: 'degrees', gridSpacingValue: '0.25' })).straight.value).toBe(0.25);
        expect(readGridSettings(doc({ realGridMode: 'km', realGridSpacing: '7' })).real.value).toBe(7);
    });
    it('rejects bad numbers', () => {
        expect(parsePixelSpacing('abc')).toBe(GRID_DEFAULTS.pixelSpacing);
        expect(parsePixelSpacing('0')).toBe(GRID_DEFAULTS.pixelSpacing);
        expect(readGridSettings(doc({ gridUnitMode: 'degrees', gridSpacingValue: '-2' })).straight.value).toBe(1);
        expect(normalizeSpacingMode('meters')).toBe('km');
        expect(normalizeSpacingMode('nope')).toBe('auto');
    });
    it('km to degrees', () => {
        const s = explicitStepDeg('km', KM_PER_DEG, 60);
        expect(s.lat).toBeCloseTo(1);
        expect(s.lon).toBeCloseTo(2, 1);
        expect(explicitStepDeg('auto', 5, 0)).toBeNull();
        expect(explicitStepDeg('degrees', 0.5, 40)).toEqual({ lon: 0.5, lat: 0.5 });
    });
    it('caps runaway line counts and picks auto steps', () => {
        expect(capStep(0.001, 10, 250)).toBeGreaterThanOrEqual(0.04);
        expect(10 / capStep(0.001, 10, 250)).toBeLessThanOrEqual(250);
        expect(capStep(1, 10)).toBe(1);
        expect(autoDegreeStep(1, 10)).toBe(0.1);
        expect(autoDegreeStep(1000, 3)).toBe(90);
    });
    it('colour and opacity helpers', () => {
        expect(withAlpha('#ff0000', 0.5)).toBe('rgba(255,0,0,0.5)');
        expect(opacityFraction('150', 20)).toBe(1);
        expect(opacityFraction('', 20)).toBe(0.2);
    });
});
