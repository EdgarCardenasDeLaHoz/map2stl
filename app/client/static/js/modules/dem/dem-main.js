// ============================================================
// DEM MAIN — modules/dem/dem-main.js
// Handles main DEM loading, canvas rendering, DEM empty-state,
// workflow stepper, print dimensions, bed optimizer, and
// satellite image loading.
//
// All functions exposed on window.*
// Closure vars accessed via window.appState.* or window.get*()/set*() getters.
// ============================================================

'use strict';

import { finiteRange } from './dem-stats.js';
import { selectedDemSource } from './dem-source.js';
import { settleProjectionPreview } from './projection-preview.js';
import { isDemResponseCurrent } from './projection-switch.js';
import { parseBedSize } from '../export/print-scale.js';
import { DEM_CANVAS_SELECTOR, GEO_M_PER_DEG_LAT, GEO_M_PER_DEG_LON } from '../core/constants.js';
import { buildColorLUT, decodeDemValues, decodeSatValues, emitStackUpdate, getBboxCoords, getProjectionParams, layerResolution, setLayerStatus, showErrInEl } from '../core/ui-helpers.js';
import { EV, events } from '../core/events.js';
import { showToast } from '../core/ui-helpers.js';
import { api } from '../core/api.js';
import { setBboxInputValues, syncBboxMiniMap } from '../../vue/composables/useBboxEditor';
import { drawColorbar, drawHistogram, enableZoomAndPan, renderSatelliteCanvas, updateAxesOverlay } from './dem-loader.js';
import { drawGridlinesOverlay } from './dem-gridlines.js';
import { getLayerSourceCanvases } from '../layers/stacked-layers.js';
import { renderCityOnDEM } from '../layers/city-render.js';
import { loadCityData } from '../layers/city-overlay.js';
import { loadEsaLandCover } from '../layers/water-mask.js';
import { _setExportButtonsEnabled } from '../export/export-handlers.js';
import { _readBuildParams } from '../export/viewer/preview.js';
import { loadServerDefaults } from '../ui/presets.js';
import { switchDemSubtab } from '../ui/view-management.js';
import { getBoundingBox } from '../core/app-accessors.js';
import { clearLayerCache } from '../layers/layer-cache.js';

// Colormap LUT cache — keyed by colormap name; rebuilt only on first use per colormap.
const _lutCache = new Map();

/** Invalidate LUT cache entries. Pass a colormap name to drop one entry, or omit to clear all. */
export const _invalidateLutCache = (colormap) => {
    if (colormap) _lutCache.delete(colormap);
    else _lutCache.clear();
};

/** True for both plain Array and typed arrays (Float32Array, etc.) */
const _isArrayLike = (v) => Array.isArray(v) || ArrayBuffer.isView(v);

// Delegate to shared helpers from ui-helpers.js (loaded before this module).
const _getBboxCoords = (...a) => getBboxCoords(...a);
const _showErr = (...a) => showErrInEl(...a);

// ---------------------------------------------------------------------------
// Off-thread DEM rendering worker (Plan A)
// ---------------------------------------------------------------------------

// Lazy-initialised singleton. null = not yet created; false = unavailable.
let _demWorker = null;
let _demWorkerOk = null;   // null = untested, true = ok, false = failed
let _demWorkerGen = 0;     // incremented each call; stale responses are discarded

/** Map from gen → { canvas, ctx } for pending worker renders. */
const _demWorkerPending = new Map();

function _getDemWorker() {
    if (_demWorkerOk === false) return null;
    if (_demWorker) return _demWorker;
    try {
        _demWorker = new Worker('/static/js/workers/dem-render-worker.js');
        _demWorker.onmessage = _onDemWorkerMessage;
        _demWorker.onerror = () => { _demWorkerOk = false; _demWorker = null; };
        _demWorkerOk = true;
    } catch (_e) {
        _demWorkerOk = false;
        _demWorker = null;
    }
    return _demWorker;
}

function _onDemWorkerMessage({ data }) {
    const { type, gen, pixels, width, height, message } = data;
    const pending = _demWorkerPending.get(gen);
    _demWorkerPending.delete(gen);
    if (!pending) return;  // stale — discard
    // Painted (or failed): a projection preview may hand over to this canvas now. Checked
    // here as well as on the redraw below, which a hidden tab never runs (rAF).
    delete pending.canvas.dataset.pending;
    const sources = getLayerSourceCanvases();
    if (sources) settleProjectionPreview(sources);

    if (type === 'error') {
        console.warn('[dem-render-worker] error:', message);
        return;
    }

    const { ctx } = pending;
    ctx.putImageData(new ImageData(pixels, width, height), 0, 0);
    // The Edit stack copies this canvas: redraw it now that the pixels are in. Without
    // this, a region with no later layer update (the Amazon: no city data) kept an
    // empty terrain view (2026-10-03).
    emitStackUpdate();
}

// ---------------------------------------------------------------------------
// _applyDemResult — post-fetch DEM rendering pipeline
// ---------------------------------------------------------------------------

/**
 * Render a successful DEM API response to the canvas and update all dependent UI.
 * Called by loadDEM after a successful fetch. Not exposed on window.*.
 *
 * @param {Object} data            - Parsed API response with dem_values, dimensions, etc.
 * @param {number} north/south/east/west - Bbox bounds for the loaded DEM
 */
