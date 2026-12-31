// ============================================================
// FILE-TOP HELPERS (available before DOMContentLoaded)
// ============================================================

// ============================================================
// GLOBAL STATE
// All application state lives on window.appState (reactive Proxy
// from modules/state.js).  Modules subscribe via .on('key', fn).
// Legacy window.get*/set* aliases kept for backward compatibility.
// ============================================================

// Shared state object — exposed on window so extracted modules can read/write it.
// All application state lives on the reactive Proxy created by modules/state.js.
// Modules can subscribe via window.appState.on('key', fn).
// Do NOT reassign window.appState — that would destroy the Proxy and its listeners.

import { setupGridToggle } from './modules/map/bbox-panel.js';
import { _setDemEmptyState, _updateWorkflowStepper } from './modules/dem/dem-main.js';

import { setupWaterMaskListeners } from './modules/layers/water-mask.js';

import { _setExportButtonsEnabled } from './modules/export/export-handlers.js';
import { applyCurveSettings } from './modules/ui/curve-editor.js';
import { switchView, setupDemSubtabs } from './modules/ui/view-management.js';
import { setupEventListeners } from './modules/events/event-listeners.js';
import { openRegionFromLocation } from './modules/regions/region-links.js';
import { loadCoordinates } from './modules/core/vue-bridge.js';

// Map & globe instances (set once during init by vue/explore/leafletMap.ts)
window.appState.map = null;
window.appState.globeScene = null;
window.appState.globe = null;

// Map layers
window.appState.drawnItems = null;
window.appState.preloadedLayer = null;    // layer for rectangles loaded from saved coordinates
window.appState.editMarkersLayer = null;  // permanent Edit buttons inside each bbox
window.appState.boundingBox = null;

// Region management
window.appState.coordinatesData = [];
window.appState.selectedRegion = null;

// DEM / layer data
window.appState.currentDemBbox = null;
window.appState.osmCityData = null;
window.appState.selectedCityBuildingIndex = null;
window.appState.lastDemData = null;
window.appState.lastWaterMaskData = null;
window.appState.satEsaLoaded = false;

// Shared helpers (set later by modules)

// Land cover configuration — owned by water-mask.js; exposed on window.appState.
window.appState.landCoverConfig = {
    10: { name: 'Tree Cover', color: [0, 100, 0], elevation: 0.1 },
    20: { name: 'Shrubland', color: [255, 187, 34], elevation: 0.05 },
    30: { name: 'Grassland', color: [255, 255, 76], elevation: 0.02 },
    40: { name: 'Cropland', color: [240, 150, 255], elevation: 0.0 },
    50: { name: 'Built-up', color: [250, 0, 0], elevation: 0.15 },
    60: { name: 'Bare/Sparse', color: [180, 180, 180], elevation: 0.0 },
    70: { name: 'Snow/Ice', color: [240, 240, 240], elevation: 0.0 },
    80: { name: 'Water', color: [0, 100, 200], elevation: -0.1 },
    90: { name: 'Wetland', color: [0, 150, 160], elevation: -0.02 },
    95: { name: 'Mangroves', color: [0, 207, 117], elevation: 0.0 },
    100: { name: 'Moss/Lichen', color: [250, 230, 160], elevation: 0.0 },
    0: { name: 'No Data/Ocean', color: [0, 50, 150], elevation: -0.15 }
};
window.appState.landCoverConfigDefaults = JSON.parse(JSON.stringify(window.appState.landCoverConfig));

// Track the bbox that each layer was loaded for
window.appState.layerBboxes = {
    dem: null,
    water: null,
    landCover: null
};

// Layer loading status: 'empty' | 'loading' | 'loaded' | 'error'
window.appState.layerStatus = {
    dem: 'empty',
    water: 'empty',
    landCover: 'empty'
};

// DEM + export parameters — single source of truth, replaces hidden DOM inputs.
window.appState.demParams = {
    dim: 200,
    depthScale: 0.5,
    waterScale: 0.05,
    subtractWater: true,
    satScale: 500,
    height: 10,
    base: 2,
};

// (lastAppliedPresetName moved to modules/presets.js)

// ============================================================
// INITIALIZATION
// ============================================================

document.addEventListener('DOMContentLoaded', async function () {
    // Check if required libraries are loaded
    if (typeof L === 'undefined') {
        console.error('Leaflet library not loaded!');
        document.getElementById('coordinatesList').innerHTML = '<div class="loading" style="color:red">Error: Leaflet library failed to load. Try refreshing or use a different browser.</div>';
        // Still try to load coordinates without map
        await loadCoordinates();
        return;
    }

    // The Leaflet map and the globe start themselves (vue/explore/ExploreMap.vue, GlobeView.vue)
    // when main-vue.ts announces the app-state bridge, which happened just before this handler.
    await loadCoordinates();

    setupEventListeners();
    setupDemSubtabs();
    setupWaterMaskListeners();
    setupGridToggle();

    // The sidebar starts in normal mode from SidebarPanel.vue's own onMounted.
    // Setting the classes and the toggle button's text here as well only fought
    // that component for the same nodes.

    // The DEM source dropdown and API-key warning are populated by
    // dem-main.js's populateDemSources() on DOMContentLoaded.

    // Activate default tab (map) so tab button gets .active class
    switchView('map');

    // A shortcut link (/#region=Granada&tab=edit, region-links.js) opens that region.
    await openRegionFromLocation();
});

// Appearance
window.appState.waterOpacity = 0.7;

// ============================================================
// SIDEBAR
// ============================================================

window.appState.sidebarState = 'normal'; // 'normal', 'expanded', 'hidden'

// The floating "Regions" button is wired by SidebarPanel.vue, which owns the
// sidebar mode. A second listener used to live here and set the classes and the
// toggle button's label by hand, fighting Vue's own render for the same nodes.

// ============================================================
// 3D MODEL VIEWER & EXPORT
// ============================================================

window.appState.generatedModelData = null;

window.appState._applyCurveSettings = function (points, presetName) {
    applyCurveSettings(points, presetName);
};

document.addEventListener('DOMContentLoaded', () => {
    _setExportButtonsEnabled(false);
    _setDemEmptyState(true);
    _updateWorkflowStepper();
});

