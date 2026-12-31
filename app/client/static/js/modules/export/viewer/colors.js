/**
 * viewer/colors.js — colours, the Layers legend, satellite drape and the view modes.
 * Split from model-viewer.js (F-SPLITFILES); behaviour unchanged.
 */

import {
    SOIL_COLOR, hexToRgb01, layerColor, layerLabel, layerLegend, partColor, satelliteUVs, splitFacesBySlope, takesSatelliteImage,
} from '../city-fullmodel.js';
import { V, _hiddenLayers } from './state.js';
import { _paintQuickSatellite, _raw } from './city.js';
import { _paintWater } from './preview.js';
import { cropDemToCut, getActiveCut } from '../cut-state.js';
import { topSurfaceRange } from '../top-range.js';
import { showToast } from '../../core/ui-helpers.js';
import { mapElevationToColor } from '../../dem/dem-loader.js';
import { loadSatelliteRGBImage } from '../../dem/dem-main.js';

let _partsTex = null;           // the one satellite texture shared by the finished model's parts
let _satToken = 0;              // latest satellite drape request (_applySatelliteTexture)
let _normalsActive = false;     // true when MeshNormalMaterial is active

// ─────────────────────────────────────────────────────────────────────────────
// Color helpers
// ─────────────────────────────────────────────────────────────────────────────

/** How far the 3D view pulls a colormap towards grey, and how much it darkens it. */
const TERRAIN_DESAT = 0.4, TERRAIN_DIM = 0.85;

/** Return [r,g,b] in 0–1 range for elevation t in [0,1] using colormap cmap.
 *
 * The map's colormaps are made for a flat image; lit in 3D and seen beside the
 * city's own parts, their greens read as neon and swamp the model. The 3D view
 * therefore desaturates and darkens them. The Edit map still uses them raw
 * (`mapElevationToColor`).
 */
export function _elevColor(t, cmap) {
    if (cmap === 'none') return hexToRgb01(layerColor('terrain'));   // Layers style
    // dem-loader.js is always loaded before this file
    const rgb = mapElevationToColor(t, cmap);
    const lum = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2];
    return rgb.map(c => (c + (lum - c) * TERRAIN_DESAT) * TERRAIN_DIM);
}

/** Per-vertex colours for a part, by its own height range, in colormap `cmap`.
 *
 * Used for the finished model's terrain part (`_showCityFull`), which arrives as
 * bare geometry: the preview mesh's colours are per DEM pixel and cannot be
 * reused for it. Satellite falls back to the terrain ramp, as the preview does.
 *
 * @param {Float32Array} positions viewer-frame xyz triples (y up)
 * @returns {Float32Array} one rgb triple per vertex
 */
export function _heightColors(positions, cmap, shared = null) {
    const n = positions.length / 3;
    // The top surface only: the solid's floor at y = 0 would stretch the ramp over 0..max and
    // the colour bar (viewerColorbar, same range) would read 0 mm. Floor vertices clamp to 0.
    // `shared` ({min, max} display y) gives one scale across the finished model's parts.
    const { min: yMin, max: yMax } = shared || topSurfaceRange(positions, _floorEps());
    const range = Math.max(yMax - yMin, 1e-6);
    const ramp = cmap === 'satellite' ? 'terrain' : cmap;
    const colors = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) {
        const t = Math.min(1, Math.max(0, (positions[i * 3 + 1] - yMin) / range));
        const rgb = _elevColor(t, ramp);
        colors[i * 3] = rgb[0]; colors[i * 3 + 1] = rgb[1]; colors[i * 3 + 2] = rgb[2];
    }
    return colors;
}

export const HEIGHT_RAMPS = new Set(['terrain', 'viridis', 'gray']);

/**
 * One height scale for every part of the finished model: the lowest point of the terrain's
 * top surface up to the highest point of any part (buildings and canopy stand above the
 * terrain). Null when there is no finished model.
 */
function _fullPartsRange() {
    if (!V.cityFullGroup) return null;
    const eps = _floorEps(V.cityFullGroup.userData.frame?.scale);
    let min = Infinity, max = -Infinity;
    V.cityFullGroup.traverse(m => {
        const pos = m.isMesh && m.geometry?.attributes?.position?.array;
        if (!pos || !pos.length) return;
        const r = topSurfaceRange(pos, eps);
        if (m.name === 'terrain') min = Math.min(min, r.min);
        max = Math.max(max, r.max);
    });
    return Number.isFinite(min) && max > min ? { min, max } : null;
}