function _applyDemResult(data, north, south, east, west) {
    let demVals = decodeDemValues(data);
    let h = Number(data.dimensions[0]);
    let w = Number(data.dimensions[1]);

    // Handle nested arrays (legacy plain-array path only)
    if (Array.isArray(demVals) && demVals.length && Array.isArray(demVals[0])) {
        h = demVals.length;
        w = demVals[0].length;
        demVals = demVals.flat();
    }

    const colormap = document.getElementById('demColormap').value;
    // The server sends the range; scan the values only when it did not (one pass, no copy).
    const hasRange = data.min_elevation !== undefined && data.max_elevation !== undefined;
    const calc = hasRange ? null : finiteRange(demVals);
    const vmin = data.min_elevation !== undefined ? data.min_elevation : (calc.count ? calc.min : 0);
    const vmax = data.max_elevation !== undefined ? data.max_elevation : (calc.count ? calc.max : 1);

    // Store bounding box for gridlines
    window.appState.currentDemBbox = { north, south, east, west };

    // A freshly-fetched DEM invalidates any previously-applied composite and
    // any browser-side edit — export must not ship stale values against new
    // terrain. Say so, since a projection change reloads the DEM too.
    if (window.appState) {
        if (window.appState._newCompositeApplied) {
            showToast('DEM reloaded - the applied composite was cleared. '
                + 'Apply it again to include it in the model.', 'warning', 6000);
        }
        window.appState._newCompositeApplied = false;
        window.appState.demValuesEdited = false;
        // The last preview was built from the previous DEM. Drop it so export
        // stays disabled until the Extrude view rebuilds from this one.
        if (window.appState.generatedModelData) {
            window.appState.generatedModelData = null;
            _setExportButtonsEnabled(false);
        }
    }

    // Render DEM canvas — projection applied server-side, no client warp needed
    const canvas = renderDEMCanvas(demVals, w, h, colormap, vmin, vmax);
    const container = document.getElementById('demImage');
    container.innerHTML = '';
    container.appendChild(canvas);
    canvas.classList.add('dem-canvas-responsive');
    container.classList.add('dem-container-relative');

    // Update overlays
    updateAxesOverlay(window.appState.currentDemBbox);
    drawColorbar(vmin, vmax, colormap);
    // Next task: the histogram is a 1M-value pass the first paint does not need.
    setTimeout(() => drawHistogram(demVals), 0);

    // Draw gridlines after canvas is appended and sized
    requestAnimationFrame(() => drawGridlinesOverlay('demImage'));

    // Update stacked layers view
    emitStackUpdate();

    // Populate bbox fine-tune inputs
    setBboxInputValues(north, south, east, west);
    const elevRange = document.getElementById('bboxElevRange');
    if (elevRange) elevRange.textContent = `${Math.round(vmax)} m`;
    const elevMin = document.getElementById('bboxElevMin');
    if (elevMin) elevMin.textContent = `${Math.round(vmin)} m`;

    // Sync mini-map rectangle to new bbox
    syncBboxMiniMap();

    // Update rescale inputs with current values
    document.getElementById('rescaleMin').value = Math.floor(vmin);
    document.getElementById('rescaleMax').value = Math.ceil(vmax);

    // Handle landuse/satellite data if available
    const landuseContainer = document.getElementById('demLanduse');
    const landuseWrapper = document.querySelector('.dem-landuse-container');
    if ((data.sat_values_b64 || data.sat_values) && data.sat_dimensions && data.sat_available) {
        const sat_h = data.sat_dimensions[0];
        const sat_w = data.sat_dimensions[1];
        const satCanvas = renderSatelliteCanvas(decodeSatValues(data), sat_w, sat_h);
        if (landuseContainer && satCanvas) {
            landuseContainer.innerHTML = '';
            landuseContainer.appendChild(satCanvas);
        }
        landuseWrapper?.classList.remove('hidden');
    } else {
        landuseWrapper?.classList.add('hidden');
    }

    // Enable zoom/pan on new canvas
    enableZoomAndPan(canvas);

    // Store bbox on lastDemData for physical dimensions calculation
    if (window.appState.lastDemData) window.appState.lastDemData.bbox = { north, south, east, west };

    // Pre-projection grid size, reported by the DEM endpoint. Layers that have to
    // align with the DEM (composite's city raster) must be rasterized at this size
    // and projected once; passing the projected size back to the server projects
    // the data a second time. Absent when no projection was applied.
    if (window.appState.lastDemData) {
        window.appState.lastDemData.sourceDimensions =
            Array.isArray(data.source_dimensions) ? data.source_dimensions : null;
    }

    // Cities: refresh city overlay on DEM canvas after reload
    if (window.appState?.osmCityData) requestAnimationFrame(() => renderCityOnDEM());

    // Auto-load city data if any city layer toggle is enabled and region is small enough
    const _anyLayerOn = ['cityLayerBuildings', 'cityLayerRoads', 'cityLayerWaterways']
        .some(id => document.getElementById(id)?.checked);
    if (_anyLayerOn && !window.appState?.osmCityData && typeof loadCityData === 'function') {
        loadCityData();
    }

    // Update print dimensions panel (Extrude tab)
    updatePrintDimensions();

    const clipOn = document.getElementById('paramClipNans')?.checked ? 'on' : 'off';
    const dimsText = `${h}x${w}`;
    showToast(
        `DEM loaded (${vmin.toFixed(0)}m - ${vmax.toFixed(0)}m, ${dimsText}, clip:${clipOn})`,
        'success',
    );
}

