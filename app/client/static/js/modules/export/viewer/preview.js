/**
 * viewer/preview.js — the preview build: build parameters, the request gate, the mesh from the server response.
 * Split from model-viewer.js (F-SPLITFILES); behaviour unchanged.
 */

import { V, _full } from './state.js';
import { _applySatelliteTexture, _applyViewMode, _disposeMesh, _elevColor, _emitColorsChanged } from './colors.js';
import {
    _cancelFullModel, _fullModelRequest, _noBuildingsText, _scheduleFullModel, _svCount, _updateCityQuickView, refreshCityLayers,
} from './city.js';
import { _updateHud, _updateSceneOverlays } from './overlays.js';
import { initModelViewer, resetViewerCamera } from './camera.js';
import { updatePuzzlePreview } from './pieces.js';
import { withCut } from '../cut-state.js';
import { _demSettings, _setExportButtonsEnabled, citySurveyCoverageReady } from '../export-handlers.js';
import { showToast } from '../../core/ui-helpers.js';
import { api } from '../../core/api.js';
import { updatePrintDimensions } from '../../dem/dem-main.js';

// ─────────────────────────────────────────────────────────────────────────────
// Preview
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Read a numeric form field. `parseFloat(x) || default` turned a legitimate 0
 * (no base plate) into the default, so this falls back only on a value that
 * is not a number, or - for fields where zero is meaningless - not positive.
 */
export function _num(id, fallback, { positive = false, int = false } = {}) {
    const raw = document.getElementById(id)?.value;
    const v = int ? parseInt(raw, 10) : parseFloat(raw);
    if (!Number.isFinite(v) || (positive && v <= 0)) return fallback;
    return v;
}

/**
 * Every field that shapes the mesh, read from the Extrude form in one place.
 * The preview sends exactly this, stores it on generatedModelData, and every
 * export reuses the stored copy - so a downloaded file is always the model the
 * viewer last showed, never a mix of that and whatever the form says now.
 */
export function _readBuildParams() {
    const checked = (id) => document.getElementById(id)?.checked || false;
    return {
        model_height:     _num('exportModelHeight', 20, { positive: true }),
        base_height:      _num('exportBaseHeight', 5),
        exaggeration:     _num('exportExaggeration', 1.0, { positive: true }),
        mm_per_pixel:     _num('mmPerPixel', 1.0, { positive: true }),
        z_mode:           document.getElementById('exportZMode')?.value || 'auto',
        median_size:      parseInt(document.getElementById('exportMedian')?.value ?? '3', 10),
        sea_level_cap:    checked('exportSeaLevelCap'),
        engrave_label:    checked('exportEngraveLabel'),
        label_text:       document.getElementById('exportLabelText')?.value
                          || window.appState?.selectedRegion?.name || 'terrain',
        contours:         checked('exportContours'),
        contour_interval: _num('exportContourInterval', 100, { positive: true, int: true }),
        contour_style:    document.getElementById('exportContourStyle')?.value || 'engraved',
    };
}

/**
 * Remembers the last preview request so an identical one is not sent again.
 *
 * Every DEM re-render (recolour, rescale, a layer finishing its load) calls the
 * auto-rebuild, and so does entering the Extrude view; none of them change the
 * mesh, but each used to POST the same body and have the server rebuild the same
 * 700k-face mesh. The request body fully determines the mesh (it carries the DEM
 * handle, or the edited values themselves), so its serialisation is the key.
 *
 * A request is skipped while an identical one is in flight, or once it has
 * succeeded and its mesh is still the one shown; a failed one may be retried.
 * Pure (no DOM), so it is unit-tested directly.
 */
function _createPreviewGate() {
    let last = null;   // { key, state: 'pending' | 'done' | 'failed' }
    return {
        /** True if a request with this key would repeat the in-flight or shown mesh. */
        isDuplicate(key, meshShown) {
            if (last === null || last.key !== key) return false;
            return last.state === 'pending' || (last.state === 'done' && meshShown);
        },
        /** Record a request about to be sent; returns the ticket to settle. */
        begin(key) {
            last = { key, state: 'pending' };
            return last;
        },
        /** Mark a request finished. A ticket superseded by a newer begin() is ignored. */
        settle(ticket, ok) {
            if (ticket === last) last.state = ok ? 'done' : 'failed';
        },
        /** Forget the last request (the viewer was cleared): an identical one is sent again. */
        reset() {
            last = null;
        },
    };
}

