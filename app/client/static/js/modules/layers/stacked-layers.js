/**
 * modules/layers/stacked-layers.js — Zoom/pan stacked layer view and coordinate grid overlay.
 *
 * Imported by main.js before app.js, so its window.* functions exist when
 * app.js runs its DOMContentLoaded handler.
 *
 * Shared state is read from window.appState (set up by app.js):
 *   window.appState.currentDemBbox   — bounding box of the currently rendered DEM
 *   window.appState.selectedRegion   — currently selected region object
 *   window.appState.lastDemData      — last rendered DEM data {values, width, height}
 *
 * Internal state kept in module scope (not on appState):
 *   stackZoom           — current zoom/pan transform {scale, offsetX, offsetY}
 *   stackZoomInitialized — guard against double event-listener attachment
 *
 * Layer order, opacity and visibility are owned by the Edit page's Layers rail
 * (vue/components/dem/EditLayersPanel.vue) and saved per region as settings.view.layers
 * (modules/ui/presets.js). The pure rules live in layer-stack-state.js.
 */
import {
    DEFAULT_LAYER_OPACITY, DEFAULT_LAYER_ORDER, groupOf, parseLayerState, serializeLayerState,
} from './layer-stack-state.js';
import { stackLayoutRect, stackPoint, applyViewRotation, restoreViewRotation } from './view-rotation.js';
import { frameAspect, graticuleLines, niceDegreeStep, projectedFrac } from '../dem/graticule.js';
import { readGridSettings, explicitStepDeg, capStep, withAlpha } from '../dem/grid-options.js';
import {
    projectionPreviewFrame, projectionPreviewSource, settleProjectionPreview,
} from '../dem/projection-preview.js';

let stackZoom = { scale: 1, offsetX: 0, offsetY: 0 };
let stackZoomInitialized = false;
let _gridCacheKey = null;
let _gridPixelMode = false;
// The {scale, offsetX, offsetY} that drawLayerGrid() last actually redrew the
// grid canvas pixels at. Between redraws (e.g. mid-drag, where only a cheap
// CSS transform runs on every mousemove) the grid canvas gets the same CSS
// transform, relative to this baseline, so it visibly tracks the pan/zoom
// instead of sitting frozen until the drag ends.
let _gridBakedZoom = { scale: 1, offsetX: 0, offsetY: 0 };

// Cached DOM references (populated lazily on first use)
let _layerModeBtns = null;
let _cachedDemCanvas = null;

/** Toggle grid labels between lat/lon coordinates and pixel indices. */
window.setGridPixelMode = function setGridPixelMode(on) {
    _gridPixelMode = on;
    _gridCacheKey = null; // force redraw
    const sizeLabel = document.getElementById('demPixelSizeLabel');
    if (sizeLabel) {
        if (on) {
            const d = window.appState?.lastDemData;
            sizeLabel.textContent = d ? `DEM: ${d.width} × ${d.height} px` : 'DEM: — px';
            sizeLabel.classList.remove('hidden');
        } else {
            sizeLabel.classList.add('hidden');
        }
    }
    window.drawLayerGrid?.();
};

// All layer canvas IDs — render order (first = bottom, last = top).
// Reordered in place by setLayerOrder (the Layers rail), so LAYER_STACK stays the same array.
// NOTE: Water and Hydrology are combined into WaterHydrology for unified rendering
const _layerOrder = [...DEFAULT_LAYER_ORDER];
const LAYER_STACK = _layerOrder;  // alias kept for backward compat
// Layers that only exist to be looked at (F-FINALHEIGHT): raised to the top when shown.
const RAISE_ON_SHOW = new Set(['FinalHeight']);

/**
 * Maps each layer mode key to its DOM canvas element ID.
 * Kept separate from mode names so the HTML IDs can differ (e.g. Hydrology → layerHydroCanvas).
 */
// Every layer in _layerOrder except CityOverlay, which is not a canvas buffer: it is the
// `#layersStack .osm-overlay` element, shown, hidden and faded by _syncCityOverlayLayerState.
const LAYER_CANVAS_IDS = {
    Dem: 'layerDemCanvas',
    WaterHydrology: 'layerWaterHydrologyCanvas',
    Sat: 'layerSatCanvas',
    SatImg: 'layerSatImgCanvas',
    CityRaster: 'layerCityRasterCanvas',
    Trails: 'layerTrailsCanvas',
    MeshImport: 'layerMeshImportCanvas',
    CompositeDem: 'layerCompositeDemCanvas',
    Borders: 'layerBordersCanvas',
    FinalHeight: 'layerFinalHeightCanvas',
};

/**
 * Layers that can fetch their own data when they are switched on.
 *
 * `ready()` reports whether the layer already holds something to draw, so
 * activating it costs a request only the first time; every loader here also
 * de-duplicates its own in-flight calls. A layer whose fetch came back empty (no rivers, no
 * trails in the box) counts as ready too: its status is 'loaded' with no canvas, and the
 * projection switch (event-listeners-map.js) has usually fetched it already when the DEM lands. Two layers are deliberately absent:
 * `MeshImport` comes from a file the user uploads, and `CompositeDem` is built
 * from layers that are already loaded rather than fetched.
 */
const LAYER_AUTOLOAD = {
    Dem: {
        ready: () => !!window.appState?.lastDemData,
        load: () => window.loadDEM?.(),
    },
    WaterHydrology: {
        ready: () => !!window.appState?.waterHydrologyCanvas
            || window.appState?.layerStatus?.waterHydrology === 'loaded',
        load: () => window.loadWaterHydrology?.(),
    },
    Sat: {
        ready: () => !!document.querySelector('#satelliteImage canvas'),
        load: () => window.loadEsaLandCover?.(),
    },
    SatImg: {
        ready: () => !!window.appState?.satImgSourceCanvas,
        load: () => window.loadSatelliteRGBImage?.(),
    },
    CityRaster: {
        ready: () => !!window.appState?.cityRasterSourceCanvas,
        load: () => window.loadCityRaster?.(),
    },
    CityOverlay: {
        ready: () => !!window.appState?.osmCityData,
        load: () => window.loadCityData?.(),
    },
    Borders: {
        ready: () => !!window.appState?.bordersSourceCanvas,
        load: () => window.loadBorders?.({ activate: false }),
    },
    Trails: {
        ready: () => !!window.appState?.lastTrailsData
            || window.appState?.layerStatus?.trails === 'loaded',
        // Already switched on by setStackMode, so it must not click itself again.
        load: () => window.loadTrails?.({ activate: false }),
    },
};

/**
 * A layer switched on before the DEM existed (e.g. Edit → Rivers & lakes before Load DEM)
 * stays active with no data: its loader refuses without a DEM, and only switching it on
 * calls the loader. So when a DEM arrives, fetch every active layer that is still empty.
 * Ready layers are left alone: a full reload (loadAllLayers) already fetches them.
 */