// ---------------------------------------------------------------------------
// loadDEM
// ---------------------------------------------------------------------------

/**
 * Main DEM loader. Fetches DEM data from /api/terrain/dem for the current bbox,
 * renders to canvas with colormap and projection, draws histogram and colorbar,
 * stores result in appState.lastDemData, and updates stacked layers.
 * Exported through loadDEM() below, which also records the newest call's promise.
 * @param {boolean} [highRes=false] - Use 600px dim instead of the form value
 * @returns {Promise<void>}
 */
async function _loadDEM(highRes = false) {
    // Abort any in-flight DEM request before starting a new one
    if (loadDEM._controller) {
        loadDEM._controller.abort();
    }
    loadDEM._controller = new AbortController();
    const signal = loadDEM._controller.signal;

    const boundingBox = getBoundingBox();
    const selectedRegion = window.appState.selectedRegion;

    const coords = _getBboxCoords(boundingBox, selectedRegion);
    if (!coords) {
        document.getElementById('demImage').innerHTML = '<p>Please select a region or draw a bounding box first.</p>';
        showToast('Please select a region first', 'warning');
        return;
    }
    const { north, south, east, west } = coords;

    const demSource = selectedDemSource();
    const p = window.appState.demParams;
    const proj = getProjectionParams();

    const dim = highRes ? 600 : parseInt(document.getElementById('paramDim').value, 10) || 600;

    const params = new URLSearchParams({
        north, south, east, west,
        dim,
        depth_scale: p.depthScale,
        water_scale: p.waterScale,
        subtract_water: p.subtractWater,
        dataset: 'esa',
        projection: proj.projection,
        maintain_dimensions: proj.maintainDimensions,
        clip_valid_region: proj.clipValidRegion,
    });
    // Absent when no source is known: the server then uses its own default.
    if (demSource) params.append('dem_source', demSource);

    // Record exactly what we asked for. Export sends these settings back so the
    // server can reconstruct the DEM cache key and read the array off disk
    // instead of receiving it over the wire. It must be a snapshot of this
    // request, not a re-read of the form: `highRes` overrides the form's dim,
    // and the user can edit any of these controls between loading a DEM and
    // exporting it. Re-reading the DOM at export time was what produced the
    // "Missing DEM data" cache misses. Only committed on success, below.
    const requestedDemSettings = {
        bbox: { north, south, east, west },
        dem: {
            dim,
            dem_source: demSource,
            projection: proj.projection,
            depth_scale: p.depthScale,
            water_scale: p.waterScale,
            subtract_water: p.subtractWater,
            maintain_dimensions: proj.maintainDimensions,
            clip_valid_region: proj.clipValidRegion,
            show_sat: false,
        },
    };

    // Clear DEM cache before loading new DEM
    clearLayerCache();
    window.appState.demSampling = null;
    // While loading, show spinner/canvas area and hide the empty-state message.
    _setDemEmptyState(false);

    // Update layer status
    setLayerStatus('dem', 'loading');

    // Show loading indicator and clear old DEM
    const demImageContainer = document.getElementById('demImage');
    demImageContainer.innerHTML = `<div class="loading"><span class="spinner"></span>Loading DEM... <button class="dem-cancel-btn">✕ Cancel</button></div>`;
    demImageContainer.querySelector('.dem-cancel-btn')
        .addEventListener('click', () => loadDEM._controller?.abort());
    showToast('Loading DEM data...', 'info');

    try {
        const { data, error: loadErr } = await api.dem.load(params, signal);
        if (signal.aborted) return;  // intentional cancellation — not an error
        // Another region (or box) was picked while this request ran: its response must not
        // become the loaded DEM, or every layer that reacts to lastDemData runs for the old
        // box with the new region's settings (isDemResponseCurrent).
        if (!isDemResponseCurrent({ north, south, east, west },
            _getBboxCoords(getBoundingBox(), window.appState.selectedRegion))) {
            if (loadDEM._controller?.signal === signal) setLayerStatus('dem', 'empty');
            return;
        }
        if (loadErr) {
            console.error('Failed to load /api/terrain/dem:', loadErr);
            _showErr('demImage', loadErr);
            setLayerStatus('dem', 'error');
            showToast('Failed to load DEM: ' + loadErr, 'error');
            return;
        }

        if (data.error) {
            _showErr('demImage', data.error);
            setLayerStatus('dem', 'error');
            showToast('Failed to load DEM: ' + data.error, 'error');
            return;
        }

        // Track bbox and update status
        window.appState.layerBboxes.dem = { north, south, east, west };
        // dem_id names the exact grid the server returned; export sends it back
        // so the server never has to re-derive the cache key (core/dem/dem_store.py).
        window.appState.lastDemRequest = { ...requestedDemSettings, dem_id: data.dem_id };
        // Native resolution vs the returned grid, for DemSamplingInfo.vue.
        window.appState.demSampling = data.source_resolution || null;
        setLayerStatus('dem', 'loaded');

        // The server flags DEMs that came back with no real relief (the source
        // had no coverage for this bbox — e.g. a continent-scale region on the
        // local SRTM tiles). Warn the user instead of showing a flat map that
        // then fails to export. Record it so export/preview can react too.
        window.appState.lastDemEmpty = !!data.dem_empty;
        if (data.dem_empty) {
            const msg = data.dem_warning ||
                'No elevation data covers this region.';
            // The layer technically loaded (a flat array), so leave the status
            // as 'loaded'; the toast carries the actionable warning.
            showToast(msg + ' (See 🩺 Diagnostics or 🔑 Keys.)', 'warning', 9000);
        }
        // The chosen dataset cannot cover an area this large; the server used a coarser one.
        if (data.source_note) showToast(data.source_note, 'info', 8000);

        // Client-side rendering of DEM data
        if ((data.dem_values || data.dem_values_b64) && data.dimensions) {
            _applyDemResult(data, north, south, east, west);
        } else {
            document.getElementById('demImage').innerHTML = '<p>No DEM data available</p>';
            setLayerStatus('dem', 'error');
            showToast('No DEM data available', 'warning');
        }
    } catch (error) {
        if (error.name === 'AbortError') {
            document.getElementById('demImage').innerHTML = '<p>DEM load cancelled.</p>';
            setLayerStatus('dem', 'empty');
            return;
        }
        console.error('Error loading DEM:', error);
        console.error('Error stack:', error.stack);
        _showErr('demImage', `Failed to load DEM: ${error.message || error}`);
        setLayerStatus('dem', 'error');
        showToast('Failed to load DEM', 'error');
    }
}

