/**
 * vue/composables/useCompareView.ts - the Edit view's inline layer compare (CompareView.vue owns
 * the selects and both canvases).
 *
 * useCompareView(selects, canvases) → { render(side), register, unregister }
 *   render(side) copies the chosen layer's canvas into that side's panel.
 * updateCompareCanvases() - for legacy code (view-management.js): render both sides of the
 *   mounted CompareView.
 */
import type { Ref } from 'vue';
import { DEM_CANVAS_SELECTOR } from '../../modules/core/constants.js';

type Side = 'left' | 'right';

const SOURCE_SELECTORS: Record<string, string> = {
    dem: `#demImage ${DEM_CANVAS_SELECTOR}`,
    water: '#waterMaskImage canvas',
    sat: '#satelliteImage canvas',
    combined: '#combinedImage canvas',
};

let _renderBoth: (() => void) | null = null;

export function useCompareView(
    selects: Record<Side, Ref<string>>,
    canvases: Record<Side, Ref<HTMLCanvasElement | null>>,
) {
    function render(side: Side): void {
        const canvas = canvases[side].value;
        if (!canvas) return;
        const srcCanvas = document.querySelector<HTMLCanvasElement>(SOURCE_SELECTORS[selects[side].value]);
        const ctx = canvas.getContext('2d');
        if (!ctx) return;

        if (!srcCanvas || !srcCanvas.width || !srcCanvas.height) {
            canvas.width = 300; canvas.height = 150;
            ctx.clearRect(0, 0, canvas.width, canvas.height);
            ctx.fillStyle = '#444'; ctx.font = '13px sans-serif'; ctx.textAlign = 'center';
            ctx.fillText('Load this layer first', 150, 80);
            return;
        }
        canvas.width = srcCanvas.width;
        canvas.height = srcCanvas.height;
        ctx.drawImage(srcCanvas, 0, 0);
    }
    const both = () => { render('left'); render('right'); };
    return {
        render,
        register: () => { _renderBoth = both; },
        unregister: () => { if (_renderBoth === both) _renderBoth = null; },
    };
}

/** Render both compare panels (no-op before CompareView.vue is mounted). */
export function updateCompareCanvases(): void {
    _renderBoth?.();
}