function _loadEmptyActiveLayers() {
    for (const mode of _activeLayers) {
        const entry = LAYER_AUTOLOAD[mode];
        if (mode === 'Dem' || !entry || entry.ready()) continue;
        Promise.resolve(entry.load()).catch((e) => console.warn(`[stacked-layers] ${mode} after DEM load:`, e));
    }
}
function _listenForDem() {
    window.events?.on(window.EV?.DEM_LOADED, _loadEmptyActiveLayers);
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', _listenForDem);
else setTimeout(_listenForDem, 0);

/** Return the layer buffer canvas for the given mode, or null if not found. */
function _getLayerBuffer(mode) {
    return getOrCreateCanvas(mode);
}

/**
 * Return (or lazily create) the hidden source canvas for a given layer mode.
 * Checks the in-memory registry first; falls back to the existing static DOM
 * element (kept in DemContainer.vue for backward compat); creates a new canvas
 * and appends it to #layersStack if neither exists. Null for a layer with no
 * canvas buffer (CityOverlay): clearAllLayerBuffers walks every layer, and used to
 * append a stray id-less canvas for it on the first region change.
 *
 * @param {string} layerName - One of the LAYER_CANVAS_IDS keys
 * @returns {HTMLCanvasElement|null}
 */
function getOrCreateCanvas(layerName) {
    if (_canvasRegistry.has(layerName)) return _canvasRegistry.get(layerName);
    const id = LAYER_CANVAS_IDS[layerName];
    if (!id) return null;
    let c = document.getElementById(id);
    if (!c) {
        c = document.createElement('canvas');
        c.id = id;
        c.className = 'layer-canvas hidden';
        document.getElementById('layersStack')?.appendChild(c);
    }
    _canvasRegistry.set(layerName, c);
    return c;
}

const _canvasRegistry = new Map();

/**
 * Release GPU backing store for a layer buffer by zeroing its dimensions.
 * The canvas element remains in the DOM and will be resized again on next render.
 */
function _freeLayerBuffer(mode) {
    const buf = _getLayerBuffer(mode);
    if (buf && (buf.width > 0 || buf.height > 0)) {
        buf.width = 0;
        buf.height = 0;
    }
}

/**
 * Free ALL layer buffer canvases and clear the display canvas.
 * Called on region change to prevent stale layer content from the previous region
 * bleeding into the new render.
 */
window.clearAllLayerBuffers = function clearAllLayerBuffers() {
    for (const mode of LAYER_STACK) {
        _freeLayerBuffer(mode);
    }
    for (const id of ['stackViewCanvas', 'stackViewCanvasTop']) {
        const display = document.getElementById(id);
        if (display && (display.width > 0 || display.height > 0)) {
            const ctx = display.getContext('2d');
            ctx.clearRect(0, 0, display.width, display.height);
        }
    }
    // Reset zoom/pan so the new region starts at default view
    stackZoom = { scale: 1, offsetX: 0, offsetY: 0 };
    _gridCacheKey = null;
    _gridBakedZoom = { scale: 1, offsetX: 0, offsetY: 0 };
    const gridCanvas = document.getElementById('layerGridCanvas');
    if (gridCanvas) gridCanvas.style.transform = '';
    const riverCanvas = document.getElementById('riverLinesCanvas');
    if (riverCanvas) riverCanvas.style.transform = '';
};

// Multi-layer state: set of active layer keys + per-layer opacity (0–1)
let _activeLayers = new Set(['Dem', 'CityOverlay', 'FinalHeight']);
/** Hidden by the rail's eye (or saved hidden): the "show what prints" pass skips these. */
const _hiddenByChoice = new Set();
let _layerOpacities = { ...DEFAULT_LAYER_OPACITY };

// ─── Composite | Satellite split view ───────────────────────────────────────
// A dual-pane alternative to the opacity-blended stack: draws the Composite
// DEM and satellite image buffers side by side in one canvas instead of
// alpha-blending them together. Both halves are drawn from the same buffers
// used by the normal blended path and the whole canvas still receives one
// shared stackZoom CSS transform, so pan/zoom stays in lockstep between panes
// without any extra synchronization code.
let _splitViewEnabled = false;

/** Enable/disable the Composite | Satellite side-by-side split view. */
window.setSplitViewEnabled = function setSplitViewEnabled(on) {
    _splitViewEnabled = !!on;
    if (_splitViewEnabled) {
        _activeLayers.add('CompositeDem');
        _activeLayers.add('SatImg');
        if (!window.appState?.satImgSourceCanvas) {
            window.loadSatelliteRGBImage?.().then(() => window.updateStackedLayers?.());
        }
    }
    window.updateStackedLayers?.();
};

window.isSplitViewEnabled = function isSplitViewEnabled() { return _splitViewEnabled; };

/** Draw CompositeDem (left) and SatImg (right) side by side into `ctx`. */
function _drawSplitView(ctx, w, h) {
    const halfW = Math.floor(w / 2);
    const compositeBuf = _getLayerBuffer('CompositeDem');
    const satBuf = _getLayerBuffer('SatImg');

    ctx.save();
    ctx.beginPath();
    ctx.rect(0, 0, halfW, h);
    ctx.clip();
    if (compositeBuf && compositeBuf.width > 0) {
        ctx.drawImage(compositeBuf, 0, 0, compositeBuf.width, compositeBuf.height, 0, 0, w, h);
    }
    ctx.restore();

    ctx.save();
    ctx.beginPath();
    ctx.rect(halfW, 0, w - halfW, h);
    ctx.clip();
    if (satBuf && satBuf.width > 0) {
        ctx.drawImage(satBuf, 0, 0, satBuf.width, satBuf.height, 0, 0, w, h);
    }
    ctx.restore();

    // Divider line
    ctx.strokeStyle = 'rgba(255,255,255,0.6)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(halfW, 0);
    ctx.lineTo(halfW, h);
    ctx.stroke();
}

/**
 * Toggle a layer on/off; at least one layer stays on.
 *
 * Switching a layer on fetches its data when it has none yet, so making a layer
 * visible is enough to populate it — see LAYER_AUTOLOAD. The fetch is fired
 * without awaiting it, and the button state and stack are refreshed straight
 * away, so the layer reads as active while its request is still in flight.
 */
window.setStackMode = function setStackMode(mode) {
    if (!LAYER_STACK.includes(mode)) return;

    let autoload = null;
    if (_activeLayers.has(mode) && _activeLayers.size > 1) {
        _activeLayers.delete(mode);
        // Free GPU backing store for this buffer — it will be re-allocated on next render
        _freeLayerBuffer(mode);
    } else {
        _activeLayers.add(mode);
        const entry = LAYER_AUTOLOAD[mode];
        if (entry && !entry.ready()) autoload = entry.load;
    }

    _afterVisibilityChange(mode, autoload);
};

/** Refresh the mode buttons, the rail and the map after a layer was shown or hidden. */
function _afterVisibilityChange(mode, autoload) {
    // The strip is a Vue v-for that can re-render, so query it again when it is stale.
    if (!_layerModeBtns || !_layerModeBtns[0]?.isConnected) {
        _layerModeBtns = document.querySelectorAll('#layerModeSelector .layer-mode-btn');
    }
    _layerModeBtns.forEach(btn => {
        btn.classList.toggle('active', _activeLayers.has(btn.dataset.mode));
    });

    _notifyLayerStackChanged();
    _syncCityOverlayLayerState();
    window.updateStackedLayers?.();

    if (autoload) {
        // Loaders report their own failures through toasts; catching here only
        // keeps a rejected fetch from surfacing as an unhandled rejection.
        Promise.resolve(autoload())
            .then(() => window.updateStackedLayers?.())
            .catch(err => console.warn(`Auto-load failed for ${mode}:`, err));
    }
}

/**
 * Show or hide one layer on the map (the Layers rail's switches). Unlike setStackMode it
 * may hide the last layer: Terrain off leaves the map's background, never the print.
 * @param {string} mode  layer key
 * @param {boolean} on
 * @param {{autoload?: boolean, user?: boolean}} [opts]  autoload false: do not fetch a layer that
 *   has no data (applying saved settings; _loadEmptyActiveLayers fetches it once the DEM arrives);
 *   user true: the rail's eye, so hiding it is remembered (getHiddenLayers)
 */
window.setLayerVisible = function setLayerVisible(mode, on, opts = {}) {
    if (opts.user && LAYER_STACK.includes(mode)) { if (on) _hiddenByChoice.delete(mode); else _hiddenByChoice.add(mode); }
    if (!LAYER_STACK.includes(mode) || _activeLayers.has(mode) === !!on) return;
    let autoload = null;
    if (on) {
        _activeLayers.add(mode);
        // A view-only layer switched on by hand goes to the top: below Land cover or
        // Satellite it would be hidden and look broken. Saved settings keep their order.
        if (RAISE_ON_SHOW.has(mode) && opts.autoload !== false) {
            _layerOrder.splice(_layerOrder.indexOf(mode), 1);
            _layerOrder.push(mode);
        }
        const entry = LAYER_AUTOLOAD[mode];
        if (opts.autoload !== false && entry && !entry.ready()) autoload = entry.load;
    } else {
        _activeLayers.delete(mode);
        _freeLayerBuffer(mode);
    }
    _afterVisibilityChange(mode, autoload);
};

/**
 * Set a layer's opacity on the map (0–1) and refresh. A rail row's companions
 * (layer-stack-state.js COMPANIONS: the combined height map with Terrain, the city
 * raster with Buildings & roads) take the same value.
 */
window.setLayerOpacity = function setLayerOpacity(mode, value) {
    const v = Math.max(0, Math.min(1, Number(value)));
    if (!Number.isFinite(v)) return;
    for (const k of groupOf(mode)) _layerOpacities[k] = v;
    if (mode === 'CityOverlay') _syncCityOverlayLayerState();
    window.updateStackedLayers?.();
};

/** Return a copy of every layer's opacity on the map (0–1). */
window.getLayerOpacities = function getLayerOpacities() {
    return { ..._layerOpacities };
};

/**
 * Replace the draw order (bottom → top). Unknown keys are ignored and missing ones keep
 * their default slot, so a stale saved order cannot drop a layer.
 */
window.setLayerOrder = function setLayerOrder(order) {
    const parsed = parseLayerState({ order })?.order;
    if (!parsed || parsed.join() === _layerOrder.join()) return;
    _layerOrder.splice(0, _layerOrder.length, ...parsed);
    _notifyLayerStackChanged();
    window.updateStackedLayers?.();
};

/** The rail's state for the region's settings: {order, opacity, visible}. */
window.getLayerStackState = function getLayerStackState() {
    return serializeLayerState(_layerOrder, _layerOpacities, _activeLayers);
};

/**
 * Apply saved rail state (settings.view.layers). null puts the defaults back, so a region
 * saved before 2026-10-14 does not inherit the previous region's order.
 */
window.applyLayerStackState = function applyLayerStackState(saved) {
    const st = parseLayerState(saved) || { order: null, opacity: {}, visible: {} };
    _layerOrder.splice(0, _layerOrder.length, ...(st.order || DEFAULT_LAYER_ORDER));
    _layerOpacities = { ...DEFAULT_LAYER_OPACITY, ...st.opacity };
    const quiet = { autoload: false };
    _hiddenByChoice.clear();
    for (const [k, on] of Object.entries(st.visible)) {
        window.setLayerVisible(k, on, quiet);
        if (!on) _hiddenByChoice.add(k);
    }
    if (!('Dem' in st.visible)) window.setLayerVisible('Dem', true, quiet);
    // Final height is on by default: a region that never saved a choice gets it too.
    if (!('FinalHeight' in st.visible)) window.setLayerVisible('FinalHeight', true, quiet);
    _notifyLayerStackChanged();
    _syncCityOverlayLayerState();
    window.updateStackedLayers?.();
};

/** Return a copy of the current layer render order (bottom → top). */
window.getLayerOrder = function getLayerOrder() {
    return [..._layerOrder];
};

/** Layers the user hid with the rail's eye, or that the region saved hidden (a copy). */
window.getHiddenLayers = function getHiddenLayers() {
    return new Set(_hiddenByChoice);
};

/** Return a copy of the set of layers currently switched on. */
window.getActiveLayers = function getActiveLayers() {
    return new Set(_activeLayers);
};

/**
 * Tell the UI that the render order or the active set has changed.
 * The Layers rail (EditLayersPanel.vue) and the hidden mode strip (LayerViewSection.vue)
 * re-read getLayerOrder() and getActiveLayers() on this event.
 */
function _notifyLayerStackChanged() {
    window.dispatchEvent(new CustomEvent('layer-stack-changed'));
}

function _syncCityOverlayLayerState() {
    const overlay = document.querySelector('#layersStack .osm-overlay');
    if (!overlay) return;
    const visible = _activeLayers.has('CityOverlay');
    const masterOpacity = (document.getElementById('activeLayerOpacity')?.value ?? 100) / 100;
    overlay.style.display = visible ? '' : 'none';
    overlay.style.opacity = String(masterOpacity * (_layerOpacities.CityOverlay ?? 1));
}

// ─────────────────────────────────────────────────────────────────────────────
// Internal helpers
// ─────────────────────────────────────────────────────────────────────────────

/** Apply a CSS transform string to the display canvas and OSM overlay. */
function _applyTransformCSS(xfm) {
    for (const id of ['stackViewCanvas', 'stackViewCanvasTop']) {
        const displayCanvas = document.getElementById(id);
        if (displayCanvas) { displayCanvas.style.transformOrigin = '0 0'; displayCanvas.style.transform = xfm; }
    }
    const osmOverlay = document.querySelector('#layersStack .osm-overlay');
    if (osmOverlay) { osmOverlay.style.transformOrigin = '0 0'; osmOverlay.style.transform = xfm; }
    if (window.appState) window.appState.stackZoom = stackZoom;
    _applyGridCSSDelta();
    window.riverLinesCSSDelta?.();   // modules/layers/river-lines.js, same idea as the grid
}

/**
 * CSS-transform the grid canvas by the delta between the current stackZoom
 * and the zoom last actually baked into its pixels (by drawLayerGrid). This
 * makes the grid visibly follow continuous pan/zoom gestures even though its
 * content is only re-rasterized (cheaply) once the gesture settles — without
 * this, the grid stayed frozen in place while the terrain slid underneath it
 * during an active drag.
 */
function _applyGridCSSDelta() {
    const gridCanvas = document.getElementById('layerGridCanvas');
    if (!gridCanvas) return;
    const dx = stackZoom.offsetX - _gridBakedZoom.offsetX;
    const dy = stackZoom.offsetY - _gridBakedZoom.offsetY;
    const ds = stackZoom.scale / _gridBakedZoom.scale;
    gridCanvas.style.transformOrigin = '0 0';
    gridCanvas.style.transform = `translate(${dx}px, ${dy}px) scale(${ds})`;
}

/**
 * Pick a "nice" pixel interval targeting approximately `targetLines` grid lines
 * across a DEM of `totalPixels` pixels.
 * @param {number} totalPixels - DEM width or height in pixels
 * @param {number} targetLines - Desired approximate number of grid lines
 * @returns {number} Interval in pixel indices
 */
function nicePixelInterval(totalPixels, targetLines) {
    const raw = totalPixels / targetLines;
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    for (const mult of [1, 2, 5, 10]) {
        const candidate = mag * mult;
        if (totalPixels / candidate <= targetLines) return candidate;
    }
    return mag * 10;
}

/**
 * Pick a "nice" geographic grid interval in degrees targeting approximately
 * `targetLines` grid lines across the visible range.
 * @param {number} rangeInPixels  - Visible canvas dimension in pixels
 * @param {number} pixelsPerDegree - Current scale factor
 * @param {number} targetLines    - Desired approximate number of grid lines
 * @returns {number} Grid interval in degrees
 */
function niceGeoInterval(rangeInPixels, pixelsPerDegree, targetLines) {
    const candidates = [0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 45, 90];
    const totalRange = rangeInPixels / pixelsPerDegree;
    for (const c of candidates) {
        if (totalRange / c <= targetLines) return c;
    }
    return candidates[candidates.length - 1];
}

/**
 * Format a coordinate value as a degree string with N/S/E/W suffix.
 * @param {number}  val   - Coordinate value in degrees
 * @param {boolean} isLat - true for latitude (N/S), false for longitude (E/W)
 * @returns {string} Formatted coordinate string
 */
function formatCoord(val, isLat, interval) {
    // Choose decimal places based on grid interval so city-scale labels stay distinct.
    // interval undefined → fall back to magnitude-based heuristic.
    let dp;
    if (interval !== undefined) {
        if (interval >= 5) dp = 0;
        else if (interval >= 1) dp = 1;
        else if (interval >= 0.1) dp = 2;
        else if (interval >= 0.01) dp = 3;
        else dp = 4;
    } else {
        const abs = Math.abs(val);
        dp = abs >= 10 ? 1 : abs >= 1 ? 2 : 3;
    }
    const str = Math.abs(val).toFixed(dp);
    if (isLat) return str + (val >= 0 ? 'N' : 'S');
    return str + (val >= 0 ? 'E' : 'W');
}

// ─────────────────────────────────────────────────────────────────────────────
// Exported (window-level) functions
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Copy rendered layer canvases into the stacked view, aligning them to a shared
 * aspect ratio derived from the current DEM bbox.
 * Calls applyStackedTransform, drawLayerGrid, and renderCityOverlay.
 */
/** The real rendered source canvas of each layer mode (null when that layer is not loaded). */
const LAYER_SOURCES = {
    Dem: () => document.querySelector(`#demImage ${window.DEM_CANVAS_SELECTOR}`),
    WaterHydrology: () => window.appState?.waterHydrologyCanvas || null,
    Sat: () => document.querySelector('#satelliteImage canvas'),
    SatImg: () => window.appState?.satImgSourceCanvas || null,
    CityRaster: () => window.appState?.cityRasterSourceCanvas || null,
    Trails: () => window.appState?.trailsSourceCanvas || null,
    Borders: () => window.appState?.bordersSourceCanvas || null,
    FinalHeight: () => window.appState?.finalHeightSourceCanvas || null,
    MeshImport: () => window.appState?.meshSourceCanvas || null,
    CompositeDem: () => window.appState?.compositeDemSourceCanvas || null,
};

/**
 * The real source canvas of every active layer, by mode (the projection preview snapshots
 * these; modules/dem/projection-preview.js).
 * @returns {Object<string, HTMLCanvasElement|null>}
 */
window.getLayerSourceCanvases = function getLayerSourceCanvases() {
    const out = {};
    for (const mode of LAYER_STACK) {
        if (_activeLayers.has(mode) && LAYER_SOURCES[mode]) out[mode] = LAYER_SOURCES[mode]() || null;
    }
    return out;
};

window.updateStackedLayers = function updateStackedLayers() {
    const stack = document.getElementById('layersStack');
    if (!stack) return;

    applyViewRotation();   // a freshly built stack picks up the saved angle
    const stackRect = stackLayoutRect(stack);
    const stackWidth = stackRect.width || 600;
    const stackHeight = stackRect.height || 400;

    // While a projection preview stands in for the DEM, the frame takes the new projection's
    // predicted raster shape (the reload has cleared the DEM and its box meanwhile).
    // A released preview ends here once every layer it held has its real picture.
    settleProjectionPreview(window.getLayerSourceCanvases());
    const preview = projectionPreviewFrame();
    const bbox = window.appState?.currentDemBbox || preview?.bbox ||
        (window.appState?.selectedRegion ? { ...window.appState.selectedRegion } : null);

    let targetWidth = stackWidth;
    let targetHeight = stackHeight;
    let targetX = 0;
    let targetY = 0;

    if (bbox) {
        const { projection, maintainDimensions } = window.getProjectionParams?.() || {};
        const bboxAspect = frameAspect(bbox, preview || window.appState?.lastDemData, projection, maintainDimensions);
        const stackAspect = stackWidth / stackHeight;

        if (bboxAspect > stackAspect) {
            targetWidth = stackWidth;
            targetHeight = stackWidth / bboxAspect;
            targetY = (stackHeight - targetHeight) / 2;
        } else {
            targetHeight = stackHeight;
            targetWidth = stackHeight * bboxAspect;
            targetX = (stackWidth - targetWidth) / 2;
        }
    }

    // Publish letterbox geometry so drawLayerGrid and tooltip can use it
    if (window.appState) {
        window.appState.demLayout = { x: targetX, y: targetY, w: targetWidth, h: targetHeight };
    }

    // Source canvas for each layer mode: the real one, or its projection preview until the
    // real one for the newest projection has landed.
    const sourceOf = (mode) => projectionPreviewSource(mode, LAYER_SOURCES[mode]?.() || null);

    // Pixel density of the stack: at least the layers' own resolution (up to 3x the
    // view). Drawing a 1000 px river grid into a 600 px canvas dropped rows and
    // columns of the one-pixel rivers, and zooming in (a CSS transform) showed the
    // dashes it left (Colombia, 2026-10-04). The canvases keep their CSS size.
    let srcMax = 0;
    LAYER_STACK.forEach(mode => {
        if (!_activeLayers.has(mode) || mode === 'CityOverlay') return;
        const src = sourceOf(mode);
        if (src?.width) srcMax = Math.max(srcMax, src.width / targetWidth, src.height / targetHeight);
    });
    const density = Math.min(3, Math.max(1, Math.ceil(srcMax), Math.ceil(window.devicePixelRatio || 1)));
    const pxW = Math.round(stackWidth * density);
    const pxH = Math.round(stackHeight * density);

    /** Give a stack canvas the stack's pixel size, keeping its CSS size (no GPU flush when unchanged). */
    function sizeCanvas(c) {
        if (c.width !== pxW) c.width = pxW;
        if (c.height !== pxH) c.height = pxH;
        const cssW = `${stackWidth}px`, cssH = `${stackHeight}px`;
        if (c.style.width !== cssW) c.style.width = cssW;
        if (c.style.height !== cssH) c.style.height = cssH;
    }

    /**
     * Draw a source canvas into a destination canvas at the shared target rect.
     * @param {HTMLCanvasElement} destCanvas   - Destination canvas
     * @param {HTMLCanvasElement} sourceCanvas - Source rendered canvas
     */
    function drawLayerToTarget(destCanvas, sourceCanvas) {
        if (!destCanvas || !sourceCanvas) return;
        sizeCanvas(destCanvas);
        const ctx = destCanvas.getContext('2d');
        ctx.clearRect(0, 0, pxW, pxH);
        ctx.imageSmoothingQuality = 'high';
        ctx.drawImage(sourceCanvas,
            0, 0, sourceCanvas.width, sourceCanvas.height,
            targetX * density, targetY * density, targetWidth * density, targetHeight * density);
    }

    // Draw each active layer into its own buffer
    LAYER_STACK.forEach(mode => {
        if (!_activeLayers.has(mode)) return;
        if (mode === 'CityOverlay') return;
        const src = sourceOf(mode);
        const buffer = _getLayerBuffer(mode);
        if (src && buffer) drawLayerToTarget(buffer, src);
        // No picture (yet): show nothing. A kept buffer holds the last picture at the last
        // pixel density, and composited at a new density it lands in the wrong place.
        else if (buffer?.width) { buffer.width = 0; buffer.height = 0; }
    });

    // Composite all active layers in render order. The buildings are their own canvas
    // (.osm-overlay, above stackViewCanvas), so layers ordered above them go to
    // stackViewCanvasTop, which sits above that overlay.
    const displayCanvas = document.getElementById('stackViewCanvas');
    const topCanvas = document.getElementById('stackViewCanvasTop');
    const cityIdx = _activeLayers.has('CityOverlay') ? LAYER_STACK.indexOf('CityOverlay') : LAYER_STACK.length;
    if (displayCanvas) {
        sizeCanvas(displayCanvas);
        const dCtx = displayCanvas.getContext('2d');
        dCtx.clearRect(0, 0, pxW, pxH);
        let tCtx = null;
        if (topCanvas) {
            sizeCanvas(topCanvas);
            tCtx = topCanvas.getContext('2d');
            tCtx.clearRect(0, 0, pxW, pxH);
        }

        if (_splitViewEnabled) {
            _drawSplitView(dCtx, pxW, pxH);
        } else {
            const masterOpacity = (document.getElementById('activeLayerOpacity')?.value ?? 100) / 100;
            LAYER_STACK.forEach((mode, i) => {
                if (!_activeLayers.has(mode)) return;
                if (mode === 'CityOverlay') return;
                const buffer = _getLayerBuffer(mode);
                if (!buffer || buffer.width === 0 || buffer.height === 0) return;
                const ctx = (i > cityIdx && tCtx) ? tCtx : dCtx;
                ctx.globalAlpha = masterOpacity * (_layerOpacities[mode] ?? 1);
                ctx.drawImage(buffer, 0, 0);
            });
            dCtx.globalAlpha = 1;
            if (tCtx) tCtx.globalAlpha = 1;
        }
    }

    _syncCityOverlayLayerState();

    window.drawLayerGrid();

    window.applyStackedTransform();

    if (window.appState?.osmCityData && _activeLayers.has('CityOverlay')) {
        window.renderCityOverlay();
    } else if (window.appState?.osmCityData) {
        // Hidden by the eye: _syncCityOverlayLayerState has set display:none. Keep the
        // canvas and the worker's last picture, so showing it again is a repaint, not a
        // fresh draw of every building (Granada: 24 k footprints).
    } else {
        window._cancelCityRenders?.();
        document.querySelector('#layersStack .osm-overlay')?.remove();
    }
};

/**
 * Draw the Edit map's grids on `#layerGridCanvas`, in screen space (not subject to the CSS
 * zoom/pan transform), all mapped onto the height map's letterbox (appState.demLayout):
 *   - pixel grid (#showPixelGrid): every N height-map pixels;
 *   - straight grid (#showGridlines): straight lines with degree labels on the edges.
 *     Parallels sit where the projection puts them; meridians are an even split of the
 *     frame, which is exact unless the projection bends them;
 *   - true grid (#showRealGrid): real meridians and parallels through the region's
 *     projection (modules/dem/graticule.js), labelled on the map. Where it parts from the
 *     straight grid is the projection's distortion.
 */
window.drawLayerGrid = function drawLayerGrid() {
    const gridCanvas = document.getElementById('layerGridCanvas');
    const stack = document.getElementById('layersStack');
    const yAxis = document.getElementById('layersYAxis');
    const xAxis = document.getElementById('layersXAxis');
    if (!gridCanvas || !stack) return;

    const rect = stackLayoutRect(stack);
    const gw = rect.width;
    const gh = rect.height;
    if (gw === 0 || gh === 0) return;

    // During a projection preview the DEM (and its box) is reloading: grid the preview's frame.
    const preview = projectionPreviewFrame();
    const { demLayout: demLayoutRef } = window.appState || {};
    const bbox = window.appState?.currentDemBbox || preview?.bbox;
    const demDataRef = preview || window.appState?.lastDemData;
    // Only the bounding box is required. The grid used to depend on
    // #layerDemCanvas having non-zero dimensions, but that buffer is only sized
    // while the Dem layer is active, so viewing Sat or Trails on their own left
    // the graticule frozen: drawLayerGrid returned here and _applyGridCSSDelta
    // went on sliding and scaling a stale bitmap through every pan and zoom.
    if (!bbox) return;

    const { scale, offsetX, offsetY } = stackZoom;
    const grid = readGridSettings(document);
    const densityCheck = grid.straight.count;
    const showGrid = grid.straight.on;
    const projection = document.getElementById('paramProjection')?.value || 'none';
    // Independent pixel grid (DEM pixel space, user-set spacing, default 100).
    const pixelGridOn = grid.pixel.on;
    const realGridOn = grid.real.on;
    const realGridColor = grid.real.color;
    const maintainDimensions = document.getElementById('paramMaintainDimensions')?.checked ?? false;
    const pixelGridSpacing = grid.pixel.spacing;
    const pixelGridColor = grid.pixel.color;
    const gridSig = JSON.stringify(grid);
    const newKey = `${bbox.north}|${bbox.south}|${bbox.east}|${bbox.west}|${scale.toFixed(3)}|${Math.round(offsetX / 2)}|${Math.round(offsetY / 2)}|${gw}|${gh}|${_gridPixelMode}|${projection}|${maintainDimensions}|${gridSig}|${demLayoutRef ? `${demLayoutRef.x},${demLayoutRef.y},${demLayoutRef.w},${demLayoutRef.h}` : ''}`;
    if (newKey === _gridCacheKey) return;
    _gridCacheKey = newKey;

    // We're about to re-rasterize the grid at the current stackZoom — clear
    // any interim CSS transform applied during a drag/zoom gesture (see
    // _applyGridCSSDelta) and record this as the new baseline.
    gridCanvas.style.transform = '';
    _gridBakedZoom = { ...stackZoom };

    gridCanvas.width = gw;
    gridCanvas.height = gh;

    const ctx = gridCanvas.getContext('2d');
    ctx.clearRect(0, 0, gw, gh);

    if (yAxis) yAxis.innerHTML = '';
    if (xAxis) xAxis.innerHTML = '';
    // Container extent in device pixels. This was read off #layerDemCanvas, but
    // every layer buffer is sized to the stack rect rather than to the DEM
    // image, so the two were always the same number whenever the DEM was drawn
    // — and this one is also defined when it is not.
    const cw = gw;
    const ch = gh;

    // ── Red pixel grid (independent of the geographic gridlines) ────────────
    // Draws lines every `pixelGridSpacing` DEM pixels, mapped through the same
    // letterbox + zoom transform as everything else, and updates the dims label.
    if (pixelGridOn) {
        const demW = demDataRef?.width || cw;
        const demH = demDataRef?.height || ch;
        const layout = demLayoutRef || { x: 0, y: 0, w: cw, h: ch };
        const toScreenX = (pxCol) => (layout.x + pxCol / demW * layout.w) * scale + offsetX;
        const toScreenY = (pxRow) => (layout.y + pxRow / demH * layout.h) * scale + offsetY;

        ctx.save();
        ctx.strokeStyle = withAlpha(pixelGridColor, grid.pixel.alpha);
        ctx.fillStyle = pixelGridColor;
        ctx.lineWidth = 1.25;
        ctx.font = 'bold 10px monospace';
        ctx.shadowColor = 'rgba(0,0,0,0.7)';
        ctx.shadowBlur = 2;

        for (let col = 0; col <= demW; col += pixelGridSpacing) {
            const x = toScreenX(col);
            if (x < -2 || x > gw + 2) continue;
            ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, gh); ctx.stroke();
            ctx.fillText(`${col}px`, Math.min(x + 3, gw - 34), 11);
        }
        // far edge (full width) if spacing doesn't land on it
        if (demW % pixelGridSpacing !== 0) {
            const xe = toScreenX(demW);
            ctx.beginPath(); ctx.moveTo(xe, 0); ctx.lineTo(xe, gh); ctx.stroke();
        }
        for (let row = 0; row <= demH; row += pixelGridSpacing) {
            const y = toScreenY(row);
            if (y < -2 || y > gh + 2) continue;
            ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(gw, y); ctx.stroke();
            ctx.fillText(`${row}px`, 3, Math.min(y + 11, gh - 3));
        }
        if (demH % pixelGridSpacing !== 0) {
            const ye = toScreenY(demH);
            ctx.beginPath(); ctx.moveTo(0, ye); ctx.lineTo(gw, ye); ctx.stroke();
        }
        ctx.restore();

        const dimsLabel = document.getElementById('pixelGridDimsLabel');
        if (dimsLabel) {
            dimsLabel.textContent = `Pixel grid: ${demW} × ${demH} px  (every ${pixelGridSpacing} px)`;
            dimsLabel.classList.remove('hidden');
        }
    } else {
        const dimsLabel = document.getElementById('pixelGridDimsLabel');
        if (dimsLabel) dimsLabel.classList.add('hidden');
    }

    /** The true grid: real meridians and parallels, clipped to the height map, labelled. */
    function drawTrueGrid() {
        if (!realGridOn) return;
        const layout = demLayoutRef || { x: 0, y: 0, w: cw, h: ch };
        // About eight lines across what is on screen, so zooming in refines the step.
        const span = Math.max(bbox.north - bbox.south, bbox.east - bbox.west) / Math.max(1, scale);
        // Auto: about eight lines across the view. Explicit km or degrees: that step (parallels
        // are exact; meridians use the same degree step).
        const fixed = explicitStepDeg(grid.real.mode, grid.real.value, (bbox.north + bbox.south) / 2);
        const step = fixed ? capStep(fixed.lat, span, 250) : niceDegreeStep(span, 8);
        const { lines } = graticuleLines(bbox, projection, { maintainDimensions, step, segments: 64 });
        const sx = (p) => (layout.x + p.x * layout.w) * scale + offsetX;
        const sy = (p) => (layout.y + p.y * layout.h) * scale + offsetY;
        const left = Math.max(0, layout.x * scale + offsetX);
        const top = Math.max(0, layout.y * scale + offsetY);
        const right = Math.min(gw, (layout.x + layout.w) * scale + offsetX);
        const bottom = Math.min(gh, (layout.y + layout.h) * scale + offsetY);
        if (right <= left || bottom <= top) return;

        ctx.save();
        ctx.beginPath();
        ctx.rect(left, top, right - left, bottom - top);
        ctx.clip();
        ctx.strokeStyle = withAlpha(realGridColor, grid.real.alpha);
        ctx.lineWidth = 1.5;
        for (const l of lines) {
            ctx.beginPath();
            l.pts.forEach((p, i) => (i ? ctx.lineTo(sx(p), sy(p)) : ctx.moveTo(sx(p), sy(p))));
            ctx.stroke();
        }
        // Labels: a meridian at its lowest visible point, a parallel at its leftmost one.
        ctx.font = '600 11px system-ui, sans-serif';
        ctx.lineJoin = 'round';
        ctx.lineWidth = 3;
        ctx.strokeStyle = 'rgba(0, 0, 0, 0.75)';
        ctx.fillStyle = realGridColor;
        const inView = (x, y) => x >= left && x <= right && y >= top && y <= bottom;
        for (const l of lines) {
            let best = null;
            for (const p of l.pts) {
                const x = sx(p), y = sy(p);
                if (!inView(x, y)) continue;
                if (!best || (l.kind === 'meridian' ? y > best.y : x < best.x)) best = { x, y };
            }
            if (!best) continue;
            const w = ctx.measureText(l.label).width;
            const tx = l.kind === 'meridian' ? Math.min(best.x + 3, right - w - 2) : Math.max(best.x + 4, left + 2);
            const ty = l.kind === 'meridian' ? Math.min(best.y - 5, bottom - 5) : Math.max(best.y - 4, top + 12);
            ctx.strokeText(l.label, tx, ty);
            ctx.fillText(l.label, tx, ty);
        }
        ctx.restore();
    }

    if (!showGrid) {
        drawTrueGrid();
        return;
    }
    const gridColor = withAlpha(grid.straight.color, grid.straight.alpha);
    const tickColor = withAlpha(grid.straight.color, Math.min(1, Math.max(0.5, grid.straight.alpha * 2.5)));
    ctx.lineWidth = 1;
    ctx.font = '9px monospace';

    if (_gridPixelMode) {
        // ── Pixel index mode ────────────────────────────────────────────────
        // Axes show DEM pixel indices (0 … width/height) instead of lat/lon.
        // The DEM is letterboxed inside the stack container at demLayout.{x,y,w,h}.
        const demData = demDataRef;
        const demWidth = demData?.width || cw;
        const demHeight = demData?.height || ch;
        const layout = demLayoutRef || { x: 0, y: 0, w: cw, h: ch };

        // pixel p maps to: letterbox origin + fraction-of-image * letterbox size,
        // then scaled/panned by the current zoom transform.
        /** @param {number} px @returns {number} Screen x for pixel column px */
        function pixToScreenX(px) { return (layout.x + px / demWidth * layout.w) * scale + offsetX; }
        /** @param {number} py @returns {number} Screen y for pixel row py */
        function pixToScreenY(py) { return (layout.y + py / demHeight * layout.h) * scale + offsetY; }

        const targetLines = Math.max(2, densityCheck);
        const xInterval = nicePixelInterval(demWidth, targetLines);
        const yInterval = nicePixelInterval(demHeight, targetLines);

        // Vertical grid lines (pixel columns) — pre-compute visible pixel range
        const xFrag = xAxis ? document.createDocumentFragment() : null;
        const visPxStart = Math.max(0, Math.floor(((-2 - offsetX) / scale - layout.x) / layout.w * demWidth / xInterval) * xInterval);
        const visPxEnd = Math.min(demWidth, Math.ceil(((gw + 2 - offsetX) / scale - layout.x) / layout.w * demWidth));
        for (let px = visPxStart; px <= visPxEnd; px += xInterval) {
            const x = pixToScreenX(px);
            if (x < -2 || x > gw + 2) continue;
            if (showGrid) {
                ctx.strokeStyle = gridColor;
                ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, gh); ctx.stroke();
            }
            ctx.strokeStyle = tickColor;
            ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, 6); ctx.stroke();
            ctx.beginPath(); ctx.moveTo(x, gh); ctx.lineTo(x, gh - 6); ctx.stroke();
            if (xFrag) {
                const span = document.createElement('span');
                span.className = 'axis-tick';
                span.style.left = x + 'px';
                span.textContent = String(px);
                xFrag.appendChild(span);
            }
        }
        if (xAxis && xFrag) xAxis.appendChild(xFrag);

        // Horizontal grid lines (pixel rows) — pre-compute visible pixel range
        const yFrag = yAxis ? document.createDocumentFragment() : null;
        const visPyStart = Math.max(0, Math.floor(((-2 - offsetY) / scale - layout.y) / layout.h * demHeight / yInterval) * yInterval);
        const visPyEnd = Math.min(demHeight, Math.ceil(((gh + 2 - offsetY) / scale - layout.y) / layout.h * demHeight));
        for (let py = visPyStart; py <= visPyEnd; py += yInterval) {
            const y = pixToScreenY(py);
            if (y < -2 || y > gh + 2) continue;
            if (showGrid) {
                ctx.strokeStyle = gridColor;
                ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(gw, y); ctx.stroke();
            }
            ctx.strokeStyle = tickColor;
            ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(6, y); ctx.stroke();
            ctx.beginPath(); ctx.moveTo(gw, y); ctx.lineTo(gw - 6, y); ctx.stroke();
            if (yFrag) {
                const span = document.createElement('span');
                span.className = 'axis-tick';
                span.style.top = y + 'px';
                span.textContent = String(py);
                yFrag.appendChild(span);
            }
        }
        if (yAxis && yFrag) yAxis.appendChild(yFrag);

    } else {
        // ── Lat/lon coordinate mode (default) ───────────────────────────────
        // Straight lines on the height map's letterbox. A parallel's height comes from the
        // projection (every projection here maps a latitude to one row); a meridian is the
        // even split of the frame. The true grid draws the meridians a projection bends.
        const lonRange = (bbox.east - bbox.west) || 1;
        const latRange = (bbox.north - bbox.south) || 1;
        const layout = demLayoutRef || { x: 0, y: 0, w: cw, h: ch };
        const at = projectedFrac(bbox, projection, maintainDimensions);

        /** @param {number} lon @returns {number} Canvas x */
        const lonToX = (lon) => (layout.x + (lon - bbox.west) / lonRange * layout.w) * scale + offsetX;
        /** @param {number} lat @returns {number} Canvas y */
        const latToY = (lat) => (layout.y + at(lat, bbox.west).y * layout.h) * scale + offsetY;

        const pxPerLon = (layout.w * scale) / lonRange;
        const pxPerLat = (layout.h * scale) / latRange;

        const targetLines = Math.max(2, densityCheck);
        // Auto: a nice step for the requested line count. Km / degrees: the user's step, widened
        // only if it would draw more than a few hundred lines.
        const fixed = explicitStepDeg(grid.straight.mode, grid.straight.value, (bbox.north + bbox.south) / 2);
        const lonInterval = fixed ? capStep(fixed.lon, gw / pxPerLon) : niceGeoInterval(gw, pxPerLon, targetLines);
        const latInterval = fixed ? capStep(fixed.lat, gh / pxPerLat) : niceGeoInterval(gh, pxPerLat, targetLines);

        // Longitude (vertical) grid lines — batch label insertions via DocumentFragment
        const xFrag = xAxis ? document.createDocumentFragment() : null;
        const lonStart = Math.ceil((bbox.west - 1e-9) / lonInterval) * lonInterval;
        for (let lon = lonStart; lon <= bbox.east + 1e-9; lon = Math.round((lon + lonInterval) * 1e8) / 1e8) {
            const x = lonToX(lon);
            if (x < -2 || x > gw + 2) continue;
            ctx.strokeStyle = gridColor;
            ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, gh); ctx.stroke();
            ctx.strokeStyle = tickColor;
            ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, 6); ctx.stroke();
            ctx.beginPath(); ctx.moveTo(x, gh); ctx.lineTo(x, gh - 6); ctx.stroke();
            if (xFrag) {
                const span = document.createElement('span');
                span.className = 'axis-tick';
                span.style.left = x + 'px';
                span.textContent = formatCoord(lon, false, lonInterval);
                xFrag.appendChild(span);
            }
        }
        if (xAxis && xFrag) xAxis.appendChild(xFrag);

        // Latitude (horizontal) grid lines — batch label insertions via DocumentFragment
        const yFrag = yAxis ? document.createDocumentFragment() : null;
        const latStart = Math.ceil((bbox.south - 1e-9) / latInterval) * latInterval;
        for (let lat = latStart; lat <= bbox.north + 1e-9; lat = Math.round((lat + latInterval) * 1e8) / 1e8) {
            const y = latToY(lat);
            if (y < -2 || y > gh + 2) continue;
            ctx.strokeStyle = gridColor;
            ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(gw, y); ctx.stroke();
            ctx.strokeStyle = tickColor;
            ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(6, y); ctx.stroke();
            ctx.beginPath(); ctx.moveTo(gw, y); ctx.lineTo(gw - 6, y); ctx.stroke();
            if (yFrag) {
                const span = document.createElement('span');
                span.className = 'axis-tick';
                span.style.top = y + 'px';
                span.textContent = formatCoord(lat, true, latInterval);
                yFrag.appendChild(span);
            }
        }
        if (yAxis && yFrag) yAxis.appendChild(yFrag);
    }

    drawTrueGrid();
    if (yAxis) yAxis.style.height = gh + 'px';
};

