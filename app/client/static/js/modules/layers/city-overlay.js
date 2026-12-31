/**
 * modules/layers/city-overlay.js — OSM/city data overlay for the stacked layers view.
 *
 * Imported by main.js before app.js, so its window.* functions exist when
 * app.js runs its DOMContentLoaded handler.
 *
 * Shared state is read from / written to window.appState (set up by app.js):
 *   window.appState.selectedRegion   — currently selected region object
 *   window.appState.currentDemBbox   — bounding box of the currently rendered DEM
 *   window.appState.osmCityData      — last fetched OSM feature collections
 *   window.appState.haversineDiagKm  — bbox diagonal distance helper
 *
 * Performance notes:
 *   Buildings are batched into ALPHA_BUCKETS opacity groups so ctx.globalAlpha is
 *   set once per bucket rather than once per feature (~8 vs ~3000 state changes).
 *   Roads are batched by rounded lineWidth for the same reason.
 *   Both render functions are debounced through requestAnimationFrame.
 *
 * Render functions (renderCityOverlay, renderCityOnDEM) and raster helpers
 * (loadCityRaster, _updateCitiesLoadButton)
 * live in city-render.js, which must be loaded immediately after this file.
 *
 * loadCityData() runs the fetch as a background job (POST /api/cities/start, see
 * city-fetch.js) and mirrors its status into appState.cityFetch for
 * CityFetchProgress.vue; window.cancelCityFetch() stops it.
 */

import {
    cityPanelOsmParams, coarseBuildingsMode, coarseFetchFields, modelMmPerM, runCityFetch, summarizeCityFetch,
} from './city-fetch.js';
import { roofShapesValue } from './city-detail.js';
import { panoramaHeightsParam, withoutSingles } from './pano-heights.js';
import { currentRotation, stackPoint } from './view-rotation.js';
import { lccParameters, projectedFrac } from '../dem/graticule.js';
import { CITY_COARSE_MAX_DIAG_KM, CITY_MAX_DIAG_KM } from '../core/constants.js';
import { getLayerColormap } from '../core/ui-helpers.js';
import { showToast } from '../core/ui-helpers.js';
import { api } from '../core/api.js';

const ALPHA_BUCKETS = 8;   // number of opacity bands for building height shading
const PATH_CHUNK = 32;      // footprints per canvas path: one huge path is slow to build (see _drawCityCanvas)

// ---------------------------------------------------------------------------
// PERF1 — shared output object for geoToPx so every call reuses one allocation
// instead of creating a new [x, y] array per vertex.
// Callers must read _pt.x / _pt.y immediately and never store the reference.
// ---------------------------------------------------------------------------
const _pt = { x: 0, y: 0 };

// ---------------------------------------------------------------------------
// PERF6 Part A — per-layer OffscreenCanvas cache.
//
// Each of the three city layers (buildings, roads, waterways) is rendered
// to its own OffscreenCanvas and cached independently.  Toggling a layer only
// re-composites (4 drawImage blits) without re-drawing anything.  Only the
// specific layer whose data or canvas layout changed is re-rendered.
//
// Two cache sets: one for the stacked-layers view, one for the DEM canvas view.
// Invalidated by _invalidateCityCache() (data change) or by cache-key mismatch
// (canvas resize / bbox change / projection change).
// ---------------------------------------------------------------------------
const _LAYER_NAMES = ['waterways', 'buildings', 'roads'];

/** Maps layer name → the DOM toggle checkbox ID for that layer. */
const _LAYER_TOGGLES = {
    buildings:     'cityLayerBuildings',
    roads:         'cityLayerRoads',
    waterways:     'cityLayerWaterways',
};

function _makeLayerCache() {
    return Object.fromEntries(_LAYER_NAMES.map(n => [n, { canvas: null, key: '' }]));
}

let _cityDataVersion = 0;   // incremented every time osmCityData changes
let _cityDataAbortController = null;  // abort controller for loadCityData
const _stackLayer    = _makeLayerCache();  // per-layer offscreen cache for stacked view
const _demLayer      = _makeLayerCache();  // per-layer offscreen cache for DEM view

/** null = untested, true = OffscreenCanvas available, false = not available */
let _offscreenOk = null;

// ---------------------------------------------------------------------------
// Shared render state object — city-render.js reads/writes these through
// window._cityRenderState so module-scoped variables stay encapsulated.
// ---------------------------------------------------------------------------
export const _cityRenderState = {
    get offscreenOk()      { return _offscreenOk; },
    set offscreenOk(v)     { _offscreenOk = v; },
    get stackLayer()       { return _stackLayer; },
    get demLayer()         { return _demLayer; },
    get LAYER_NAMES()      { return _LAYER_NAMES; },
    get LAYER_TOGGLES()    { return _LAYER_TOGGLES; },
    get cityDataVersion()  { return _cityDataVersion; },
};

/**
 * Bump the data version and invalidate all per-layer caches.
 * Call after loading new city data so the next render re-draws all layers.
 */
window._invalidateCityCache = function () {
    _cityDataVersion++;
    for (const obj of Object.values(_stackLayer)) { obj.canvas = null; obj.key = ''; }
    for (const obj of Object.values(_demLayer))   { obj.canvas = null; obj.key = ''; }
};

/**
 * Serialise a cache key from the parameters that affect pixel output.
 * PERF2: invZ removed — CSS transform handles intermediate zoom frames.
 * The cache is only invalidated when the actual pixel layout or data changes,
 * not on every zoom step.
 */
function _makeCacheKey(version, W, H, bboxKey) {
    const proj = document.getElementById('paramProjection')?.value || 'none';
    return `${version}|${W}|${H}|${bboxKey}|${proj}`;
}

// Expose for city-render.js
window._makeCacheKey = _makeCacheKey;

/**
 * Build a projection-aware geoToPx function.
 * Maps (lat, lon) → writes result into the shared _pt object (PERF1).
 * Caller MUST read _pt.x / _pt.y immediately after the call and never store
 * the returned reference, since _pt is overwritten by the next call.
 *
 * @param {number} north/south/east/west  – bbox bounds
 * @param {number} canvasX/Y             – top-left of the drawing rect within the canvas
 * @param {number} canvasW/H             – size of the drawing rect
 * @returns {function(lat:number, lon:number): typeof _pt}
 */
