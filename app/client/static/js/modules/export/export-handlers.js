/**
 * modules/export-handlers.js — Model generation and file export handlers.
 *
 * Imported by main.js and the event listeners / Vue components that start an export.
 *
 * Public API (named exports):
 *   _setExportButtonsEnabled(enabled) — toggle export button states
 *   downloadSTL()                     — POST to /api/export/stl → download
 *   downloadModel(format)             — POST to /api/export/{format} → download
 *   downloadCrossSection()            — POST to /api/export/crosssection → download
 *   downloadFitTest()                 — POST to /api/export/fit-test → puzzle fit-test STL
 *   cancelExport()                    — abandon the in-flight export (client-side)
 *   runPreflight(format)              — POST /api/export/preflight with the body the
 *                                       'city' / 'puzzle' export would send → {data, error}
 *   runSplitForView()                 — Pieces view: start the job the Download button would
 *                                       start (same body), poll it, fetch /api/export/pieces/{id}
 *                                       and show it (viewer/pieces.js::showPieces). Progress as window
 *                                       events 'pieces-progress' {pct, message}, result as
 *                                       'pieces-loaded' {pieces, bodyKey, ms} / 'pieces-failed'
 *                                       {message}. The finished task is remembered with its body;
 *                                       Download reuses it when the body is unchanged.
 *   splitBodyKey()                    — short key of the body the Download button would send now
 *                                       (compare with a loaded 'pieces-loaded' bodyKey: stale)
 *   splitTask()                       — {taskId, bodyKey} of the finished split task (the Print view
 *                                       slices it), or null
 *   cancelSplitForView()              — abandon a Split now in flight
 *
 * External dependencies:
 *   window.appState.lastDemData
 *   window.appState.selectedRegion
 *   window.appState.generatedModelData  (written here, read by _updateWorkflowStepper)
 *   window.appState._updateWorkflowStepper()
 *   window.appState.osmCityData, cityHeightOverrides  (City Model layer_data)
 *   window.appState.osmCityParams  (OSM tolerance / min area / detail the city data
 *                                   was loaded with; sent with the City Model build)
 *   window.appState.cityLandmarkOverrides  (City Model landmark_overrides, F-LANDMARK)
 */

import { buildingsWithOverrides, hasOverrides } from '../layers/building-heights.js';
import { panoramaHeightsParam, withoutSingles } from '../layers/pano-heights.js';
import { cityBuildOsmParams } from '../layers/city-fetch.js';
import { ALHAMBRA_BBOX, bboxIntersects, cityDetailFields, fetchSurveySources, surveyCoverage, surveyCoverageReady } from '../layers/city-detail.js';
import {
    readRiverDepthMm, readVectorRivers, readVectorRiversMinDepthMm,
} from '../layers/hydrology-print.js';
import { FEATURE_SOURCES } from '../layers/composite-spec.js';
import { overridesForBuild } from '../layers/landmark-overrides.js';
import { EXPORT_STALL_TIMEOUT_MS, createStallWatch, exportProgressText } from './export-poll.js';
import { bodyHash } from './pieces-utils.js';
import { selectedDemSource } from '../dem/dem-source.js';
import { parseBedSize } from './print-scale.js';
import { cutFilename, decodeRecipeHeader, getActiveCut, sidecarName, withCut } from './cut-state.js';
import { CITY_COARSE_MAX_DIAG_KM } from '../core/constants.js';
import { getProjectionParams } from '../core/ui-helpers.js';
import { showToast } from '../core/ui-helpers.js';
import { api } from '../core/api.js';
import { haversineDiagKm } from '../core/number-utils.js';
import { cityFullModelRun } from './viewer/city.js';
import { _readBuildParams } from './viewer/preview.js';
import { watchJob } from '../core/job-stream.js';
import { puzzleEdgesFor, showPieces } from './viewer/pieces.js';
import { buildCompositeLayerSpec } from '../layers/composite-dem.js';

// ─────────────────────────────────────────────────────────────────────────────
// Helpers
// ─────────────────────────────────────────────────────────────────────────────

export function _setExportButtonsEnabled(enabled) {
    const ids = ['downloadSTLBtn', 'downloadOBJBtn', 'download3MFBtn',
        'exportCityBtn', 'downloadCrossSectionBtn', 'exportPuzzle3MFBtn', 'modelDownloadBtn'];
    for (const id of ids) {
        const el = document.getElementById(id);
        if (!el) continue;
        el.disabled = !enabled;
        el.style.opacity = enabled ? '' : '0.4';
        el.style.cursor = enabled ? '' : 'not-allowed';
    }
    const emptyEl = document.getElementById('modelEmptyState');
    if (emptyEl) emptyEl.classList.toggle('hidden', enabled);
}

function _triggerDownload(blob, filename) {
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = filename;
    document.body.appendChild(a); a.click();
    window.URL.revokeObjectURL(url); a.remove();
}

