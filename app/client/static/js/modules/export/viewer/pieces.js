/**
 * viewer/pieces.js — puzzle cut lines, the Pieces view and dragging cuts.
 * Split from model-viewer.js (F-SPLITFILES); behaviour unchanged.
 */

import {
    MIN_AUTO_PIECE_MM, evenEdges, gridKey, isCustom, jigsawCuts, minPieceMm, moveEdge, nearestEdge, roundEdges,
} from '../puzzle-cuts.js';
import { V, _full, _pieces } from './state.js';
import { _disposeMesh } from './colors.js';
import { _fitCamera, _visibleBounds } from './camera.js';
import { _makeTextSprite } from './overlays.js';
import { _num } from './preview.js';
import { defaultPieceMm, parseBedSize, piecesNeeded } from '../print-scale.js';
import { explodeOffsets, orientationSigns, parsePieceKey, pieceColor } from '../pieces-utils.js';
import { parseModelParts, toViewerFrame } from '../city-fullmodel.js';

// ─────────────────────────────────────────────────────────────────────────────
// Puzzle preview
// ─────────────────────────────────────────────────────────────────────────────

/**
 * The puzzle grid the Export tab describes: Split/Puzzle's Columns × Rows when
 * that is enabled, else the City Model's grid from its max piece size (the
 * server's plan_grid rule). null when neither puzzle is on or no mesh is shown.
 */
function _puzzleGrid() {
    const g = V.geometry_scale_for_overlays;
    if (!g.modelWidthMm) return null;
    const num = (id, fallback) => _num(id, fallback, { positive: true });
    let cols, rows;
    // Largest piece, tab included (server puzzle.py::piece_limit): the City field, else the bed.
    let limitMm = defaultPieceMm(parseBedSize(document.getElementById('bedSizeSelect')?.value,
        document.getElementById('bedCustomW')?.value, document.getElementById('bedCustomH')?.value));
    if (document.getElementById('puzzleEnabled')?.checked) {
        cols = Math.max(1, Math.round(num('splitCols', 3)));
        rows = Math.max(1, Math.round(num('splitRows', 3)));
    } else if (document.getElementById('cityPuzzleEnabled')?.checked) {
        const piece = num('cityPieceMm', limitMm);
        limitMm = piece;
        ({ cols, rows } = piecesNeeded(g.modelWidthMm, g.modelDepthMm, { w: piece, h: piece }, piece));
    } else {
        return null;
    }
    const key = gridKey(cols, rows, g.modelWidthMm, g.modelDepthMm);
    const saved = window.appState?.puzzleEdges;
    const own = saved && saved.key === key;
    // The knob both export routes send (export-handlers.js::_puzzleOptions), so
    // the drawn cut is the one the server cuts.
    const knob = {
        shape: document.getElementById('splitKnobShape')?.value || 'notched',
        // 1 or 2 (Joints page); the server gets the same (export-handlers.js::_puzzleOptions).
        tabsPerEdge: parseInt(document.getElementById('splitTabsPerEdge')?.value, 10) === 1 ? 1 : 2,
        // Blank or 0: scale to the piece (puzzle-cuts.js::knobSize).
        knobWidth: num('splitKnobWidth', 0),
        knobDepth: num('splitKnobDepth', 0),
        clearance: _num('splitClearance', 0.45),
        limitMm,
    };
    return {
        cols, rows, key, knob,
        colEdges: own ? saved.cols : evenEdges(g.modelWidthMm, cols),
        rowEdges: own ? saved.rows : evenEdges(g.modelDepthMm, rows),
        // A knob that scales with the piece always fits; a set one needs room.
        minGap: knob.knobWidth > 0 && knob.knobDepth > 0
            ? minPieceMm(knob.knobWidth, knob.knobDepth, knob.clearance) : MIN_AUTO_PIECE_MM,
    };
}

/**
 * Dragged cut positions for the export request, if the drawn grid is cols × rows
 * (or whatever is drawn, when called without arguments); null for an even split.
 */
export function puzzleEdgesFor(cols, rows) {
    const grid = _puzzleGrid();
    if (!grid || (cols !== undefined && (grid.cols !== cols || grid.rows !== rows))) return null;
    if (!isCustom(grid.colEdges) && !isCustom(grid.rowEdges)) return null;
    return { col_edges_mm: roundEdges(grid.colEdges), row_edges_mm: roundEdges(grid.rowEdges) };
}

