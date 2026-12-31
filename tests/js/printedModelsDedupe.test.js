import { describe, it, expect, vi, beforeEach } from 'vitest';
import { setActivePinia, createPinia } from 'pinia';
import { useRegionsStore } from '../../app/client/static/js/vue/stores/regions.ts';
import { useAppStore } from '../../app/client/static/js/vue/stores/app.ts';

// The store imports the selection composable, which pulls in the whole legacy graph.
vi.mock('../../app/client/static/js/vue/composables/useRegionSelection.ts',
    () => ({ selectCoordinate: vi.fn(), goToEdit: vi.fn() }));
vi.mock('../../app/client/static/js/modules/core/ui-helpers.js', () => ({ showToast: vi.fn() }));

describe('printed-models request sharing', () => {
    let s;
    beforeEach(() => {
        setActivePinia(createPinia());
        s = useRegionsStore();
        s.invalidatePrinted();   // the request state is module-level, shared by every store instance
        globalThis.fetch = vi.fn(async () => ({ ok: true, json: async () => ({ status: 'ready', regions: {} }) }));
    });

    it('fetches once however many callers load it', async () => {
        await Promise.all([s.loadPrinted(), s.loadPrinted(), s.loadPrinted()]);
        expect(fetch).toHaveBeenCalledTimes(1);
        expect(useAppStore().printedModels.status).toBe('ready');
    });

    it('refetches after invalidate or force', async () => {
        await s.loadPrinted();
        s.invalidatePrinted();
        await s.loadPrinted();
        await s.loadPrinted({ force: true });
        expect(fetch).toHaveBeenCalledTimes(3);
    });

    it('lets a failed request be retried', async () => {
        fetch.mockRejectedValueOnce(new Error('offline'));
        await s.loadPrinted();
        await s.loadPrinted();
        expect(fetch).toHaveBeenCalledTimes(2);
    });
});