function _buildGeoToPx(north, south, east, west, canvasX, canvasY, canvasW, canvasH) {
    const latRange   = north - south;
    const lonRange   = east  - west;
    const projection = document.getElementById('paramProjection')?.value || 'none';
    const toRad      = d => d * Math.PI / 180;
    const mercYfn    = l => Math.log(Math.tan(Math.PI / 4 + toRad(Math.max(-85, Math.min(85, l))) / 2));
    const mercN      = mercYfn(north), mercS = mercYfn(south), mercRange = mercN - mercS;
    // Match backend maintain_dimensions projection math used by geo2stl/projections.py.
    // For cosine/equidistant, backend scales each output row by cos(lat)/avg_cos.
    const avgCos     = (() => {
        const rows = Math.max(2, Math.round(canvasH));
        let sum = 0;
        for (let i = 0; i < rows; i++) {
            const t = i / (rows - 1);
            const lat = north - t * latRange;
            sum += Math.cos(toRad(lat));
        }
        return sum / rows;
    })();
    const sinNorth   = Math.sin(toRad(north));
    const sinSouth   = Math.sin(toRad(south));
    const sinRange   = sinNorth - sinSouth;
    const centerLon  = (east + west) / 2;
    // laea / lcc: bounding-rectangle raster of the projected bbox (graticule.js). lcc is
    // equidistant where its cone is undefined, as on the server.
    const bboxObj    = { north, south, east, west };
    const conicFrac  = (projection === 'laea' || (projection === 'lcc' && lccParameters(bboxObj)))
        ? projectedFrac(bboxObj, projection) : null;

    return function geoToPx(lat, lon) {
        const xLin = (lon - west) / lonRange;
        const yLin = (north - lat) / latRange;
        let xFrac, yFrac;
        switch (projection) {
            case 'mercator':
                xFrac = xLin;
                yFrac = mercRange > 1e-10 ? (mercN - mercYfn(lat)) / mercRange : yLin;
                break;
            case 'laea':
            case 'lcc': {
                if (conicFrac) {
                    const f = conicFrac(lat, lon);
                    xFrac = f.x;
                    yFrac = f.y;
                    break;
                }
                // lcc without a cone: equidistant
                const rowCos = Math.cos(toRad(lat));
                const scale = avgCos > 1e-10 ? (rowCos / avgCos) : 1;
                xFrac = (1 - scale) / 2 + xLin * scale;
                yFrac = yLin;
                break;
            }
            case 'cosine':
            case 'equidistant': {
                const rowCos = Math.cos(toRad(lat));
                const scale = avgCos > 1e-10 ? (rowCos / avgCos) : 1;
                xFrac = (1 - scale) / 2 + xLin * scale;
                yFrac = yLin;
                break;
            }
            case 'lambert': {
                xFrac = xLin;
                const sinLat = Math.sin(toRad(lat));
                yFrac = Math.abs(sinRange) > 1e-10 ? (sinNorth - sinLat) / sinRange : yLin;
                break;
            }
            case 'sinusoidal': {
                const rowCos = Math.cos(toRad(lat));
                xFrac = 0.5 + ((lon - centerLon) / lonRange) * rowCos;
                yFrac = yLin;
                break;
            }
            default:
                xFrac = xLin;
                yFrac = yLin;
        }
        xFrac = Math.max(0, Math.min(1, xFrac));
        yFrac = Math.max(0, Math.min(1, yFrac));
        // PERF1: write into shared object, no allocation
        _pt.x = canvasX + xFrac * canvasW;
        _pt.y = canvasY + yFrac * canvasH;
        return _pt;
    };
}

// Expose for city-render.js
window._buildGeoToPx = _buildGeoToPx;

/**
 * PERF4: Pre-bake all features' coordinates into a flat Float32Array in pixel space,
 * and record the pixel bounding box for PERF5 viewport culling.
 *
 * Each feature gets `feat._px = { buf, counts, key, x0, y0, x1, y1 }` where:
 *   buf    — flat Float32Array of [x0,y0, x1,y1, ...] for every vertex across all rings
 *   counts — Uint16Array of vertex count per ring
 *   key    — the bakKey this was baked for (used to detect stale caches)
 *   x0/y0/x1/y1 — pixel bounding box (for PERF5 culling)
 *
 * If bakKey matches feat._px.key the feature is already up to date and skipped.
 * Baking is O(total vertices) and only runs when the canvas layout or bbox changes.
 * The DEM view bakes into its own slot (`_pxDem`) so the two views don't rebake
 * each other's coordinates on every render.
 *
 * @param {Array}    features  — GeoJSON Feature array (mutated in place)
 * @param {Function} geoToPx  — projection function from _buildGeoToPx
 * @param {string}   bakKey   — stable key for the current canvas/bbox/projection config
 * @param {string}   [slot]   — feature property to bake into (default `_px`)
 */
function _prebakeFeatures(features, geoToPx, bakKey, slot = '_px') {
    for (const feat of features) {
        const cur = feat[slot];
        const hasValidPx = !!(
            cur &&
            cur.key === bakKey &&
            cur.buf?.buffer?.byteLength > 0 &&
            cur.counts?.buffer?.byteLength > 0
        );
        if (hasValidPx) continue;   // already baked for this config and buffers are usable

        const geom = feat.geometry;
        if (!geom?.coordinates) { feat[slot] = null; continue; }

        let rings;
        switch (geom.type) {
            case 'Polygon':         rings = geom.coordinates;          break;
            case 'MultiPolygon':    rings = geom.coordinates.flat(1);  break;
            case 'LineString':      rings = [geom.coordinates];        break;
            case 'MultiLineString': rings = geom.coordinates;          break;
            case 'Point':           rings = [[geom.coordinates]];      break;
            default:                rings = null;
        }
        if (!rings) { feat[slot] = null; continue; }

        // Count total vertices across all rings
        const counts = new Uint16Array(rings.length);
        let total = 0;
        rings.forEach((r, i) => { counts[i] = r.length; total += r.length; });

        // Fill pixel coords and compute pixel bbox in one pass
        const buf = new Float32Array(total * 2);
        let idx = 0;
        let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
        for (const ring of rings) {
            for (const coord of ring) {
                geoToPx(coord[1], coord[0]);   // writes into _pt
                buf[idx++] = _pt.x;
                buf[idx++] = _pt.y;
                if (_pt.x < x0) x0 = _pt.x;  if (_pt.x > x1) x1 = _pt.x;
                if (_pt.y < y0) y0 = _pt.y;  if (_pt.y > y1) y1 = _pt.y;
            }
        }
        feat[slot] = { buf, counts, key: bakKey, x0, y0, x1, y1 };
    }
}

// Expose for city-render.js
window._prebakeFeatures = _prebakeFeatures;

// ---------------------------------------------------------------------------
// Data loading
// ---------------------------------------------------------------------------