/** Display height (y) at or below which a vertex is the solid's floor: 0.001 mm. */
function _floorEps(scale = V.geometry_scale_for_overlays.scale) {
    return 1e-3 * (scale > 0 ? scale : 1);
}

/**
 * Re-colour the finished model's parts for `cmap`, in place (no refetch). A height ramp
 * colours every part on one scale (_fullPartsRange); other choices give terrain the ramp
 * and the other parts their flat colour; Layers ('none') gives every part, terrain included,
 * its LAYER_COLORS colour. In Satellite mode, once `_partsTex` exists, the parts
 * `takesSatelliteImage` names take the shared image on their flat faces and a plain
 * colour on their steep ones; everything else keeps its flat colour. Called again when
 * "Satellite image on roofs" flips.
 */
export function _paintFullParts(cmap) {
    if (!V.cityFullGroup) return;
    const frame = V.cityFullGroup.userData.frame;
    const buildingsColor = document.getElementById('layerBuildingsColor')?.value || '#c8b89a';
    const roofs = !!window.appState?.viewerSatRoofs;
    const tex = cmap === 'satellite' && frame ? _partsTex : null;
    if (!tex) _dropPartsTexture();
    const heightRange = HEIGHT_RAMPS.has(cmap) ? _fullPartsRange() : null;
    V.cityFullGroup.traverse(mesh => {
        if (!mesh.isMesh) return;
        const g = mesh.geometry;
        if (!mesh.userData.origIndex) mesh.userData.origIndex = g.index.array;
        const layers = cmap === 'none';   // Layers style: the palette colour for every part, terrain too
        const plain = layers ? layerColor(mesh.name) : partColor(mesh.name, buildingsColor);
        let mats;
        if (tex && takesSatelliteImage(mesh.name, roofs)) {
            if (!mesh.userData.split) {
                mesh.userData.split = splitFacesBySlope(
                    g.attributes.position.array, mesh.userData.origIndex);
            }
            const { flat, steep } = mesh.userData.split;
            if (!g.attributes.uv) g.setAttribute('uv', new THREE.BufferAttribute(
                satelliteUVs(g.attributes.position.array, frame), 2));
            const ordered = new Uint32Array(flat.length + steep.length);
            ordered.set(flat);
            ordered.set(steep, flat.length);
            g.setIndex(new THREE.BufferAttribute(ordered, 1));
            g.clearGroups();
            g.addGroup(0, flat.length, 0);
            g.addGroup(flat.length, steep.length, 1);
            // Steep faces: soil, or the building's own colour for the walls under a photo roof.
            mats = [new THREE.MeshStandardMaterial({ map: tex, flatShading: true }),
                new THREE.MeshStandardMaterial({
                    color: takesSatelliteImage(mesh.name, false) ? SOIL_COLOR : plain, flatShading: true })];
        } else {
            g.setIndex(new THREE.BufferAttribute(mesh.userData.origIndex, 1));   // original order, one group
            g.clearGroups();
            mats = new THREE.MeshStandardMaterial({ color: plain, flatShading: true });
            // Height ramps colour every part on one scale (user, 2026-12-05: "how come
            // everything is not colored by the height"); otherwise only the terrain takes it.
            if (!layers && (mesh.name === 'terrain' || (heightRange && HEIGHT_RAMPS.has(cmap)))) {
                g.setAttribute('color', new THREE.BufferAttribute(
                    _heightColors(g.attributes.position.array, cmap, heightRange), 3));
                mats.vertexColors = true;
                mats.color.set(0xffffff);
            }
        }
        _swapMaterial(mesh, mats);
    });
    V.needsRender = true;
    _emitColorsChanged();
}

/** Replace a mesh's own material(s), freeing the old ones; Normals keeps its stand-in. */
export function _swapMaterial(mesh, mats) {
    const old = _realMaterial(mesh);
    if (mesh._savedMaterial) mesh._savedMaterial = mats; else mesh.material = mats;
    [].concat(old).forEach(m => m.dispose());   // not their map: it is shared
    _applyViewMode(mesh);
}