export function updatePuzzlePreview() {
    if (!V.terrainMesh || !V.modelScene) return;
    const old = V.modelScene.getObjectByName('puzzleCuts');
    if (old) {
        old.traverse(c => { c.geometry?.dispose(); c.material?.map?.dispose(); c.material?.dispose(); });
        V.modelScene.remove(old);
    }
    const grid = _puzzleGrid();
    // Hidden unless the viewer asks for them (ModelContainer.vue's "Cut lines" control).
    if (!grid || (window.appState?.cutView ?? 'hidden') === 'hidden') { V.needsRender = true; return; }

    // Model mm (x from west, y from south) -> display units, as the mesh is mapped.
    const g = V.geometry_scale_for_overlays;
    const S = g.scale || 1;
    const dx = (xMm) => xMm * S - g.xOffset;
    const dz = (yMm) => (g.modelDepthMm - yMm) * S - g.zOffset;
    const zS = dz(0);
    // The real cut, knobs and all, so the preview shows the pieces that come
    // out of the printer; straight lines when the knob does not fit.
    const { polylines, knobs } = jigsawCuts(grid.colEdges, grid.rowEdges, grid.knob);
    // Draped on the terrain: each segment is split at the DEM pixel spacing and every
    // point is lifted to the surface (plus a hair, so the line is not lost in it).
    const step = Math.max(g.mmPerPx || 1, 0.25);
    const lift = 0.5;
    const verts = [];
    const at = (x, y) => [dx(x), (_surfaceMm(x, y) + lift) * S, dz(y)];
    for (const line of polylines) {
        for (let i = 1; i < line.length; i++) {
            const [x0, y0] = line[i - 1], [x1, y1] = line[i];
            const n = Math.max(1, Math.ceil(Math.hypot(x1 - x0, y1 - y0) / step));
            let prev = at(x0, y0);
            for (let j = 1; j <= n; j++) {
                const next = at(x0 + (x1 - x0) * j / n, y0 + (y1 - y0) * j / n);
                verts.push(...prev, ...next);
                prev = next;
            }
        }
    }
    const group = new THREE.Group();
    group.name = 'puzzleCuts';
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.Float32BufferAttribute(verts, 3));
    // Depth-tested, so hills and buildings in front of a cut hide it like a real seam.
    const editing = window.appState?.cutView === 'edit';
    const lines = new THREE.LineSegments(geo, new THREE.LineBasicMaterial({ color: editing ? 0xff2222 : 0xcc4444 }));
    group.add(lines);
    if (grid.cols * grid.rows > 1) {
        const custom = isCustom(grid.colEdges) || isCustom(grid.rowEdges);
        const label = _makeTextSprite(`${grid.cols}×${grid.rows}${custom ? ' custom' : ''}`
            + `${knobs ? '' : ' · knob too big for these pieces'}${editing ? ' · drag a cut to move it' : ''}`,
            { fontSize: 15, color: '#ff9999' });
        label.scale.multiplyScalar(0.6);
        label.position.set(0, (g.totalHeightMm || 0) * S + 0.5, zS + 6);
        group.add(label);
    }
    V.modelScene.add(group);
    V.needsRender = true;
}


// ─────────────────────────────────────────────────────────────────────────────
// Pieces view (F-VIEWMODES phase B)
// ─────────────────────────────────────────────────────────────────────────────

/** Hide the normal model for one render (Pieces and Print views); returns [object, previous visible] pairs to restore. */
export function _hideModelForPieces() {
    const saved = [];
    for (const o of [V.terrainMesh, V.cityQuickMesh, V.cityFullGroup, V.modelScene?.getObjectByName('puzzleCuts')]) {
        if (o) { saved.push([o, o.visible]); o.visible = false; }
    }
    if (V.piecesGroup) { saved.push([V.piecesGroup, V.piecesGroup.visible]); V.piecesGroup.visible = !V._gcodeMode; }
    if (V.gcodeGroup) { saved.push([V.gcodeGroup, V.gcodeGroup.visible]); V.gcodeGroup.visible = V._gcodeMode; }
    return saved;
}

/** Display frame of the current preview, which the pieces file (model mm) is placed in. */
export function _pieceFrame() {
    const g = V.geometry_scale_for_overlays;
    return _full.frame || { scale: g.scale, xOffset: g.xOffset, zOffset: g.zOffset,
                            cols: g.cols, rows: g.rows, mmPerPx: g.mmPerPx ?? 1 };
}

/**
 * Pieces view: one mesh per part of a pieces file (parseModelParts), each its own palette colour,
 * flat-shaded under the scene's lights. Replaces earlier pieces. Returns the list the overlay
 * shows; sizes come from `info` ([{key, bbox_mm:[w,d,h]}]) or, without it, the geometry bounds.
 */