// The newest call's promise, beside its AbortController: a projection switch whose request a
// newer loadDEM aborted waits on this one instead (projection-switch.js awaitNewestDemLoad).
export function loadDEM(highRes = false) {
    const run = _loadDEM(highRes);
    loadDEM._promise = run;
    return run;
}

// ---------------------------------------------------------------------------
// renderDEMCanvas
// ---------------------------------------------------------------------------

/** What the last state-updating render announced: re-announce only when it changes. */
let _announced = null;

/**
 * Render elevation values to a canvas element using a colour lookup table.
 * A new DEM (values array, size or display range differ from the last announced one)
 * is stored in appState.lastDemData, announced (DEM_LOADED, model auto-rebuild) and its
 * layer status updated; drawing the same DEM again (recolour, resize) only updates the
 * colormap. The bbox and source size carry over while the grid size is unchanged. Unless
 * `skipStateUpdate` is set, for callers (mesh heightmap preview/registration)
 * that only want the colorized canvas and must not clobber the real DEM's
 * lastDemData/curveData/workflow state with their own unrelated raster.
 * @param {number[]} values - Flat array of elevation values (row-major)
 * @param {number} width - Canvas width in pixels
 * @param {number} height - Canvas height in pixels
 * @param {string} colormap - Colormap name ('terrain','viridis','jet','rainbow','hot','gray')
 * @param {number} [vmin] - Minimum value for colour mapping
 * @param {number} [vmax] - Maximum value for colour mapping
 * @param {{skipStateUpdate?: boolean}} [opts] - set skipStateUpdate to render
 *   a canvas without touching appState.lastDemData/curveData/workflow/layer status
 * @returns {HTMLCanvasElement} The rendered canvas element
 */
