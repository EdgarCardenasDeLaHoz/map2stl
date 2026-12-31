import { describe, it, expect, beforeAll, beforeEach, vi } from 'vitest';

// renderDEMCanvas used to re-announce the DEM (DEM_LOADED, model rebuild, a fresh
// lastDemData without bbox/sourceDimensions) on every recolour and resize frame
// (audit 2026-10-05). Only a new DEM - values, size or display range - is announced now.

let announced;
const h = vi.hoisted(() => ({ emit: null }));
vi.mock('../../app/client/static/js/modules/core/events.js', () => ({
    EV: { DEM_LOADED: 'dem:loaded' },
    events: { emit: (...a) => h.emit(...a), on() {} },
}));
vi.mock('../../app/client/static/js/modules/core/ui-helpers.js', async (orig) => ({
    ...(await orig()),
    buildColorLUT: () => new Uint8Array(1024 * 3),
    setLayerStatus() {},
}));
// The empty-state toggle switches the DEM sub-tab; this test is not about the tab strip.
vi.mock('../../app/client/static/js/modules/ui/view-management.js', () => ({ switchDemSubtab() {}, switchView() {}, setupDemSubtabs() {} }));
let renderDEMCanvas;

beforeAll(async () => {
    h.emit = (ev) => { if (ev === 'dem:loaded') announced++; };
    const ctx = { putImageData() {} };
    globalThis.document = {
        createElement: () => ({ getContext: () => ctx, classList: { add() {} }, style: {} }),
        getElementById: () => null,
        querySelector: () => null,
        addEventListener() {},
    };
    globalThis.ImageData = class { constructor(w, h) { this.data = new Uint8ClampedArray(w * h * 4); } };
    globalThis.window = globalThis.window || {};
    Object.assign(globalThis.window, {
        appState: { layerBboxes: {} },
        addEventListener() {},
    });
    ({ renderDEMCanvas } = await import('../../app/client/static/js/modules/dem/dem-main.js'));
});

beforeEach(() => { announced = 0; });

describe('renderDEMCanvas', () => {
    it('announces a new DEM once, not again for a recolour or a resize frame', () => {
        const values = new Float32Array([1, 2, 3, 4]);
        renderDEMCanvas(values, 2, 2, 'terrain', 1, 4);
        window.appState.lastDemData.bbox = { north: 1, south: 0, east: 1, west: 0 };
        window.appState.lastDemData.sourceDimensions = [2, 2];
        expect(announced).toBe(1);

        renderDEMCanvas(values, 2, 2, 'viridis', 1, 4);   // recolour
        renderDEMCanvas(values, 2, 2, 'viridis', 1, 4);   // resize frame
        expect(announced).toBe(1);
        expect(window.appState.lastDemData.colormap).toBe('viridis');
        expect(window.appState.lastDemData.bbox).toEqual({ north: 1, south: 0, east: 1, west: 0 });
    });

    it('announces a changed display range (curve editor re-normalises)', () => {
        const values = new Float32Array([1, 2, 3, 4]);
        renderDEMCanvas(values, 2, 2, 'terrain', 1, 4);
        announced = 0;
        renderDEMCanvas(values, 2, 2, 'terrain', 0, 10);
        expect(announced).toBe(1);
    });

    it('announces new values on the same grid and keeps bbox and source size', () => {
        const values = new Float32Array([1, 2, 3, 4]);
        renderDEMCanvas(values, 2, 2, 'terrain', 1, 4);
        window.appState.lastDemData.bbox = { north: 5, south: 4, east: 5, west: 4 };
        window.appState.lastDemData.sourceDimensions = [3, 3];
        announced = 0;
        const curved = new Float32Array([2, 3, 4, 5]);                // a curve apply
        renderDEMCanvas(curved, 2, 2, 'terrain', 1, 4);
        expect(announced).toBe(1);
        expect(window.appState.lastDemData.values).toBe(curved);
        expect(window.appState.lastDemData.bbox).toEqual({ north: 5, south: 4, east: 5, west: 4 });
        expect(window.appState.lastDemData.sourceDimensions).toEqual([3, 3]);
    });

    it('drops bbox and source size when the grid size changes (a new region)', () => {
        renderDEMCanvas(new Float32Array(4), 2, 2, 'terrain', 0, 1);
        window.appState.lastDemData.bbox = { north: 1, south: 0, east: 1, west: 0 };
        renderDEMCanvas(new Float32Array(9), 3, 3, 'terrain', 0, 1);
        expect(window.appState.lastDemData.bbox).toBeUndefined();
    });

    it('skipStateUpdate renders without touching state', () => {
        const before = window.appState.lastDemData;
        renderDEMCanvas(new Float32Array(4), 2, 2, 'terrain', 0, 1, { skipStateUpdate: true });
        expect(window.appState.lastDemData).toBe(before);
        expect(announced).toBe(0);
    });
});
