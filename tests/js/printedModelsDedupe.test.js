import { describe, it, expect, vi, beforeEach } from 'vitest';

describe('printed-models request sharing', () => {
    beforeEach(() => {
        vi.resetModules();
        globalThis.window = globalThis;
        globalThis.appState = {};
        globalThis.fetch = vi.fn(async () => ({ ok: true, json: async () => ({ status: 'ready', regions: {} }) }));
    });

    it('fetches once however many callers load it', async () => {
        const a = await import('../../app/client/static/js/modules/regions/printed-models.js');
        await Promise.all([a.loadPrintedModels(), a.loadPrintedModels(), a.loadPrintedModels()]);
        expect(fetch).toHaveBeenCalledTimes(1);
        expect(window.appState.printedModels.status).toBe('ready');
    });

    it('refetches after invalidate or force', async () => {
        const m = await import('../../app/client/static/js/modules/regions/printed-models.js');
        await m.loadPrintedModels();
        m.invalidatePrintedModels();
        await m.loadPrintedModels();
        await m.loadPrintedModels({ force: true });
        expect(fetch).toHaveBeenCalledTimes(3);
    });

    it('lets a failed request be retried', async () => {
        fetch.mockRejectedValueOnce(new Error('offline'));
        const m = await import('../../app/client/static/js/modules/regions/printed-models.js');
        await m.loadPrintedModels();
        await m.loadPrintedModels();
        expect(fetch).toHaveBeenCalledTimes(2);
    });
});