/**
 * Fetch city/OSM data from `/api/cities` for the selected region.
 * Checks the server cache first. Stores result in window.appState.osmCityData
 * and renders the overlay.
 * @returns {Promise<void>}
 */
window.loadCityData = async function loadCityData() {
    const { selectedRegion } = window.appState || {};
    if (!selectedRegion) { showToast('Select a region first', 'warning'); return; }
    // haversineDiagKm lives on window (model-viewer.js), not appState.
    const diagKm = typeof window.haversineDiagKm === 'function'
        ? window.haversineDiagKm(selectedRegion.north, selectedRegion.south, selectedRegion.east, selectedRegion.west)
        : 0;
    const maxDiag = CITY_MAX_DIAG_KM ?? 10;
    const maxDiagCoarse = CITY_COARSE_MAX_DIAG_KM ?? 25;
    // Regions between the two thresholds still get city data, just the
    // coarse tier (roads + water + large buildings, no walls/small detail) —
    // only regions beyond the coarse cap are rejected outright.
    const detail = diagKm > maxDiag ? 'coarse' : 'full';
    if (diagKm > maxDiagCoarse) {
        // Expected for large regions (it also runs after every DEM load): not an error.
        showToast(`City layers skipped: region is ${Math.round(diagKm).toLocaleString()} km across `
            + `(city data covers up to ${maxDiagCoarse} km).`, 'info');
        return;
    }
    // Coarse tier: buildings at least 1 mm wide on the print (needs the model's scale), or
    // the fixed large-only floor (Buildings drill-in: Small buildings).
    const mmPerM = modelMmPerM({
        bbox: window.appState?.currentDemBbox || selectedRegion,
        dem: window.appState?.lastDemData,
        mmPerPx: parseFloat(document.getElementById('mmPerPixel')?.value) || 1,
    });
    const coarseFields = coarseFetchFields(detail, mmPerM,
        document.getElementById('cityCoarseBuildings')?.value);
    if (detail === 'coarse') {
        const sized = coarseFields.coarse_buildings === 'print' && coarseFields.mm_per_m;
        showToast(`Region is ${diagKm.toFixed(1)} km — loading coarse city data (roads, water, `
            + (sized ? 'buildings at least 1 mm wide on the print)' : 'large buildings only)'), 'info');
    }

    // Abort any in-flight city data request for the previous region (this also
    // cancels its server-side task).
    if (_cityDataAbortController) _cityDataAbortController.abort();
    window.appState.cityFetch = null;
    _cityDataAbortController = new AbortController();
    const signal = _cityDataAbortController.signal;

    const statusEl = document.getElementById('cityDataStatus');
    const loadBtn  = document.getElementById('loadCityDataBtn');
    if (statusEl) statusEl.textContent = 'Checking cache…';
    if (loadBtn)  loadBtn.disabled = true;

    // Show loading dot on cities strip button
    const citiesDot = document.getElementById('stripDotCities');
    if (citiesDot) { citiesDot.classList.remove('loaded', 'error'); citiesDot.classList.add('loading'); }

    try {
        // Always fetch all city feature types; visibility is controlled in the View tab.
        // Coarse tier drops walls/towers/churches/fortifications (small-structure detail)
        // and lets the server raise min_area to COARSE_MIN_BUILDING_AREA_M2.
        const layers = detail === 'coarse'
            ? ['buildings', 'roads', 'waterways']
            : ['buildings', 'walls', 'towers', 'churches', 'fortifications', 'roads', 'waterways'];

        const { simplify_tolerance: simplifyTol, min_area: minArea } = cityPanelOsmParams(
            document.getElementById('citySimplifyTolerance')?.value,
            document.getElementById('cityMinArea')?.value);
        const mPerLevel   = parseFloat(document.getElementById('cityMPerLevel')?.value) || 3.5;

        // Check cache using the same key params as the actual data endpoint
        if (api.cities.cached) {
            const cacheParams = new URLSearchParams({
                north: selectedRegion.north, south: selectedRegion.south,
                east: selectedRegion.east, west: selectedRegion.west,
                simplify_tolerance: simplifyTol, min_area: minArea,
                m_per_level: mPerLevel,
            });
            const { data: cacheInfo } = await api.cities.cached(cacheParams);
            if (signal.aborted) return;
            if (statusEl) statusEl.textContent = cacheInfo?.cached ? 'Loading from cache…' : 'Fetching from OpenStreetMap…';
        } else {
            if (statusEl) statusEl.textContent = 'Fetching from OpenStreetMap…';
        }

        // Background job: per-layer progress, current Overpass mirror, Cancel
        // (CityFetchProgress.vue). The synchronous POST /api/cities stays for the SDK.
        const run = await runCityFetch(api.cities, {
            north: selectedRegion.north, south: selectedRegion.south,
            east:  selectedRegion.east,  west:  selectedRegion.west,
            layers,
            simplify_tolerance: simplifyTol,
            min_area: minArea,
            m_per_level: mPerLevel,
            detail,
            ...coarseFields,
            // The server skips roof classification when the model is too fine for roofs.
            ...(Number.isFinite(mmPerM) && mmPerM > 0 ? { mm_per_m: mmPerM } : {}),
            roof_shapes: roofShapesValue(document.getElementById('cityRoofShapes')?.value),
            panorama_heights: panoramaHeightsParam(window.appState?.panoHeights),
        }, {
            signal,
            onStatus: (st) => {
                if (_cityDataAbortController?.signal !== signal) return;   // superseded
                // runCityFetch reports the cancelled task once more after an abort;
                // that must not put the old region's progress back on screen.
                if (signal.aborted) return;
                window.appState.cityFetch = st;
                if (statusEl && st.status === 'running') {
                    statusEl.textContent = `Fetching from OpenStreetMap… ${summarizeCityFetch(st)}`;
                }
            },
        });
        // A newer loadCityData() aborted this one: it owns the status line now.
        if (_cityDataAbortController?.signal !== signal) return;
        if (run.status === 'cancelled') {
            if (statusEl) statusEl.textContent = 'Cancelled.';
            const cd = document.getElementById('stripDotCities');
            if (cd) cd.classList.remove('loading');
            return;
        }
        if (signal.aborted) return;

        if (run.status !== 'done') {
            const cityErr = run.error || run.status;
            showToast('OSM error: ' + cityErr, 'error');
            window.refreshCityNotice?.();
            if (statusEl) statusEl.textContent = 'Failed.';
            const cd = document.getElementById('stripDotCities');
            if (cd) { cd.classList.remove('loading', 'loaded'); cd.classList.add('error'); }
            return;
        }
        const data = run.data;
        // Street View heights: the server has no tier filter, so single readings come off here.
        if (data.buildings?.features) {
            data.buildings.features = withoutSingles(data.buildings.features, window.appState?.panoHeights?.singles ?? true);
        }

        // Merge towers, churches, fortifications polygon features into buildings
        for (const key of ['towers', 'churches', 'fortifications']) {
            if (data[key]?.features?.length) {
                if (!data.buildings) data.buildings = { type: 'FeatureCollection', features: [] };
                for (const feat of data[key].features) {
                    const t = feat.geometry?.type;
                    if (t === 'Polygon' || t === 'MultiPolygon') {
                        data.buildings.features.push(feat);
                    }
                }
            }
            delete data[key];
        }
        // Remove POIs entirely
        delete data.pois;

        _computeFeatureBboxes(data.buildings);
        _computeFeatureBboxes(data.roads);
        _computeFeatureBboxes(data.walls);
        if (data.buildings?.features) {
            data.buildings.features.forEach((feat, idx) => { feat._cityIndex = idx; });
        }
        window.appState.set('osmCityData', data);
        window.appState.osmCityTaskId = run.taskId ?? null;
        window.appState.osmCityDetail = detail;
        // The City Model build reads the OSM cache with these (export-handlers.js).
        window.appState.osmCityParams = {
            simplify_tolerance: simplifyTol, min_area: minArea, detail,
            ...(detail === 'coarse' ? { coarse_buildings: coarseBuildingsMode(coarseFields.coarse_buildings) } : {}),
        };
        window.syncCityBuildingsTable?.();
        window.appState.selectedCityBuildingIndex = null;
        window._invalidateCityCache();   // new data → force full re-render
        window.loadCityRaster?.();       // auto-load raster view (fast, server-side)

        _updateCityLayerCount('buildings',  data.buildings?.features?.length);
        _updateCityLayerCount('roads',      data.roads?.features?.length);
        _updateCityLayerCount('waterways',  data.waterways?.features?.length);

        // Update cities strip dot
        const citiesDot = document.getElementById('stripDotCities');
        if (citiesDot) { citiesDot.classList.remove('loading', 'error'); citiesDot.classList.add('loaded'); }

        // Count malformed features (missing geometry or unrecognised type)
        let skippedCount = 0;
        for (const collection of [data.buildings, data.roads, data.waterways, data.walls]) {
            for (const feat of (collection?.features || [])) {
                if (!feat.geometry || !feat.geometry.coordinates) skippedCount++;
            }
        }
        if (skippedCount > 0 && showToast) {
            showToast(`Warning: ${skippedCount} feature${skippedCount > 1 ? 's' : ''} had missing geometry and were skipped`, 'warning');
        }

        window.renderCityOverlay?.();
        if (statusEl) {
            const floor = data.coarse_min_area_m2;
            statusEl.textContent = `Loaded (${data.diagonal_km?.toFixed(1) ?? '?'} km`
                + (floor ? `, buildings from ${Math.round(floor).toLocaleString()} m²` : '') + ')';
        }
        showToast('City data loaded', 'success');
        _updateEnhanceButton();
    } catch (e) {
        if (e.name === 'AbortError') return;
        console.error('loadCityData error:', e);
        showToast('City data error: ' + e.message, 'error');
        if (statusEl) statusEl.textContent = 'Error.';
        const cd = document.getElementById('stripDotCities');
        if (cd) { cd.classList.remove('loading', 'loaded'); cd.classList.add('error'); }
    } finally {
        if (loadBtn) loadBtn.disabled = false;
    }
};

