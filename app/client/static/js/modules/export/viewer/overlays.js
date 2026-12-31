/**
 * viewer/overlays.js — scene overlays (grid, axes, scale bars, bed outline) and the HUD.
 * Split from model-viewer.js (F-SPLITFILES); behaviour unchanged.
 */

import { V } from './state.js';
import { haversineDiagKm } from '../../core/number-utils.js';
import { parseBedSize } from '../print-scale.js';

// ─────────────────────────────────────────────────────────────────────────────
// Scene overlays — grid, axes, vertical scale bar
// ─────────────────────────────────────────────────────────────────────────────

export function _makeTextSprite(text, { fontSize = 22, color = '#dddddd', bg = 'rgba(0,0,0,0.45)', pad = 3 } = {}) {
    const canvas = document.createElement('canvas');
    const ctx    = canvas.getContext('2d');
    ctx.font = `${fontSize}px monospace`;
    const tw = ctx.measureText(text).width;
    canvas.width  = Math.ceil(tw + pad * 2 + 2);
    canvas.height = Math.ceil(fontSize + pad * 2);
    ctx.font = `${fontSize}px monospace`;
    if (bg) { ctx.fillStyle = bg; ctx.fillRect(0, 0, canvas.width, canvas.height); }
    ctx.fillStyle = color;
    ctx.fillText(text, pad + 1, fontSize + pad - 2);
    const tex = new THREE.Texture(canvas);
    tex.needsUpdate = true;
    const sprite = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, depthTest: false, transparent: true }));
    const aspect = canvas.width / canvas.height;
    sprite.scale.set(aspect * 5.5, 5.5, 1);
    return sprite;
}

function _niceInterval(range) {
    const raw = range / 6;
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    for (const mult of [1, 2, 2.5, 5, 10]) {
        if (mult * mag >= raw) return mult * mag;
    }
    return mag * 10;
}

/**
 * Add/refresh ground grid, axes helper, and vertical scale bar.
 * Mesh is normalized to x∈[-50,+50], z∈[-50,+50], y∈[0,30] in display units;
 * physical scale is read from data.model_height + data.base_height.
 */
export function _updateSceneOverlays(data) {
    if (!V.modelScene) return;

    // Remove previous overlays so this is idempotent on re-preview
    ['groundGrid', 'axesHelper', 'vertScale', 'horizScale'].forEach(name => {
        const old = V.modelScene.getObjectByName(name);
        if (old) {
            old.traverse(c => { c.geometry?.dispose(); c.material?.map?.dispose(); c.material?.dispose(); });
            V.modelScene.remove(old);
        }
    });

    // Use the same scale factor _buildMeshFromPreview applied — preserves real
    // physical proportions (e.g. 600×800×20 mm renders as 75×100×2.5 display u).
    const SCALE = V.geometry_scale_for_overlays.scale || 1;
    const mmPerPx = data.mm_per_pixel ?? 1.0;
    const widthMm = V.geometry_scale_for_overlays.widthMm
        ?? (data.cols || 0) * mmPerPx;
    const depthMm = V.geometry_scale_for_overlays.depthMm
        ?? (data.rows || 0) * mmPerPx;
    const totalHeightMm = V.geometry_scale_for_overlays.totalHeightMm
        || (data.model_height || 0) + (data.base_height || 0);

    const viewW = widthMm * SCALE;         // physical width in display units (mm × SCALE)
    const viewD = depthMm * SCALE;         // physical depth
    const heightScale = SCALE;             // display units per mm — same for all axes

    // Ground grid — cell size is a "nice" mm value covering the model footprint
    const cellMm     = _niceInterval(Math.max(widthMm, depthMm));
    const gridCellsW = Math.max(1, Math.ceil(widthMm / cellMm));
    const gridCellsD = Math.max(1, Math.ceil(depthMm / cellMm));
    const gridDivs   = Math.max(gridCellsW, gridCellsD);
    const gridSize   = gridDivs * cellMm * SCALE;
    const gridHelper = new THREE.GridHelper(gridSize, gridDivs, 0x555555, 0x303030);
    gridHelper.name  = 'groundGrid';
    V.modelScene.add(gridHelper);

    // Axes helper at front-left corner
    const axisLen    = Math.max(viewW, viewD) * 0.18;
    const axesHelper = new THREE.AxesHelper(axisLen);
    axesHelper.name  = 'axesHelper';
    axesHelper.position.set(-viewW / 2, 0, viewD / 2);
    V.modelScene.add(axesHelper);

    // Vertical scale bar (back-right corner) — min and max only
    if (totalHeightMm > 0) {
        const vertGroup = new THREE.Group();
        vertGroup.name  = 'vertScale';
        const totalU    = totalHeightMm * heightScale;
        const lineMat   = new THREE.LineBasicMaterial({ color: 0xaaaaaa, depthTest: false });

        // Vertical line + end ticks
        const lineGeo = new THREE.BufferGeometry().setFromPoints([
            new THREE.Vector3(0, 0, 0),
            new THREE.Vector3(0, totalU, 0),
        ]);
        vertGroup.add(new THREE.Line(lineGeo, lineMat));
        for (const yU of [0, totalU]) {
            const tickGeo = new THREE.BufferGeometry().setFromPoints([
                new THREE.Vector3(-2, yU, 0),
                new THREE.Vector3( 2, yU, 0),
            ]);
            vertGroup.add(new THREE.Line(tickGeo, lineMat));
        }
        // Min (0 mm) and max (totalHeightMm) labels only
        const minLabel = _makeTextSprite(`0 mm`, { fontSize: 19, color: '#bbddff' });
        minLabel.position.set(10, 0, 0);
        vertGroup.add(minLabel);
        const maxLabel = _makeTextSprite(`${Math.round(totalHeightMm)} mm`, { fontSize: 19, color: '#ff9966' });
        maxLabel.position.set(10, totalU, 0);
        vertGroup.add(maxLabel);

        vertGroup.position.set(viewW / 2 + 6, 0, -viewD / 2);
        V.modelScene.add(vertGroup);
    }

    // Horizontal callouts: footprint limits + grid cell size + (optional) km diagonal
    const horizGroup = new THREE.Group();
    horizGroup.name = 'horizScale';
    if (widthMm > 0) {
        const xLabel = _makeTextSprite(`W ${Math.round(widthMm)} mm`, { fontSize: 18, color: '#ff9966' });
        xLabel.position.set(0, -1, viewD / 2 + 5);
        horizGroup.add(xLabel);
    }
    if (depthMm > 0) {
        const zLabel = _makeTextSprite(`D ${Math.round(depthMm)} mm`, { fontSize: 18, color: '#9fdb9f' });
        zLabel.position.set(-viewW / 2 - 5, -1, 0);
        horizGroup.add(zLabel);
    }
    // The grid's cell size is a HUD line, not a sprite: as a sprite it sat over
    // the model itself from most camera angles. The km diagonal is already a HUD
    // line (_updateHud), so it has no sprite either.
    V._hudGrid = `grid ${Math.round(cellMm)} mm`;
    _renderHud();
    if (horizGroup.children.length > 0) V.modelScene.add(horizGroup);

    updateBedOutline();
    V.needsRender = true;
}