export const _previewGate = _createPreviewGate();

// Rebuilds fire on every settings change, so two can overlap. Each request
// takes a number; a response that is not the latest is dropped, or a slow
// older answer could land last and become the model the export ships.

export async function previewModelIn3D() {
    const ldd = window.appState?.lastDemData;
    if (!ldd?.values?.length) {
        showToast('Load a DEM first (Edit tab → Reload).', 'warning'); return;
    }

    const build = _readBuildParams();
    const ds = _demSettings ? _demSettings() : {};
    // F-CUT: the active cut crops the preview; a change of cut is a new key, so it rebuilds.
    const body = withCut({
        ...ds,
        ...build,
        // View-only: the exported file is always a closed solid. Absent
        // checkbox means solid, matching the server default.
        solid: document.getElementById('viewerSolidPreview')?.checked ?? true,
    });
    const key = JSON.stringify(body);
    // Once generatedModelData is cleared (a failed rebuild, a reset) the viewer no
    // longer shows this key's mesh, so the same body is worth sending again.
    if (_previewGate.isDuplicate(key, !!window.appState.generatedModelData)) return;

    const seq = ++V._previewSeq;
    const ticket = _previewGate.begin(key);
    const statusEl = document.getElementById('modelStatus');
    if (statusEl) statusEl.textContent = '⏳ Building mesh…';
    window.appState.modelPreviewState = 'building';

    if (!V.modelRenderer) initModelViewer();

    const hadModel = !!window.appState.generatedModelData;
    try {
        const { data, error: previewErr } = await api.export.preview(body);
        if (seq !== V._previewSeq) {                // superseded by a newer rebuild or a clear
            _previewGate.settle(ticket, false);
            return;
        }
        if (previewErr) throw new Error(previewErr);

        const cmap = document.getElementById('viewerColormap')?.value || 'terrain';
        _replaceMesh(_buildMeshFromPreview(data, cmap));
        _emitColorsChanged();
        if (cmap === 'satellite') _applySatelliteTexture();
        _updateHud(data);
        _updateSceneOverlays(data);
        const quick = _updateCityQuickView(data);

        window.appState.generatedModelData = {
            values: ldd.values, width: ldd.width, height: ldd.height,
            vmin: ldd.vmin, vmax: ldd.vmax,
            // What the export sends: the same DEM settings and build fields
            // this preview was made from.
            demSettings: ds,
            buildParams: build,
            // Printed height (mm) of this preview, base included: the Printed size card.
            zMaxMm: data.z_max,
            // Legacy names, still read by the cross-section export.
            mmPerPixel: build.mm_per_pixel,
            modelHeight: build.model_height,
            exaggeration: build.exaggeration,
            baseHeight: build.base_height,
        };
        _previewGate.settle(ticket, true);
        window.appState.modelPreviewState = 'ready';
        _setExportButtonsEnabled(true);
        updatePrintDimensions();     // peak height from this preview's z_max
        window.appState._updateWorkflowStepper?.();
        const w = data.cols ?? ldd.width, h = data.rows ?? ldd.height;   // a cut shows its own grid
        const warn = data.composite_error ? `  ⚠ composite failed, raw DEM shown` : '';
        const statusFor = (n) => `Preview: ${w}×${h}, `
            + `${data.face_count.toLocaleString()} faces, `
            + `${(data.z_max ?? 0).toFixed(1)} mm tall`
            + (n ? `, ${n.toLocaleString()} buildings (quick view)`
                + (_svCount() ? ` · ${_svCount().toLocaleString()} with Street View heights` : '')
                : _noBuildingsText()) + warn;
        // Only what the quick view and the City Model frame read: the vertices are large.
        V._lastPreview = {
            data: { scale: data.scale, cols: data.cols, rows: data.rows, mm_per_pixel: data.mm_per_pixel },
            statusFor,
        };
        if (statusEl) statusEl.textContent = statusFor(quick);
        _scheduleFullModel(V._lastPreview.data, statusFor(quick));
        // The request reads survey coverage synchronously; asked for the first time it is
        // still 'unknown' and the trees are left out. Rebuild once the answer is in.
        const preview = V._lastPreview;
        citySurveyCoverageReady().then(() => {
            if (V._lastPreview === preview && _fullModelRequest()?.key !== _full.key) refreshCityLayers();
        });
        resetViewerCamera();
        if (data.composite_error) {
            showToast('Server composite failed - preview shows the raw DEM: '
                + data.composite_error, 'error', 8000);
        } else if (!hadModel) {
            // Only on the first build; a toast per keystroke piles up.
            showToast('3D preview ready — drag to rotate, shift+drag to pan, scroll to zoom.', 'success');
        }
    } catch (e) {
        _previewGate.settle(ticket, false);
        if (seq !== V._previewSeq) return;
        // The form no longer matches any mesh, so there is nothing honest to
        // export: drop the stale model and disable the buttons until a rebuild
        // succeeds.
        window.appState.generatedModelData = null;
        window.appState.modelPreviewState = 'error';
        // The background City Model belongs to the last good preview: stop it, or
        // its poll writes over the error below and its result is drawn anyway.
        V._lastPreview = null;
        _cancelFullModel();
        _setExportButtonsEnabled(false);
        window.appState._updateWorkflowStepper?.();
        if (statusEl) statusEl.textContent = '❌ ' + e.message;
        showToast('Preview failed: ' + e.message, 'error');
    }
}