function _progressEl() {
    return {
        wrap: document.getElementById('modelProgress'),
        bar: document.getElementById('modelProgressBar'),
        text: document.getElementById('modelProgressText'),
        set(pct, msg) {
            if (this.wrap) this.wrap.classList.remove('hidden');
            if (this.bar) {
                this.bar.style.width = pct + '%';
                // Clear any red left by a previous failed export.
                this.bar.style.backgroundColor = '';
            }
            if (this.text) this.text.textContent = msg;
        },
        done(msg) { this.set(100, msg); setTimeout(() => { if (this.wrap) this.wrap.classList.add('hidden'); }, 1000); },
        /** Show a failure and leave it on screen.
         *
         * This used to auto-hide after 2s, which meant a failed export could
         * erase its own only explanation before the user looked back at the
         * tab. The bar now stays until the next export starts (`set()` clears
         * the red), and the caller also raises a toast.
         */
        error(msg) {
            if (this.wrap) this.wrap.classList.remove('hidden');
            if (this.text) this.text.textContent = msg;
            if (this.bar) { this.bar.style.width = '100%'; this.bar.style.backgroundColor = '#e74c3c'; }
        }
    };
}

function _regionName() {
    const r = window.appState?.selectedRegion;
    return r?.name ? r.name.replace(/[^a-zA-Z0-9]/g, '_') : 'terrain';
}

/** Download file name stem: `<Region>` or, with a cut active, `<Region>_<Cut>` (as the server names it). */
function _fileStem() {
    return cutFilename(_regionName(), getActiveCut());
}

/**
 * Return bbox + DEM settings so the server can look up the cached DEM
 * instead of receiving the full array over the wire.
 *
 * These have to hash to the same cache key the server used when it *wrote*
 * the DEM (see app/server/core/dem/dem_cache.py), so the settings must describe
 * the DEM that is currently loaded — not whatever the form says right now.
 * loadDEM() snapshots its own request into appState.lastDemRequest for
 * exactly this purpose; the DOM read below is only a fallback for DEMs
 * loaded before that snapshot existed, and its defaults are kept in step
 * with DEM_SETTING_DEFAULTS on the server.
 */
export function _demSettings() {
    const snapshot = window.appState?.lastDemRequest;
    const bbox = snapshot?.bbox || window.appState?.currentDemBbox
        || window.appState?.selectedRegion || {};
    const p = window.appState?.demParams || {};
    const proj = getProjectionParams();
    const settings = {
        // Preferred by the server; bbox + dem below are the fallback for a DEM
        // loaded before handles existed, and are still needed by composite exports.
        dem_id: snapshot?.dem_id,
        bbox: {
            north: bbox.north, south: bbox.south,
            east: bbox.east, west: bbox.west,
        },
        dem: snapshot?.dem ? { ...snapshot.dem } : {
            dim: parseInt(document.getElementById('paramDim')?.value, 10) || 600,
            dem_source: selectedDemSource(),
            projection: proj.projection,
            depth_scale: p.depthScale ?? 0.5,
            water_scale: p.waterScale ?? 0.05,
            subtract_water: p.subtractWater ?? true,
            maintain_dimensions: proj.maintainDimensions,
            clip_valid_region: proj.clipValidRegion,
            show_sat: false,
        },
    };
    // Values edited in the browser (elevation curve, imported-mesh blend) exist
    // nowhere on the server, so the only way the model can carry them is to
    // ship the array. That array already contains any applied composite, so
    // it wins over the layer spec below.
    const edited = window.appState?.lastDemData;
    if (window.appState?.demValuesEdited && edited?.values?.length) {
        settings.dem_values = Array.from(edited.values);
        settings.height = edited.height;
        settings.width = edited.width;
        return settings;
    }

    // Composite DEM panel (composite-dem.js). Preferred path: send the layer
    // spec and let the server add and subtract the layers itself, so the mesh
    // and the export are built from the server's arithmetic rather than from
    // an array the browser shipped. The inline values are the fallback for a
    // channel the server cannot build yet (land cover, vegetation, trails) —
    // exporting the spec then would silently drop it. Both carry the terrain
    // stage only: rasterised OSM channels are filtered out here as well as in
    // the builder, since the mesh gets those from the City Model's vector
    // stage (F-ARCH two-stage pipeline).
    if (window.appState?._newCompositeApplied) {
        const spec = window.appState?.compositeLayerSpec
            || buildCompositeLayerSpec();
        const terrainLayers = (spec?.layers || [])
            .filter(l => !FEATURE_SOURCES.includes(l.source));
        if (terrainLayers.length && !spec.unsupported?.length) {
            settings.composite_layers = terrainLayers;
            settings.composite_dim = settings.dem.dim;
        } else {
            if (spec?.unsupported?.length) {
                console.info('[export] composite computed in-browser — no server '
                    + `source for: ${spec.unsupported.join(', ')}`);
            }
            const dem = window.appState?.lastDemData;
            if (dem?.values?.length) {
                settings.dem_values = Array.from(dem.values);
                settings.height = dem.height;
                settings.width = dem.width;
            }
        }
    } else if (document.getElementById('compositeEnabled')?.checked) {
        // Live composite (F-DESIGN, 2026-10-02): with the composite on and every enabled
        // channel buildable by the server (DEM, water, rivers, lakes), the layer spec goes
        // with each preview and export without pressing Apply. The server carves them on
        // the base DEM, so nothing compounds; Apply is still needed for channels it cannot
        // build yet (land cover, vegetation, trails).
        const spec = buildCompositeLayerSpec();
        const terrainLayers = (spec?.layers || []).filter(l => !FEATURE_SOURCES.includes(l.source));
        if (terrainLayers.some(l => l.blend_mode !== 'base') && !spec.unsupported?.length) {
            settings.composite_layers = terrainLayers;
            settings.composite_dim = settings.dem.dim;
        }
    }
    // Rivers and lakes are carved in print mm, not metres: at 30 mm of relief for the
    // Amazon's 9.5 km, a 5 m channel was 0.016 mm deep (2026-10-02).
    if (settings.composite_layers) settings.river_depth_mm = readRiverDepthMm();
    return settings;
}