/** Cancel the running city fetch (CityFetchProgress.vue's Cancel button). */
window.cancelCityFetch = function cancelCityFetch() {
    _cityDataAbortController?.abort();
};

// ---------------------------------------------------------------------------
// Feature bounding boxes
// ---------------------------------------------------------------------------

/**
 * Compute the geo bounding box of a GeoJSON geometry by scanning all coordinates.
 * Result is stored as feat._bbox = {minLon, maxLon, minLat, maxLat}.
 * @param {Object} geom - GeoJSON geometry
 * @returns {{minLon:number, maxLon:number, minLat:number, maxLat:number}|null}
 */
function _computeGeomBbox(geom) {
    if (!geom?.coordinates) return null;
    let minLon = Infinity, maxLon = -Infinity, minLat = Infinity, maxLat = -Infinity;
    function scan(c) {
        if (!Array.isArray(c)) return;
        if (typeof c[0] === 'number') {
            if (c[0] < minLon) minLon = c[0]; if (c[0] > maxLon) maxLon = c[0];
            if (c[1] < minLat) minLat = c[1]; if (c[1] > maxLat) maxLat = c[1];
            return;
        }
        c.forEach(scan);
    }
    scan(geom.coordinates);
    return isFinite(minLon) ? { minLon, maxLon, minLat, maxLat } : null;
}

/**
 * Return the centroid of a baked feature in canvas pixel space.
 */
function _featurePxCentroid(feat) {
    const px = feat?._px;
    if (!px?.buf?.length) return null;
    let sumX = 0;
    let sumY = 0;
    let count = 0;
    for (let i = 0; i < px.buf.length; i += 2) {
        sumX += px.buf[i];
        sumY += px.buf[i + 1];
        count++;
    }
    return count ? { x: sumX / count, y: sumY / count } : null;
}

/**
 * Even-odd point-in-polygon test against a baked pixel buffer.
 */
function _pointInFeaturePx(x, y, feat) {
    const geomType = feat?.geometry?.type;
    if (geomType !== 'Polygon' && geomType !== 'MultiPolygon') return false;
    const px = feat?._px;
    if (!px?.buf?.length || !px.counts?.length) return false;
    if (x < px.x0 || x > px.x1 || y < px.y0 || y > px.y1) return false;

    let inside = false;
    let offset = 0;
    for (const count of px.counts) {
        let j = offset + (count - 1) * 2;
        for (let i = 0; i < count; i++) {
            const xi = px.buf[offset + i * 2];
            const yi = px.buf[offset + i * 2 + 1];
            const xj = px.buf[j];
            const yj = px.buf[j + 1];
            const intersects = ((yi > y) !== (yj > y)) &&
                (x < ((xj - xi) * (y - yi)) / ((yj - yi) || 1e-9) + xi);
            if (intersects) inside = !inside;
            j = offset + i * 2;
        }
        offset += count * 2;
    }
    return inside;
}

