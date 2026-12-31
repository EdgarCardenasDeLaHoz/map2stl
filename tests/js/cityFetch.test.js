/**
 * cityFetch.test.js — background city fetch client
 * (app/client/static/js/modules/layers/city-fetch.js), against a fake api.
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import {
    cityBuildOsmParams, cityPanelOsmParams, coarseBuildingsMode, coarseFetchFields, mirrorHost, modelMmPerM,
    runCityFetch, summarizeCityFetch,
} from '../../app/client/static/js/modules/layers/city-fetch.js';

const status = (st, states, extra = {}) => ({
    task_id: 't1', status: st,
    layers: Object.entries(states).map(([name, state]) => ({ name, state })),
    elapsed_s: 3.4, mirror: 'https://overpass.kumi.systems/api', ...extra,
});

function fakeApi(statuses, { result = { buildings: { features: [] } } } = {}) {
    const calls = [];
    const queue = [...statuses];
    return {
        calls,
        start: async (body) => { calls.push(['start', body]); return { data: queue.shift(), error: null }; },
        status: async (id) => { calls.push(['status', id]); return { data: queue.shift(), error: null }; },
        result: async (id) => { calls.push(['result', id]); return { data: result, error: null }; },
        cancel: async (id) => { calls.push(['cancel', id]); return { data: status('cancelled', {}), error: null }; },
    };
}

describe('summarizeCityFetch / mirrorHost', () => {
    it('counts finished layers and names the mirror host', () => {
        const s = status('running', { buildings: 'done', roads: 'fetching', walls: 'cached' });
        expect(summarizeCityFetch(s)).toBe('2/3 layers · 3 s · overpass.kumi.systems');
    });
    it('handles missing fields', () => {
        expect(summarizeCityFetch({})).toBe('0/0 layers');
        expect(mirrorHost(null)).toBe('');
    });
});

describe('runCityFetch', () => {
    it('polls until done, reports every status and returns the result', async () => {
        const api = fakeApi([
            status('running', { buildings: 'pending' }),
            status('running', { buildings: 'fetching' }),
            status('done', { buildings: 'done' }),
        ]);
        const seen = [];
        const out = await runCityFetch(api, { north: 1 }, { onStatus: s => seen.push(s.layers[0].state), intervalMs: 0 });
        expect(out.status).toBe('done');
        expect(out.data).toEqual({ buildings: { features: [] } });
        expect(seen).toEqual(['pending', 'fetching', 'done']);
        expect(api.calls.map(c => c[0])).toEqual(['start', 'status', 'status', 'result']);
    });

    it('returns the error of a failed task without asking for a result', async () => {
        const api = fakeApi([
            status('running', { buildings: 'fetching' }),
            status('error', { buildings: 'failed' }, { error: 'All mirrors failed' }),
        ]);
        const out = await runCityFetch(api, {}, { intervalMs: 0 });
        expect(out).toMatchObject({ status: 'error', error: 'All mirrors failed' });
        expect(api.calls.some(c => c[0] === 'result')).toBe(false);
    });

    it('cancels the server task when the signal aborts', async () => {
        const api = fakeApi([status('running', { buildings: 'fetching' })]);
        const ctrl = new AbortController();
        const seen = [];
        const p = runCityFetch(api, {}, { signal: ctrl.signal, intervalMs: 10_000, onStatus: s => seen.push(s.status) });
        ctrl.abort();
        const out = await p;
        expect(out.status).toBe('cancelled');
        expect(api.calls.at(-1)).toEqual(['cancel', 't1']);
        expect(seen.at(-1)).toBe('cancelled');
    });

    it('reports a start failure', async () => {
        const api = { start: async () => ({ data: null, error: 'HTTP 422: too large' }) };
        expect(await runCityFetch(api, {})).toEqual({ status: 'error', error: 'HTTP 422: too large' });
    });
});

describe('City Model OSM params', () => {
    it('parses the panel like loadCityData, with the panel defaults', () => {
        expect(cityPanelOsmParams('2.5', '10')).toEqual({ simplify_tolerance: 2.5, min_area: 10 });
        expect(cityPanelOsmParams(undefined, '')).toEqual({ simplify_tolerance: 3, min_area: 5 });
    });

    it('builds from the settings the loaded city data used', () => {
        const loaded = { simplify_tolerance: 3, min_area: 5, detail: 'coarse' };
        // The panel was edited after loading: the loaded data (and its height
        // overrides) still belong to the loaded settings.
        expect(cityBuildOsmParams(loaded, '1', '50')).toEqual(
            { simplify_tolerance: 3, min_area: 5, detail: 'coarse' });
    });

    it('falls back to the panel when no city data was loaded', () => {
        expect(cityBuildOsmParams(null, '1.5', '20')).toEqual(
            { simplify_tolerance: 1.5, min_area: 20, detail: 'full' });
    });
});

describe('coarse tier fields (building floor by print size)', () => {
    // Breckenridge: 12.1 km diagonal, 1:14,865 at 1 mm per pixel.
    const bbox = { north: 39.51, south: 39.43, east: -106.03, west: -106.125 };

    it('reads the mode, print by default', () => {
        expect(coarseBuildingsMode(undefined)).toBe('print');
        expect(coarseBuildingsMode('garbage')).toBe('print');
        expect(coarseBuildingsMode('large')).toBe('large');
    });

    it('turns the DEM and mm/px into mm per ground metre', () => {
        const dem = { width: 1000, height: 1000 };
        const v = modelMmPerM({ bbox, dem, mmPerPx: 1 });
        expect(v).toBeGreaterThan(0);
        expect(modelMmPerM({ bbox, dem, mmPerPx: 2 })).toBeCloseTo(2 * v, 9);
        expect(modelMmPerM({ bbox, dem: null, mmPerPx: 1 })).toBeNull();
        expect(modelMmPerM({ bbox: null, dem, mmPerPx: 1 })).toBeNull();
    });

    it('adds the fields to a coarse request only', () => {
        expect(coarseFetchFields('full', 0.067, 'print')).toEqual({});
        expect(coarseFetchFields('coarse', 0.067, undefined)).toEqual({ coarse_buildings: 'print', mm_per_m: 0.067 });
        expect(coarseFetchFields('coarse', 0.067, 'large')).toEqual({ coarse_buildings: 'large', mm_per_m: 0.067 });
        expect(coarseFetchFields('coarse', null, 'print')).toEqual({ coarse_buildings: 'print' });
    });

    it('carries the loaded choice into the build request', () => {
        const loaded = { simplify_tolerance: 3, min_area: 5, detail: 'coarse', coarse_buildings: 'large' };
        expect(cityBuildOsmParams(loaded, '1', '50')).toEqual(loaded);
    });
});

describe('runCityFetch over the event stream', () => {
    afterEach(() => vi.unstubAllGlobals());

    it('follows the stream to the end without polling status', async () => {
        let es;
        vi.stubGlobal('EventSource', class {
            constructor() { es = this; this.readyState = 0; }
            addEventListener(n, fn) { this.fn = fn; }
            close() { this.readyState = 2; }
        });
        const api = fakeApi([status('running', { roads: 'running' }), status('done', { roads: 'done' })]);
        const seen = [];
        const p = runCityFetch(api, {}, { onStatus: (s) => seen.push(s.status) });
        await new Promise((r) => setTimeout(r, 0));
        es.fn({ data: JSON.stringify(status('running', { roads: 'running' })) });
        es.fn({ data: JSON.stringify(status('done', { roads: 'done' })) });
        const out = await p;
        expect(out.status).toBe('done');
        expect(seen).toEqual(['running', 'running', 'done']);
        expect(api.calls.some(([k]) => k === 'status')).toBe(false);
    });
});