// Track last zoom scale at which city overlay was re-rendered (for LOD threshold)
let _cityOverlayLastScale = 1;
let _cityOverlayDebounceTimer = null;

/**
 * Apply the current stackZoom transform (translate + scale) as CSS to the
 * layer canvases, then redraw the grid at screen resolution.
 *
 * Performance: the city overlay canvas is also CSS-transformed for smooth visual
 * during continuous zoom/pan.  A full canvas re-render is only triggered when:
 *   - zoom scale changes by more than 15% (LOD road-width update), or
 *   - 300 ms after the last zoom/pan event settles.
 * This avoids re-rendering thousands of buildings on every wheel tick.
 */
window.applyStackedTransform = function applyStackedTransform() {
    const xfm = `translate(${stackZoom.offsetX}px, ${stackZoom.offsetY}px) scale(${stackZoom.scale})`;
    _applyTransformCSS(xfm);
    window.drawLayerGrid();
    window.drawRiverLines?.();       // screen-space like the grid: redrawn at the new zoom

    // Schedule city re-render only when needed
    if (window.appState?.osmCityData && _activeLayers.has('CityOverlay') && typeof window.renderCityOverlay === 'function') {
        const scaleChange = Math.abs(stackZoom.scale - _cityOverlayLastScale) / _cityOverlayLastScale;
        if (scaleChange > 0.15) {
            // Significant zoom jump (LOD change) — render immediately
            clearTimeout(_cityOverlayDebounceTimer);
            _cityOverlayLastScale = stackZoom.scale;
            window.renderCityOverlay();
        } else {
            // Small incremental scroll — debounce, render after zoom settles
            clearTimeout(_cityOverlayDebounceTimer);
            _cityOverlayDebounceTimer = setTimeout(() => {
                _cityOverlayLastScale = stackZoom.scale;
                window.renderCityOverlay();
            }, 300);
        }
    }
};