/**
 * Return the building feature index under a canvas point, or the nearest
 * centroid if the pointer lands just outside a simplified polygon edge.
 */
function _pickCityBuildingAtPx(x, y) {
    const features = window.appState?.osmCityData?.buildings?.features || [];
    let nearestIndex = -1;
    let nearestDist2 = Infinity;

    for (let i = 0; i < features.length; i++) {
        const feat = features[i];
        if (_pointInFeaturePx(x, y, feat)) return i;
        const ctr = _featurePxCentroid(feat);
        if (!ctr) continue;
        const dx = ctr.x - x;
        const dy = ctr.y - y;
        const dist2 = dx * dx + dy * dy;
        if (dist2 < nearestDist2) {
            nearestDist2 = dist2;
            nearestIndex = i;
        }
    }

    return nearestIndex;
}

/**
 * Ensure building features are baked in pixel space for the active canvas before pick-hit tests.
 */
function _ensurePickBuffers(canvas) {
    const city = window.appState?.osmCityData;
    const features = city?.buildings?.features;
    if (!features?.length || !canvas) return;

    const bbox = window.appState?.currentDemBbox || window.appState?.selectedRegion;
    if (!bbox) return;

    const W = canvas.width || Math.round(canvas.getBoundingClientRect().width) || 600;
    const H = canvas.height || Math.round(canvas.getBoundingClientRect().height) || 400;
    const { north, south, east, west } = bbox;

    let tX = 0, tY = 0, tW = W, tH = H;
    const isStackLike = canvas.id === 'stackViewCanvas' || canvas.classList?.contains('osm-overlay');
    if (isStackLike) {
        const latRange = north - south;
        if (latRange > 0) {
            const latMid = (north + south) / 2;
            const latCos = Math.cos(latMid * Math.PI / 180);
            const bboxAspect = ((east - west) * latCos) / latRange;
            const stackAspect = W / H;
            if (bboxAspect > stackAspect) {
                tW = W;
                tH = W / bboxAspect;
                tY = (H - tH) / 2;
            } else {
                tH = H;
                tW = H * bboxAspect;
                tX = (W - tW) / 2;
            }
        }
    }

    const geoToPx = window._buildGeoToPx(north, south, east, west, tX, tY, tW, tH);
    const projection = document.getElementById('paramProjection')?.value || 'none';
    const bboxKey = `${north.toFixed(4)},${south.toFixed(4)},${east.toFixed(4)},${west.toFixed(4)}`;
    const bakKey = `pick|${W}|${H}|${bboxKey}|${projection}|${isStackLike ? 'stack' : 'plain'}`;
    window._prebakeFeatures(features, geoToPx, bakKey);
}

/**
 * Set the active city building and re-render city overlays.
 */
window.selectCityBuilding = function selectCityBuilding(index) {
    const features = window.appState?.osmCityData?.buildings?.features || [];
    if (!Number.isInteger(index) || index < 0 || index >= features.length) {
        window.appState.selectedCityBuildingIndex = null;
        window.syncSelectedCityBuilding?.(null);
        return;
    }
    window.appState.selectedCityBuildingIndex = index;
    window.syncSelectedCityBuilding?.(index);
    window.renderCityOverlay?.();
    window.renderCityOnDEM?.();
};

/**
 * Annotate each feature in a FeatureCollection with `_bbox`, its geo bounding
 * box {minLon, maxLon, minLat, maxLat}, for sub-pixel culling in draw.
 *
 * @param {Object|null} geojson - GeoJSON FeatureCollection (mutated in-place)
 */
function _computeFeatureBboxes(geojson) {
    if (!geojson?.features) return;
    for (const feat of geojson.features) {
        feat._bbox = _computeGeomBbox(feat.geometry);
    }
}

// ---------------------------------------------------------------------------
// UI helpers
// ---------------------------------------------------------------------------

/**
 * Update the feature-count badge next to a city layer checkbox.
 * @param {'buildings'|'roads'|'waterways'|'pois'} layer
 * @param {number|null|undefined} count - Feature count, or falsy to clear
 */
window._updateCityLayerCount = function _updateCityLayerCount(layer, count) {
    const ids = {
        buildings:     'cityBuildingCount',
        roads:         'cityRoadCount',
        waterways:     'cityWaterwayCount',
    };
    const el = document.getElementById(ids[layer]);
    if (el) el.textContent = count != null ? `(${count})` : '';
};

// Convenience alias used internally
const _updateCityLayerCount = window._updateCityLayerCount;

/**
 * Clear osmCityData and remove the OSM overlay canvas from the stacked-layers view.
 */
window.clearCityOverlay = function clearCityOverlay() {
    if (window.appState) {
        window.appState.set('osmCityData', null);
        window.appState.osmCityTaskId = null;
    }
    window.syncCityBuildingsTable?.();
    if (window.appState) window.appState.selectedCityBuildingIndex = null;
    // Cancel pending renders (RAF IDs live in city-render.js)
    window._cancelCityRenders?.();
    // Remove stacked-layers OSM overlay
    document.querySelector('#layersStack .osm-overlay')?.remove();
    // Remove DEM canvas OSM overlay (Cities 8)
    document.querySelector('#demImage .city-dem-overlay')?.remove();
    const statusEl = document.getElementById('cityDataStatus');
    if (statusEl) statusEl.textContent = '';
    ['cityBuildingCount', 'cityRoadCount', 'cityWaterwayCount'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.textContent = '';
    });
    const cd = document.getElementById('stripDotCities');
    if (cd) cd.classList.remove('loaded', 'loading', 'error');
    _updateEnhanceButton();
    const enhStatus = document.getElementById('enhanceHeightsStatus');
    if (enhStatus) enhStatus.textContent = '';
};

// ---------------------------------------------------------------------------
// Core draw routine (shared between stacked-layers and DEM canvas views)
// ---------------------------------------------------------------------------