/**
 * Outline of the selected printer bed (#bedSizeSelect, or the custom W×H),
 * centred under the model at the mesh's display scale. Orange when the model
 * footprint does not fit the bed in either orientation.
 */
export function updateBedOutline() {
    if (!V.modelScene) return;
    const old = V.modelScene.getObjectByName('bedOutline');
    if (old) {
        old.traverse(c => { c.geometry?.dispose(); c.material?.map?.dispose(); c.material?.dispose(); });
        V.modelScene.remove(old);
    }
    const g = V.geometry_scale_for_overlays;
    if (!V.terrainMesh || !g.widthMm) { V._hudBed = null; _renderHud(); V.needsRender = true; return; }

    const bed = parseBedSize(
        document.getElementById('bedSizeSelect')?.value,
        document.getElementById('bedCustomW')?.value,
        document.getElementById('bedCustomH')?.value,
    );
    const fits = (g.widthMm <= bed.w && g.depthMm <= bed.h) || (g.widthMm <= bed.h && g.depthMm <= bed.w);
    const color = fits ? 0x4a9fd4 : 0xe67e22;
    const hw = bed.w * g.scale / 2;
    const hd = bed.h * g.scale / 2;
    const y = 0.05;   // just above the ground grid so the two do not z-fight

    const group = new THREE.Group();
    group.name = 'bedOutline';
    const geo = new THREE.BufferGeometry().setFromPoints([
        new THREE.Vector3(-hw, y, -hd), new THREE.Vector3(hw, y, -hd),
        new THREE.Vector3(hw, y, hd), new THREE.Vector3(-hw, y, hd),
        new THREE.Vector3(-hw, y, -hd),
    ]);
    group.add(new THREE.Line(geo, new THREE.LineBasicMaterial({ color })));
    // The bed's size and the fit warning read in the HUD, off the model.
    V._hudBed = { text: `bed ${bed.w}×${bed.h} mm${fits ? '' : ' — model larger'}`, fits };
    _renderHud();
    V.modelScene.add(group);
    V.needsRender = true;
}

// ─────────────────────────────────────────────────────────────────────────────
// HUD
// ─────────────────────────────────────────────────────────────────────────────


/** Draw the HUD from its parts: mesh stats, the ground grid, the printer bed line. */
export function _renderHud() {
    const hud = document.getElementById('viewerHud');
    if (!hud) return;
    hud.textContent = V._hudMeshLines.join('\n');
    // Both used to be sprites in the scene, over the model.
    if (V._hudGrid) {
        const line = document.createElement('div');
        line.textContent = V._hudGrid;
        line.style.color = '#9a9a9a';
        hud.appendChild(line);
    }
    if (!V._hudBed) return;
    const line = document.createElement('div');
    line.textContent = V._hudBed.text;
    if (!V._hudBed.fits) line.style.color = '#f0a060';
    hud.appendChild(line);
}

export function _updateHud(data) {
    const pv = data.preview;
    V._hudMeshLines = [`${data.face_count.toLocaleString()} faces  |  ${data.cols}×${data.rows} pts`
        + (pv?.adaptive ? `  |  adaptive ±${pv.max_error_mm} mm${pv.stride > 1 ? `, every ${pv.stride} px` : ''}` : '')];
    const r = window.appState?.selectedRegion;
    if (r) V._hudMeshLines.push(`~${haversineDiagKm(r.north, r.south, r.east, r.west).toFixed(1)} km diagonal`);
    _renderHud();
}
