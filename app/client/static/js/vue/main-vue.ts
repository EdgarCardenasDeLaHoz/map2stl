/**
 * main-vue.ts — Vue 3 + Pinia entry point.
 *
 * The only script index.html loads for the app (one module graph, F-GLOBALS step 1).
 *
 * Stage 1: mounts App.vue into #vue-app (empty shell).
 * Stage 2: imports the legacy modules (main.js) after the mount, so their module-level
 *          code runs in the same bundle as the Vue code: one copy of each module.
 * Stage 3: Pinia store created; appState bridge installed once the legacy modules have
 *          run their init, before their DOMContentLoaded handlers.
 */
// First, in this order: the legacy modules that Vue components import evaluate before main.js
// does, and some register DOMContentLoaded handlers that read window.appState.
import '../modules/core/storage-migrate.js';
import '../modules/core/state.js';
import { createApp, markRaw, watch } from 'vue';
import { createPinia } from 'pinia';

import App from './App.vue';
// Registered globally so the Export tab mounts it with one template line (F-LANDMARK 6).
import ModelScorePanel from './components/views/ModelScorePanel.vue';
import { useAppStore } from './stores/app';
import { useRegionsStore } from './stores/regions';
import { refreshCityLayers } from '../modules/export/viewer/city.js';
import { markBridgeReady, registerLoadCoordinates } from '../modules/core/vue-bridge.js';

// ─── 1. Bootstrap Vue ────────────────────────────────────────────────────────

const pinia = createPinia();
const app = createApp(App);

app.use(pinia);
app.component('ModelScorePanel', ModelScorePanel);

app.mount('#vue-app');

// ─── 2. appState bridge (installed after the legacy modules have all run their init) ─
//
// Step 3 below imports main.js, which imports state.js, which creates window.appState.
// Once that import resolves, all module-level code in main.js has run, so
// window.appState has all its initial values set.
//
// Strategy:
//   a) Snapshot the current window.appState (the hand-rolled Proxy from state.js)
//   b) $patch those values into the Pinia store
//   c) Replace window.appState with a new Proxy that reads/writes the store
//   d) Preserve the .get/.set/.on API surface
//
// After this point every window.appState.foo read/write goes to Pinia.

const ALL_KEYS = [
    'map', 'globeScene', 'globe',
    'drawnItems', 'preloadedLayer', 'editMarkersLayer', 'boundingBox',
    'selectedRegion', 'coordinatesData', 'printedModels',
    'lastDemData', 'currentDemBbox', 'lastWaterMaskData',
    'layerBboxes', 'layerStatus', 'demParams',
    'landCoverConfig', 'landCoverConfigDefaults',
    'waterOpacity', 'viewRotation', 'curvePoints', 'activeCurvePreset',
    'originalDemValues', 'curveDataVmin', 'curveDataVmax',
    'osmCityData', 'cityRasterSourceCanvas', 'compositeDemSourceCanvas', 'finalHeightSourceCanvas', 'finalHeightStatus',
    'compositeCityRaster',
    'satImgSourceCanvas', '_satImgRawCanvas', '_satImgBbox',
    'generatedModelData', 'terrainMesh', 'cuts',
    '_updateWorkflowStepper', '_applyCurveSettings',
] as const;

// Canvas / function keys that must not be made reactive by Pinia
const RAW_KEYS = new Set([
    'map', 'globeScene', 'globe',
    'drawnItems', 'preloadedLayer', 'editMarkersLayer', 'boundingBox',
    'cityRasterSourceCanvas', 'compositeDemSourceCanvas', 'finalHeightSourceCanvas',
    'satImgSourceCanvas', '_satImgRawCanvas',
    'terrainMesh',
    // Tens of thousands of features: deep reactivity put a Vue proxy on every read of
    // the city overlay and the 3D quick view (~1 s per pass on Philadelphia). Replaced
    // whole, never changed in place, so watchers on the key still fire.
    'osmCityData',
    '_updateWorkflowStepper', '_applyCurveSettings',
]);

function installAppStateBridge(): void {
    const store = useAppStore();

    // (a) Snapshot existing values from the old window.appState proxy
    const oldProxy = window.appState as Record<string, unknown>;
    const snapshot: Record<string, unknown> = {};
    for (const key of ALL_KEYS) {
        const val = oldProxy[key];
        if (val !== undefined) {
            snapshot[key] = RAW_KEYS.has(key) && val !== null ? markRaw(val as object) : val;
        }
    }

    // (b) Patch snapshot into Pinia store
    store.$patch(snapshot);

    // (c) Build the bridge proxy
    const _methods = {
        get(key: string): unknown {
            return (store as unknown as Record<string, unknown>)[key];
        },
        set(key: string, val: unknown): void {
            if (RAW_KEYS.has(key) && val !== null && typeof val === 'object') {
                val = markRaw(val as object);
            }
            (store as unknown as Record<string, unknown>)[key] = val;
        },
        on(key: string, fn: (val: unknown) => void): void {
            watch(
                () => (store as unknown as Record<string, unknown>)[key],
                fn,
                { immediate: false },
            );
        },
    };

    const bridgeProxy = new Proxy(_methods, {
        get(target, prop: string) {
            // Expose .get/.set/.on by name; read state for everything else
            return prop in target
                ? target[prop as keyof typeof target]
                : (store as unknown as Record<string, unknown>)[prop];
        },
        set(_target, prop: string, val: unknown): boolean {
            if (RAW_KEYS.has(prop) && val !== null && typeof val === 'object') {
                val = markRaw(val as object);
            }
            (store as unknown as Record<string, unknown>)[prop] = val;
            return true;
        },
        has(_target, prop: string): boolean {
            return prop in _methods || prop in store.$state;
        },
    });

    // (d) Replace window.appState
    (window as unknown as Record<string, unknown>).appState = bridgeProxy;

    // The city data can arrive after the preview was built (reload): redraw the quick view.
    _methods.on('osmCityData', (v) => { if (v) refreshCityLayers(); });

    console.log('[vue] appState bridge installed — backed by Pinia store');
}

// Import the legacy modules after the mount (a static import is hoisted and would run them
// before the Vue app exists). Their DOMContentLoaded handlers (app.js, dem-main.js ...) must
// run after the bridge is installed, so the bridge goes in first; when the browser has
// already fired DOMContentLoaded by the time the import resolves, replay it once for them.
let domReady = document.readyState === 'complete';
document.addEventListener('DOMContentLoaded', () => { domReady = true; }, { once: true });

// The legacy modules (import, save-new-region, Edit's save) reload the saved regions through
// vue-bridge.js::loadCoordinates; the list, the boxes and the table all rebuild from the Pinia store.
registerLoadCoordinates(() => useRegionsStore().load());

// The "Printed" flag for saved regions (Explore list, header chip).
void useRegionsStore().loadPrinted();

// (Promise chain, not top-level await: the build target does not allow it.)
import('../main.js').then(() => {
    installAppStateBridge();
    // Components that register with appState (the Explore map: setMap, setPreloadedLayer ...)
    // wait for this: before it, those writes would go to the discarded pre-bridge proxy.
    markBridgeReady();
    window.dispatchEvent(new Event('map2stl:bridge-ready'));
    if (domReady) document.dispatchEvent(new Event('DOMContentLoaded', { bubbles: true }));
});
