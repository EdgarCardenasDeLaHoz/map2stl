/**
 * demSource.test.js - the client never hard-codes a DEM source
 * (app/client/static/js/modules/dem/dem-source.js). A missing source used to become
 * "local"; it is now omitted so the server applies its own default.
 */
import { describe, it, expect } from 'vitest';
import { selectedDemSource } from '../../app/client/static/js/modules/dem/dem-source.js';
import { hydrologyPrintQuery, nextDemGrid } from '../../app/client/static/js/modules/layers/hydrology-print.js';

const docWith = (value) => ({ getElementById: (id) => (id === 'paramDemSource' && value !== null ? { value } : null) });

describe('selectedDemSource', () => {
    it('uses the form value', () => {
        expect(selectedDemSource(docWith('COP_AWS'), { defaultDemSource: 'SRTMGL1' })).toBe('COP_AWS');
    });
    it('falls back to the server default, not "local"', () => {
        expect(selectedDemSource(docWith(''), { defaultDemSource: 'COP_AWS' })).toBe('COP_AWS');
        expect(selectedDemSource(docWith(null), { defaultDemSource: 'SRTMGL1' })).toBe('SRTMGL1');
    });
    it('is undefined when nothing is known', () => {
        expect(selectedDemSource(docWith(null), {})).toBeUndefined();
        expect(selectedDemSource(docWith(null), undefined)).toBeUndefined();
    });
    it('drops out of JSON bodies', () => {
        const body = JSON.stringify({ dim: 600, dem_source: selectedDemSource(docWith(null), {}) });
        expect(body).toBe('{"dim":600}');
    });
});

describe('hydrology print request', () => {
    const coords = { north: 1, south: 0, east: 1, west: 0 };
    const river = { hydroSource: 'hydrorivers', minOrder: 5, widthScale: 1 };
    it('omits dem_source when unknown', () => {
        const grid = nextDemGrid(docWith(null));
        expect(grid.demSource).toBeUndefined();
        expect(hydrologyPrintQuery({ coords, grid, river }).has('dem_source')).toBe(false);
    });
    it('sends the chosen source', () => {
        const grid = nextDemGrid(docWith('COP_AWS'));
        expect(hydrologyPrintQuery({ coords, grid, river }).get('dem_source')).toBe('COP_AWS');
    });
});
