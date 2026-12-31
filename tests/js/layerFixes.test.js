/**
 * layerFixes.test.js — 2026-12-13 client fixes: finiteOr (city water offset, trails fields),
 * the mesh-registration drag threshold, the superseded-export UI guard and the water-mask
 * abort handling.
 */
import { describe, it, expect, beforeAll, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

globalThis.window = globalThis.window || globalThis;

// The legacy modules import each other, so loading one evaluates neighbours that register DOM
// listeners at the top level; a bare document keeps those imports inert in node.
vi.hoisted(() => {
    globalThis.document ??= { readyState: 'complete', addEventListener() {}, getElementById: () => null,
        querySelector: () => null, querySelectorAll: () => [] };
    globalThis.window ??= { addEventListener() {} };
});

const h = vi.hoisted(() => ({ calls: { shown: [], status: [], rendered: 0, fetches: [] } }));
vi.mock('../../app/client/static/js/modules/core/api.js', () => ({
    api: { dem: { waterMask: (_p, signal) => {
        h.calls.fetches.push(signal);
        return new Promise((res) => { h.calls.resolve = res; });
    } } },
}));
vi.mock('../../app/client/static/js/modules/core/ui-helpers.js', async (orig) => ({
    ...(await orig()),
    getBboxCoords: (_b, r) => r,
    layerResolution: () => 100,
    getProjectionParams: () => ({ projection: 'none', maintainDimensions: false, clipValidRegion: true }),
    setLayerStatus: (_n, s) => h.calls.status.push(s),
    showErrInEl: (_id, m) => h.calls.shown.push(m),
    showToast: () => {},
    emitStackUpdate: () => {},
}));

const MODULES = join(__dirname, '..', '..', 'app', 'client', 'static', 'js', 'modules');
const src = (p) => readFileSync(join(MODULES, p), 'utf8').replace(/\r\n/g, '\n');

describe('finiteOr', () => {
    it('falls back for empty, junk and missing values, keeps 0 and negatives', async () => {
        const { finiteOr } = await import('../../app/client/static/js/modules/core/number-utils.js');
        expect(finiteOr('', -2)).toBe(-2);
        expect(finiteOr(undefined, 8)).toBe(8);
        expect(finiteOr('abc', 8)).toBe(8);
        expect(finiteOr('0', -2)).toBe(0);
        expect(finiteOr('-3.5', -2)).toBe(-3.5);
    });
    it('is used by the city raster offset and the trails fields', () => {
        expect(src('layers/city-render.js')).toMatch(/finiteOr\(document\.getElementById\('cityWaterOffset'\)\?\.value, -2\.0\)/);
        const t = src('layers/trails-overlay.js');
        expect(t).toMatch(/finiteOr\(document\.getElementById\('trailsReliefM'\)\?\.value, -2\.0\)/);
        expect(t).toMatch(/finiteOr\(document\.getElementById\('trailsWidthM'\)\?\.value, 8\.0\)/);
    });
});

describe('mesh registration drag threshold', () => {
    it('movedPastSlop: a few px is a click, more is a pan', async () => {
        const { movedPastSlop } = await import('../../app/client/static/js/modules/layers/mesh-registration.js');
        expect(movedPastSlop(10, 10, 12, 11)).toBe(false);
        expect(movedPastSlop(10, 10, 10, 10)).toBe(false);
        expect(movedPastSlop(10, 10, 20, 10)).toBe(true);
        expect(movedPastSlop(0, 0, 4, 4)).toBe(true);
    });
    it('the click handler ignores the click that ends a pan', () => {
        const s = src('layers/mesh-registration.js');
        expect(s).toMatch(/if \(dragged\) \{ dragged = false; return; \}/);
        expect(s).toMatch(/movedPastSlop\(downX, downY, e\.clientX, e\.clientY\)/);
    });
});

describe('superseded export', () => {
    it('only the current run touches the Cancel button and the toast', () => {
        const s = src('export/export-handlers.js');
        const body = s.slice(s.indexOf('async function _asyncExport'));
        const end = body.indexOf('// Downloads');
        const fn = body.slice(0, end);
        expect(fn).toMatch(/\} catch \(e\) \{[\s\S]*?if \(_exportAbort !== abort\) return;[\s\S]*?Export cancelled/);
        expect(fn).toMatch(/finally \{\s*if \(_exportAbort === abort\) \{\s*_setCancelVisible\(false\);/);
    });
});

describe('loadWaterMask abort handling', () => {
    let calls;
    let loadWaterMask;
    beforeAll(async () => {
        const els = new Map();
        const el = (id) => {
            if (!els.has(id)) els.set(id, { id, innerHTML: '', value: '', checked: true, classList: { add() {}, remove() {} } });
            return els.get(id);
        };
        globalThis.document = { getElementById: el, addEventListener() {}, querySelectorAll: () => [] };
        const w = globalThis.window = globalThis.window || globalThis;
        calls = h.calls;
        w.appState = { selectedRegion: { north: 1, south: 0, east: 1, west: 0 }, layerBboxes: {} };
        w.getBoundingBox = () => null;
        await import('../../app/client/static/js/modules/core/cache.js');
        try { ({ loadWaterMask } = await import('../../app/client/static/js/modules/layers/water-mask.js')); } catch { /* DOM-only setup below */ }
    });

    it('the shared fetch carries no per-caller signal and a superseded call shows nothing', async () => {
        expect(typeof loadWaterMask).toBe('function');
        const first = loadWaterMask();
        const second = loadWaterMask();
        expect(calls.fetches.length).toBe(1);          // deduped onto one request
        expect(calls.fetches[0]).toBeUndefined();      // not abortable by either caller
        calls.resolve({ error: 'boom' });
        await Promise.all([first, second]);
        // The first (superseded) call stays silent; only the current one reports the error.
        expect(calls.shown).toEqual(['boom']);
    });
});