export function renderDEMCanvas(values, width, height, colormap, vmin, vmax, opts = {}) {
    if (!opts.skipStateUpdate) {
        const prev = window.appState.lastDemData;
        const a = _announced;
        const sameDem = !!a && a.values === values && a.width === width && a.height === height;
        if (sameDem && a.vmin === vmin && a.vmax === vmax) {
            // A recolour or a resize frame: the same DEM, drawn again. Re-announcing it
            // (DEM_LOADED, model rebuild, a fresh lastDemData without bbox /
            // sourceDimensions) refetched empty layers, rebuilt the model and projected
            // the composite's city raster twice (audit 2026-10-05).
            if (prev && prev.values === values) prev.colormap = colormap;
        } else {
            _announced = { values, width, height, vmin, vmax };
            // Same grid (a curve or composite apply): keep where it is and its source size.
            const keep = prev && prev.width === width && prev.height === height
                ? { bbox: prev.bbox, sourceDimensions: prev.sourceDimensions } : {};
            const lastDemData = { ...keep, values: _isArrayLike(values) ? values : [],
                                  width, height, colormap, vmin, vmax };
            window.appState.lastDemData = lastDemData;

            _setDemEmptyState(false);
            _updateWorkflowStepper();

            // Notify curve-editor.js (and any other listeners) that a new DEM is loaded.
            events.emit(EV.DEM_LOADED, vmin, vmax);
            // (model-viewer.js rebuilds the 3D model on DEM_LOADED if the Extrude view is open.)
            window.appState.curveDataVmin = vmin;
            window.appState.curveDataVmax = vmax;

            // Track DEM layer bbox
            const currentDemBbox = window.appState.currentDemBbox;
            if (currentDemBbox) {
                window.appState.layerBboxes.dem = { ...currentDemBbox };
                setLayerStatus('dem', 'loaded');
            }
        }
    }

    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    canvas.style.maxWidth = '100%';
    canvas.classList.add('dem-canvas-responsive');
    const ctx = canvas.getContext('2d');

    const flat = _isArrayLike(values) ? values : [];
    const len = flat.length;

    // Find min/max
    let calcMin = Infinity, calcMax = -Infinity;
    for (let i = 0; i < len; i++) {
        const v = flat[i];
        if (Number.isFinite(v)) {
            if (v < calcMin) calcMin = v;
            if (v > calcMax) calcMax = v;
        }
    }
    if (calcMin === Infinity) calcMin = 0;
    if (calcMax === -Infinity) calcMax = 1;

    const min = (typeof vmin === 'number') ? vmin : calcMin;
    const max = (typeof vmax === 'number') ? vmax : calcMax;
    const range = (max - min) || 1;
    const invRange = 1 / range;

    // Pre-compute colour lookup table (cached by colormap name)
    if (!_lutCache.has(colormap)) {
        _lutCache.set(colormap, buildColorLUT(colormap));
    }
    const colorLUT = _lutCache.get(colormap);

    // Attempt off-thread rendering via dem-render-worker.js
    const worker = _getDemWorker();
    if (worker) {
        const gen = ++_demWorkerGen;
        // Clone the LUT before transferring so the cache entry remains valid.
        const lutCopy = colorLUT.slice();
        // Always copy values to a fresh Float32Array before transferring its
        // buffer — the original `flat` may alias lastDemData.values.
        const flatValues = new Float32Array(flat);
        _demWorkerPending.set(gen, { canvas, ctx });
        canvas.dataset.pending = '1';   // blank until the worker answers (projection-preview.js)
        worker.postMessage(
            { gen, values: flatValues, width, height, lut: lutCopy, vmin: min, vmax: max },
            [flatValues.buffer, lutCopy.buffer],
        );
        // Return the canvas immediately — pixels are filled asynchronously.
        return canvas;
    }

    // Sync fallback — runs when Worker API is unavailable.
    const img = new ImageData(width, height);
    const data = img.data;
    const total = width * height;
    for (let i = 0; i < total; i++) {
        const val = (i < len) ? flat[i] : NaN;
        const idx = i << 2;

        if (Number.isFinite(val)) {
            const t = (val - min) * invRange;
            const tClamped = t < 0 ? 0 : (t > 1 ? 1 : t);
            const lutIdx = (tClamped * 1023 + 0.5 | 0) * 3;
            data[idx] = colorLUT[lutIdx];
            data[idx + 1] = colorLUT[lutIdx + 1];
            data[idx + 2] = colorLUT[lutIdx + 2];
            data[idx + 3] = 255;
        } else {
            data[idx] = data[idx + 1] = data[idx + 2] = data[idx + 3] = 0;
        }
    }
    ctx.putImageData(img, 0, 0);

    return canvas;
}

// ---------------------------------------------------------------------------
// _setDemEmptyState
// ---------------------------------------------------------------------------

/**
 * Show or hide the DEM empty state and layers container.
 * @param {boolean} isEmpty
 */
export function _setDemEmptyState(isEmpty) {
    const emptyEl = document.getElementById('demEmptyState');
    const layersEl = document.getElementById('layersContainer');

    // Never show the empty-state message if a DEM canvas is already present.
    const hasDemCanvas = !!document.querySelector(`#demImage ${DEM_CANVAS_SELECTOR}`)
        || ((document.getElementById('layerDemCanvas')?.width || 0) > 0);
    if (isEmpty && hasDemCanvas) {
        if (emptyEl) emptyEl.classList.add('hidden');
        return;
    }

    if (emptyEl) emptyEl.classList.toggle('hidden', !isEmpty);
    if (layersEl) layersEl.classList.toggle('hidden', isEmpty);

    // Guard against a broken subtab state where every render pane is hidden.
    if (!isEmpty) {
        const layersHidden = document.getElementById('layersContainer')?.classList.contains('hidden') ?? true;
        const compareHidden = document.getElementById('compareInlineContainer')?.classList.contains('hidden') ?? true;
        const combinedHidden = document.getElementById('combinedContainer')?.classList.contains('hidden') ?? true;
        if (layersHidden && compareHidden && combinedHidden) {
            switchDemSubtab(window.appState?.activeDemSubtab || 'layers');
        }
    }
}

// ---------------------------------------------------------------------------
// _updateWorkflowStepper
// ---------------------------------------------------------------------------

/**
 * The three pipeline stages, named once.
 *
 * The header tabs and the hint below them used to use two different
 * vocabularies for the same three steps — the tabs said "Explore › Edit ›
 * Extrude" while the hint said "Select region › Load DEM › Generate model",
 * so the instruction never named the control it was telling you to click.
 * The hint now leads with the tab name and follows with the action.
 */
