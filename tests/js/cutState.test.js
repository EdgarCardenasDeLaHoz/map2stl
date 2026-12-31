/**
 * cutState.test.js — F-CUT client helpers (modules/export/cut-state.js, recipe-import.js) and the
 * wiring that writes the `cuts` group in presets.js::collectAllSettings.
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';

// The legacy modules import each other, so loading one evaluates neighbours that register DOM
// listeners at the top level; a bare document keeps those imports inert in node.
const h = vi.hoisted(() => ({ height: () => {} }));
vi.mock('../../app/client/static/js/modules/layers/final-height.js', () => ({ refreshFinalHeight: (...a) => h.height(...a) }));
vi.hoisted(() => {
    globalThis.document ??= { readyState: 'complete', addEventListener() {}, getElementById: () => null,
        querySelector: () => null, querySelectorAll: () => [] };
    globalThis.window ??= { addEventListener() {} };
});
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import {
    activeCut, bboxEqual, cropDemToCut, featuresInBox, clampBox, cutFilename, cutPrintMm, cutReadout, cutScaleNote, cutsForSave,
    cutsWithActive, cutsWithAdded, cutsWithBox, cutsWithRenamed, cutsWithout, decodeRecipeHeader,
    mergeRecipeCuts, moveBox, nextCutName, normalizeCuts, resizeBox, setCuts, sidecarName, withCut,
} from '../../app/client/static/js/modules/export/cut-state.js';
import { registerCutHooks } from '../../app/client/static/js/modules/export/cut-hooks.js';
import { planImport, summaryRows, uniqueName } from '../../app/client/static/js/modules/export/recipe-import.js';

const REGION = { north: 38, south: 37, east: -3, west: -4 };
const item = (id, name, box = { north: 37.6, south: 37.4, east: -3.4, west: -3.7 }) =>
    ({ id, name, shape: { type: 'rect', ...box } });

beforeEach(() => { globalThis.window = { appState: {} }; });

describe('normalizeCuts / activeCut', () => {
    it('drops bad items and an unknown active', () => {
        const c = normalizeCuts({ active: 'zz', items: [item('a', 'A'), { id: 'b' }, item('a', 'dup'), null] });
        expect(c.items.map((x) => x.id)).toEqual(['a']);
        expect(c.active).toBeNull();
    });
    it('finds the active item; null means the whole region', () => {
        const cuts = { active: 'a', items: [item('a', 'Alhambra')] };
        expect(activeCut(cuts).name).toBe('Alhambra');
        expect(activeCut({ active: null, items: cuts.items })).toBeNull();
        expect(activeCut(undefined)).toBeNull();
    });
});

describe('updaters', () => {
    it('add, activate, rename, move, delete', () => {
        let c = cutsWithAdded({ active: null, items: [] }, item('a', 'Cut 1'));
        expect(c.active).toBe('a');
        c = cutsWithRenamed(c, 'a', '  Alhambra ');
        expect(c.items[0].name).toBe('Alhambra');
        c = cutsWithBox(c, 'a', { north: 37.9, south: 37.1, east: -3.1, west: -3.9 });
        expect(c.items[0].shape.north).toBe(37.9);
        c = cutsWithActive(c, null);
        expect(c.active).toBeNull();
        c = cutsWithActive(c, 'a');
        expect(cutsWithout(c, 'a')).toEqual({ active: null, items: [] });
    });
    it('names Cut 1, Cut 2 skipping used ones', () => {
        expect(nextCutName({ items: [] })).toBe('Cut 1');
        expect(nextCutName({ items: [item('a', 'Cut 1'), item('b', 'cut 2')] })).toBe('Cut 3');
    });
});

describe('clamp / resize / move', () => {
    it('clips a box into the region', () => {
        const b = clampBox({ north: 39, south: 36, east: -2, west: -5 }, REGION);
        expect(b).toEqual(REGION);
    });
    it('keeps a minimum size', () => {
        const b = clampBox({ north: 37.5, south: 37.5, east: -3.5, west: -3.5 }, REGION);
        expect(b.north - b.south).toBeCloseTo(0.02, 9);
        expect(b.east - b.west).toBeCloseTo(0.02, 9);
    });
    it('a dragged corner stops at the region edge and never passes the opposite corner', () => {
        const box = { north: 37.6, south: 37.4, east: -3.4, west: -3.7 };
        const out = resizeBox(box, 'ne', { lat: 50, lng: 10 }, REGION);
        expect(out.north).toBe(38);
        expect(out.east).toBe(-3);
        expect(out.south).toBe(37.4);
        const flip = resizeBox(box, 'ne', { lat: 37.0, lng: -3.9 }, REGION);
        expect(flip.north - flip.south).toBeGreaterThan(0);
        expect(flip.east - flip.west).toBeGreaterThan(0);
    });
    it('moving keeps the size and stays inside', () => {
        const box = { north: 37.6, south: 37.4, east: -3.4, west: -3.7 };
        const m = moveBox(box, 5, 5, REGION);
        expect(m.north).toBe(38);
        expect(m.east).toBe(-3);
        expect(m.north - m.south).toBeCloseTo(0.2, 9);
        expect(m.east - m.west).toBeCloseTo(0.3, 9);
    });
});

describe('size readout', () => {
    it('scales the whole print by the cut share', () => {
        const p = cutPrintMm(1000, 722, REGION, { north: 37.5, south: 37, east: -3.5, west: -4 });
        expect(p.widthMm).toBeCloseTo(500, 6);
        expect(p.depthMm).toBeCloseTo(361, 6);
    });
    it('reads like the mockup', () => {
        const text = cutReadout({
            box: { north: 37.5, south: 37, east: -3.5, west: -4 }, region: REGION,
            wholeWidthMm: 1000, wholeDepthMm: 722, mPerMm: 2.8,
        });
        expect(text).toMatch(/ km · prints 500 × 361 mm at 1 mm = 2\.8 m$/);
        expect(cutScaleNote({ wholeWidthMm: 1000, wholeDepthMm: 722, mPerMm: 2.8 }))
            .toBe('1 mm = 2.8 m · same scale as the full 1000 × 722 mm print');
    });
});

describe('names and recipe', () => {
    it('file name follows the server rule', () => {
        expect(cutFilename('Granada', null)).toBe('Granada');
        expect(cutFilename('Granada', { name: 'Albaicín & Sacromonte!' })).toBe('Granada_Albaic_n_Sacromonte');
        expect(cutFilename('Granada', { name: '!!!' })).toBe('Granada');
    });
    it('sidecar replaces the extension', () => {
        expect(sidecarName('Granada_Alhambra.3mf')).toBe('Granada_Alhambra.json');
        expect(sidecarName('terrain')).toBe('terrain.json');
    });
    it('decodes the X-Recipe base64url header (UTF-8)', () => {
        const recipe = { schema: 1, region: { name: 'Málaga', bbox: REGION }, cut: null };
        const b64 = Buffer.from(JSON.stringify(recipe), 'utf8').toString('base64')
            .replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
        expect(decodeRecipeHeader(b64)).toEqual(recipe);
        expect(decodeRecipeHeader('%%%')).toBeNull();
        expect(decodeRecipeHeader(null)).toBeNull();
    });
    it('merges the recipe cut into the settings cuts and activates it', () => {
        const cut = item('x', 'Alhambra');
        const merged = mergeRecipeCuts({ active: null, items: [item('a', 'Other')] }, cut);
        expect(merged.active).toBe('x');
        expect(merged.items.map((i) => i.id)).toEqual(['a', 'x']);
        expect(mergeRecipeCuts({ active: 'a', items: [item('a', 'Other')] }, null).active).toBeNull();
    });
    it('bbox equality uses 1e-6', () => {
        expect(bboxEqual(REGION, { ...REGION, north: 38 + 5e-7 })).toBe(true);
        expect(bboxEqual(REGION, { ...REGION, north: 38.001 })).toBe(false);
    });
});

describe('request fields and state', () => {
    it('withCut adds cut, region_name and optionally region_settings', () => {
        window.appState = { selectedRegion: { name: 'Granada, ES', ...REGION }, cuts: { active: 'a', items: [item('a', 'Alhambra')] } };
        registerCutHooks({ collectSettings: () => ({ cuts: cutsForSave(), dem: { dim: 600 } }) });
        const plain = withCut({ name: 'Granada_ES' });
        expect(plain.cut.name).toBe('Alhambra');
        expect(plain.cut.shape.type).toBe('rect');
        expect(plain.region_name).toBe('Granada, ES');
        expect(plain.region_settings).toBeUndefined();
        expect(withCut({}, { settings: true }).region_settings.dem.dim).toBe(600);
    });
    it('no active cut sends null', () => {
        window.appState = { selectedRegion: { name: 'G' }, cuts: { active: null, items: [item('a', 'A')] } };
        expect(withCut({}).cut).toBeNull();
    });
    it('setCuts stores, autosaves and re-runs preview and final height', () => {
        const calls = [];
        registerCutHooks({ scheduleSave: () => calls.push('save'), rebuild: () => calls.push('rebuild') });
        h.height = () => calls.push('height');
        setCuts({ active: 'a', items: [item('a', 'A')] });
        expect(window.appState.cuts.active).toBe('a');
        expect(calls).toEqual(['save', 'rebuild', 'height']);
    });
});

describe('recipe import plan', () => {
    const recipe = { region: { name: 'Granada', bbox: REGION }, cut: item('x', 'Alhambra'), export: { size_mm: [321, 161, 22], mm_per_m: 0.357 }, settings: {} };
    it('selects an existing region with the same box', () => {
        expect(planImport(recipe, [{ name: 'Granada', ...REGION }])).toMatchObject({ kind: 'exists', target: 'Granada' });
    });
    it('creates a missing region', () => {
        expect(planImport(recipe, [{ name: 'Other', north: 1, south: 0, east: 1, west: 0 }])).toMatchObject({ kind: 'missing', createName: 'Granada' });
    });
    it('offers "(2)" when the name holds a different box', () => {
        const plan = planImport(recipe, [{ name: 'Granada', north: 1, south: 0, east: 1, west: 0 }]);
        expect(plan).toMatchObject({ kind: 'conflict', createName: 'Granada (2)' });
        expect(uniqueName('Granada', ['Granada', 'Granada (2)'])).toBe('Granada (3)');
    });
    it('summarises region, cut, size', () => {
        const rows = Object.fromEntries(summaryRows(recipe, { kind: 'exists', name: 'Granada' }));
        expect(rows.Region).toMatch(/^Granada · /);
        expect(rows.Cut).toMatch(/^Alhambra · /);
        expect(rows['Printed size']).toMatch(/^321 × 161 mm · 1 mm = /);
        expect(rows['Max size']).toBe('321 mm');
    });
});

describe('collectAllSettings writes cuts', () => {
    const src = readFileSync(join(__dirname, '..', '..', 'app', 'client', 'static', 'js', 'modules', 'ui', 'presets.js'), 'utf8');
    it('always includes the group and applies it on a full snapshot', () => {
        expect(src).toMatch(/return \{\s*\/\/[^\n]*\n\s*cuts: cutsForSave\(\),/);
        expect(src).toMatch(/if \(s\.cuts && typeof s\.cuts === 'object'\) window\.appState\.cuts = normalizeCuts\(s\.cuts\)/);
    });
    it('every export builder sends the cut', () => {
        const eh = readFileSync(join(__dirname, '..', '..', 'app', 'client', 'static', 'js', 'modules', 'export', 'export-handlers.js'), 'utf8');
        expect(eh).toMatch(/return withCut\(params\)/);
        expect(eh).toMatch(/withCut\(body, \{ settings: true \}\)/);
        expect(eh).toMatch(/preflight\(withCut\(/);
        const mv = readFileSync(join(__dirname, '..', '..', 'app', 'client', 'static', 'js', 'modules', 'export', 'viewer', 'preview.js'), 'utf8');
        expect(mv).toMatch(/const body = withCut\(\{/);
    });
});

describe('cropDemToCut / featuresInBox', () => {
    // 10 x 10 grid over REGION, value = row * 10 + col.
    const dem = { values: Float32Array.from({ length: 100 }, (_, i) => i), width: 10, height: 10, vmin: 0 };
    it('crops rows and columns by the linear fraction rule', () => {
        // lon -3.9..-3.4 -> cols 1..6 ; lat 37.2..37.6 -> rows (38-37.6)*10=4 .. 8
        const c = cropDemToCut(dem, REGION, { north: 37.6, south: 37.2, east: -3.4, west: -3.9 });
        expect([c.width, c.height]).toEqual([5, 4]);
        expect(Array.from(c.values).slice(0, 6)).toEqual([41, 42, 43, 44, 45, 51]);
        expect(c.bbox.west).toBeCloseTo(-3.9); expect(c.bbox.north).toBeCloseTo(37.6);
        expect(c.vmin).toBe(0);
    });
    it('leaves the grid alone under MIN_CELLS cells on a side (the export refuses it)', () => {
        const c = cropDemToCut(dem, REGION, { north: 37.6, south: 37.4, east: -3.4, west: -3.7 });
        expect(c).toBe(dem);
    });
    it('mirrors cut.py::_projected_range for a projected DEM', () => {
        // Expected [r0, r1, c0, c1] computed with cut._projected_range (Python) for this region
        // and cut on a 60-longest-side grid (see the shapes: projectedShape == projected_shape).
        const region = { north: 48, south: 42, east: 10, west: 2 };
        const cut = { north: 46.5, south: 43.7, east: 8.6, west: 3.9 };
        const cases = [
            ['cosine', false, 57, 60, [15, 43, 14, 47]],
            ['mercator', false, 56, 60, [16, 43, 14, 46]],
            ['sinusoidal', false, 59, 60, [15, 43, 15, 48]],
            ['lcc', false, 59, 60, [15, 43, 15, 48]],
            ['laea', false, 59, 60, [15, 43, 15, 48]],
        ];
        for (const [projection, maintainDimensions, width, height, [r0, r1, c0, c1]] of cases) {
            const d = { values: new Float32Array(width * height), width, height };
            const c = cropDemToCut(d, region, cut, { projection, maintainDimensions });
            expect([projection, maintainDimensions, c.width, c.height]).toEqual([projection, maintainDimensions, c1 - c0, r1 - r0]);
            expect(c.bbox.north).toBeCloseTo(48 - r0 * 6 / height, 9);
            expect(c.bbox.west).toBeCloseTo(2 + c0 * 8 / width, 9);
        }
    });
    it('stays within a cell of the server for the fixed-canvas cosine and gall', () => {
        const region = { north: 48, south: 42, east: 10, west: 2 };
        const cut = { north: 46.5, south: 43.7, east: 8.6, west: 3.9 };
        // cut._projected_range: cosine + maintain_dimensions 60 x 45 -> 35 x 21 cells; gall 57 x 60 -> 33 x 28
        for (const [projection, md, w, h, cw, ch] of [['cosine', true, 60, 45, 35, 21], ['gall', false, 57, 60, 33, 28]]) {
            const d = { values: new Float32Array(w * h), width: w, height: h };
            const c = cropDemToCut(d, region, cut, { projection, maintainDimensions: md });
            expect(Math.abs(c.height - ch)).toBeLessThanOrEqual(1);
            expect(Math.abs(c.width - cw)).toBeLessThanOrEqual(1);
        }
    });
    it('whole region or no cut leaves the grid unchanged', () => {
        expect(cropDemToCut(dem, REGION, null)).toBe(dem);
        const w = cropDemToCut(dem, REGION, REGION);
        expect([w.width, w.height]).toEqual([10, 10]);
        expect(Array.from(w.values)).toEqual(Array.from(dem.values));
    });
    it('keeps only buildings inside the box', () => {
        const sq = (lon, lat) => ({ geometry: { type: 'Polygon', coordinates: [[[lon, lat], [lon + 0.01, lat], [lon + 0.01, lat + 0.01], [lon, lat]]] } });
        const box = { north: 37.6, south: 37.4, east: -3.4, west: -3.7 };
        const out = featuresInBox([sq(-3.5, 37.5), sq(-3.9, 37.9)], box);
        expect(out).toHaveLength(1);
        expect(featuresInBox([sq(-3.9, 37.9)], null)).toHaveLength(1);
    });
});