/**
 * The export request: exactly what the last successful preview was built
 * from. This used to take four fields from the preview and the rest from the
 * live form, so a file could mix two different models.
 */
function _exportParams() {
    const md = window.appState?.generatedModelData;
    const params = {
        ...(md?.demSettings || _demSettings()),
        ...(md?.buildParams || _readBuildParams() || {}),
        name: _regionName(),
    };
    // Smooth river channels: read now, not from the preview. The preview always shows
    // the raster carve, so changing this does not rebuild it.
    if (params.composite_layers) {
        params.vector_rivers = readVectorRivers();
        params.vector_rivers_min_depth_mm = readVectorRiversMinDepthMm();
        if (window.appState) {
            window.appState.vectorRivers = params.vector_rivers;
            window.appState.vectorRiversMinDepthMm = params.vector_rivers_min_depth_mm;
        }
    }
    // F-CUT: `cut` (active item or null) and `region_name`; `region_settings` joins at send time.
    return withCut(params);
}

// Note: the 3D model is built by the Extrude-tab auto-rebuild preview
// (`viewer/preview.js:previewModelIn3D`), which sets
// `appState.generatedModelData` and enables the export buttons. The old
// `generateModelFromTab()` here referenced a removed `#modelResolution`
// element (it always threw) and was never wired to any button — removed.

// ─────────────────────────────────────────────────────────────────────────────
// Async export helper (start → poll → download)
// ─────────────────────────────────────────────────────────────────────────────

// A running export can only be abandoned client-side — the server task has no
// cancel route — so "cancel" means: stop polling, stop waiting, and let the
// orphaned task expire under the normal TTL sweep.
let _exportAbort = null;

/** Stop waiting on the in-flight export. Wired to the progress bar's ✕. */
export function cancelExport() {
    _exportAbort?.abort();
}

function _setCancelVisible(visible) {
    document.getElementById('modelProgressCancel')
        ?.classList.toggle('hidden', !visible);
}

/**
 * City Model: terrain + every enabled OSM layer merged server-side into one solid
 * (city2stl/city_model.py). Layer rows come from the City Model table in
 * ModelContainer.vue; value is a height multiplier for extruded layers and
 * mm above/below the terrain for surface layers.
 */
function _cityLayerSettings() {
    const layers = {};
    document.querySelectorAll('[id^="cityLayer_"][id$="_enabled"]').forEach((box) => {
        const id = box.id.slice('cityLayer_'.length, -'_enabled'.length);
        const mode = document.getElementById(`cityLayer_${id}_mode`)?.value || 'raised';
        const value = parseFloat(document.getElementById(`cityLayer_${id}_value`)?.value);
        // data-auto (Built-up): the server decides, so the request must not say.
        const style = box.dataset?.auto === '1' ? { mode } : { enabled: box.checked, mode };
        if (Number.isFinite(value)) {
            if (mode === 'extrude') style.height_scale = value;
            else style.offset_mm = value;
        }
        layers[id] = style;
    });
    return layers;
}

function _bedMm() {
    const bed = parseBedSize(document.getElementById('bedSizeSelect')?.value,
        document.getElementById('bedCustomW')?.value, document.getElementById('bedCustomH')?.value);
    return [bed.w, bed.h];
}

/**
 * A numeric field value, or `fallback` when it is not a number (or, with
 * `positive`, not above zero). `parseFloat(x) || fallback` also replaced a
 * legitimate 0: a 0 mm clearance was exported as 0.3 mm.
 */
function _numOr(raw, fallback, positive = false) {
    const v = parseFloat(raw);
    return Number.isFinite(v) && (!positive || v > 0) ? v : fallback;
}