export function showPieces(buffer, info = null) {
    if (!V.modelScene) return [];
    clearPieces();
    const frame = _pieceFrame();
    const sizes = new Map((info || []).map(i => [i.key, i.bbox_mm]));
    const group = new THREE.Group();
    group.name = 'V.piecesGroup';
    const items = [];
    const list = [];
    parseModelParts(buffer.slice(0)).forEach((part, i) => {
        toViewerFrame(part, frame);
        const mesh = new THREE.Mesh(new THREE.BufferGeometry(), new THREE.MeshStandardMaterial({
            color: pieceColor(i), flatShading: true }));
        mesh.name = part.name;
        group.add(mesh);
        const g = mesh.geometry;
        g.setAttribute('position', new THREE.BufferAttribute(part.positions, 3));
        g.setIndex(new THREE.BufferAttribute(part.indices, 1));
        g.computeVertexNormals();
        g.computeBoundingBox();
        const b = g.boundingBox, s = frame.scale || 1;
        const k = parsePieceKey(part.name) || { col: i + 1, row: 1 };
        const size = sizes.get(part.name) || [(b.max.x - b.min.x) / s, (b.max.z - b.min.z) / s,
                                              (b.max.y - b.min.y) / s];
        _pieces.meshes.set(part.name, mesh);
        _pieces.shown.set(part.name, true);
        items.push({ ...k, x: (b.min.x + b.max.x) / 2, z: (b.min.z + b.max.z) / 2 });
        list.push({ key: part.name, color: '#' + mesh.material.color.getHexString(), size, col: k.col, row: k.row });
    });
    _pieces.signs = orientationSigns(items);
    V.piecesGroup = group;
    V.piecesGroup.userData.scale = frame.scale || 1;
    V.modelScene.add(group);
    _applyPieceState();
    if (V._piecesMode) _fitCamera(_visibleBounds());
    V.needsRender = true;
    return list;
}

/** Drop the pieces (no-op without any). */
export function clearPieces() {
    if (V.piecesGroup) {
        V.modelScene?.remove(V.piecesGroup);
        V.piecesGroup.traverse(o => { if (o.isMesh) _disposeMesh(o); });
        V.piecesGroup = null;
    }
    _pieces.meshes.clear();
    _pieces.shown.clear();
    _pieces.isolated = null;
    _pieces.selected = null;
    V.needsRender = true;
}

/** Pieces view on or off: on draws the pieces instead of the model, off brings the model back. */
export function setPiecesMode(on) {
    on = !!on;
    if (on === V._piecesMode) return;
    V._piecesMode = on;
    if (V.piecesGroup) V.piecesGroup.visible = on;
    if (on && V.piecesGroup) _fitCamera(_visibleBounds());
    V.needsRender = true;
}

/** Visibility, explode offset and highlight of every piece, from _pieces. */
function _applyPieceState() {
    if (!V.piecesGroup) return;
    const scale = V.piecesGroup.userData.scale || 1;
    const off = explodeOffsets([..._pieces.meshes.keys()], _pieces.explodeMm, _pieces.signs);
    for (const [key, mesh] of _pieces.meshes) {
        mesh.visible = _pieces.isolated ? key === _pieces.isolated : _pieces.shown.get(key) !== false;
        mesh.position.set(off[key].dx * scale, 0, off[key].dz * scale);
        mesh.material.emissive.set(key === _pieces.selected ? 0x444444 : 0x000000);
    }
    V.piecesGroup.visible = V._piecesMode;
    V.needsRender = true;
}

export function setPieceVisible(key, on) {
    if (!_pieces.meshes.has(key)) return;
    _pieces.shown.set(key, !!on);
    _applyPieceState();
}

/** Explode: each piece moves outward from the centre by `mm` per grid step (0 puts them back). */
export function setPiecesExplode(mm) {
    _pieces.explodeMm = Math.max(0, Number(mm) || 0);
    _applyPieceState();
}

/** Show only `key`; null shows every piece the list has on again. */
export function isolatePiece(key) {
    _pieces.isolated = key && _pieces.meshes.has(key) ? key : null;
    _applyPieceState();
}

export function selectPiece(key) {
    _pieces.selected = key && _pieces.meshes.has(key) ? key : null;
    _applyPieceState();
}

/** A click in the Pieces view: pick the nearest visible piece under the cursor and report it. */
export function _pickPiece(e) {
    if (!V.piecesGroup || !V.modelCamera) return;
    const rect = V.modelRenderer.domElement.getBoundingClientRect();
    const ndc = new THREE.Vector2(((e.clientX - rect.left) / rect.width) * 2 - 1,
                                  -((e.clientY - rect.top) / rect.height) * 2 + 1);
    V._raycaster = V._raycaster || new THREE.Raycaster();
    V._raycaster.setFromCamera(ndc, V.modelCamera);
    const visible = V.piecesGroup.children.filter(m => m.visible);
    const hit = V._raycaster.intersectObjects(visible, false)[0];
    const key = hit ? hit.object.name : null;
    selectPiece(key);
    window.dispatchEvent(new CustomEvent('pieces-selected', { detail: { key } }));
}