const WORKFLOW_STEPS = [
    { tabId: 'tabExplore', tab: 'Explore', action: 'select a region' },
    { tabId: 'tabEdit', tab: 'Edit', action: 'load the DEM' },
    { tabId: 'tabExtrude', tab: 'Extrude', action: 'build the model' },
];

/**
 * Update the workflow stepper in the header.
 * Three steps: (1) region selected, (2) DEM loaded, (3) model generated.
 */
export function _updateWorkflowStepper() {
    const step1Done = !!window.appState.selectedRegion;
    const step2Done = !!window.appState.lastDemData;
    const step3Done = !!window.appState.generatedModelData;

    const done = [step1Done, step2Done, step3Done];
    WORKFLOW_STEPS.forEach((step, i) => {
        document.getElementById(step.tabId)?.classList.toggle('step-done', done[i]);
    });

    // The first not-yet-done step is the one to act on; earlier steps are done,
    // later ones are not reachable yet. -1 once everything is done.
    const activeIndex = done.indexOf(false);

    // This used to render a hint row under the tab strip, which repeated the
    // strip's own three labels and cost 28px of map height on every screen.
    // The wording now rides on each tab as its tooltip, and the step to act
    // on is marked with a class rather than a duplicate line of text.
    WORKFLOW_STEPS.forEach((step, i) => {
        const tab = document.getElementById(step.tabId);
        if (!tab) return;
        tab.classList.toggle('step-next', !done[i] && i === activeIndex);
        tab.title = done[i]
            ? `${step.tab} — done`
            : `${step.tab} — ${step.action}`;
    });
}

// ---------------------------------------------------------------------------
// updatePrintDimensions
// ---------------------------------------------------------------------------

/**
 * Update the physical dimensions panel in the Extrude tab.
 * Calculates real-world bbox area, print footprint in mm, map scale,
 * model height, and bed fit. Pure JS — no backend call needed.
 */
export function updatePrintDimensions() {
    const panel = document.getElementById('printDimensions');
    if (!panel) return;  // Extrude tab not mounted yet — nothing to update
    const lastDemData = window.appState.lastDemData;
    if (!lastDemData || !lastDemData.width || !lastDemData.height) {
        panel.classList.add('hidden');
        return;
    }

    // Use projected canvas dimensions — projection can change aspect ratio (e.g. lambert)
    const demCanvas = document.querySelector(`#demImage ${DEM_CANVAS_SELECTOR}`);
    const gridW = demCanvas?.width || lastDemData.width;
    const gridH = demCanvas?.height || lastDemData.height;
    const bp = _readBuildParams() || {};
    const mmPerPx = bp.mm_per_pixel ?? 1.0;
    // The built preview's z_max is the printed height, base included (export.py
    // terrain_stage). Before a preview exists, estimate: fit height × exaggeration +
    // base, which is only right in fit-to-height mode (true scale is usually lower).
    const baseH = bp.base_height ?? 0;
    const zMax = window.appState?.generatedModelData?.zMaxMm;
    const totalH = Number.isFinite(zMax)
        ? +zMax.toFixed(1)
        : +((bp.model_height ?? 30) * (bp.exaggeration ?? 1) + baseH).toFixed(1);
    const modelH = +(totalH - baseH).toFixed(1);
    const footW = Math.round(gridW * mmPerPx);
    const footH = Math.round(gridH * mmPerPx);

    document.getElementById('dimFootprint').textContent = `${footW} × ${footH} mm`;
    document.getElementById('dimHeight').textContent = `${totalH} mm (${modelH} terrain + ${baseH} base)`;

    const selectedRegion = window.appState.selectedRegion;
    const bbox = lastDemData.bbox || (selectedRegion ? {
        north: selectedRegion.north, south: selectedRegion.south,
        east: selectedRegion.east, west: selectedRegion.west
    } : null);

    if (bbox) {
        const midLat = (bbox.north + bbox.south) / 2;
        const latCos = Math.cos(midLat * Math.PI / 180);
        const realW_m = Math.abs(bbox.east - bbox.west) * GEO_M_PER_DEG_LON * latCos;
        const realH_m = Math.abs(bbox.north - bbox.south) * GEO_M_PER_DEG_LAT;
        const realW_km = realW_m / 1000;
        const realH_km = realH_m / 1000;

        document.getElementById('dimRealArea').textContent =
            `${realW_km.toFixed(1)} × ${realH_km.toFixed(1)} km`;

        const scale = Math.round(realW_m / (footW / 1000));
        document.getElementById('dimScale').textContent = `1 : ${scale.toLocaleString()}`;

        const beds = [
            { name: 'Ender 220', w: 220, h: 220 },
            { name: 'Prusa 250', w: 250, h: 210 },
            { name: 'Bambu 256', w: 256, h: 256 },
            { name: 'Bambu 350', w: 350, h: 350 },
        ];
        const fitting = beds.filter(b => footW <= b.w && footH <= b.h);
        const fitRow = document.getElementById('dimBedFitRow');
        const fitText = document.getElementById('dimBedFitText');
        if (fitting.length > 0) {
            fitText.textContent = '✓ ' + fitting.map(b => b.name).join(', ');
            fitRow.classList.add('fit-row-ok');
            fitRow.classList.remove('fit-row-warn');
        } else {
            fitText.textContent = '⚠ exceeds standard beds';
            fitRow.classList.add('fit-row-warn');
            fitRow.classList.remove('fit-row-ok');
        }
    } else {
        document.getElementById('dimRealArea').textContent = '—';
        document.getElementById('dimScale').textContent = '—';
        document.getElementById('dimBedFitText').textContent = '—';
    }

    panel.classList.remove('hidden');

    // Bed optimizer
    _updateBedOptimizer(bbox);
}