/** Tabs per edge from the Joints page (#splitTabsPerEdge): 1, or 2 (the default). */
export function tabsPerEdgeValue() {
    return parseInt(document.getElementById('splitTabsPerEdge')?.value, 10) === 1 ? 1 : 2;
}

/** Knob, engraving and layout options shared by both puzzle routes. */
function _puzzleOptions() {
    const num = (id, fallback) => _numOr(document.getElementById(id)?.value, fallback);
    const shape = document.getElementById('splitKnobShape')?.value || 'notched';
    return {
        // 0 is valid for all three: a 0 knob size means "scale to the piece"
        // (app/server/core/export/puzzle.py), a 0 clearance a press fit.
        knob_width_mm: num('splitKnobWidth', 0),
        knob_depth_mm: num('splitKnobDepth', 0),
        knob_shape: shape,
        // Notched only; the server reads 1..4, the page offers 1 or 2.
        ...(shape === 'notched' ? { tabs_per_edge: tabsPerEdgeValue() } : {}),
        clearance_mm: num('splitClearance', 0.45),
        corner_radius_mm: num('splitCornerRadius', 0.5),
        chamfer_mm: num('splitChamfer', 0.4),
    };
}

/** Request fields of the terrain puzzle (flat names, app/server/core/export/export.py:puzzle_spec). */
function _puzzleExtra() {
    // A 0 x N grid is not a puzzle, so 0 falls back here too.
    const cols = parseInt(document.getElementById('splitCols')?.value, 10) || 3;
    const rows = parseInt(document.getElementById('splitRows')?.value, 10) || 3;
    return {
        split_cols: cols,
        split_rows: rows,
        ..._puzzleOptions(),
        engrave_ids: document.getElementById('puzzleEngrave')?.checked ?? true,
        layout: document.getElementById('puzzleLayout')?.checked ?? false,
        bed_mm: _bedMm(),
        // Cuts dragged in the Extrude preview, if they belong to this grid.
        ...(puzzleEdgesFor(cols, rows) || {}),
    };
}

/** Request fields of the City Model build. */
function _cityExtra() {
    const extra = {
        layers: _cityLayerSettings(),   // buildings height_scale = the "Building height" slider
        bed_mm: _bedMm(),
        // The OSM cache entry the Cities panel loaded (tolerance, min area,
        // detail): without these the server read 0.5 m / 5 m² and refetched.
        ...cityBuildOsmParams(window.appState?.osmCityParams,
            document.getElementById('citySimplifyTolerance')?.value,
            document.getElementById('cityMinArea')?.value),
    };
    // F-DETAIL: roof shapes, survey-lidar trees, Alhambra reference model.
    const detail = cityDetailFields({
        roofShapes: document.getElementById('cityRoofShapes')?.value,
        trees: document.getElementById('cityTrees')?.checked,
        covered: surveyCoverage(window.appState?.selectedRegion, fetchSurveySources) === 'yes',
        alhambra: document.getElementById('cityAlhambra')?.checked,
        alhambraInBox: bboxIntersects(window.appState?.selectedRegion, ALHAMBRA_BBOX),
    });
    extra.roof_shapes = detail.roof_shapes;
    // F-PLINTH: level pads under buildings (server default true).
    extra.level_ground = document.getElementById('cityLevelGround')?.checked ?? true;
    extra.reference_landmarks = detail.reference_landmarks;
    // Trails Display switches decide which trail features are built (server: filter_trail_kinds).
    if (extra.layers.trails) {
        const on = (id) => document.getElementById(id)?.checked ?? true;
        extra.layers.trails = { ...extra.layers.trails, kinds: {
            ski: on('trailsShowSki'), hiking: on('trailsShowHiking'), areas: on('trailsShowAreas') } };
    }
    if (detail.trees) extra.layers.trees = { ...extra.layers.trees, ...detail.trees };
    // Heights edited in the Buildings panel exist only here; send the edited
    // buildings so the server uses them in place of its cached OSM copy.
    const overrides = window.appState?.cityHeightOverrides;
    const buildings = window.appState?.osmCityData?.buildings?.features;
    // Street View heights (Building heights card); single readings switched off stay pinned.
    extra.panorama_heights = panoramaHeightsParam(window.appState?.panoHeights);
    const pano = window.appState?.panoHeights;
    if (extra.layers.buildings?.enabled && buildings?.length && pano?.singles === false && pano.mode !== 'off' && !hasOverrides(overrides)) {
        extra.layer_data = { buildings: withoutSingles(buildings, false, { pin: true }) };
    }
    if (extra.layers.buildings?.enabled && buildings?.length && hasOverrides(overrides)) {
        extra.layer_data = { buildings: withoutSingles(buildingsWithOverrides(buildings, overrides), pano?.singles ?? true, { pin: true }) };
    }
    // Landmarks panel: buildings replaced by an uploaded mesh or a surveyed nDSM.
    const landmarks = overridesForBuild(window.appState?.cityLandmarkOverrides);
    if (extra.layers.buildings?.enabled !== false && landmarks) extra.landmark_overrides = landmarks;
    if (document.getElementById('cityPuzzleEnabled')?.checked) {
        extra.puzzle = {
            piece_mm: _numOr(document.getElementById('cityPieceMm')?.value, 200, true),
            ..._puzzleOptions(),
            engrave: document.getElementById('puzzleEngrave')?.checked ?? true,
            layout: document.getElementById('puzzleLayout')?.checked ?? false,
            bed_mm: extra.bed_mm,
            // The preview draws the City grid only while Split/Puzzle is off.
            ...(document.getElementById('puzzleEnabled')?.checked ? {}
                : puzzleEdgesFor() || {}),
        };
    }
    return extra;
}