function _buildMeshFromPreview(data, cmap) {
    // numpy2stl vertex layout: [col, row, z_mm] — x and y are PIXEL indices
    // (server keeps them as ints to halve JSON payload), z is in mm.
    // Multiply pixel coords by mm_per_pixel here so the viewer renders the
    // real physical dimensions (1 px → mm_per_pixel mm).
    // Three.js layout: x=col (→right), y=z_mm (→up), z=row (→back).
    //
    // Then scale all three axes by the SAME factor so the viewer preserves
    // the real aspect ratio.
    const rawVerts = data.vertices;
    const rawFaces = data.faces;
    const mmPerPx  = data.mm_per_pixel ?? 1.0;
    const widthMm  = Math.max(data.cols * mmPerPx, 1);
    const depthMm  = Math.max(data.rows * mmPerPx, 1);
    // The server reports the mesh's real top; model_height + base ignores
    // exaggeration, which multiplies the relief.
    const totalHeightMm = Number.isFinite(data.z_max)
        ? data.z_max
        : (data.model_height || 0) * (data.exaggeration || 1) + (data.base_height || 0);
    // Longest physical dimension maps to 100 display units; others scale equally.
    const longest = Math.max(widthMm, depthMm, totalHeightMm, 1);
    const SCALE = 100 / longest;

    const xOffset = (widthMm * SCALE) / 2;
    const zOffset = (depthMm * SCALE) / 2;
    const zMin    = data.z_min;
    const zRange  = Math.max(data.z_max - data.z_min, 1);

    const positions = new Float32Array(rawVerts.length * 3);
    const colors    = new Float32Array(rawVerts.length * 3);
    // Texture coordinates from the DEM pixel of each vertex, for the satellite
    // drape (_applySatelliteTexture): u = column, v = 1 at row 0 (north).
    const uvs       = new Float32Array(rawVerts.length * 2);
    const uDen = Math.max(data.cols - 1, 1), vDen = Math.max(data.rows - 1, 1);
    const vertexCmap = cmap === 'satellite' ? 'terrain' : cmap;
    for (let i = 0; i < rawVerts.length; i++) {
        const [c, r, z] = rawVerts[i];
        uvs[i * 2] = c / uDen;
        uvs[i * 2 + 1] = 1 - r / vDen;
        positions[i * 3]     = c * mmPerPx * SCALE - xOffset; // x (mm in display units)
        positions[i * 3 + 1] = z * SCALE;                     // y (z is already mm)
        positions[i * 3 + 2] = r * mmPerPx * SCALE - zOffset; // z (mm in display units)

        const rgb = _elevColor((z - zMin) / zRange, vertexCmap);
        colors[i * 3] = rgb[0]; colors[i * 3 + 1] = rgb[1]; colors[i * 3 + 2] = rgb[2];
    }

    if (cmap !== 'none') _paintWater(colors, data.water_idx, data.water_pct);

    // Top surface height (mm) per DEM pixel, so the cut lines can lie on the terrain.
    const topZ = _topSurfaceGrid(rawVerts, rawFaces, data.cols, data.rows);

    // Stash physical dims (mm) and the display-scale factor for overlay code.
    V.geometry_scale_for_overlays = {
        scale: SCALE,
        widthMm, depthMm, totalHeightMm,
        // The mesh spans pixel centres 0..cols-1: the model the server cuts.
        modelWidthMm: Math.max(data.cols - 1, 1) * mmPerPx,
        modelDepthMm: Math.max(data.rows - 1, 1) * mmPerPx,
        xOffset, zOffset,
        topZ, cols: data.cols, rows: data.rows, mmPerPx,
    };

    const indices = new Uint32Array(rawFaces.length * 3);
    for (let i = 0; i < rawFaces.length; i++) {
        indices[i * 3] = rawFaces[i][0]; indices[i * 3 + 1] = rawFaces[i][1]; indices[i * 3 + 2] = rawFaces[i][2];
    }

    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    geometry.setAttribute('color',    new THREE.BufferAttribute(colors, 3));
    geometry.setAttribute('uv',       new THREE.BufferAttribute(uvs, 2));
    geometry.setIndex(new THREE.BufferAttribute(indices, 1));
    geometry.computeVertexNormals();

    const material = new THREE.MeshStandardMaterial({
        vertexColors: true, flatShading: false, side: THREE.DoubleSide,
    });
    const mesh = new THREE.Mesh(geometry, material);
    // Kept so a colormap change (_rebuildColors) paints the water again.
    mesh.userData.water = { idx: data.water_idx, pct: data.water_pct };
    return mesh;
}