/** Free the parts' shared satellite texture (a no-op when there is none). */
function _dropPartsTexture() {
    _partsTex?.dispose();
    _partsTex = null;
}

/** Recolor the current mesh with a new colormap (no server round-trip). */
export function _rebuildColors(cmap) {
    try { _recolor(cmap); } finally { _emitColorsChanged(); }
}

/**
 * Layers legend: the parts drawn now, grouped under their legend label. Before the finished
 * model only the preview terrain and the quick-view buildings exist.
 * @returns {{name: string, label: string, color: string, visible: boolean, count: number}[]}
 */
export function viewerLayers() {
    const tris = new Map();   // part name -> triangles
    const add = (name, mesh) => {
        const n = (mesh.geometry?.index?.count || 0) / 3;
        tris.set(name, (tris.get(name) || 0) + n);
    };
    if (V.cityFullGroup) {
        for (const m of V.cityFullGroup.children) if (m.isMesh && !m.userData.stale) add(m.name, m);
    } else {
        if (V.terrainMesh) add('terrain', V.terrainMesh);
        if (V.cityQuickMesh) add('buildings', V.cityQuickMesh);
    }
    return layerLegend([...tris.keys()]).map(g => ({
        name: g.names[0], label: g.label, color: g.color,
        visible: !_hiddenLayers.has(g.label),
        count: g.names.reduce((a, n) => a + tris.get(n), 0),
    }));
}

/** Show or hide every drawn mesh of a legend label (view only; the export is unchanged). */
export function setViewerLayerVisible(label, on) {
    if (on) _hiddenLayers.delete(label); else _hiddenLayers.add(label);
    if (V.cityFullGroup) {
        for (const m of V.cityFullGroup.children) {
            if (layerLabel(m.name) === label) m.visible = !!on && !m.userData.stale;
        }
    } else {
        if (label === 'Terrain' && V.terrainMesh) V.terrainMesh.visible = !!on;
        if (label === 'Buildings' && V.cityQuickMesh) V.cityQuickMesh.visible = !!on;
    }
    V.needsRender = true;
    _emitColorsChanged();
}

/** Tell the Model-view colour bar (ModelContainer.vue) to re-read viewerColorbar(). */
export function _emitColorsChanged() {
    window.dispatchEvent(new CustomEvent('viewer-colors-changed'));
}

/**
 * Data for the Model view's colour bar: the active height ramp and the displayed mesh's z
 * range in mm. Display y is mm * SCALE (_buildMeshFromPreview, _full.frame), and
 * _heightColors normalises over the mesh's top-surface min/max y (the floor at y = 0 is
 * left out, top-range.js), so mm = y / SCALE. The finished
 * model's terrain part is preferred over the preview mesh when it is shown.
 * @returns {{ramp: number[][], minMm: number, maxMm: number, cmap: string}|null}
 *   ramp = [[t, r, g, b], ...] (t 0..1, rgb 0..255); null while there is no mesh.
 */
export function viewerColorbar() {
    let mesh = V.terrainMesh;
    let scale = V.geometry_scale_for_overlays?.scale;
    if (V.cityFullGroup) {
        V.cityFullGroup.traverse(m => { if (m.isMesh && m.name === 'terrain') mesh = m; });
        scale = V.cityFullGroup.userData.frame?.scale ?? scale;
    }
    if (!mesh || !(scale > 0)) return null;
    const pos = mesh.geometry?.attributes?.position?.array;
    if (!pos || !pos.length) return null;
    // Same range as the colours: the finished model's shared scale, else the mesh's top surface.
    const { min: yMin, max: yMax } = _fullPartsRange() || topSurfaceRange(pos, _floorEps(scale));
    const cmap = document.getElementById('viewerColormap')?.value || 'terrain';
    const name = cmap === 'satellite' ? 'terrain' : cmap;
    const ramp = [];
    for (let k = 0; k <= 8; k++) {
        const t = k / 8;
        const rgb = _elevColor(t, name);
        ramp.push([t, ...rgb.map(c => Math.round(Math.max(0, Math.min(1, c)) * 255))]);
    }
    return { ramp, minMm: yMin / scale, maxMm: yMax / scale, cmap };
}