/**
 * Draw OSM city features onto a canvas context.
 *
 * PERF4: Uses pre-baked Float32Array pixel coords (feat._px.buf) when available,
 * eliminating all per-frame projection math and per-vertex allocations.
 * Falls back to geoToPx for features that haven't been baked yet.
 *
 * PERF5: Viewport culling skips features whose pixel bbox doesn't intersect
 * the visible draw rectangle, cutting path commands 60–80% at high zoom.
 *
 * Buildings are batched into ALPHA_BUCKETS opacity groups (minimises globalAlpha changes).
 * Roads are batched by rounded lineWidth (minimises lineWidth state changes).
 *
 * @param {CanvasRenderingContext2D} ctx
 * @param {Function} geoToPx    - fallback for unbaked features: geoToPx(lat, lon) → _pt
 * @param {number}   invZ       - stroke-width compensation: 1 / (CSS zoom or hi-res ctx scale), so outlines stay 1 screen px
 *   (the DEM overlay passes `1 / pxScale` with ctx pre-scaled by `pxScale`)
 * @param {Object}   osmCityData
 * @param {number}   W          - canvas pixel width (for road metre→pixel scaling)
 * @param {number}   [tW]       - letterboxed draw width; defaults to W
 * @param {number}   bboxLonM   - longitudinal bbox span in metres
 * @param {Object}   [clipRect] - visible rectangle {x0,y0,x1,y1} for viewport culling (PERF5)
 * @param {string|null} [onlyLayer] - PERF6: if set, draw only this layer unconditionally
 *   (toggle state ignored).  If null/undefined, check toggle state for all layers.
 * @param {number}   [pxScale=1] - ctx scale applied by the caller (DEM overlay renders at display
 *   resolution); only roads use it, to keep their metric width independent of invZ
 */
/**
 * True for an OSM `building:part` feature (city2stl `is_part`: any value but no/none/nan).
 * The 2D map draws parts after outlines so a tall outline never hides its own parts.
 */
export function isBuildingPart(props) {
    const v = props?.['building:part'];
    return Boolean(v) && !['no', 'none', 'nan'].includes(String(v).toLowerCase());
}

