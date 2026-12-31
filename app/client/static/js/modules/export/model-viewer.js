/**
 * modules/model-viewer.js — Three.js 3D terrain viewer + puzzle export.
 *
 * Imported by main.js for its side effects (auto-rebuild wiring).
 *
 * previewModelIn3D() (build/replace terrain in the viewer) is module-local; the
 * auto-preview watcher at the bottom of this file calls it.
 *
 * Viewer API (named exports of viewer/*.js, imported where used):
 *   haversineDiagKm(N, S, E, W)                — bbox diagonal in km
 *   updatePuzzlePreview()                       — draw puzzle cut lines in viewer
 *   setViewerAutoRotate(val)             — orbit the camera around the model
 *   resetViewerCamera()                  — fit camera to everything shown
 *   rebuildViewerColors(cmap)            — recolor mesh from a colormap name
 *   viewerColorbar()                     — {ramp, minMm, maxMm, cmap} for the Model view's
 *                                                 colour bar (null without a mesh); window event
 *                                                 'viewer-colors-changed' fires after every recolour
 *                                                 or mesh build
 *   viewerLayers()                       — [{name, label, color, visible, count}] for the parts
 *                                                 drawn now (sublayers grouped under their legend
 *                                                 label, e.g. Buildings): the Layers style's legend
 *                                                 (colours: city-fullmodel.js LAYER_COLORS)
 *   setViewerLayerVisible(label, on)     — hide/show those meshes (view only, the export is
 *                                                 unchanged); reset when the model is rebuilt
 *   setViewerNormals(bool)               — toggle normals-debug material (every mesh)
 *   setViewerWireframe(bool)             — toggle wireframe (every mesh)
 *   refreshCityLayers()                  — City model layer edited: quick view now,
 *                                                 finished model rebuilt after 1.5 s
 *   updateBedOutline()                   — redraw the printer-bed outline
 *   puzzleEdgesFor(cols, rows)           — dragged cut positions {col_edges_mm,
 *                                                 row_edges_mm} for that grid, or null
 *   resetPuzzleEdges()                   — back to the even split
 *   clearViewerModel()                   — drop the previous region's mesh,
 *                                                 overlays, HUD and dragged cuts, and the pieces
 *   Pieces view (F-VIEWMODES phase B; helpers in pieces-utils.js):
 *   showPieces(buffer, info)             — build one mesh per piece from a parts file
 *                                                 (/api/export/pieces/{id}, model mm) in the group
 *                                                 `piecesGroup`; info = [{key, bbox_mm}] or null.
 *                                                 Returns [{key, color, size:[w,d,h] mm, col, row}]
 *   setPiecesMode(on)                    — Pieces view on: the normal model and cut lines
 *                                                 are not drawn, the pieces are; off restores it
 *   setPieceVisible(key, on)             — show / hide one piece
 *   setPiecesExplode(mm)                 — move each piece outward by mm per grid step
 *   isolatePiece(key|null)               — only that piece, or null for all again
 *   selectPiece(key|null)                — highlight a piece (the list calls it)
 *   clearPieces()                        — drop the pieces
 *   event 'pieces-selected' {detail:{key|null}} — a click on a piece (or on empty space)
 *   Print view (F-VIEWMODES phase C; the parser is gcode-view.js):
 *   showGcode(parsed)                    — draw parseGcode() output as line segments in
 *                                                 `gcodeGroup` (bed mm -> viewer frame: x, y -> -z,
 *                                                 z -> y, centred on the bed, model SCALE), one
 *                                                 buffer with a draw range per layer. Returns the
 *                                                 layer count; shows the top layer
 *   setGcodeLayer(n)                     — layers 1..n shown, layer n bright, the rest dimmed
 *   setGcodeTravel(on)                   — blue travel moves of the current layer
 *   setGcodeColorBy(mode)                — 'type' (Cura's line-type colours), 'speed', 'width',
 *                                                 'height' or 'flow' (blue-green-yellow-red ramp over the
 *                                                 2nd-98th percentile); recolours, no re-parse
 *   setGcodeTypeVisible(name, on)        — show/hide one ";TYPE:" (Line type mode); name is e.g. 'SKIN'
 *   gcodeLegend()                        — legend of the current colouring (see its doc), null without gcode
 *   setGcodeMode(on)                     — Print view on: the model and pieces are not drawn,
 *                                                 the gcode is; camera fits the gcode. Off restores
 *   clearGcode()                         — drop the gcode
 *
 * Puzzle cut lines (updatePuzzlePreview) are drawn at appState.puzzleEdges when
 * they belong to the current grid, else evenly, with the jigsaw knobs the
 * export sends (modules/export/puzzle-cuts.js jigsawCuts), draped on the terrain.
 * appState.cutView picks hidden (the default), shown, or 'edit', where a plain
 * left drag near a line moves that cut and fires 'puzzle-edges-changed'.
 *
 * Zoom: the wheel scales the camera distance by exp(deltaY * 0.0017) (~18 % per notch), toward
 * the terrain point under the cursor when zooming in; the minimum distance is 2 % of the fitted
 * distance. While dragging or zooming (and 150 ms after) the drawing buffer is at pixel ratio 1.
 *
 * The HUD (#viewerHud, top left) holds the mesh stats and the printer bed's
 * size and fit warning, so nothing is written over the model itself.
 *
 * State exposed on window.appState:
 *   window.appState.terrainMesh  — current terrain mesh (or null)
 *   window.appState.modelPreviewState — 'idle' | 'building' | 'ready' | 'error'
 *
 * External dependencies:
 *   THREE                                       — global Three.js
 *   window.appState.generatedModelData
 *   window.appState.lastDemData
 *   window.showToast(msg, type)                 — file-top global in app.js
 *   window.mapElevationToColor(t, cmap)         — from dem-loader.js (loaded first)
 */