function _recolor(cmap) {
    _paintQuickSatellite();      // plain colour now; roofs take the image once the drape is in
    _satToken++;                 // a satellite drape still fetching was for the previous choice
    // The finished model's parts show the ramp (terrain) and flat colours until the
    // satellite image is in; with it already loaded they take it at once.
    _paintFullParts(cmap);
    if (cmap === 'satellite') { _applySatelliteTexture(); return; }
    if (!V.terrainMesh) return;
    // The mesh's own material, also while Normals shows its stand-in: after
    // Satellite it has no vertex colours, so turning Normals off would otherwise
    // bring back untextured terrain.
    const mat = _realMaterial(V.terrainMesh);
    if (mat.map) { mat.map.dispose(); mat.map = null; }
    const geo    = V.terrainMesh.geometry;
    const colors = _heightColors(geo.attributes.position.array, cmap);
    // As _buildMeshFromPreview: 'none' is the plain grey, without the water tint.
    if (cmap !== 'none') _paintWater(colors, V.terrainMesh.userData.water?.idx, V.terrainMesh.userData.water?.pct);
    geo.setAttribute('color', new THREE.BufferAttribute(colors, 3));
    mat.vertexColors = true;
    mat.color.set(0xffffff);
    mat.needsUpdate = true;
    V.needsRender = true;
}

/** "Satellite image on roofs" switch (ModelContainer.vue): buildings take the image or not. */
export function setViewerSatRoofs(on) {
    if (window.appState) window.appState.viewerSatRoofs = !!on;
    if ((document.getElementById('viewerColormap')?.value ?? 'terrain') === 'satellite') {
        _paintFullParts('satellite');
        _paintQuickSatellite();
    }
}

let _cutCanvas = { src: null, key: '', canvas: null };
/**
 * The satellite canvas covers the whole region; under a cut the meshes span only the cut's
 * cells (cropDemToCut, the same snapped box the server keeps), so hand them that part of
 * the image, or the whole region's picture is squeezed onto the cut. Cached per source
 * canvas and box so _partsTex keeps one image.
 */
function _satCanvasForCut(src) {
    const st = window.appState;
    const cut = getActiveCut();
    const region = st?.currentDemBbox?.north != null ? st.currentDemBbox : st?.selectedRegion;
    const dem = st?.lastDemData ? _raw(st.lastDemData) : null;
    if (!src || !cut || !region || !dem) return src;
    const crop = cropDemToCut(dem, region, cut.shape);
    if (crop === dem || !crop.bbox) return src;
    const b = crop.bbox;
    const key = [b.north, b.south, b.east, b.west].join(',');
    if (_cutCanvas.src === src && _cutCanvas.key === key) return _cutCanvas.canvas;
    const dlon = region.east - region.west, dlat = region.north - region.south;
    const x0 = (b.west - region.west) / dlon * src.width, x1 = (b.east - region.west) / dlon * src.width;
    const y0 = (region.north - b.north) / dlat * src.height, y1 = (region.north - b.south) / dlat * src.height;
    const out = document.createElement('canvas');
    out.width = Math.max(1, Math.round(x1 - x0));
    out.height = Math.max(1, Math.round(y1 - y0));
    out.getContext('2d').drawImage(src, x0, y0, x1 - x0, y1 - y0, 0, 0, out.width, out.height);
    _cutCanvas = { src, key, canvas: out };
    return out;
}

/** Same box as the loaded DEM (the satellite canvas is fetched per box). */
function _sameBbox(a, b) {
    return !!a && !!b && ['north', 'south', 'east', 'west']
        .every(k => Math.abs(Number(a[k]) - Number(b[k])) < 1e-9);
}

/**
 * Drape the satellite image of the loaded DEM box over the mesh as a texture.
 * Uses the Edit tab's satellite canvas (appState.satImgSourceCanvas, same box and
 * projection as the DEM, so pixel (col, row) of the mesh lands on the same place
 * in the image) and fetches it first when it is missing or for another box.
 * Texture detail does not depend on the adaptive mesh density.
 */