/** Terrain jigsaw puzzle: a .zip of OBJ pieces + 3MFs (app/server/core/export/puzzle.py). */
export function exportPuzzle() {
    const extra = _puzzleExtra();
    if (extra.split_cols * extra.split_rows > 64) {
        showToast('Too many pieces (max 64 total)', 'warning');
        return;
    }
    return _asyncExport('puzzle', extra, `${_fileStem()}_puzzle.zip`);
}

export async function exportCityModel() {
    if (!window.appState?.lastDemRequest?.dem_id) {
        showToast('Load the DEM first', 'warning');
        return;
    }
    // _cityExtra reads the survey coverage synchronously: make sure the answer is in.
    await surveyCoverageReady(window.appState?.selectedRegion, fetchSurveySources);
    const extra = _cityExtra();
    // The Extrude viewer may be building this exact model in the background: wait for it,
    // so this build is a model-cache hit rather than a second full build alongside it.
    const running = cityFullModelRun(JSON.stringify({ format: 'city', ..._exportParams(), ...extra }));
    if (running) {
        _progressEl().set(5, 'Finishing the model being built for the 3D view...');
        await running;
    }
    return _asyncExport('city', extra, `${_fileStem()}_city.zip`);
}

/**
 * Pre-flight report for the 'city' or 'puzzle' export: the exact body that
 * export would send, to POST /api/export/preflight (nothing is built).
 * Resolves to {data, error} like every api call.
 */
export async function runPreflight(format = 'city') {
    if (!window.appState?.generatedModelData) {
        return { data: null, error: 'Load a DEM first - the pre-flight uses the model the preview shows.' };
    }
    const extra = format === 'puzzle' ? _puzzleExtra() : _cityExtra();
    return api.export.preflight(withCut({ format, ..._exportParams(), ...extra }, { settings: true }));
}

/** POST /api/export/start with `body`; resolves to the task id. */
async function _startTask(body, signal) {
    const startResp = await fetch('/api/export/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(withCut(body, { settings: true })),   // F-CUT: + region_settings for the recipe
        signal,
    });
    if (!startResp.ok) {
        const err = await startResp.json().catch(() => ({}));
        throw new Error(err.error || err.detail || `Failed to start export (HTTP ${startResp.status})`);
    }
    return (await startResp.json()).task_id;
}

/**
 * Poll a task until it is no longer running; `onTick(status, now)` after every poll. No
 * wall-clock limit (a first city build can take >10 min): keep going while the status changes
 * or the server's heartbeat says the worker is alive; give up after a stall of
 * EXPORT_STALL_TIMEOUT_MS or when the task is gone (export-poll.js). Resolves to the final
 * status; throws on an error status.
 */
async function _pollTaskLoop(task_id, startedAt, signal, onTick) {
    let status = { status: 'running', progress: 0, message: 'Starting...' };
    const watch = createStallWatch(startedAt);
    while (status.status === 'running') {
        await new Promise(r => setTimeout(r, 500));
        if (signal.aborted) throw new DOMException('Cancelled', 'AbortError');
        let pollResp = null;
        try {
            pollResp = await fetch(`/api/export/status/${encodeURIComponent(task_id)}`, { signal });
        } catch (e) {
            if (e.name === 'AbortError') throw e;
            console.warn('[export] status poll failed:', e);   // a blip counts toward the stall
        }
        if (pollResp?.status === 404) {
            throw new Error('The export task is gone (was the server restarted?). '
                + 'Start the export again.');
        }
        const polled = pollResp?.ok ? await pollResp.json().catch(() => null) : null;
        const now = Date.now();
        if (polled) status = polled;
        const { stalled } = watch.observe(polled, now);
        if (stalled) {
            throw new Error(`No progress from the server for `
                + `${Math.round(EXPORT_STALL_TIMEOUT_MS / 60000)} minutes. `
                + 'Check server.log, or try a smaller region or resolution.');
        }
        onTick?.(status, now);
    }
    if (status.status === 'error') throw new Error(status.message || 'Export failed');
    return status;
}