import { V } from './viewer/state.js';
import { EV, events } from '../core/events.js';
import { registerCutHooks } from './cut-hooks.js';
import { _cancelFullModel, _removeCityFull, _removeCityQuick, refreshCityLayers } from './viewer/city.js';
import { _disposeMesh } from './viewer/colors.js';
import { _previewGate, previewModelIn3D } from './viewer/preview.js';
import { _renderHud } from './viewer/overlays.js';
import { clearGcode } from './viewer/gcode.js';
import { clearPieces } from './viewer/pieces.js';

/**
 * Drop everything the previous region left in the viewer: the terrain mesh,
 * the city meshes, the overlays, the HUD and the dragged puzzle cuts, and
 * supersede a preview that is still building.
 *
 * Called when the selected region changes (vue/composables/useRegionSelection.ts), so the
 * old box is never on screen beside the new region's settings.
 */
export function clearViewerModel() {
    V._previewSeq++;
    // The superseded preview's mesh will never be shown, so the same body must
    // not be skipped as a duplicate when this region is selected again.
    _previewGate.reset();
    V._lastPreview = null;
    window.appState.puzzleEdges = null;
    window.appState.modelPreviewState = 'idle';
    V._hudMeshLines = [];
    V._hudBed = null;
    V._hudGrid = '';
    _renderHud();
    const status = document.getElementById('modelStatus');
    if (status) status.textContent = '';
    // A background City Model build of the old region polls /api/export/status and
    // writes its progress into #modelStatus; clearing the key supersedes it (the
    // poll returns on its next tick) and cancels one that is only scheduled.
    _cancelFullModel();
    clearPieces();
    clearGcode();
    if (!V.modelScene) return;
    _removeCityFull();
    _removeCityQuick();
    if (V.terrainMesh) {
        V.modelScene.remove(V.terrainMesh);
        _disposeMesh(V.terrainMesh);
        V.terrainMesh = null;
        window.appState.terrainMesh = null;
    }
    ['groundGrid', 'axesHelper', 'vertScale', 'horizScale', 'bedOutline', 'puzzleCuts']
        .forEach(name => {
            const old = V.modelScene.getObjectByName(name);
            if (!old) return;
            old.traverse(c => { c.geometry?.dispose(); c.material?.map?.dispose(); c.material?.dispose(); });
            V.modelScene.remove(old);
        });
    V.geometry_scale_for_overlays = { scale: 1, cols: 0, rows: 0, totalHeightMm: 0 };
    V.needsRender = true;
}