function _drawCityCanvas(ctx, geoToPx, invZ, osmCityData, W, tW, bboxLonM, clipRect, onlyLayer, pxScale = 1) {
    const drawW      = tW != null ? tW : W;
    const metrePerPx = bboxLonM / drawW;
    const selectedIndex = window.appState?.selectedCityBuildingIndex;

    /**
     * PERF6: Return true if this layer should be drawn in the current call.
     * When onlyLayer is set (per-layer offscreen bake), always draw that one layer.
     * When onlyLayer is null/undefined (legacy / fallback path), check toggle state.
     */
    function _shouldDraw(layerName) {
        if (onlyLayer != null) return onlyLayer === layerName;
        return !!document.getElementById(_LAYER_TOGGLES[layerName])?.checked;
    }

    /**
     * Draw a feature's path using pre-baked pixel coords when available.
     * @param {Object} feat        - GeoJSON feature with optional feat._px
     * @param {boolean} closePaths - true for polygons, false for linestrings
     */
    function _drawFeatPath(feat, closePaths) {
        const px = feat._px;
        if (px?.buf) {
            // PERF4 hot path — pure array iteration, no projection math
            const { buf, counts } = px;
            let i = 0;
            for (const count of counts) {
                ctx.moveTo(buf[i], buf[i + 1]); i += 2;
                for (let v = 1; v < count; v++, i += 2) ctx.lineTo(buf[i], buf[i + 1]);
                if (closePaths) ctx.closePath();
            }
        } else {
            // Fallback: live geoToPx (feature not yet baked)
            const geom = feat.geometry;
            if (!geom) return;
            const rings =
                geom.type === 'Polygon'         ? geom.coordinates :
                geom.type === 'MultiPolygon'    ? geom.coordinates.flat(1) :
                geom.type === 'LineString'      ? [geom.coordinates] :
                geom.type === 'MultiLineString' ? geom.coordinates : null;
            if (!rings) return;
            for (const ring of rings) {
                let first = true;
                for (const coord of ring) {
                    geoToPx(coord[1], coord[0]);
                    if (first) { ctx.moveTo(_pt.x, _pt.y); first = false; }
                    else ctx.lineTo(_pt.x, _pt.y);
                }
                if (closePaths) ctx.closePath();
            }
        }
    }

    /**
     * PERF5: Check whether a feature's pixel bbox is visible in clipRect.
     * Returns true if the feature should be culled (skipped).
     */
    function _culled(feat) {
        if (!clipRect) return false;
        const px = feat._px;
        if (px) {
            return px.x1 < clipRect.x0 || px.x0 > clipRect.x1 ||
                   px.y1 < clipRect.y0 || px.y0 > clipRect.y1;
        }
        // Fallback geo bbox cull for unbaked features
        if (feat._bbox) {
            geoToPx(feat._bbox.minLat, feat._bbox.minLon); const bx0 = _pt.x;
            geoToPx(feat._bbox.maxLat, feat._bbox.maxLon); const bx1 = _pt.x;
            return bx1 < clipRect.x0 || bx0 > clipRect.x1;
        }
        return false;
    }

    // ── Waterways ──────────────────────────────────────────────────────────
    // Separate polygons (lakes/ponds) from linestrings (rivers/streams) so
    // fill() only applies to closed polygons, not open river paths.
    if (_shouldDraw('waterways') && osmCityData.waterways?.features) {
        const c = document.getElementById('layerWaterwaysColor')?.value || '#4488cc';
        ctx.globalAlpha = 0.65;

        // 1) Polygon waterways (lakes, ponds, reservoirs) — fill + stroke
        //    Each polygon gets its own beginPath/fill/stroke to avoid
        //    non-zero winding rule artifacts between separate features.
        ctx.fillStyle   = c + '88';
        ctx.strokeStyle = c;
        ctx.lineWidth   = 1 * invZ;
        for (const feat of osmCityData.waterways.features) {
            if (!feat.geometry || _culled(feat)) continue;
            const t = feat.geometry.type;
            if (t === 'Polygon' || t === 'MultiPolygon') {
                ctx.beginPath();
                _drawFeatPath(feat, true);
                ctx.fill();
                ctx.stroke();
            }
        }

        // 2) LineString waterways (rivers, streams, canals) — stroke only
        ctx.strokeStyle = c;
        ctx.lineWidth   = 2 * invZ;
        ctx.beginPath();
        for (const feat of osmCityData.waterways.features) {
            if (!feat.geometry || _culled(feat)) continue;
            const t = feat.geometry.type;
            if (t === 'LineString' || t === 'MultiLineString') {
                _drawFeatPath(feat, false);
            }
        }
        ctx.stroke();

        ctx.globalAlpha = 1;
    }

    // ── Buildings — batched by opacity bucket ──────────────────────────────
    if (_shouldDraw('buildings') && osmCityData.buildings?.features?.length) {
        const baseC = document.getElementById('layerBuildingsColor')?.value || '#c8b89a';
        const palette = _buildingPalette();
        const [hLo, hHi] = _buildingHeightRange(osmCityData.buildings);
        // Crisp outline: a thin black line, 1 screen px (user, 2026-12-12), drawn opaque
        // after each bucket's translucent fill so every footprint reads on any terrain.
        ctx.strokeStyle = '#000000';
        ctx.lineWidth   = 1 * invZ;
        ctx.fillStyle   = baseC;

        // Outlines first, then building:part features on top (low to high in each), as the
        // 3D model does: a tall outline (Granada Cathedral, 45 m) hid its own lower parts.
        const buckets = Array.from({ length: 2 * ALPHA_BUCKETS }, () => []);
        let selectedFeat = null;
        for (const feat of osmCityData.buildings.features) {
            if (feat._cityIndex === selectedIndex) {
                selectedFeat = feat;
                continue;
            }
            // PERF5: sub-pixel + viewport cull using pre-baked pixel bbox
            const px = feat._px;
            if (px) {
                if (px.x1 - px.x0 < 0.5 && px.y1 - px.y0 < 0.5) continue;  // sub-pixel
                if (clipRect && (px.x1 < clipRect.x0 || px.x0 > clipRect.x1 ||
                                 px.y1 < clipRect.y0 || px.y0 > clipRect.y1)) continue;
            } else if (feat._bbox) {
                // Fallback cull for unbaked features
                geoToPx(feat._bbox.minLat, feat._bbox.minLon); const bx0 = _pt.x;
                geoToPx(feat._bbox.maxLat, feat._bbox.maxLon); const bx1 = _pt.x;
                if (Math.abs(bx1 - bx0) < 0.5) continue;
            }
            const h  = feat.properties?.height_m || 10;
            const t  = Math.min(1, Math.max(0, (h - hLo) / (hHi - hLo)));
            const bi = Math.min(ALPHA_BUCKETS - 1, Math.floor(t * ALPHA_BUCKETS));
            buckets[bi + (isBuildingPart(feat.properties) ? ALPHA_BUCKETS : 0)].push(feat);
        }

        for (let b = 0; b < 2 * ALPHA_BUCKETS; b++) {
            if (!buckets[b].length) continue;
            const bi = b % ALPHA_BUCKETS;
            // Colour by height: one colormap colour per bucket. One colour: alpha by height.
            const fillAlpha = palette ? 0.85 : 0.40 + (bi / (ALPHA_BUCKETS - 1)) * 0.45;
            ctx.fillStyle = palette ? palette[bi] : baseC;
            // Paths of PATH_CHUNK footprints: one path per bucket (thousands of subpaths)
            // took Chrome ~2 s to build for Granada's 24 k buildings; chunks of 32 take ~30 ms.
            const feats = buckets[b];
            for (let s = 0; s < feats.length; s += PATH_CHUNK) {
                ctx.beginPath();
                const end = Math.min(feats.length, s + PATH_CHUNK);
                for (let j = s; j < end; j++) _drawFeatPath(feats[j], true);
                ctx.globalAlpha = fillAlpha;
                ctx.fill();
                ctx.globalAlpha = 0.9;
                ctx.stroke();
            }
        }

        if (selectedFeat) {
            ctx.save();
            ctx.globalAlpha = 0.95;
            ctx.lineWidth = 2.5 * invZ;
            ctx.strokeStyle = '#ffffff';
            ctx.fillStyle = '#ffd24d66';
            ctx.beginPath();
            _drawFeatPath(selectedFeat, true);
            ctx.fill();
            ctx.stroke();
            ctx.restore();
        }
        ctx.globalAlpha = 1;
    }

    // ── Roads — batched by lineWidth ───────────────────────────────────────
    if (_shouldDraw('roads') && osmCityData.roads?.features?.length) {
        const c         = document.getElementById('layerRoadsColor')?.value || '#cc8844';
        const baseWidth = 1.5; // canvas road display width (fixed default; road_depression_m controls 3D export)
        ctx.strokeStyle = c;
        ctx.globalAlpha = 0.75;

        const groups = new Map();
        for (const feat of osmCityData.roads.features) {
            if (_culled(feat)) continue;  // PERF5: viewport cull
            const widthM  = feat.properties?.road_width_m || baseWidth;
            // invZ makes strokes screen-constant; roads are metric, so undo it for the hi-res scale
            const widthPx = Math.max(0.5, (widthM / metrePerPx) * invZ * pxScale);
            const key     = Math.round(widthPx * 2) / 2;
            if (!groups.has(key)) groups.set(key, []);
            groups.get(key).push(feat);
        }

        for (const [lineWidth, feats] of groups) {
            ctx.lineWidth = lineWidth;
            ctx.beginPath();
            for (const feat of feats) {
                _drawFeatPath(feat, false);
            }
            ctx.stroke();
        }
        ctx.globalAlpha = 1;
    }

    // ── Walls — stroked with width, rendered with buildings toggle ──────────
    // Walls are kept as separate data but drawn when buildings are visible,
    // similar to how waterway LineStrings are handled (stroke with width).
    if (_shouldDraw('buildings') && osmCityData.walls?.features?.length) {
        const c = document.getElementById('layerBuildingsColor')?.value || '#c8a882';
        ctx.strokeStyle = c;
        ctx.lineWidth   = 3 * invZ;
        ctx.globalAlpha = 0.85;
        ctx.lineJoin    = 'round';
        ctx.lineCap     = 'round';

        // Polygon walls (enclosed wall areas): stroke outline
        for (const feat of osmCityData.walls.features) {
            if (!feat.geometry || _culled(feat)) continue;
            const t = feat.geometry.type;
            if (t === 'Polygon' || t === 'MultiPolygon') {
                ctx.beginPath();
                _drawFeatPath(feat, true);
                ctx.stroke();
            }
        }

        // LineString walls (open wall segments): batched stroke
        ctx.beginPath();
        for (const feat of osmCityData.walls.features) {
            if (!feat.geometry || _culled(feat)) continue;
            const t = feat.geometry.type;
            if (t === 'LineString' || t === 'MultiLineString') {
                _drawFeatPath(feat, false);
            }
        }
        ctx.stroke();
        ctx.globalAlpha = 1;
        ctx.lineJoin    = 'miter';
        ctx.lineCap     = 'butt';
    }
}

/**
 * Building fill colours for the Edit map, one per height bucket, from #cityColormap
 * ("Colour buildings by"; 'inherit' = the DEM colormap). null when set to 'single'
 * (one colour, #layerBuildingsColor, with opacity by height).
 * @returns {string[]|null} ALPHA_BUCKETS css colours, low to high
 */