/** An open stream sends nothing while a step holds still; after this long, one status fetch checks the worker's heartbeat. */
const STREAM_IDLE_CHECK_MS = 10000;

/**
 * Follow a task to its end like _pollTaskLoop (same stall rule, same result and errors), but
 * over the job's event stream: `onTick` runs per event. A quiet stream is checked every
 * STREAM_IDLE_CHECK_MS with one status fetch, so the stall watch still sees the heartbeat.
 * Without a usable stream it falls back to _pollTaskLoop.
 */
function _pollTask(task_id, startedAt, signal, onTick) {
    const watch = createStallWatch(startedAt);
    return new Promise((resolve, reject) => {
        let over = false;
        let close = () => {};
        let timer = null;
        let lastSeen = Date.now();
        let checking = false;
        let fell = false;
        const end = (fn, v) => {
            if (over) return;
            over = true;
            clearInterval(timer);
            signal.removeEventListener('abort', onAbort);
            close();
            fn(v);
        };
        const onAbort = () => end(reject, new DOMException('Cancelled', 'AbortError'));
        const see = (status, now) => {
            const { stalled } = watch.observe(status, now);
            if (stalled) {
                return end(reject, new Error(`No progress from the server for `
                    + `${Math.round(EXPORT_STALL_TIMEOUT_MS / 60000)} minutes. `
                    + 'Check server.log, or try a smaller region or resolution.'));
            }
            if (!status) return;
            onTick?.(status, now);
            if (status.status !== 'running') {
                if (status.status === 'error') end(reject, new Error(status.message || 'Export failed'));
                else end(resolve, status);
            }
        };
        if (signal.aborted) return onAbort();
        signal.addEventListener('abort', onAbort, { once: true });
        close = watchJob(task_id, {
            onStatus: (status) => { lastSeen = Date.now(); see(status, lastSeen); },
            fallbackPoll: () => {
                if (over) return;
                fell = true;
                clearInterval(timer);
                _pollTaskLoop(task_id, startedAt, signal, onTick).then(
                    (v) => end(resolve, v), (e) => end(reject, e));
            },
        });
        if (over || fell) return;
        timer = setInterval(async () => {
            const now = Date.now();
            if (checking || now - lastSeen < STREAM_IDLE_CHECK_MS) { see(null, now); return; }
            checking = true;
            try {
                const r = await fetch(`/api/export/status/${encodeURIComponent(task_id)}`, { signal });
                if (over) return;
                if (r.status === 404) {
                    return end(reject, new Error('The export task is gone (was the server restarted?). '
                        + 'Start the export again.'));
                }
                const polled = r.ok ? await r.json().catch(() => null) : null;
                see(polled, Date.now());
            } catch { see(null, Date.now()); } finally { checking = false; }
        }, 1000);
    });
}

// ─────────────────────────────────────────────────────────────────────────────
// Pieces view: the split job, shared with the Download button
// ─────────────────────────────────────────────────────────────────────────────

// The finished split task the Pieces view shows: its id (null once downloaded) and the
// hash of the body that built it.
let _splitTask = { taskId: null, bodyKey: '' };
let _splitAbort = null;

/** The body the Download button sends now for this box: City model, or the terrain puzzle. */
function _splitBody() {
    const city = _isCityBox();
    return city ? { format: 'city', ..._exportParams(), ..._cityExtra() }
        : { format: 'puzzle', ..._exportParams(), ..._puzzleExtra() };
}

/** City-sized boxes (<= CITY_COARSE_MAX_DIAG_KM) download the City model, larger ones the puzzle. */
function _isCityBox() {
    const b = window.appState?.currentDemBbox || window.appState?.selectedRegion;
    if (!b) return false;
    return haversineDiagKm(b.north, b.south, b.east, b.west) <= (CITY_COARSE_MAX_DIAG_KM ?? 25);
}

/** The finished split task the Pieces and Print views use: {taskId, bodyKey}, or null (none, or downloaded). */
export function splitTask() {
    return _splitTask.taskId ? { taskId: _splitTask.taskId, bodyKey: _splitTask.bodyKey } : null;
}

/** Short key of the body Download would send now. */
export function splitBodyKey() {
    return bodyHash(JSON.stringify(_splitBody()));
}

/** The remembered task id when it was built from `body` and is still alive on the server. */
async function _reusableSplitTask(body, signal) {
    if (!_splitTask.taskId || _splitTask.bodyKey !== bodyHash(JSON.stringify(body))) return null;
    try {
        const r = await fetch(`/api/export/status/${encodeURIComponent(_splitTask.taskId)}`, { signal });
        const st = r.ok ? await r.json() : null;
        if (st?.status === 'complete') return _splitTask.taskId;
    } catch (e) {
        if (e.name === 'AbortError') throw e;
    }
    _splitTask = { taskId: null, bodyKey: _splitTask.bodyKey };
    return null;
}

