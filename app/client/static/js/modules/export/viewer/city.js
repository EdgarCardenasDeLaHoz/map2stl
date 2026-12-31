/**
 * viewer/city.js — the City Model: quick view, the background finished model, layer refresh, hover.
 * Split from model-viewer.js (F-SPLITFILES); behaviour unchanged.
 */

import { HEIGHT_CLASS_COLOURS, heightClass, hexToRgb, hoverCard, streetViewCount } from '../../layers/pano-heights.js';
import {
    HEIGHT_RAMPS, _applySatelliteTexture, _applyViewMode, _disposeMesh, _emitColorsChanged, _heightColors, _paintFullParts, _realMaterial, _swapMaterial,
} from './colors.js';
import { V, _full, _hiddenLayers } from './state.js';
import {
    buildingPrisms, demGroundMm, withPartPatches, withoutCoveredOutlines, withoutOpenEnclosures,
} from '../city-quickview.js';
import { buildingsWithOverrides, hasOverrides } from '../../layers/building-heights.js';
import { cropDemToCut, featuresInBox, getActiveCut } from '../cut-state.js';
import {
    layerColor, layerLabel, parseModelParts, partColor, previewRequestBody, sameBuildKey, satelliteUVs, splitFacesBySlope, staleParts, toViewerFrame,
} from '../city-fullmodel.js';
import { noBuildingsNotice } from '../city-notice.js';
import { CITY_COARSE_MAX_DIAG_KM } from '../../core/constants.js';
import { haversineDiagKm } from '../../core/number-utils.js';
import { cityExportBody } from '../export-handlers.js';
import { watchJob } from '../../core/job-stream.js';
import { _buildGeoToPx } from '../../layers/city-overlay.js';

/** The plain object behind a Vue reactive proxy (or the value itself). */
export const _raw = (o) => o?.__v_raw ?? o;

/** True for a box the Download button builds as a City Model (≤ CITY_COARSE_MAX_DIAG_KM). */
function _isCityBox() {
    const b = window.appState?.currentDemBbox || window.appState?.selectedRegion;
    return !!b && haversineDiagKm(b.north, b.south, b.east, b.west) <= (CITY_COARSE_MAX_DIAG_KM ?? 25);
}

export function _removeCityFull() {
    if (!V.cityFullGroup) return;
    V.modelScene.remove(V.cityFullGroup);
    V.cityFullGroup.traverse(o => { if (o.isMesh) _disposeMesh(o); });
    V.cityFullGroup = null;
    _hiddenLayers.clear();
    if (V.terrainMesh) V.terrainMesh.visible = true;   // hidden while the model's own terrain was shown
    V.needsRender = true;
    _emitColorsChanged();
}

/** Back to the preview terrain and the quick view when a shown finished model goes stale. */
function _fallBackToQuickView() {
    if (!V.cityFullGroup) return;
    _removeCityFull();
    if (V._lastPreview) _full.status = V._lastPreview.statusFor(_updateCityQuickView(V._lastPreview.data));
}

/** Append to the preview's status line; a building or failed preview owns the line instead. */
function _setStatusSuffix(base, suffix) {
    if (window.appState?.modelPreviewState !== 'ready') return;
    const el = document.getElementById('modelStatus');
    if (el) el.textContent = base + (suffix ? ` · ${suffix}` : '');
}

/** Stop the server task of the running background build (POST /api/jobs/{id}/cancel): it stops between layers. */
function _cancelFullTask() {
    const id = _full.taskId;
    _full.taskId = null;
    if (id) fetch(`/api/jobs/${encodeURIComponent(id)}/cancel`, { method: 'POST' }).catch(() => {});
}

/** Drop the background City Model build: a running poll returns on its next tick. */
export function _cancelFullModel() {
    clearTimeout(_full.timer);
    _cancelFullTask();
    Object.assign(_full, { key: '', layers: {}, state: 'idle', buffer: null, timer: null,
        status: '', run: null, taskId: null });
}

/** The City Model request the Download button would send now, or null outside a city box. */
export function _fullModelRequest() {
    if (!_isCityBox()) return null;
    const body = cityExportBody();
    // The key spans the whole body, so it already carries reference_landmarks / roof_shapes;
    // named here so a change to any of them can never be served the cached model.
    delete body.puzzle;   // the viewer reads only the parts: no puzzle cut (preview_only, _runFullModel)
    const key = JSON.stringify({ ...body, reference_landmarks: !!body.reference_landmarks,
        roof_shapes: body.roof_shapes ?? 'auto', trees: body.layers?.trees?.enabled === true });
    return { key, layers: body.layers || {} };
}