export async function _applySatelliteTexture() {
    const mesh = V.terrainMesh;
    const group = V.cityFullGroup;
    if (!mesh && !group) return;
    const token = ++_satToken;
    const st = window.appState || {};
    // At least the DEM grid's resolution (texture detail is free), at most 2048 px.
    const grid = st.generatedModelData ? Math.max(st.generatedModelData.width, st.generatedModelData.height) : 1024;
    const want = Math.min(2048, Math.max(1024, grid));
    const have = st.satImgSourceCanvas ? Math.max(st.satImgSourceCanvas.width, st.satImgSourceCanvas.height) : 0;
    if (!have || have < 0.9 * want || !_sameBbox(st._satImgBbox, st.currentDemBbox)) {
        try { await loadSatelliteRGBImage({ dim: want }); } catch (_) { /* toast shown there */ }
    }
    const canvas = _satCanvasForCut(window.appState?.satImgSourceCanvas);
    // Dropped unless it is still the latest request, for the same meshes (a rebuild
    // re-drapes its own) and with Satellite still chosen: a colormap picked while
    // the image loaded must not be painted over.
    if (token !== _satToken || mesh !== V.terrainMesh || group !== V.cityFullGroup) return;
    if ((document.getElementById('viewerColormap')?.value ?? 'satellite') !== 'satellite') return;
    if (!canvas) {
        showToast('No satellite image for this region - showing the terrain colormap.', 'warning');
        _rebuildColors('terrain');
        return;
    }
    if (group) {
        if (_partsTex?.image !== canvas) {
            _dropPartsTexture();
            _partsTex = new THREE.CanvasTexture(canvas);
            _partsTex.anisotropy = V.modelRenderer?.capabilities?.getMaxAnisotropy?.() || 1;
        }
        _paintFullParts('satellite');
    }
    if (!mesh) return;
    const mat = _realMaterial(mesh);
    mat.map?.dispose();
    const tex = new THREE.CanvasTexture(canvas);
    tex.anisotropy = V.modelRenderer?.capabilities?.getMaxAnisotropy?.() || 1;
    mat.map = tex;
    mat.vertexColors = false;
    mat.color.set(0xffffff);
    mat.needsUpdate = true;
    _paintQuickSatellite();      // quick-view roofs share this texture
    V.needsRender = true;
}

// ─────────────────────────────────────────────────────────────────────────────
// View modes: Normals and Wireframe, on every displayed mesh
// ─────────────────────────────────────────────────────────────────────────────

/** The mesh's own material, also while Normals shows a MeshNormalMaterial in its place. */
export function _realMaterial(mesh) {
    return mesh._savedMaterial || mesh.material;
}

/** Every model mesh in the scene: terrain, quick-view buildings, finished-model parts. */
function _displayedMeshes() {
    const meshes = [V.terrainMesh, V.cityQuickMesh].filter(Boolean);
    V.cityFullGroup?.traverse(o => { if (o.isMesh) meshes.push(o); });
    return meshes;
}

/** Free a mesh's geometry, its own material and texture, and the Normals stand-in. */
export function _disposeMesh(mesh) {
    mesh.geometry?.dispose();
    const real = _realMaterial(mesh);
    [].concat(real).forEach(m => { m.map?.dispose(); m.dispose(); });
    if (mesh.material !== real) mesh.material.dispose();
}

/**
 * Bring one mesh in line with the Normals and Wireframe toggles. Called for every
 * mesh when a toggle changes and for each mesh as it is created, so the city parts
 * and a rebuilt terrain follow them too. Wireframe is set on both materials, so it
 * survives Normals being turned off.
 */
export function _applyViewMode(mesh) {
    if (_normalsActive && !mesh._savedMaterial) {
        mesh._savedMaterial = mesh.material;
        const first = [].concat(mesh.material)[0];
        mesh.material = new THREE.MeshNormalMaterial({ side: first.side, flatShading: first.flatShading });
    } else if (!_normalsActive && mesh._savedMaterial) {
        mesh.material.dispose();
        mesh.material = mesh._savedMaterial;
        delete mesh._savedMaterial;
    }
    for (const m of [].concat(mesh.material, _realMaterial(mesh))) {
        m.wireframe = V._wireframeActive;
        m.needsUpdate = true;
    }
}

export function setViewerNormals(active) {
    _normalsActive = !!active;
    _displayedMeshes().forEach(_applyViewMode);
    V.needsRender = true;
}

export function setViewerWireframe(on) {
    V._wireframeActive = !!on;
    _displayedMeshes().forEach(_applyViewMode);
    V.needsRender = true;
}
