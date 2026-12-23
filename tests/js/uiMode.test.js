import { describe, it, expect, beforeEach } from 'vitest';
import { setActivePinia, createPinia } from 'pinia';
import { parseStored, UI_TOOLS, useUiModeStore } from '../../app/client/static/js/vue/stores/uiMode.ts';

describe('uiMode (tool switches)', () => {
    it('starts with every tool off when nothing (or garbage) is stored', () => {
        expect(parseStored(null)).toEqual({ tools: {} });
        expect(parseStored('{bad json')).toEqual({ tools: {} });
    });

    it('keeps the tools of a store written while the mode existed', () => {
        expect(parseStored('{"mode":"custom","tools":{"viewer":true}}')).toEqual({ tools: { viewer: true } });
    });

    it('turns every tool on for an old "everything" store', () => {
        const { tools } = parseStored('{"mode":"everything","tools":{}}');
        expect(UI_TOOLS.every(t => tools[t.id])).toBe(true);
    });

    it('has unique tool ids, each on a page with a one-line hint', () => {
        const ids = UI_TOOLS.map(t => t.id);
        expect(new Set(ids).size).toBe(ids.length);
        for (const t of UI_TOOLS) {
            expect(t.hint.length).toBeGreaterThan(0);
            expect(['edit', 'extrude']).toContain(t.page);
        }
    });

    describe('openOnly', () => {
        beforeEach(() => setActivePinia(createPinia()));

        it('opens one tool and closes the others of that page', () => {
            const ui = useUiModeStore();
            ui.setAll(true, 'extrude');
            ui.openOnly('viewer', 'extrude');
            expect(ui.shows('viewer')).toBe(true);
            expect(UI_TOOLS.filter(t => t.id !== 'viewer').some(t => ui.shows(t.id))).toBe(false);
            ui.openOnly('crossSection', 'extrude');
            expect(ui.shows('crossSection')).toBe(true);
            expect(ui.shows('viewer')).toBe(false);
        });

        it('closes the tool when called with the one already open', () => {
            const ui = useUiModeStore();
            ui.openOnly('viewer', 'extrude');
            ui.openOnly('viewer', 'extrude');
            expect(ui.shows('viewer')).toBe(false);
        });
    });
});