/** Download deletes its task: it cannot be reused, but the pieces on screen stay. */
function _forgetSplitTask(taskId) {
    if (_splitTask.taskId === taskId) _splitTask = { taskId: null, bodyKey: _splitTask.bodyKey };
}

function _emit(type, detail) {
    window.dispatchEvent(new CustomEvent(type, { detail }));
}

export function cancelSplitForView() {
    _splitAbort?.abort();
}

/**
 * Split now (Pieces view): the job the Download button would start, with the same body, then the
 * pieces file shown in the viewer. Resolves to true when the pieces are on screen.
 */
export async function runSplitForView() {
    if (!window.appState?.lastDemRequest?.dem_id) {
        showToast('Load the DEM first', 'warning');
        return false;
    }
    _splitAbort?.abort();
    const abort = new AbortController();
    _splitAbort = abort;
    const startedAt = Date.now();
    _emit('pieces-progress', { pct: 0, message: 'Starting...' });
    try {
        const body = _splitBody();
        if (body.format === 'city') {
            // _cityExtra reads the survey coverage synchronously: make sure the answer is in.
            await surveyCoverageReady(window.appState?.selectedRegion, fetchSurveySources);
            Object.assign(body, _cityExtra());
        }
        const bodyKey = bodyHash(JSON.stringify(body));
        // A model the 3D view is building for this exact request: wait for it (cache hit).
        const running = body.format === 'city' ? cityFullModelRun(JSON.stringify(body)) : null;
        if (running) await running;
        const task_id = await _startTask(body, abort.signal);
        const st = await _pollTask(task_id, startedAt, abort.signal, (s, now) =>
            _emit('pieces-progress', { pct: s.progress, message: exportProgressText(s.message, now - startedAt) }));
        if (!st.pieces) throw new Error('The server built no pieces for these settings.');
        const res = await fetch(`/api/export/pieces/${encodeURIComponent(task_id)}`, { signal: abort.signal });
        if (!res.ok) throw new Error(`Pieces HTTP ${res.status}`);
        const buffer = await res.arrayBuffer();
        const pieces = showPieces(buffer, st.piece_info || null);
        _splitTask = { taskId: task_id, bodyKey };
        _emit('pieces-loaded', { pieces, bodyKey, ms: Date.now() - startedAt });
        return true;
    } catch (e) {
        if (e.name === 'AbortError') { _emit('pieces-failed', { message: 'Cancelled' }); return false; }
        console.error('split for view error:', e);
        _emit('pieces-failed', { message: e.message });
        showToast(`Split failed: ${e.message}`, 'error', 6000);
        return false;
    } finally {
        if (_splitAbort === abort) _splitAbort = null;
    }
}

