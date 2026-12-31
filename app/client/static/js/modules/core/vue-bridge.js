/**
 * modules/core/vue-bridge.js — what the Vue app hands to the legacy modules (F-GLOBALS step 13).
 *
 * Vue components register a function here when they mount; legacy modules (and other components)
 * import the wrappers below. Each wrapper does nothing, and returns undefined, until something
 * is registered, as the `window.fn?.()` calls it replaces did. Nothing here keeps app state:
 * that is appState.
 */

// ── The saved-regions list (vue/stores/regions.ts, registered by main-vue.ts) ─────────────────
let _loadCoordinates = null;
export function registerLoadCoordinates(fn) { _loadCoordinates = fn; }
/** Reload the saved regions; the list, the boxes and the table all rebuild from the store. */
export const loadCoordinates = () => _loadCoordinates?.();

// ── The Explore map's start gate (main-vue.ts → vue/explore/ExploreMap.vue) ──────────────────
let _ready = false;
export function markBridgeReady() { _ready = true; }
/** True once the Pinia app-state bridge replaced window.appState (writes before it are lost). */
export const isBridgeReady = () => _ready;

// ── The City Buildings table (vue/components/dem/CityBuildingsPanel.vue) ─────────────────────
let _panel = null;
/** `api`: { open, toggle, hide, setAvailable, isCollapsed, isVisible, syncTable, syncSelected }. */
export function registerCityBuildingsPanel(api) { _panel = api; }
export function unregisterCityBuildingsPanel(api) { if (_panel === api) _panel = null; }
export const openCityBuildingsPanel = () => _panel?.open();
export const toggleCityBuildingsPanel = () => _panel?.toggle();
export const hideCityBuildingsPanel = () => _panel?.hide();
export const setCityBuildingsTableAvailable = (available) => _panel?.setAvailable(available);
export const isCityBuildingsPanelCollapsed = () => _panel?.isCollapsed();
export const isCityBuildingsPanelVisible = () => _panel?.isVisible();
export const syncCityBuildingsTable = () => _panel?.syncTable();
export const syncSelectedCityBuilding = (index) => _panel?.syncSelected(index);

// ── The City layer rows (vue/components/views/model/CityLayersCard.vue) ──────────────────────
let _setCityLayer = null;
export function registerCityLayerSetter(fn) { _setCityLayer = fn; }
/** Set one layer's row from outside (a saved region's settings, presets.js). */
export const setCityLayer = (id, patch) => _setCityLayer?.(id, patch);

// ── The Explore map's controls (vue/explore/leafletMap.ts, registered when the map starts) ───
let _mapControls = null;
/** `api`: { setTileLayer, toggleTerrainOverlay, setTerrainOverlayOpacity, getDrawControl }. */
export function registerMapControls(api) { _mapControls = api; }
export const setTileLayer = (layerKey) => _mapControls?.setTileLayer(layerKey);
export const toggleTerrainOverlay = (show) => _mapControls?.toggleTerrainOverlay(show);
export const setTerrainOverlayOpacity = (opacity) => _mapControls?.setTerrainOverlayOpacity(opacity);
export const getDrawControl = () => _mapControls?.getDrawControl();

// ── The sidebar (vue/components/sidebar/SidebarPanel.vue) ────────────────────────────────────
let _sidebar = null;
/** `api`: { setMode, setEditorOpen, openEditor }. */
export function registerSidebar(api) { _sidebar = api; }
export function unregisterSidebar(api) { if (_sidebar === api) _sidebar = null; }
export const setSidebarMode = (mode) => _sidebar?.setMode(mode);
export const setRegionEditorOpen = (open) => _sidebar?.setEditorOpen(open);
export const openRegionEditor = (index) => _sidebar?.openEditor(index);

// ── The globe (vue/explore/GlobeView.vue) ────────────────────────────────────────────────────
let _globe = null;
/** `api`: { init, setOpen }. */
export function registerGlobe(api) { _globe = api; }
export function unregisterGlobe(api) { if (_globe === api) _globe = null; }
export const initGlobe = () => _globe?.init();
export const setGlobeOpen = (open) => _globe?.setOpen(open);

// ── The place search on the Explore map (vue/components/views/LandmarkSearch.vue) ────────────
let _clearLandmarkSearch = null;
export function registerClearLandmarkSearch(fn) { _clearLandmarkSearch = fn; }
/** The new-region flow clears the search when it is cancelled or saved. */
export const clearLandmarkSearch = () => _clearLandmarkSearch?.();

// ── Which Edit layers the model or the canvas needs (vue/stores/editLayers.ts) ───────────────
let _isEditLayerWanted = null;
export function registerEditLayerWanted(fn) { _isEditLayerWanted = fn; }
/** True (fetch it) until the store has registered. */
export const isEditLayerWanted = (id) => (_isEditLayerWanted ? _isEditLayerWanted(id) : true);