// ── Dragging cut lines ──────────────────────────────────────────────────────

/** Terrain top (mm) at model mm (x from west, y from south), bilinear between DEM pixels. */
function _surfaceMm(xMm, yMm) {
    const g = V.geometry_scale_for_overlays;
    if (!g.topZ) return g.totalHeightMm || 0;
    const fc = Math.min(Math.max(xMm / g.mmPerPx, 0), g.cols - 1);
    const fr = Math.min(Math.max((g.modelDepthMm - yMm) / g.mmPerPx, 0), g.rows - 1);
    const c0 = Math.floor(fc), r0 = Math.floor(fr);
    const c1 = Math.min(c0 + 1, g.cols - 1), r1 = Math.min(r0 + 1, g.rows - 1);
    const z = (c, r) => { const v = g.topZ[r * g.cols + c]; return Number.isFinite(v) ? v : 0; };
    const tc = fc - c0, tr = fr - r0;
    return (z(c0, r0) * (1 - tc) + z(c1, r0) * tc) * (1 - tr)
        + (z(c0, r1) * (1 - tc) + z(c1, r1) * tc) * tr;
}

/** Model mm {x from west, y from south} under the mouse: on the terrain, else on its top plane. */
function _mouseToModelMm(e) {
    const lines = V.modelScene?.getObjectByName('puzzleCuts');
    if (!lines || !V.modelCamera) return null;
    const rect = V.modelRenderer.domElement.getBoundingClientRect();
    const ndc = new THREE.Vector2(((e.clientX - rect.left) / rect.width) * 2 - 1,
        -((e.clientY - rect.top) / rect.height) * 2 + 1);
    V._raycaster = V._raycaster || new THREE.Raycaster();
    V._raycaster.setFromCamera(ndc, V.modelCamera);
    const g = V.geometry_scale_for_overlays;
    const S = g.scale || 1;
    let hit = V.terrainMesh && V._raycaster.intersectObject(V.terrainMesh, false)[0]?.point;
    if (!hit) {
        hit = new THREE.Vector3();
        const plane = new THREE.Plane(new THREE.Vector3(0, 1, 0), -(g.totalHeightMm || 0) * S);
        if (!V._raycaster.ray.intersectPlane(plane, hit)) return null;
    }
    return { x: (hit.x + g.xOffset) / S, y: g.modelDepthMm - (hit.z + g.zOffset) / S };
}

/** The interior cut line under the mouse: { axis, index, grid, cursor } or null. */
export function _cutUnderMouse(e) {
    // Only the "Move" setting picks cuts up, so orbiting never nudges one.
    if (window.appState?.cutView !== 'edit' || !V.modelScene?.getObjectByName('puzzleCuts')) return null;
    const grid = _puzzleGrid();
    const p = grid && _mouseToModelMm(e);
    if (!p) return null;
    const g = V.geometry_scale_for_overlays;
    if (p.x < 0 || p.y < 0 || p.x > g.modelWidthMm || p.y > g.modelDepthMm) return null;
    const tol = Math.max(2, 0.015 * Math.max(g.modelWidthMm, g.modelDepthMm));
    const ci = nearestEdge(grid.colEdges, p.x, tol);
    const ri = nearestEdge(grid.rowEdges, p.y, tol);
    const dc = ci > 0 ? Math.abs(grid.colEdges[ci] - p.x) : Infinity;
    const dr = ri > 0 ? Math.abs(grid.rowEdges[ri] - p.y) : Infinity;
    if (dc === Infinity && dr === Infinity) return null;
    return dc <= dr ? { axis: 'cols', index: ci, grid, cursor: 'ew-resize' }
        : { axis: 'rows', index: ri, grid, cursor: 'ns-resize' };
}

export function _startCutDrag(e) {
    V._cutDrag = _cutUnderMouse(e);
    return !!V._cutDrag;
}

export function _moveCutDrag(e) {
    const p = _mouseToModelMm(e);
    if (!p) return;
    const d = V._cutDrag;
    const key = d.axis === 'cols' ? 'colEdges' : 'rowEdges';
    d.grid[key] = moveEdge(d.grid[key], d.index, d.axis === 'cols' ? p.x : p.y, d.grid.minGap);
    window.appState.puzzleEdges = { cols: d.grid.colEdges, rows: d.grid.rowEdges, key: d.grid.key };
    updatePuzzlePreview();
}

export function _endCutDrag() {
    if (!V._cutDrag) return;
    V._cutDrag = null;
    window.dispatchEvent(new CustomEvent('puzzle-edges-changed'));
}

/** Back to the even split (the Export tab's "Reset cuts"). */
export function resetPuzzleEdges() {
    window.appState.puzzleEdges = null;
    updatePuzzlePreview();
    window.dispatchEvent(new CustomEvent('puzzle-edges-changed'));
}
