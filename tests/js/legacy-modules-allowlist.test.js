// F-VUEMIGRATE guard: the legacy client (app/client/static/js/modules/) only shrinks. A file
// that is not on this list fails the test; add new code under vue/ (lib/, composables/, components/).
// When a file is deleted or moved into vue/, remove it from the list (a stale entry fails too).
import { describe, it, expect } from 'vitest';
import { readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';

const ROOT = new URL('../../app/client/static/js/modules', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');

const ALLOWED = [
    'core/api.js',
    'core/app-accessors.js',
    'core/cache.js',
    'core/colormaps.js',
    'core/constants.js',
    'core/events.js',
    'core/job-stream.js',
    'core/number-utils.js',
    'core/state.js',
    'core/storage-migrate.js',
    'core/test-hooks.js',
    'core/ui-helpers.js',
    'core/usage-log.js',
    'core/vue-bridge.js',
    'dem/dem-gridlines.js',
    'dem/dem-loader.js',
    'dem/dem-main.js',
    'dem/dem-sampling.js',
    'dem/dem-source.js',
    'dem/dem-stats.js',
    'dem/graticule.js',
    'dem/grid-options.js',
    'dem/projection-default.js',
    'dem/projection-preview.js',
    'dem/projection-switch.js',
    'events/event-listeners-export.js',
    'events/event-listeners-map.js',
    'events/event-listeners-ui.js',
    'events/event-listeners.js',
    'export/city-fullmodel.js',
    'export/city-notice.js',
    'export/city-quickview.js',
    'export/colorbar-utils.js',
    'export/cut-hooks.js',
    'export/cut-map.js',
    'export/cut-state.js',
    'export/export-handlers.js',
    'export/export-poll.js',
    'export/gcode-view.js',
    'export/model-viewer.js',
    'export/pieces-utils.js',
    'export/print-scale.js',
    'export/puzzle-cuts.js',
    'export/recipe-import.js',
    'export/top-range.js',
    'export/viewer/camera.js',
    'export/viewer/city.js',
    'export/viewer/colors.js',
    'export/viewer/gcode.js',
    'export/viewer/overlays.js',
    'export/viewer/pieces.js',
    'export/viewer/preview.js',
    'export/viewer/state.js',
    'layers/borders-overlay.js',
    'layers/building-heights.js',
    'layers/city-detail.js',
    'layers/city-fetch.js',
    'layers/city-overlay.js',
    'layers/city-render.js',
    'layers/composite-dem.js',
    'layers/composite-spec.js',
    'layers/final-height.js',
    'layers/hydrology-print.js',
    'layers/landmark-overrides.js',
    'layers/layer-cache.js',
    'layers/layer-stack-state.js',
    'layers/mesh-layer.js',
    'layers/mesh-registration.js',
    'layers/pano-heights.js',
    'layers/river-lines.js',
    'layers/river-style.js',
    'layers/stacked-layers.js',
    'layers/trails-overlay.js',
    'layers/view-rotation.js',
    'layers/water-hydrology-combined.js',
    'layers/water-mask.js',
    'ui/app-setup.js',
    'ui/benchmark-format.js',
    'ui/curve-editor-state.js',
    'ui/curve-editor.js',
    'ui/escape-stack.js',
    'ui/guide-links.js',
    'ui/heights-format.js',
    'ui/keyboard-shortcuts.js',
    'ui/keys-banner.js',
    'ui/photo-solve-format.js',
    'ui/plate-align-format.js',
    'ui/presets.js',
    'ui/tool-region.js',
    'ui/view-management.js',
];

function walk(dir, out = []) {
    for (const name of readdirSync(dir)) {
        const p = join(dir, name);
        if (statSync(p).isDirectory()) walk(p, out);
        else if (/\.(js|ts|vue)$/.test(name)) out.push(relative(ROOT, p).replace(/\\/g, '/'));
    }
    return out;
}

describe('legacy modules allowlist', () => {
    const found = walk(ROOT).sort();
    it('has no new file under modules/', () => {
        expect(found.filter((f) => !ALLOWED.includes(f))).toEqual([]);
    });
    it('lists no file that is gone', () => {
        expect(ALLOWED.filter((f) => !found.includes(f))).toEqual([]);
    });
});
