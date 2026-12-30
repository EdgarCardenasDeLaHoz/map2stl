/**
 * buildingScaleWiring.test.js — "Building height" slider (#cityLayer_buildings_value): presets.js maps the
 * old 0.5 default to x1 on load; Extrude and the raster path read the same slider.
 * Both modules are side-effecting browser scripts, so the code under test is sliced out of the source.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const js = (...p) => readFileSync(join(__dirname, '..', '..', 'app', 'client', 'static', 'js', 'modules', ...p), 'utf8');

describe('presets.js legacy building_scale', () => {
    const src = js('ui', 'presets.js');
    const fn = src.match(/^function _legacyBuildingScale\(v\) \{[\s\S]*?^\}$/m);
    const legacy = new Function(`${fn[0]}; return _legacyBuildingScale;`)();

    it('reads the old default 0.5 as x1 and keeps real choices', () => {
        expect(legacy(0.5)).toBe(1.0);
        expect(legacy('0.5')).toBe(1.0);
        expect(legacy(1)).toBe(1);
        expect(legacy(2)).toBe(2);
        expect(legacy(0.3)).toBe(0.3);
    });

    it('presets save and restore the visible slider; the legacy control is gone', () => {
        expect(src).toMatch(/set\('cityLayer_buildings_value', _legacyBuildingScale\(city\.building_scale\)\)/);
        expect(src).toMatch(/_flt\('cityLayer_buildings_value', _dv\('city.building_scale'\)\)/);
        expect(src).not.toMatch(/cityBuildingScale/);
    });
});

describe('Building height slider reaches both builds', () => {
    it('Extrude: _cityLayerSettings sends the slider as the buildings height_scale', () => {
        const src = js('export', 'export-handlers.js');
        expect(src).toMatch(/cityLayer_\$\{id\}_value/);
        expect(src).toMatch(/if \(mode === 'extrude'\) style\.height_scale = value/);
    });

    it('raster path reads the same slider', () => {
        expect(js('layers', 'city-render.js')).toMatch(/getElementById\('cityLayer_buildings_value'\)/);
    });
});