/**
 * Highest mesh surface (mm) over each DEM pixel. The mesh is adaptive, so most pixels
 * have no vertex: every face is rasterised over the pixels it covers (side walls have
 * no area in plan and drop out), keeping the highest z, as the cut lines need it.
 */
function _topSurfaceGrid(verts, faces, cols, rows) {
    const top = new Float32Array(cols * rows).fill(-Infinity);
    for (const [a, b, c] of faces) {
        const [x0, y0, z0] = verts[a], [x1, y1, z1] = verts[b], [x2, y2, z2] = verts[c];
        const det = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2);
        if (Math.abs(det) < 1e-9) continue;
        const cMin = Math.max(0, Math.ceil(Math.min(x0, x1, x2))), cMax = Math.min(cols - 1, Math.floor(Math.max(x0, x1, x2)));
        const rMin = Math.max(0, Math.ceil(Math.min(y0, y1, y2))), rMax = Math.min(rows - 1, Math.floor(Math.max(y0, y1, y2)));
        for (let r = rMin; r <= rMax; r++) {
            for (let col = cMin; col <= cMax; col++) {
                const l0 = ((y1 - y2) * (col - x2) + (x2 - x1) * (r - y2)) / det;
                const l1 = ((y2 - y0) * (col - x2) + (x0 - x2) * (r - y2)) / det;
                const l2 = 1 - l0 - l1;
                if (l0 < -1e-6 || l1 < -1e-6 || l2 < -1e-6) continue;
                const z = l0 * z0 + l1 * z1 + l2 * z2, k = r * cols + col;
                if (z > top[k]) top[k] = z;
            }
        }
    }
    return top;
}

/**
 * Colour the carved rivers, lakes and the open sea like the Edit map does
 * (water-hydrology-combined.js): rivers (30, 100, 200), more opaque the deeper,
 * open sea (0, 100, 255). The server sends the water vertices and their relative
 * carve depth in % (200 = open sea). Opacity starts at 0, not Edit's 60/255: vertex
 * colours spread over whole triangles, so the Amazon's order-1 streams (62 % of the
 * cells) tinted all the land blue.
 */
export function _paintWater(colors, idx, pct) {
    if (!idx?.length) return;
    for (let k = 0; k < idx.length; k++) {
        const sea = pct[k] > 100;
        const [r, g, b] = sea ? [0, 100 / 255, 1] : [30 / 255, 100 / 255, 200 / 255];
        const a = sea ? 150 / 255 : Math.min(1, pct[k] / 100) * 220 / 255;
        const i = idx[k] * 3;
        colors[i] = colors[i] * (1 - a) + r * a;
        colors[i + 1] = colors[i + 1] * (1 - a) + g * a;
        colors[i + 2] = colors[i + 2] * (1 - a) + b * a;
    }
}

function _replaceMesh(newMesh) {
    if (V.terrainMesh) {
        V.modelScene.remove(V.terrainMesh);
        _disposeMesh(V.terrainMesh);
    }
    V.terrainMesh = newMesh;
    _applyViewMode(V.terrainMesh);
    V.modelScene.add(V.terrainMesh);
    window.appState.terrainMesh = V.terrainMesh;
    V.needsRender = true;
    updatePuzzlePreview();
}
