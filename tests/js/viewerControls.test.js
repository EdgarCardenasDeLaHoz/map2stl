/**
 * viewerControls.test.js — UI audit issues 7 and 8 (2026-12-23): controls that cannot apply to a
 * region, the region's saved view angle, and the 3D viewer's overlay positions.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { storedRotation } from '../../app/client/static/js/modules/layers/view-rotation.js';
import {
    areaTooLarge, notApplicableReason, switchShownOn, isAreaLimited,
} from '../../app/client/static/js/vue/components/dem/layerApplicability.ts';

const read = (p) => readFileSync(new URL(`../../app/client/static/${p}`, import.meta.url), 'utf8');
// Colombia (~3,000 km across) and a ~3 km town box.
const COLOMBIA = { north: 13, south: -7, east: -65, west: -85 };
const TOWN = { north: 37.19, south: 37.17, east: -3.58, west: -3.60 };

describe('7a/7b: layers that cannot apply', () => {
    it('only city and trails are area-limited', () => {
        expect(isAreaLimited('city')).toBe(true);
        expect(isAreaLimited('trails')).toBe(true);
        expect(isAreaLimited('water')).toBe(false);
    });
    it('a huge region is too large, a town is not, no region is not', () => {
        expect(areaTooLarge(COLOMBIA, 25)).toBe(true);
        expect(areaTooLarge(TOWN, 25)).toBe(false);
        expect(areaTooLarge(null, 25)).toBe(false);
    });
    it('falls back to 25 km when the limit is not set', () => {
        expect(areaTooLarge(COLOMBIA, undefined)).toBe(true);
    });
    it('names the layer and the limit', () => {
        expect(notApplicableReason('city', COLOMBIA, 25)).toBe('Area too large for city detail — limit 25 km');
        expect(notApplicableReason('trails', COLOMBIA, 25)).toContain('trail data');
        expect(notApplicableReason('city', TOWN, 25)).toBe('');
        expect(notApplicableReason('water', COLOMBIA, 25)).toBe('');
    });
    it('shows a stored "on" as off without changing it', () => {
        const reason = notApplicableReason('city', COLOMBIA, 25);
        expect(switchShownOn(true, reason)).toBe(false);
        expect(switchShownOn(true, '')).toBe(true);
        expect(switchShownOn(false, '')).toBe(false);
    });
    it('the panels use the helper and leave the stored setting alone', () => {
        const rail = read('js/vue/components/dem/EditLayersPanel.vue');
        expect(rail).toContain('switchShownOn(l.inModel(), reason(l))');
        const settings = read('js/vue/components/dem/LayerSettings.vue');
        expect(settings).toContain('notApplicableReason');
        expect(settings).toMatch(/:inert="notApplicable/);
    });
});

describe('7c: a region\'s saved view angle', () => {
    it('reads view.rotation, else a top-level rotation', () => {
        expect(storedRotation({ view: { rotation: 35 } })).toBe(35);
        expect(storedRotation({ rotation: 35.0 })).toBe(35);
        expect(storedRotation({ view: { rotation: 10 }, rotation: 35 })).toBe(10);
    });
    it('folds the angle and ignores junk or nothing', () => {
        expect(storedRotation({ rotation: 215 })).toBe(-145);
        expect(storedRotation({ rotation: 'x' })).toBeNull();
        expect(storedRotation({ rotation: null })).toBeNull();
        expect(storedRotation({ view: {} })).toBeNull();
        expect(storedRotation(null)).toBeNull();
    });
    it('keeps 0 as a real saved angle', () => {
        expect(storedRotation({ view: { rotation: 0 } })).toBe(0);
    });
    it('presets.js saves and applies it', () => {
        const src = read('js/modules/ui/presets.js');
        expect(src).toContain('rotation: Number(window.appState.viewRotation) || 0');
        expect(src).toContain('window.setViewRotation?.(savedRotation)');
    });
});

describe('8: viewer overlays', () => {
    const px = (css, sel, prop) => {
        const m = css.match(new RegExp(`${sel.replace('.', '\\.')}\\s*\\{[^}]*?${prop}:\\s*(\\d+)px`));
        return m ? Number(m[1]) : null;
    };
    it('the height legend sits above the Ramp chip', () => {
        const heights = read('js/vue/components/views/ViewerHeights.vue');
        const model = read('js/vue/components/views/ModelContainer.vue');
        const legendBottom = px(heights, '.vh-legend', 'bottom');
        const rampBottom = px(model, '.vm-info', 'bottom');
        expect(legendBottom).toBeGreaterThanOrEqual(rampBottom + 36);
    });
    it('keeps the quick buttons clear of the Model / Pieces / Print switch', () => {
        expect(px(read('js/vue/components/views/ViewerHeights.vue'), '.vh-quick', 'right')).toBe(222);
    });
    it('the cut chip is inside the caption, not floating over it', () => {
        const model = read('js/vue/components/views/ModelContainer.vue');
        const overlay = model.slice(model.indexOf('class="model-overlay"'));
        expect(overlay.indexOf('id="cutChip"')).toBeGreaterThan(-1);
        expect(overlay.indexOf('id="cutChip"')).toBeLessThan(overlay.indexOf('id="modelStatus"'));
        expect(model).not.toMatch(/\.cut-chip \{[^}]*position: absolute/);
    });
    it('toasts stay above the bottom-left chips and the Explore buttons', () => {
        const bottom = px(read('css/app.css'), '.toast-container', 'bottom');
        expect(bottom).toBeGreaterThanOrEqual(60);
    });
});