async function _asyncExport(format, extra = {}, fileName = null) {
    const pr = _progressEl();
    const name = _fileStem();

    _exportAbort?.abort();          // supersede any earlier export
    const abort = new AbortController();
    _exportAbort = abort;
    const startedAt = Date.now();

    pr.set(0, `Starting ${format.toUpperCase()} export...`);
    _setCancelVisible(true);

    try {
        const body = { format, ..._exportParams(), ...extra };
        // The Pieces view may have built exactly this job already: use that task.
        let task_id = await _reusableSplitTask(body, abort.signal);
        if (task_id) {
            pr.set(98, 'Using the pieces already built for the Pieces view...');
        } else {
            task_id = await _startTask(body, abort.signal);
            await _pollTask(task_id, startedAt, abort.signal,
                (st, now) => pr.set(st.progress, exportProgressText(st.message, now - startedAt)));
        }

        // 3. Download the result
        pr.set(98, `Downloading ${format.toUpperCase()}...`);
        const dlResp = await fetch(
            `/api/export/download/${encodeURIComponent(task_id)}`, { signal: abort.signal });
        if (!dlResp.ok) throw new Error('Download failed');

        _forgetSplitTask(task_id);      // the server deletes the task once it is downloaded
        const blob = await dlResp.blob();
        // Grab extra headers for STL quality info
        const isWatertight = dlResp.headers.get('X-Watertight') === 'true';
        const faceCount = dlResp.headers.get('X-Face-Count');

        const savedAs = fileName || `${name}.${format}`;
        _triggerDownload(blob, savedAs);
        // F-CUT: single-file downloads carry their recipe in X-Recipe: save it beside the file
        // (zips hold <name>.json already, a 3MF embeds it too).
        const recipe = decodeRecipeHeader(dlResp.headers.get('X-Recipe'));
        if (recipe && !savedAs.endsWith('.zip')) {
            _triggerDownload(new Blob([JSON.stringify(recipe, null, 2)], { type: 'application/json' }), sidecarName(savedAs));
        }

        // All three formats go through the same repair and send these headers.
        if (faceCount) {
            const faces = `${parseInt(faceCount).toLocaleString()} faces`;
            const quality = isWatertight ? 'watertight' : 'NOT watertight';
            showToast(`${format.toUpperCase()} ready - ${faces}, ${quality}`,
                isWatertight ? 'success' : 'warning', 5000);
        } else {
            showToast(`${format.toUpperCase()} ready`, 'success');
        }
        if (_exportAbort === abort) pr.done('Complete!');
    } catch (e) {
        // A superseded run (a newer export aborted it) must not touch the UI the new run owns.
        if (_exportAbort !== abort) return;
        if (e.name === 'AbortError') {
            pr.set(0, 'Export cancelled.');
            showToast('Export cancelled', 'info');
            return;
        }
        console.error(`${format} export error:`, e);
        // Both surfaces: the bar (persistent, next to the button that failed)
        // and a toast (visible even if the user has switched tabs).
        pr.error(`${format.toUpperCase()} export failed: ${e.message}`);
        showToast(`${format.toUpperCase()} export failed: ${e.message}`, 'error', 6000);
    } finally {
        if (_exportAbort === abort) {
            _setCancelVisible(false);
            _exportAbort = null;
        }
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// Downloads
// ─────────────────────────────────────────────────────────────────────────────

export function downloadSTL() {
    if (!window.appState?.generatedModelData) {
        showToast('Load a DEM first - the 3D preview builds from it, and export needs that preview.', 'warning'); return;
    }
    _asyncExport('stl');
}

export function downloadModel(format) {
    if (!window.appState?.generatedModelData) {
        showToast('Load a DEM first - the 3D preview builds from it, and export needs that preview.', 'warning'); return;
    }
    _asyncExport(format);
}

export function downloadCrossSection() {
    if (!window.appState?.generatedModelData) {
        showToast('Load a DEM first - the 3D preview builds from it, and export needs that preview.', 'warning'); return;
    }
    const cutAxis = document.getElementById('crossSectionAxis')?.value || 'lat';
    const cutValue = parseFloat(document.getElementById('crossSectionValue')?.value);
    if (isNaN(cutValue)) { showToast('Enter a cut coordinate first', 'warning'); return; }
    const thickness = _numOr(document.getElementById('crossSectionThickness')?.value, 5, true);
    const statusEl = document.getElementById('crossSectionStatus');
    if (statusEl) statusEl.textContent = 'Generating…';

    const name = _regionName();

    // The same body as the model export (DEM settings + build fields: mm_per_pixel,
    // z_mode, exaggeration, model/base height, median, sea-level cap), so the server
    // cuts the slab from the heightfield the model was built from. It used to send
    // three heights and no mm/px or vertical mode: the slab came out at 1 mm/px in
    // Fit mode whatever the model used.
    const params = _exportParams();
    fetch('/api/export/crosssection', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            ...params,
            north: params.bbox.north, south: params.bbox.south,
            east: params.bbox.east, west: params.bbox.west,
            cut_axis: cutAxis,
            cut_value: cutValue,
            thickness_mm: thickness,
            name
        })
    })
        .then(response => {
            if (!response.ok) return response.json().then(e => { throw new Error(e.error || 'Cross-section failed'); });
            return response.blob();
        })
        .then(blob => {
            const axis = cutAxis === 'lat' ? `lat${cutValue.toFixed(4)}` : `lon${cutValue.toFixed(4)}`;
            _triggerDownload(blob, `${name}_cross_${axis}.stl`);
            if (statusEl) statusEl.textContent = 'Downloaded.';
            showToast('Cross-section STL ready', 'success');
        })
        .catch(e => {
            console.error('Cross-section error:', e);
            if (statusEl) statusEl.textContent = 'Error: ' + e.message;
            showToast('Cross-section error: ' + e.message, 'error');
        });
}

// ─────────────────────────────────────────────────────────────────────────────
// Expose on window
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Download the puzzle fit-test coupon: one two-piece joint per clearance
 * (0.2 to 0.5 mm), cut with the chosen knob shape. Needs no region.
 */
export async function downloadFitTest() {
    try {
        const resp = await fetch('/api/export/fit-test', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(_puzzleOptions()),
        });
        if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            throw new Error(err.error || `HTTP ${resp.status}`);
        }
        _triggerDownload(await resp.blob(), 'puzzle_fit_test.stl');
        showToast('Fit test ready: print it, then use the clearance that fits', 'success', 5000);
    } catch (e) {
        console.error('Fit test error:', e);
        showToast('Fit test failed: ' + e.message, 'error', 6000);
    }
}

// The City Model export request, as exportCityModel sends it: the viewer builds the same
// one in the background (viewer/city.js::_scheduleFullModel), so a download hits the cache.
export const cityExportBody = () => ({ format: 'city', ..._exportParams(), ..._cityExtra() });
/** Resolves once the selected box's survey coverage is known (model-viewer.js rebuilds then). */
export const citySurveyCoverageReady = () => surveyCoverageReady(window.appState?.selectedRegion, fetchSurveySources);
