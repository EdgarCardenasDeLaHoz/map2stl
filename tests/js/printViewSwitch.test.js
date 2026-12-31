import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { BED_PRESETS, PRINT_BED, bedLabel } from '../../app/client/static/js/modules/export/print-scale.js';

const views = 'app/client/static/js/vue/components/views/';
const container = readFileSync(`${views}ModelContainer.vue`, 'utf8');
// F-SPLITFILES: the cards and composables live in views/model/.
const model = (f) => readFileSync(`${views}model/${f}`, 'utf8');
const heights = readFileSync(`${views}ViewerHeights.vue`, 'utf8');

describe('shared printer label', () => {
    it('Print view and Size card take the name from the preset list', () => {
        expect(bedLabel(PRINT_BED)).toBe('Ender 220\u00d7220');
        expect(bedLabel('nope')).toBe('Custom\u2026');
        expect(model('useSlice.ts')).toContain('const PRINTER_NAME = bedLabel(PRINT_BED)');
        expect(model('SizeCard.vue')).toContain('v-for="b in BED_PRESETS"');
        expect(container + model('SizeCard.vue') + model('useSlice.ts')).not.toContain('Ender-3 V3 SE');
        expect(BED_PRESETS.map(p => p.value)).toContain(PRINT_BED);
    });
});

describe('Print view does not start the split job by itself', () => {
    it('the view-mode watcher only refreshes; splitNow is behind a button', () => {
        const watcher = model('usePieces.ts').match(/watch\(\[viewMode, hasMesh\][\s\S]*?\);\r?\n/)[0];
        expect(watcher).not.toContain('splitNow');
        expect(model('PrintCards.vue')).toMatch(/@click="splitNow">Prepare print pieces</);
        expect(model('PrintCards.vue')).toMatch(/@click="cancelSplit">Cancel</);
    });
    it('splitNow is the only caller of the split job', () => {
        expect(model('usePieces.ts').match(/^\s+runSplitForView\(/gm)).toHaveLength(1);
    });
});

describe('view switch ghost text', () => {
    it('the viewer quick buttons sit left of the switch, not under it', () => {
        expect(heights).toMatch(/\.vh-quick \{[^}]*right: (\d+)px/);
        const right = +heights.match(/\.vh-quick \{[^}]*right: (\d+)px/)[1];
        expect(right).toBeGreaterThanOrEqual(3 * 64 + 10 + 10);
    });
    it('segments are equal width', () => {
        expect(container).toMatch(/\.vm-switch button \{ flex: 1 1 0;/);
    });
    it('Print chips are only rendered in the Print view', () => {
        expect(model('PrintOverlay.vue')).toContain(`v-if="viewMode === 'print' && showSlice"`);
    });
});