/**
 * After a city preview, build the finished City Model in the background (the same
 * request the Download button sends, so the download then hits the model cache) and
 * show its parts in place of the quick view. Waits 1.5 s for the settings to settle.
 *
 * A new request takes over at once, not when its timer fires: the older build's
 * poll stops, its result is dropped (so it can never be drawn in the new preview's
 * frame) and its server task is cancelled (it stops between layers).
 * The request carries `preview_only` and no puzzle: the server writes only the parts
 * file, not the STL/3MF zip or the puzzle cut (city_model_task.py::run_city_model). `keepShown` (a layer
 * edit, same preview) leaves the shown model up until the new one arrives.
 */
export function _scheduleFullModel(data, baseStatus, { keepShown = false, req = _fullModelRequest() } = {}) {
    clearTimeout(_full.timer);
    _full.timer = null;
    if (!keepShown) _removeCityFull();
    if (!req) { _cancelFullModel(); _removeCityFull(); return; }
    if (_full.state === 'running' && _full.key !== req.key) _cancelFullTask();   // superseded: stop its server build
    const { scale, xOffset, zOffset } = V.geometry_scale_for_overlays;
    _full.frame = { scale, xOffset, zOffset, cols: data.cols, rows: data.rows, mmPerPx: data.mm_per_pixel ?? 1 };
    _full.status = baseStatus;
    const shown = V.cityFullGroup?.userData;
    if (shown?.key === req.key) {
        // A layer edit undone before its rebuild ran: the shown model is current again.
        Object.assign(_full, { key: req.key, layers: req.layers, state: 'done', buffer: shown.buffer, run: null });
        _setStatusSuffix(_withoutQuickView(baseStatus), _fullModelLabel(shown.faces));
        return;
    }
    if (req.key === _full.key && _full.buffer) { _showCityFull(); return; }
    if (req.key === _full.key && _full.state === 'running') return;
    Object.assign(_full, { key: req.key, layers: req.layers, state: 'scheduled', buffer: null, run: null });
    _full.timer = setTimeout(() => { _full.timer = null; _full.run = _runFullModel(req.key); }, 1500);
}

/**
 * The background build of this exact request, started now if it is only scheduled, or
 * null. The Download button waits for it (export-handlers.js::exportCityModel), so its
 * own build is a model-cache hit instead of a second full build (Granada: two
 * identical builds at once took 320 s).
 */
export function cityFullModelRun(key) {
    key = sameBuildKey(key);   // the Download body has the puzzle, the viewer's request does not
    if (_full.timer && _full.key === key) {
        clearTimeout(_full.timer);
        _full.timer = null;
        _full.run = _runFullModel(key);
    }
    return _full.key === key && _full.state === 'running' ? _full.run : null;
}

/**
 * Follow the finished model's build task (event stream; /api/export/status polled once a second
 * as the fallback) until it completes. Resolves true when complete, false when `key` was
 * superseded; rejects when the task failed, was cancelled or is gone.
 */
function _followFullModel(id, key) {
    return new Promise((resolve, reject) => {
        let over = false;
        let close = () => {};
        const end = (fn, v) => { if (over) return; over = true; close(); fn(v); };
        const see = (st) => {
            if (over) return;
            if (_full.key !== key) return end(resolve, false);
            if (!st) return end(reject, new Error('the build task is gone'));
            if (st.status === 'error') return end(reject, new Error(st.message));
            if (st.status === 'cancelled') return end(reject, new Error('the build was cancelled'));
            if (st.status === 'complete') return end(resolve, true);
            _setStatusSuffix(_full.status, `finished model ${st.progress}%: ${st.message}`);
        };
        const poll = async () => {
            try {
                while (!over) {
                    await new Promise(r => setTimeout(r, 1000));
                    if (_full.key !== key) return end(resolve, false);
                    see(await fetch(`/api/export/status/${id}`).then(r => (r.ok ? r.json() : null)));
                }
            } catch (e) { end(reject, e); }
        };
        close = watchJob(id, { onStatus: see, fallbackPoll: () => { void poll(); } });
    });
}