// ---------------------------------------------------------------------------
// _updateBedOptimizer
// ---------------------------------------------------------------------------

/**
 * Compute the recommended resolution and print scale for the selected printer bed.
 * @param {Object|null} bbox - {north, south, east, west} or null
 */
export function _updateBedOptimizer(bbox) {
    const resultEl = document.getElementById('bedOptimizerResult');
    if (!resultEl || !bbox) return;

    const { w: bedW, h: bedH } = parseBedSize(
        document.getElementById('bedSizeSelect')?.value,
        document.getElementById('bedCustomW')?.value,
        document.getElementById('bedCustomH')?.value,
    );

    const midLat = (bbox.north + bbox.south) / 2;
    const latCos = Math.cos(midLat * Math.PI / 180);
    const realW_m = Math.abs(bbox.east - bbox.west) * GEO_M_PER_DEG_LON * latCos;
    const realH_m = Math.abs(bbox.north - bbox.south) * GEO_M_PER_DEG_LAT;

    const aspectRatio = realW_m / realH_m;
    let printW, printH;
    if (aspectRatio >= bedW / bedH) {
        printW = bedW; printH = bedW / aspectRatio;
    } else {
        printH = bedH; printW = bedH * aspectRatio;
    }

    const scale = Math.round(realW_m / (printW / 1000));
    const pieces = (printW > bedW || printH > bedH) ? Math.ceil(printW / bedW) * Math.ceil(printH / bedH) : 1;
    const recRes = Math.min(600, Math.max(100, Math.round(printW / 0.5 / 100) * 100));

    let html = `<b>Fit to ${bedW}×${bedH} mm bed:</b><br>`;
    html += `Print size: ${printW.toFixed(0)} × ${printH.toFixed(0)} mm<br>`;
    html += `Scale: 1 : ${scale.toLocaleString()}<br>`;
    html += `Recommended resolution: ${recRes}×${recRes}<br>`;
    if (pieces > 1) {
        html += `<span style="color:#e67e22;">⚠ ${printW.toFixed(0)}×${printH.toFixed(0)} mm exceeds bed — needs ${pieces}-piece puzzle</span>`;
    } else {
        html += `<span style="color:#52b788;">✓ Fits bed with ${(bedW - printW).toFixed(0)}×${(bedH - printH).toFixed(0)} mm margin</span>`;
    }
    resultEl.innerHTML = html;
}

// ---------------------------------------------------------------------------
// loadSatelliteImage
// ---------------------------------------------------------------------------

let _satelliteRGBAbortController = null;

/**
 * ESA land cover. Older name kept for its callers: it routes through the
 * dedicated loader (water-mask.js::loadEsaLandCover) so the auto-load and the
 * manual "Load ESA Land Cover" use identical settings and cannot race.
 * @returns {Promise<void>}
 */
export async function loadSatelliteImage() {
    return await loadEsaLandCover();
}

// ---------------------------------------------------------------------------
// loadSatelliteRGBImage — fetch real satellite tiles from ESRI WMTS
// ---------------------------------------------------------------------------

/**
 * Fetch real satellite imagery from /api/terrain/satellite (ESRI World Imagery).
 * Renders the base64 JPEG to a source canvas stored on appState.satImgSourceCanvas,
 * then triggers a stacked layers update.
 * @param {{dim?: number}} [opts] - `dim` overrides the resolution control (the 3D
 *   viewer's satellite drape asks for the DEM's own resolution or more).
 * @returns {Promise<void>}
 */
export async function loadSatelliteRGBImage(opts = {}) {
    if (_satelliteRGBAbortController) _satelliteRGBAbortController.abort();
    _satelliteRGBAbortController = new AbortController();
    const signal = _satelliteRGBAbortController.signal;

    const boundingBox = getBoundingBox();
    const selectedRegion = window.appState.selectedRegion;

    const coords = _getBboxCoords(boundingBox, selectedRegion);
    if (!coords) {
        showToast('Please select a region or draw a bounding box first.', 'warning');
        return;
    }
    const { north, south, east, west } = coords;

    const dim = opts.dim || layerResolution('satImgResolution');
    const satProj = getProjectionParams();
    const params = new URLSearchParams({
        north, south, east, west, dim,
        projection: satProj.projection,
        maintain_dimensions: satProj.maintainDimensions,
        clip_valid_region: satProj.clipValidRegion,
    });

    showToast('Loading satellite imagery...', 'info');

    try {
        const { data, error: satImgErr } = await api.dem.satellite(params, signal);
        if (satImgErr) throw new Error(satImgErr);

        // Draw the JPEG into a canvas, apply projection, and store as source
        const bbox = window.appState?.currentDemBbox || { north, south, east, west };
        await new Promise((resolve, reject) => {
            const img = new Image();
            img.onload = () => {
                const raw = document.createElement('canvas');
                raw.width = img.naturalWidth;
                raw.height = img.naturalHeight;
                raw.getContext('2d').drawImage(img, 0, 0);
                // `dimensions` ([h, w], as for the DEM) is the size the server built:
                // flag a decoded image of another size (it would misalign with the DEM).
                const [dh, dw] = data.dimensions || [];
                if (dh && (dh !== img.naturalHeight || dw !== img.naturalWidth)) {
                    console.warn(`Satellite image is ${img.naturalWidth}x${img.naturalHeight}, server said ${dw}x${dh}`);
                }
                window.appState._satImgRawCanvas = raw;
                window.appState._satImgBbox = bbox;
                window.appState.satImgSourceCanvas = raw;
                resolve();
            };
            img.onerror = reject;
            img.src = `data:image/jpeg;base64,${data.image}`;
        });

        events.emit(EV.STACKED_UPDATE);
        showToast('Satellite imagery loaded', 'success');
    } catch (err) {
        if (err.name === 'AbortError' || signal.aborted) return;
        console.error('loadSatelliteRGBImage error:', err);
        showToast(`Satellite load failed: ${err.message}`, 'error');
    }
}

