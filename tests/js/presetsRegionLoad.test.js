/**
 * presetsRegionLoad.test.js — region settings load/autosave guards in ui/presets.js:
 * stale GET dropped (F1), GET failure blocks autosave but "none saved" does not (F2),
 * satellite.dim restored (F5), rescale range cleared when absent (F7), flush on switch (F12).
 * presets.js is a side-effecting browser module, so it is imported against a tiny fake DOM.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

const h = vi.hoisted(() => ({ api: null, toasts: null }));
vi.mock('../../app/client/static/js/modules/core/api.js', () => ({
    api: new Proxy({}, { get: (_t, k) => h.api[k] }),
}));
vi.mock('../../app/client/static/js/modules/core/ui-helpers.js', async (orig) => ({
    ...(await orig()),
    showToast: (m, t) => h.toasts.push([m, t]),
}));

vi.mock('../../app/client/static/js/modules/layers/stacked-layers.js', () => ({
    applyLayerStackState() {}, getLayerStackState: () => null,
}));

let els, win, api, toasts, mod;

function el(value = '') {
    return { value, checked: false, dataset: {}, style: {}, dispatchEvent() { return true; }, addEventListener() {}, classList: { add() {}, remove() {}, toggle() {} } };
}

async function load() {
    vi.resetModules();
    els = { saveSettingsStatus: el(), satImgResolution: el('600'), rescaleMin: el('5'), rescaleMax: el('9'), paramDim: el('600') };
    toasts = [];
    api = {
        settings: { default: vi.fn(async () => ({ data: { settings: {} }, error: null })) },
        regions: { getSettings: vi.fn(), saveSettings: vi.fn(async () => ({ data: {}, error: null })) },
    };
    h.api = api; h.toasts = toasts;
    win = {
        appState: { selectedRegion: { name: 'A' }, demParams: {} },
        addEventListener() {},
    };
    globalThis.window = win;
    globalThis.document = { getElementById: id => els[id] ?? null, querySelectorAll: () => [], addEventListener() {}, querySelector: () => null };
    globalThis.Event = class { constructor(t) { this.type = t; } };
    globalThis.CSS = { escape: s => s };
    mod = await import('../../app/client/static/js/modules/ui/presets.js');
}

beforeEach(async () => { vi.useFakeTimers(); await load(); });
afterEach(() => { vi.useRealTimers(); delete globalThis.window; delete globalThis.document; });

const deferred = () => { let resolve; const promise = new Promise(r => { resolve = r; }); return { promise, resolve }; };

describe('F1 stale response', () => {
    it('drops a GET that returns after another region was selected', async () => {
        const d = deferred();
        api.regions.getSettings.mockReturnValueOnce(d.promise);
        const p = mod.loadAndApplyRegionSettings('A');
        win.appState.selectedRegion = { name: 'B' };
        d.resolve({ data: { settings: { satellite: { dim: 123 } } }, error: null });
        expect(await p).toBeNull();
        expect(els.satImgResolution.value).toBe('600');
    });

    it('a newer call for the same region supersedes the older one', async () => {
        const d1 = deferred(), d2 = deferred();
        api.regions.getSettings.mockReturnValueOnce(d1.promise).mockReturnValueOnce(d2.promise);
        const p1 = mod.loadAndApplyRegionSettings('A');
        const p2 = mod.loadAndApplyRegionSettings('A');
        d2.resolve({ data: { settings: { satellite: { dim: 300 } } }, error: null });
        d1.resolve({ data: { settings: { satellite: { dim: 100 } } }, error: null });
        expect(await p1).toBeNull();
        expect(await p2).toBe(true);
        expect(els.satImgResolution.value).toBe(300);
    });
});

describe('F2 failure blocks autosave', () => {
    async function edit() {
        mod.scheduleSettingsAutoSave();
        await vi.advanceTimersByTimeAsync(2000);
    }

    it('a 500 on the settings GET stops autosave and toasts', async () => {
        api.regions.getSettings.mockResolvedValue({ data: null, error: 'HTTP 500 Internal Server Error' });
        expect(await mod.loadAndApplyRegionSettings('A')).toBe(false);
        await vi.advanceTimersByTimeAsync(10);
        expect(toasts.some(t => t[1] === 'error')).toBe(true);
        await edit();
        expect(api.regions.saveSettings).not.toHaveBeenCalled();
    });

    it('a thrown network error blocks too', async () => {
        api.regions.getSettings.mockRejectedValue(new Error('offline'));
        await mod.loadAndApplyRegionSettings('A');
        await edit();
        expect(api.regions.saveSettings).not.toHaveBeenCalled();
    });

    it('404 / empty settings still allow autosave', async () => {
        api.regions.getSettings.mockResolvedValue({ data: null, error: 'HTTP 404 Not Found' });
        await mod.loadAndApplyRegionSettings('A');
        await vi.advanceTimersByTimeAsync(10);
        await edit();
        expect(api.regions.saveSettings).toHaveBeenCalledTimes(1);
    });

    it('a later successful load unblocks the region', async () => {
        api.regions.getSettings.mockResolvedValueOnce({ data: null, error: 'HTTP 500' });
        await mod.loadAndApplyRegionSettings('A');
        api.regions.getSettings.mockResolvedValueOnce({ data: { settings: {} }, error: null });
        await mod.loadAndApplyRegionSettings('A');
        await vi.advanceTimersByTimeAsync(10);
        await edit();
        expect(api.regions.saveSettings).toHaveBeenCalledTimes(1);
    });
});

describe('F5 / F7 restore', () => {
    it('restores satellite.dim', () => {
        mod.applyAllSettings({ satellite: { dim: 450 } });
        expect(els.satImgResolution.value).toBe(450);
    });

    it('clears the rescale range when the saved value is null or absent', () => {
        mod.applyAllSettings({ view: { rescale_min: null } });
        expect(els.rescaleMin.value).toBe('');
        expect(els.rescaleMax.value).toBe('');
        mod.applyAllSettings({ view: { rescale_min: 10, rescale_max: 20 } });
        expect(els.rescaleMin.value).toBe(10);
        expect(els.rescaleMax.value).toBe(20);
    });
});

describe('F12 flush on region switch', () => {
    it('saves the pending edit under the old region name', async () => {
        mod.scheduleSettingsAutoSave();
        mod.flushPendingAutoSave();
        await Promise.resolve();
        expect(api.regions.saveSettings).toHaveBeenCalledTimes(1);
        expect(api.regions.saveSettings.mock.calls[0][0]).toBe('A');
        await vi.advanceTimersByTimeAsync(2000);
        expect(api.regions.saveSettings).toHaveBeenCalledTimes(1);
    });

    it('sends PUTs in order', async () => {
        const order = [];
        const d = deferred();
        api.regions.saveSettings
            .mockImplementationOnce(async () => { await d.promise; order.push(1); return { error: null }; })
            .mockImplementationOnce(async () => { order.push(2); return { error: null }; });
        const p1 = mod.saveRegionSettings('A');
        const p2 = mod.saveRegionSettings('A');
        await Promise.resolve();
        d.resolve();
        await Promise.all([p1, p2]);
        expect(order).toEqual([1, 2]);
    });
});

describe('best DEM source per region', () => {
    it('asks for the defaults with the selected region box', async () => {
        win.appState.selectedRegion = { name: 'A', north: 37.19, south: 37.17, east: -3.58, west: -3.61 };
        api.regions.getSettings.mockResolvedValueOnce({ data: { settings: {} }, error: null });
        await mod.loadAndApplyRegionSettings('A');
        expect(api.settings.default).toHaveBeenCalledWith(win.appState.selectedRegion);
    });
});

describe('server-owned defaults', () => {
    it('collectAllSettings with defaults loaded and no inputs has no undefined server-owned values', async () => {
        const defaults = {
            dem: { dim: 600, depth_scale: 0.5, water_scale: 0.05, subtract_water: true },
            projection: { projection: 'cosine', clip_valid_region: true },
            view: { colormap: 'terrain', gridlines_show: true, gridlines_count: 10, pixel_grid_show: true, real_grid_show: true },
            water: { dim: 600, dataset: 'esa' }, esa: { dim: 600, refine: true }, satellite: { dim: 600 },
            export: { model_height: 30, mm_per_pixel: 1, base_height: 10, exaggeration: 1, sea_level_cap: false, floor_val: 0, engrave_label: false, label_text: '', contours: false, contour_interval: 100, contour_style: 'engraved' },
            split: { split_rows: 4, split_cols: 4, knob_width_mm: 20, knob_depth_mm: 8, clearance_mm: 0.45, corner_radius_mm: 0.5, knob_shape: 'notched', chamfer_mm: 0.4 },
            city: { simplify_tolerance: 0.5, min_area: 5, building_scale: 1, road_depression_m: 0, water_depression_m: -2, roof_shapes: 'auto', reference_landmarks: false },
            hydrology: { source: 'hydrorivers', min_order: 3, width_scale: 1 },
        };
        win.appState.defaults = defaults;
        els = {};
        const out = mod.collectAllSettings();
        for (const [sec, keys] of Object.entries(defaults)) {
            for (const k of Object.keys(keys)) expect(out[sec][k], `${sec}.${k}`).toBeDefined();
        }
    });
});