async function _runFullModel(key) {
    if (_full.key !== key) return;
    _full.state = 'running';
    try {
        const start = await fetch('/api/export/start', {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: previewRequestBody(key),
        });
        if (!start.ok) throw new Error(`HTTP ${start.status}`);
        const { task_id: id } = await start.json();
        if (_full.key !== key) {                               // superseded while the request was in flight
            fetch(`/api/jobs/${encodeURIComponent(id)}/cancel`, { method: 'POST' }).catch(() => {});
            return;
        }
        _full.taskId = id;
        if (!(await _followFullModel(id, key))) return;        // superseded or cancelled
        const res = await fetch(`/api/export/model-parts/${id}`);
        if (!res.ok) throw new Error(`parts HTTP ${res.status}`);
        const buffer = await res.arrayBuffer();
        if (_full.key !== key) return;
        Object.assign(_full, { state: 'done', buffer, taskId: null });
        _showCityFull();
    } catch (e) {
        if (_full.key !== key) return;
        _full.state = 'error';
        console.warn('[preview] finished model failed:', e);
        _fallBackToQuickView();
        _setStatusSuffix(_full.status, `finished model failed: ${e.message}`);
    }
}

const _withoutQuickView = (status) => status.replace(/, [\d,]+ buildings \(quick view\)/, '');
const _fullModelLabel = (faces) => `finished model as printed (${faces.toLocaleString()} faces)`;

/**
 * Replace the quick view and the preview terrain with the finished model's parts
 * (_full.buffer, in _full.frame). Only over a good preview: a building or failed
 * one has no frame to put them in. A part file that cannot be drawn leaves the
 * preview as it is and says so in the status line; it never fails the preview.
 */
function _showCityFull() {
    if (window.appState?.modelPreviewState !== 'ready' || !_full.buffer || !V.modelScene) return;
    const buildingsColor = document.getElementById('layerBuildingsColor')?.value || '#c8b89a';
    const cmap = document.getElementById('viewerColormap')?.value || 'terrain';
    const group = new THREE.Group();
    let faces = 0;
    try {
        // parse a copy: toViewerFrame works in place and the buffer is shown again later
        for (const part of parseModelParts(_full.buffer.slice(0))) {
            toViewerFrame(part, _full.frame);
            // flatShading: the parts are welded solids, so a roof vertex is shared
            // with the walls under it; averaged normals smear that corner and make a
            // block of prisms read as torn, tilted shards.
            const mesh = new THREE.Mesh(new THREE.BufferGeometry(), new THREE.MeshStandardMaterial({
                color: partColor(part.name, buildingsColor), flatShading: true }));
            mesh.name = part.name;                 // the layer's own name, for recolouring
            group.add(mesh);                       // before filling it, so a failure still frees it
            const g = mesh.geometry;
            g.setAttribute('position', new THREE.BufferAttribute(part.positions, 3));
            g.setIndex(new THREE.BufferAttribute(part.indices, 1));
            g.computeVertexNormals();
            if (part.name === 'terrain') {
                // The model's own terrain, not the preview mesh: every other part's
                // walls run from below the ground up (city_model.build_layer), and
                // against the preview terrain, which the layers are not cut into,
                // that buried wall showed. (The "hollow outline" look itself was
                // toViewerFrame turning every part inside out; fixed there.)
                // Flat-shaded like the rest: the solid is welded, so smooth normals
                // would round its vertical sides into the ground.
                mesh.material.vertexColors = true;
                g.setAttribute('color', new THREE.BufferAttribute(_heightColors(part.positions, cmap), 3));
            }
            _applyViewMode(mesh);
            faces += part.indices.length / 3;
        }
    } catch (e) {
        group.traverse(o => { if (o.isMesh) _disposeMesh(o); });
        console.warn('[preview] finished model could not be drawn:', e);
        _fallBackToQuickView();
        _setStatusSuffix(_full.status, `finished model could not be drawn: ${e.message}`);
        return;
    }
    _removeCityFull();
    _removeCityQuick();
    // The preview terrain is the same ground, one stage earlier: drawn together
    // they z-fight. Kept when the parts bring no ground of their own. Restored by
    // _removeCityFull.
    if (V.terrainMesh && group.getObjectByName('terrain')) V.terrainMesh.visible = false;
    // What refreshCityLayers compares a layer edit against, and restores on undo.
    group.userData = { key: _full.key, layers: _full.layers, buffer: _full.buffer, faces, frame: _full.frame };
    V.cityFullGroup = group;
    V.modelScene.add(group);
    V.needsRender = true;
    _setStatusSuffix(_withoutQuickView(_full.status), _fullModelLabel(faces));
    if (cmap === 'satellite') _applySatelliteTexture();   // the parts show the ramp until the image is in
    else if (HEIGHT_RAMPS.has(cmap) || cmap === 'none') _paintFullParts(cmap); // shared height scale / Layers palette
    _emitColorsChanged();   // the legend now lists the finished model's parts
}