// ---------------------------------------------------------------------------
// DEM source list
// ---------------------------------------------------------------------------

/**
 * Fill #paramDemSource from GET /api/terrain/sources.
 *
 * The option list used to be hardcoded in the template, which meant it drifted
 * from the server: `h5_local` was never listed, so the local SRTM3 store was
 * unreachable from the UI, and OpenTopography entries stayed selectable even
 * with no API key configured. The server already reports both the full list and
 * per-source `available` flags, so ask it.
 *
 * Falls back to leaving the markup's options in place if the call fails —
 * a stale list beats an empty one.
 */
/** Sources listed first in #paramDemSource; everything else is under "More sources". */
const PRIMARY_DEM_SOURCES = new Set(['COP_AWS', 'h5_local', 'SRTMGL1', 'COP30']);

export async function populateDemSources(attempt = 0) {
    // The select is rendered by the Vue bundle, which may mount after
    // DOMContentLoaded. Retry briefly rather than silently doing nothing.
    await loadServerDefaults();
    const select = document.getElementById('paramDemSource');
    if (!select) {
        if (attempt < 20) setTimeout(() => populateDemSources(attempt + 1), 100);
        return;
    }

    const { data, error } = await api.dem.sources();
    if (error || !data?.sources?.length) {
        console.warn('Could not load DEM source list; keeping built-in options:', error);
        return;
    }

    // Preserve whatever was already chosen (a preset, saved region settings or
    // the user may have set it first). Until one has, the markup's first option
    // is only a placeholder, so the server's default_source (SRTM 30 m with an
    // OpenTopography key, else the local store) takes its place.
    if (!select.dataset.demSourceListener) {
        select.dataset.demSourceListener = '1';
        select.addEventListener('change', () => { select.dataset.demSourceChosen = '1'; });
    }
    const previous = select.dataset.demSourceChosen ? select.value : (window.appState.defaults?.dem?.dem_source || data.default_source || select.value);
    select.innerHTML = '';
    // The common sources lead; the rest go under a "More sources" group so the
    // list reads as a choice of three. Option values are unchanged, so nothing
    // that reads or sets #paramDemSource notices the grouping.
    const more = document.createElement('optgroup');
    more.label = 'More sources';
    for (const src of data.sources) {
        const opt = document.createElement('option');
        opt.value = src.id;
        opt.textContent = src.available
            ? src.label
            : `${src.label} (unavailable)`;
        // Unavailable sources stay visible but unselectable, so the reason a
        // source is missing is discoverable rather than silent.
        opt.disabled = !src.available;
        if (src.note) opt.title = src.note;
        (PRIMARY_DEM_SOURCES.has(src.id) ? select : more).appendChild(opt);
    }
    if (more.children.length) select.appendChild(more);
    if (previous && select.querySelector(`option[value="${CSS.escape(previous)}"]:not(:disabled)`)) {
        select.value = previous;
    } else {
        // Rebuilding the option list leaves the browser on index 0 whether or
        // not that option is disabled — disabled only blocks the *user* from
        // picking it, never a programmatic or default selection. With `local`
        // first and unavailable, the select therefore read "local" and every
        // fetch came back flat. Land on the first source that actually works.
        const firstUsable = select.querySelector('option:not(:disabled)');
        if (firstUsable) select.value = firstUsable.value;
    }

    const warn = document.getElementById('demSourceApiKeyWarning');
    if (warn) warn.style.display = data.opentopo_api_key_configured ? 'none' : '';
}

// ---------------------------------------------------------------------------
// DOMContentLoaded: initialise empty state and workflow stepper
// ---------------------------------------------------------------------------

document.addEventListener('DOMContentLoaded', () => {
    _setExportButtonsEnabled(false);
    _setDemEmptyState(true);
    _updateWorkflowStepper();
    populateDemSources();

    // Wire appState callbacks so other modules (e.g., presets.js) can trigger them
    window.appState._updateWorkflowStepper = _updateWorkflowStepper;
});