/**
 * Auto-rotate orbits the camera, as OrbitControls.autoRotate would (the page loads
 * three.js core only, so the viewer's own orbit code does it): turning the scene's
 * objects instead left every part but the terrain, the cut lines and the bed
 * outline standing still.
 */
export function setViewerAutoRotate(val) {
    V.viewerAutoRotate = !!val;
    V.needsRender = true;
}

// The F-DETAIL switches are part of the finished model's request (cityExportBody) too.
if (typeof document !== 'undefined') {
    const detailControl = /^(city(Alhambra|RoofShapes|Trees)|trailsShow(Ski|Hiking|Areas))$/;
    ['input', 'change'].forEach((type) => document.addEventListener(type, (e) => {
        if (detailControl.test(e.target?.id || '')) refreshCityLayers();
    }));
}

// ─────────────────────────────────────────────────────────────────────────────
// Auto-rebuild wiring
// ─────────────────────────────────────────────────────────────────────────────
// Replaces the manual Generate/Preview buttons. The mesh is rebuilt:
//   1. when any Fetch-tab input changes (debounced),
//   2. when the model container becomes visible (entering the Extrude view),
//   3. when a fresh DEM is loaded while the Extrude view is already open.
// All triggers funnel into _scheduleRebuild() which guards on (DEM available)
// AND (model container visible) before firing previewModelIn3D().

const _FETCH_INPUT_IDS = [
    'mmPerPixel', 'exportModelHeight', 'exportBaseHeight',
    'exportExaggeration', 'exportZMode', 'exportMedian', 'exportSeaLevelCap', 'viewerSolidPreview',
    'exportEngraveLabel', 'exportContours', 'exportContourInterval', 'exportContourStyle',
];
// Text input: use 'input' (not 'change') so the preview updates as you type,
// not only after the field loses focus.
const _FETCH_INPUT_IDS_LIVE = ['exportLabelText'];

let _rebuildTimer = null;

export function _scheduleRebuild() {
    if (_rebuildTimer) clearTimeout(_rebuildTimer);
    _rebuildTimer = setTimeout(_doAutoRebuild, 200);
}

// A new DEM while the Extrude view is open, and a changed cut (cut-state.js::setCuts).
events.on(EV.DEM_LOADED, _scheduleRebuild);
registerCutHooks({ rebuild: _scheduleRebuild });

function _doAutoRebuild() {
    _rebuildTimer = null;
    const ldd = window.appState?.lastDemData;
    if (!ldd?.values?.length) return;            // no DEM yet — silent skip
    const mc = document.getElementById('modelContainer');
    if (!mc) return;
    if (mc.classList.contains('hidden')) return; // not visible — silent skip
    if (mc.style.display === 'none') return;
    previewModelIn3D();
}

function _attachAutoRebuildListeners() {
    for (const id of _FETCH_INPUT_IDS) {
        document.getElementById(id)?.addEventListener('change', _scheduleRebuild);
    }
    for (const id of _FETCH_INPUT_IDS_LIVE) {
        document.getElementById(id)?.addEventListener('input', _scheduleRebuild);
    }
    // First build when the user switches into the Extrude view.
    const mc = document.getElementById('modelContainer');
    if (mc) {
        new MutationObserver(_scheduleRebuild)
            .observe(mc, { attributes: true, attributeFilter: ['class', 'style'] });
    }
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', _attachAutoRebuildListeners);
} else {
    // Defer one tick so the Vue components have mounted their inputs.
    setTimeout(_attachAutoRebuildListeners, 0);
}