/**
 * A City model layer was edited (ModelContainer.vue's cityLayer_* controls). The
 * quick-view buildings follow the Buildings row at once; on a shown finished model,
 * the parts of layers now off are hidden at once and changed buildings give way
 * to the quick view. The finished model itself is rebuilt after the usual 1.5 s,
 * since the layers are part of its request (export-handlers.js::cityExportBody).
 */
export function refreshCityLayers() {
    const last = V._lastPreview;
    if (!last || !V.modelScene || window.appState?.modelPreviewState !== 'ready') return;
    const req = _fullModelRequest();
    let quick = 0;
    if (V.cityFullGroup) {
        const hide = staleParts(V.cityFullGroup.userData.layers, req?.layers);
        for (const m of V.cityFullGroup.children) {
            m.userData.stale = hide.has(m.name);
            m.visible = !m.userData.stale && !_hiddenLayers.has(layerLabel(m.name));
        }
        if (hide.has('buildings')) quick = _updateCityQuickView(last.data);
        else _removeCityQuick();
        V.needsRender = true;
    } else {
        quick = _updateCityQuickView(last.data);
    }
    const base = last.statusFor(quick);
    _setStatusSuffix(base, V.cityFullGroup ? 'finished model updates for the layer change' : '');
    _scheduleFullModel(last.data, base, { keepShown: true, req });
}

/**
 * Buildings on the terrain preview (city-quickview.js) for a city-sized box with the
 * Buildings layer on and loaded; removed otherwise. Returns the building count.
 */
export function _updateCityQuickView(data) {
    _removeCityQuick();
    const st = window.appState;
    const bbox = st?.currentDemBbox || st?.selectedRegion;
    let feats = st?.osmCityData?.buildings?.features;
    const on = document.getElementById('cityLayer_buildings_enabled')?.checked ?? true;
    if (!bbox || !feats?.length || !on || !data.scale || !st.lastDemData?.values?.length
        || haversineDiagKm(bbox.north, bbox.south, bbox.east, bbox.west) > (CITY_COARSE_MAX_DIAG_KM ?? 25)) {
        return 0;
    }
    // F-CUT: the preview grid is the cut's crop of the DEM, so map onto that crop.
    let dem = _raw(st.lastDemData), box = bbox;
    const cut = getActiveCut();
    if (cut) {
        const crop = cropDemToCut(dem, bbox, cut.shape);
        if (crop !== dem) { dem = crop; box = crop.bbox; feats = featuresInBox(feats, box); }
    }
    if (hasOverrides(st.cityHeightOverrides)) feats = buildingsWithOverrides(feats, st.cityHeightOverrides);
    feats = withPartPatches(feats, _partPatchesFor(st?.selectedRegion?.name));
    feats = withoutOpenEnclosures(feats);   // the finished model prints these as a wall ring
    feats = withoutCoveredOutlines(feats);  // where parts exist they are the building
    const geoToPx = _buildGeoToPx(box.north, box.south, box.east, box.west, 0, 0, data.cols, data.rows);
    const t0 = performance.now();
    const bySource = st.heightColours !== 'plain' && streetViewCount(feats) > 0;
    const g = buildingPrisms(feats, {
        colorOf: bySource ? (p) => hexToRgb(HEIGHT_CLASS_COLOURS[heightClass(p)]) : undefined,
        // geoToPx gives pixel-edge coordinates; preview vertices sit on pixel centres.
        toPx: (lat, lon) => { const p = geoToPx(lat, lon); return { x: p.x - 0.5, y: p.y - 0.5 }; },
        // lastDemData stays reactive (vmin/vmax change in place); read its raw grid.
        groundMm: demGroundMm(dem, data.cols, data.rows, data.scale),
        zMmPerM: data.scale.z_mm_per_m,
        mmPerPx: data.mm_per_pixel ?? 1,
        multiplier: parseFloat(document.getElementById('cityLayer_buildings_value')?.value) || 1,
        triangulate: (contour, holes) => THREE.ShapeUtils.triangulateShape(
            contour.map(([x, y]) => new THREE.Vector2(x, y)),
            holes.map(h => h.map(([x, y]) => new THREE.Vector2(x, y)))),
    });
    const { scale, xOffset, zOffset } = V.geometry_scale_for_overlays;
    const p = g.positions;
    for (let i = 0; i < p.length; i += 3) {
        p[i] = p[i] * scale - xOffset; p[i + 1] *= scale; p[i + 2] = p[i + 2] * scale - zOffset;
    }
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.BufferAttribute(p, 3));
    geometry.setIndex(new THREE.BufferAttribute(g.indices, 1));
    if (g.colors) geometry.setAttribute('color', new THREE.BufferAttribute(g.colors, 3));
    geometry.computeVertexNormals();
    const color = _quickColor();
    // flatShading for the same reason as the finished parts: extruded footprints
    // share roof and wall vertices, and smooth normals round their edges away.
    V.cityQuickMesh = new THREE.Mesh(geometry, new THREE.MeshStandardMaterial({
        color: g.colors ? '#ffffff' : color, vertexColors: !!g.colors, side: THREE.DoubleSide, flatShading: true }));
    V.cityQuickMesh.userData.pick = { owners: g.owners, feats };
    V.cityQuickMesh.userData.origIndex = g.indices;
    _applyViewMode(V.cityQuickMesh);
    _paintQuickSatellite();
    V.cityQuickMesh.visible = !_hiddenLayers.has('Buildings');
    V.modelScene.add(V.cityQuickMesh);
    V.needsRender = true;
    _emitColorsChanged();
    console.info(`[preview] ${g.count} buildings (quick view) in ${Math.round(performance.now() - t0)} ms`);
    return g.count;
}

