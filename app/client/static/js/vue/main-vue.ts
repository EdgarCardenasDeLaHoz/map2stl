/**
 * main-vue.ts — Vue 3 + Pinia entry point.
 *
 * Loaded BEFORE main.js in index.html (both are type="module" so both defer,
 * but script order within deferred modules is preserved by the browser).
 *
 * Stage 1: mounts App.vue into #vue-app (empty shell).
 * Stage 2: Pinia store created; appState bridge installed after DOMContentLoaded
 *          so that all existing JS modules can finish their own init first.
 */
import { createApp, markRaw, watch } from 'vue';
import { createPinia } from 'pinia';

import App from './App.vue';
// Registered globally so the Export tab mounts it with one template line (F-LANDMARK 6).
import ModelScorePanel from './components/views/ModelScorePanel.vue';
import { useAppStore } from './stores/app';
import { useRegionsStore } from './stores/regions';

// ─── 1. Bootstrap Vue ────────────────────────────────────────────────────────

const pinia = createPinia();
const app = createApp(App);

app.use(pinia);
app.component('ModelScorePanel', ModelScorePanel);

app.mount('#vue-app');

// ─── 2. appState bridge (installed after modules have all run their init) ─────
//
// Both <script type="module"> tags are deferred and execute in document order.
// vue-main.js runs first, then main.js.  main.js imports state.js which creates
// window.appState.  By the time DOMContentLoaded fires all module-level code in
// main.js has already run, so window.appState has all its initial values set.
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
    'haversineDiagKm',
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
    'haversineDiagKm',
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
    _methods.on('osmCityData', (v) => { if (v) window.refreshCityLayers?.(); });

    console.log('[vue] appState bridge installed — backed by Pinia store');
}

// Wait until after all JS module init code has run before installing the bridge.
// DOMContentLoaded fires after all deferred <script type="module"> module-level
// code has executed, so this handler runs after state.js has created window.appState.
document.addEventListener('DOMContentLoaded', () => {
    // Install the bridge immediately (no setTimeout) so that subsequent
    // DOMContentLoaded handlers in app.js, composite-dem.js, city-overlay.js etc.
    // register their appState.on(...) listeners against the Pinia-backed bridge.
    // app.js will set its initial values through the bridge (into Pinia) afterward.
    installAppStateBridge();
    // Components that register with appState (the Explore map: setMap, setPreloadedLayer ...)
    // wait for this: before it, those writes would go to the discarded pre-bridge proxy.
    (window as any).__map2stlBridgeReady = true;
    window.dispatchEvent(new Event('map2stl:bridge-ready'));
});

// The legacy modules (import, save-new-region, Edit's save) reload the saved regions through
// this name; the list, the boxes and the table all rebuild from the Pinia store.
(window as any).loadCoordinates = () => useRegionsStore().load();