/**
 * Attach wheel-zoom and mouse-drag-pan listeners to the stacked layers container.
 * Also adds a hover tooltip showing elevation and coordinates.
 * Guards against double-initialisation with stackZoomInitialized.
 */
window.enableStackedZoomPan = function enableStackedZoomPan() {
    const stack = document.getElementById('layersStack');
    if (!stack || stackZoomInitialized) return;
    stackZoomInitialized = true;
    _cachedDemCanvas = document.getElementById('layerDemCanvas');

    let isPanning = false;
    let startX, startY;
    restoreViewRotation();

    stack.classList.add('stack-cursor-grab', 'stack-overflow-hidden');

    // Tooltip for pixel elevation / coordinates
    let stackTooltip = document.createElement('div');
    stackTooltip.id = 'stackTooltip';
    stackTooltip.className = 'stack-tooltip hidden';
    document.body.appendChild(stackTooltip);

    // Lightweight CSS-only pan (called on every mousemove tick) — no expensive
    // grid re-rasterization, but _applyTransformCSS also nudges the grid
    // canvas's own CSS transform (see _applyGridCSSDelta) so it visibly
    // follows the drag instead of sitting frozen until mouseup.
    function _applyCSSTransformOnly() {
        const xfm = `translate(${stackZoom.offsetX}px, ${stackZoom.offsetY}px) scale(${stackZoom.scale})`;
        _applyTransformCSS(xfm);
    }

    stack.addEventListener('mousemove', (e) => {
        if (isPanning) {
            const pt = stackPoint(e, stack);   // rotation undone: pan follows the pointer on screen
            stackZoom.offsetX = pt.x - startX;
            stackZoom.offsetY = pt.y - startY;
            _applyCSSTransformOnly();  // CSS only — grid redraws on mouseup
            stackTooltip.classList.add('hidden');
            return;
        }

        const demCanvas = _cachedDemCanvas;
        const { lastDemData, demLayout, currentDemBbox } = window.appState || {};
        if (!demCanvas || !lastDemData) { stackTooltip.classList.add('hidden'); return; }

        const { x: mouseX, y: mouseY } = stackPoint(e, stack);
        // Undo zoom/pan to get position in unscaled container space
        const canvasX = (mouseX - stackZoom.offsetX) / stackZoom.scale;
        const canvasY = (mouseY - stackZoom.offsetY) / stackZoom.scale;
        // Normalize relative to the letterboxed DEM rect, not the full container
        const layout = demLayout || { x: 0, y: 0, w: demCanvas.width, h: demCanvas.height };
        const normX = (canvasX - layout.x) / layout.w;
        const normY = (canvasY - layout.y) / layout.h;

        if (normX < 0 || normX > 1 || normY < 0 || normY > 1) {
            stackTooltip.classList.add('hidden');
            return;
        }

        const { width, height, values } = lastDemData;
        const pixelX = Math.min(Math.floor(normX * width), width - 1);
        const pixelY = Math.min(Math.floor(normY * height), height - 1);
        const idx = pixelY * width + pixelX;

        if (idx >= 0 && idx < values.length) {
            const elevation = values[idx];
            let lat = '', lon = '';
            const bbox = currentDemBbox;
            if (bbox) {
                lat = (bbox.north - normY * (bbox.north - bbox.south)).toFixed(4);
                lon = (bbox.west + normX * (bbox.east - bbox.west)).toFixed(4);
            }
            stackTooltip.innerHTML = `
                <b>Elevation:</b> ${elevation.toFixed(1)}m<br>
                <b>Pixel:</b> (${pixelX}, ${pixelY})<br>
                ${lat ? `<b>Lat:</b> ${lat}° <b>Lon:</b> ${lon}°` : ''}
            `;
            stackTooltip.classList.remove('hidden');
            stackTooltip.style.left = (e.clientX + 15) + 'px';
            stackTooltip.style.top = (e.clientY + 15) + 'px';
        } else {
            stackTooltip.classList.add('hidden');
        }
    });

    stack.addEventListener('mouseleave', () => {
        isPanning = false;
        stack.classList.remove('stack-cursor-grabbing');
        stack.classList.add('stack-cursor-grab');
        stackTooltip.classList.add('hidden');
    });

    stack.addEventListener('dblclick', () => {
        stackZoom = { scale: 1, offsetX: 0, offsetY: 0 };
        window.applyStackedTransform();
        stack.classList.remove('stack-cursor-grabbing');
        stack.classList.add('stack-cursor-grab');
    });

    stack.addEventListener('mousedown', (e) => {
        if (e.button === 0) {
            isPanning = true;
            const pt = stackPoint(e, stack);
            startX = pt.x - stackZoom.offsetX;
            startY = pt.y - stackZoom.offsetY;
            stack.classList.remove('stack-cursor-grab');
            stack.classList.add('stack-cursor-grabbing');
            stackTooltip.classList.add('hidden');
        }
    });

    stack.addEventListener('mouseup', () => {
        if (isPanning) {
            isPanning = false;
            window.applyStackedTransform();  // Full redraw (grid + city overlay) once pan ends
        }
        stack.classList.remove('stack-cursor-grabbing');
        stack.classList.add('stack-cursor-grab');
    });

    stack.addEventListener('wheel', (e) => {
        e.preventDefault();
        const { x: mouseX, y: mouseY } = stackPoint(e, stack);
        const zoomFactor = e.deltaY > 0 ? 0.9 : 1.1;
        const newScale = Math.max(0.5, Math.min(5, stackZoom.scale * zoomFactor));
        const scaleChange = newScale / stackZoom.scale;
        stackZoom.offsetX = mouseX - (mouseX - stackZoom.offsetX) * scaleChange;
        stackZoom.offsetY = mouseY - (mouseY - stackZoom.offsetY) * scaleChange;
        stackZoom.scale = newScale;
        window.applyStackedTransform();
    });
};

// Listen for STACKED_UPDATE events (replaces scattered direct calls)
window.events?.on(window.EV?.STACKED_UPDATE, () => window.updateStackedLayers());