/**
 * Landmark part patches for a region (GET /api/regions/{name}/landmark-parts), fetched once per
 * region. Until they arrive this returns {} and the quick view is redrawn when they do.
 */
const _partPatches = { region: null, patches: {} };
function _partPatchesFor(region) {
    if (!region) return {};
    if (_partPatches.region !== region) {
        _partPatches.region = region;
        _partPatches.patches = {};
        fetch(`/api/regions/${encodeURIComponent(region)}/landmark-parts`)
            .then(r => (r.ok ? r.json() : null))
            .then((j) => {
                if (_partPatches.region !== region || !j?.patches || !Object.keys(j.patches).length) return;
                _partPatches.patches = j.patches;
                if (V.cityQuickMesh && V._lastPreview) _full.status = V._lastPreview.statusFor(_updateCityQuickView(V._lastPreview.data));
            })
            .catch(() => { /* the quick view stays with OSM part heights */ });
    }
    return _partPatches.patches;
}

/** Status-line text saying why the preview has no buildings ('' when there is nothing to say). */
export function _noBuildingsText() {
    const st = window.appState;
    const b = st?.currentDemBbox || st?.selectedRegion;
    const text = noBuildingsNotice({
        layerOn: document.getElementById('cityLayer_buildings_enabled')?.checked ?? true,
        diagKm: b ? haversineDiagKm(b.north, b.south, b.east, b.west) : null,
        maxKm: CITY_COARSE_MAX_DIAG_KM ?? 25,
        cityData: st?.osmCityData || null,
        fetch: st?.cityFetch || null,
    });
    return text ? ` · ⚠ ${text}` : '';
}

/** The city fetch ended without data: say so on the status line (nothing else re-draws it). */
export function refreshCityNotice() {
    const last = V._lastPreview;
    if (!last || V.cityQuickMesh || V.cityFullGroup || _full.state === 'running') return;
    _setStatusSuffix(last.statusFor(0), '');
}

/** Street View / photo heights on the buildings shown (status line). */
export function _svCount() {
    return streetViewCount(window.appState?.osmCityData?.buildings?.features);
}

/** Recolour the preview buildings (Colours menu: by height source or plain). */
export function refreshCityQuickColours() {
    if (V._lastPreview && V.cityQuickMesh) _updateCityQuickView(V._lastPreview.data);
}

