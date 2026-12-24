/**
 * cityNotice.test.js: the status-line reason for an Extrude preview without buildings
 * (app/client/static/js/modules/export/city-notice.js).
 */
import { describe, it, expect } from 'vitest';
import { noBuildingsNotice } from '../../app/client/static/js/modules/export/city-notice.js';

const base = { layerOn: true, diagKm: 7.1, maxKm: 25, cityData: null, fetch: null };
const data = (n) => ({ buildings: { features: Array.from({ length: n }, () => ({})) } });

describe('noBuildingsNotice', () => {
    it('says nothing when the Buildings layer is off', () => {
        expect(noBuildingsNotice({ ...base, layerOn: false, diagKm: 99 })).toBe('');
    });
    it('names the limit when the area is too large', () => {
        expect(noBuildingsNotice({ ...base, diagKm: 31.4 })).toBe(
            'No buildings: area too large for city detail (31.4 km across, limit 25 km)');
    });
    it('says the data is still loading while the fetch runs', () => {
        expect(noBuildingsNotice({ ...base, fetch: { status: 'running' } })).toMatch(/^Loading buildings/);
    });
    it('says the fetch failed, with its error', () => {
        const t = noBuildingsNotice({ ...base, fetch: { status: 'error', error: 'Overpass timeout' } });
        expect(t).toBe('No buildings: the OpenStreetMap fetch failed (Overpass timeout)');
    });
    it('says there is no building data when the fetch returned none', () => {
        expect(noBuildingsNotice({ ...base, cityData: data(0) })).toBe('No building data for this area');
    });
    it('says nothing when the data has buildings', () => {
        expect(noBuildingsNotice({ ...base, cityData: data(3) })).toBe('');
    });
    it('says nothing when no city fetch was ever made', () => {
        expect(noBuildingsNotice(base)).toBe('');
    });
});
