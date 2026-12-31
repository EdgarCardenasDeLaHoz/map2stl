// Layers rail: the eye (map visibility) and the switch (the model) are separate controls.
import { describe, it, expect, vi, beforeAll } from 'vitest';

// The store reads window at import time.
const h = vi.hoisted(() => {
    globalThis.window ??= { addEventListener() {} };
    return { setLayerVisible: null };
});
vi.mock('../../app/client/static/js/modules/layers/stacked-layers.js', () => ({
    getActiveLayers: () => new Set(),
    setStackMode() {},
    setLayerVisible: (...a) => h.setLayerVisible(...a),
}));

let EDIT_LAYERS, setPreviewVisible;
beforeAll(async () => {
    globalThis.window = globalThis;
    ({ EDIT_LAYERS, setPreviewVisible } = await import('../../app/client/static/js/vue/stores/editLayers.ts'));
});

describe('EDIT_LAYERS model side', () => {
    it('only view-only rows lack a model switch', () => {
        const viewOnly = EDIT_LAYERS.filter((l) => l.viewOnly).map((l) => l.id).sort();
        expect(viewOnly).toEqual(['borders', 'finalHeight', 'landcover', 'mesh', 'terrain']);
        const switchable = EDIT_LAYERS.filter((l) => l.stack && !l.viewOnly).map((l) => l.id).sort();
        expect(switchable).toEqual(['city', 'satellite', 'trails', 'water']);
    });
    it('view-only rows have a no-op setInModel', () => {
        for (const l of EDIT_LAYERS.filter((x) => x.viewOnly)) expect(() => l.setInModel(true)).not.toThrow();
    });
});

describe('setPreviewVisible', () => {
    it('passes the user flag only for the rail eye', () => {
        const fn = vi.fn();
        h.setLayerVisible = fn;
        setPreviewVisible('Trails', false, true);
        setPreviewVisible('Trails', true);
        expect(fn).toHaveBeenNthCalledWith(1, 'Trails', false, { user: true });
        expect(fn).toHaveBeenNthCalledWith(2, 'Trails', true, {});
    });
});