/** The building under the mouse in the preview, as a hover card in appState.heightHover. */
let _hoverAt = 0;
export function _hoverBuilding(e) {
    const now = performance.now();
    if (now - _hoverAt < 60) return;      // a raycast over tens of thousands of faces: not every move
    _hoverAt = now;
    const st = window.appState;
    const pick = V.cityQuickMesh?.userData.reordered ? null : V.cityQuickMesh?.userData.pick;
    if (!pick || !V.modelCamera) { if (st.heightHover) st.heightHover = null; return; }
    const rect = V.modelRenderer.domElement.getBoundingClientRect();
    const ndc = new THREE.Vector2(((e.clientX - rect.left) / rect.width) * 2 - 1,
        -((e.clientY - rect.top) / rect.height) * 2 + 1);
    V._raycaster = V._raycaster || new THREE.Raycaster();
    V._raycaster.setFromCamera(ndc, V.modelCamera);
    const hit = V._raycaster.intersectObject(V.cityQuickMesh, false)[0];
    let found = null;
    if (hit && hit.faceIndex != null) {
        const i = hit.faceIndex * 3;
        let lo = 0, hi = pick.owners.length - 1;
        while (lo <= hi) {
            const mid = (lo + hi) >> 1, o = pick.owners[mid];
            if (i < o.i0) hi = mid - 1; else if (i >= o.i1) lo = mid + 1; else { found = o; break; }
        }
    }
    const props = found ? pick.feats[found.f]?.properties : null;
    st.heightHover = props ? { ...hoverCard(props), x: e.clientX - rect.left, y: e.clientY - rect.top } : null;
}

/** Quick-view building colour: the palette's in the Layers style, else the Edit tab's. */
function _quickColor() {
    if (document.getElementById('viewerColormap')?.value === 'none') return layerColor('buildings');
    return document.getElementById('layerBuildingsColor')?.value || '#c8b89a';
}

/**
 * Quick-view buildings in Satellite mode with "Satellite image on roofs": roofs take the
 * terrain's drape (same texture, same pixel mapping as _buildMeshFromPreview, so a roof
 * shows the image of the ground it stands on) and walls keep the building colour.
 * Otherwise one plain material. Called when the quick view is built, when the terrain's
 * drape lands (_applySatelliteTexture), on a colour change and when the switch flips.
 */
export function _paintQuickSatellite() {
    const mesh = V.cityQuickMesh;
    if (!mesh) return;
    const g = mesh.geometry;
    const tex = (document.getElementById('viewerColormap')?.value === 'satellite' && window.appState?.viewerSatRoofs)
        ? (V.terrainMesh && _realMaterial(V.terrainMesh).map) : null;
    const frame = V.geometry_scale_for_overlays;
    const color = _quickColor();
    const hasVC = !!g.attributes.color;   // colours by height source (Colours menu)
    let mats;
    if (tex && frame?.cols) {
        if (!mesh.userData.split) mesh.userData.split = splitFacesBySlope(g.attributes.position.array, mesh.userData.origIndex);
        if (!g.attributes.uv) g.setAttribute('uv', new THREE.BufferAttribute(satelliteUVs(g.attributes.position.array, frame), 2));
        const { flat, steep } = mesh.userData.split;
        const ordered = new Uint32Array(flat.length + steep.length);
        ordered.set(flat);
        ordered.set(steep, flat.length);
        g.setIndex(new THREE.BufferAttribute(ordered, 1));
        g.clearGroups();
        g.addGroup(0, flat.length, 0);
        g.addGroup(flat.length, steep.length, 1);
        // The map is the terrain's: _removeCityQuick and _swapMaterial leave it alone.
        mesh.userData.reordered = true;   // face order no longer matches userData.pick.owners: no hover card
        mats = [new THREE.MeshStandardMaterial({ map: tex, side: THREE.DoubleSide, flatShading: true }),
            new THREE.MeshStandardMaterial({ color: hasVC ? '#ffffff' : color, vertexColors: hasVC, side: THREE.DoubleSide, flatShading: true })];
    } else {
        g.setIndex(new THREE.BufferAttribute(mesh.userData.origIndex, 1));
        g.clearGroups();
        mesh.userData.reordered = false;
        mats = new THREE.MeshStandardMaterial({ color: hasVC ? '#ffffff' : color, vertexColors: hasVC, side: THREE.DoubleSide, flatShading: true });
    }
    _swapMaterial(mesh, mats);   // disposes the old materials, not their (shared) map
    V.needsRender = true;
}

export function _removeCityQuick() {
    if (window.appState) window.appState.heightHover = null;
    if (!V.cityQuickMesh) return;
    V.modelScene.remove(V.cityQuickMesh);
    // Not _disposeMesh: its roofs may carry the terrain's texture, which stays in use.
    V.cityQuickMesh.geometry.dispose();
    const real = _realMaterial(V.cityQuickMesh);
    [].concat(real).forEach(m => m.dispose());
    if (V.cityQuickMesh.material !== real) V.cityQuickMesh.material.dispose();
    V.cityQuickMesh = null;
    V.needsRender = true;
    _emitColorsChanged();
}