function _buildingPalette() {
    if (document.getElementById('cityColormap')?.value === 'single') return null;
    const cmap = getLayerColormap('city') || 'terrain';
    const toColor = window.mapElevationToColor;
    if (!toColor) return null;
    return Array.from({ length: ALPHA_BUCKETS }, (_, i) => {
        const [r, g, b] = toColor((i + 0.5) / ALPHA_BUCKETS, cmap);
        return `rgb(${Math.round(r * 255)},${Math.round(g * 255)},${Math.round(b * 255)})`;
    });
}

/**
 * Height range the building colours span: the 2nd to 98th percentile of height_m, so one
 * tower does not flatten every other building into the bottom colour. Cached on the
 * FeatureCollection (new data = new object).
 * @returns {[number, number]} [low, high] metres, high > low
 */
function _buildingHeightRange(fc) {
    if (fc?._hRange) return fc._hRange;
    const hs = (fc?.features || []).map(f => f.properties?.height_m || 10).sort((a, b) => a - b);
    let lo = 3, hi = 80;
    if (hs.length) {
        lo = hs[Math.floor(0.02 * (hs.length - 1))];
        hi = hs[Math.floor(0.98 * (hs.length - 1))];
    }
    if (!(hi > lo)) hi = lo + 1;
    if (fc) fc._hRange = [lo, hi];
    return [lo, hi];
}

// Expose for city-render.js
window._drawCityCanvas = _drawCityCanvas;
window._buildingPalette = _buildingPalette;
window._buildingHeightRange = _buildingHeightRange;

// ---------------------------------------------------------------------------
// Google 3D height enhancement
// ---------------------------------------------------------------------------

/** Whether the Google 3D API key is configured (checked once at startup). */
let _google3dAvailable = false;

/** Check API key availability and show/hide the enhance section. */
async function _checkGoogle3dAvailable() {
    try {
        const { data } = await api.cities.google3dAvailable();
        _google3dAvailable = !!(data?.available);
    } catch (_) {
        _google3dAvailable = false;
    }
    const section = document.getElementById('enhanceHeightsSection');
    if (section) section.style.display = _google3dAvailable ? '' : 'none';
}

/** Enable/disable the enhance button based on city data state. */
function _updateEnhanceButton() {
    const btn = document.getElementById('enhanceHeightsBtn');
    if (!btn) return;
    const hasCities = !!(window.appState?.osmCityData?.buildings?.features?.length);
    btn.disabled = !hasCities || !_google3dAvailable;
}

/**
 * Enhance loaded building heights using Google 3D photogrammetric tiles.
 * Posts the current buildings GeoJSON + bbox to the backend, which fetches
 * a height raster and samples it at each building centroid.
 */
window.enhanceBuildingHeights = async function enhanceBuildingHeights() {
    const cityData = window.appState?.osmCityData;
    if (!cityData?.buildings?.features?.length) {
        showToast('Load city data first', 'warning');
        return;
    }
    const region = window.appState?.selectedRegion;
    if (!region) {
        showToast('Select a region first', 'warning');
        return;
    }

    const btn = document.getElementById('enhanceHeightsBtn');
    const statusEl = document.getElementById('enhanceHeightsStatus');
    if (btn) btn.disabled = true;
    if (statusEl) statusEl.textContent = 'Fetching Google 3D heights...';

    try {
        const body = {
            north: region.north,
            south: region.south,
            east: region.east,
            west: region.west,
            dim: 512,
        };

        const { data, error } = await api.cities.enhanceHeights(body);
        if (error) throw new Error(error);

        // Replace buildings with enhanced data
        cityData.buildings = data.buildings;
        const stats = data.stats || {};

        // Invalidate render caches and re-render
        window._invalidateCityCache?.();
        window.renderCityOverlay?.();
        window.renderCityOnDEM?.();

        const msg = `Enhanced ${stats.enhanced || 0}/${stats.total || 0} buildings`;
        if (statusEl) statusEl.textContent = msg;
        showToast(msg, 'success', 4000);
    } catch (e) {
        console.error('enhanceBuildingHeights error:', e);
        if (statusEl) statusEl.textContent = 'Enhancement failed';
        showToast('Height enhancement failed: ' + e.message, 'error');
    } finally {
        _updateEnhanceButton();
    }
};

// ---------------------------------------------------------------------------
// Reactive subscriptions via appState (ARCH1)
// Re-render overlays automatically when data or bbox changes.
// ---------------------------------------------------------------------------
function _initCityOverlaySubscriptions() {
    // Check Google 3D API key availability (non-blocking)
    _checkGoogle3dAvailable();

    if (!window.appState?.on) return;   // state.js not loaded

    document.addEventListener('click', (e) => {
        const canvas = e.target?.closest?.('canvas.city-dem-overlay, canvas.osm-overlay, #stackViewCanvas, #layerCityRasterCanvas');
        if (!canvas) return;
        if (!window.isCityBuildingsPanelVisible?.()) return;
        if (!document.getElementById('cityLayerBuildings')?.checked) return;
        const city = window.appState?.osmCityData;
        if (!city?.buildings?.features?.length) return;
        _ensurePickBuffers(canvas);
        const stack = document.getElementById('layersStack');
        let x, y;
        if (currentRotation() && stack?.contains(canvas)) {
            // Rotated view: the canvas rect is the bounding box of the turned canvas, so go
            // through stack pixels and undo the pan/zoom the canvas carries as CSS.
            if (!canvas.offsetWidth || !canvas.offsetHeight) return;
            const p = stackPoint(e, stack);
            const z = window.appState?.stackZoom || { scale: 1, offsetX: 0, offsetY: 0 };
            x = ((p.x - z.offsetX) / z.scale) * (canvas.width / canvas.offsetWidth);
            y = ((p.y - z.offsetY) / z.scale) * (canvas.height / canvas.offsetHeight);
        } else {
            const rect = canvas.getBoundingClientRect();
            if (!rect.width || !rect.height) return;
            x = (e.clientX - rect.left) * (canvas.width / rect.width);
            y = (e.clientY - rect.top) * (canvas.height / rect.height);
        }
        const picked = _pickCityBuildingAtPx(x, y);
        if (picked >= 0) window.selectCityBuilding(picked);
    });

    // When bbox changes, cache is stale — re-render with new projection
    window.appState.on('currentDemBbox', () => {
        if (!window.appState.osmCityData) return;
        window._invalidateCityCache();
        window.renderCityOverlay?.();
        window.renderCityOnDEM?.();
    });
}

// Module scripts run after DOMContentLoaded in browsers; guard against both cases.
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', _initCityOverlaySubscriptions);
} else {
    _initCityOverlaySubscriptions();
}
