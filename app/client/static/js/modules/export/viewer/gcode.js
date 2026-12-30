/**
 * viewer/gcode.js — the Print view: sliced gcode drawn as line segments.
 * Split from model-viewer.js (F-SPLITFILES); behaviour unchanged.
 */

import {
    COLOR_MODES, TRAVEL_COLOR, TYPE_COLORS, TYPE_LABELS, TYPE_NAMES, legendText, percentileRange, rampColor, rampCss, segmentValues,
} from '../gcode-view.js';
import { V, _gcode } from './state.js';
import { _fitCamera, _visibleBounds } from './camera.js';
import { _pieceFrame } from './pieces.js';
import { parseBedSize } from '../print-scale.js';

// ─────────────────────────────────────────────────────────────────────────────
// Print view (F-VIEWMODES phase C): the sliced gcode as coloured line segments
// ─────────────────────────────────────────────────────────────────────────────

/** Bed centre in mm, from the printer select (Ender 220 x 220 by default). */
function _bedCentre() {
    const bed = parseBedSize(document.getElementById('bedSizeSelect')?.value,
        document.getElementById('bedCustomW')?.value, document.getElementById('bedCustomH')?.value);
    return { cx: bed.w / 2, cy: bed.h / 2 };
}

/**
 * Print view: draw parseGcode() output (gcode-view.js). Two buffers hold every extrude and
 * travel segment, layer after layer, so a layer is a draw range, not a mesh: a 50 MB gcode
 * costs two geometries. The extrude buffer is drawn twice, sharing its attributes: dimmed up to
 * the shown layer, bright for the shown layer. Gcode mm map to the viewer frame at the model's
 * SCALE (bed x -> x, bed y -> -z, z -> y, bed centre at the origin). Returns the layer count.
 */
export function showGcode(parsed) {
    if (!V.modelScene) return 0;
    clearGcode();
    const layers = parsed?.layers || [];
    if (!layers.length) return 0;
    const S = _pieceFrame().scale || 1;
    const { cx, cy } = _bedCentre();
    let nExt = 0, nTrv = 0;
    for (const L of layers) { nExt += L.extrude.length / 3; nTrv += L.travel.length / 3; }
    const ePos = new Float32Array(nExt * 3), eCol = new Float32Array(nExt * 3);
    const tPos = new Float32Array(nTrv * 3);
    const put = (dst, o, src, i) => {
        dst[o] = (src[i] - cx) * S; dst[o + 1] = src[i + 2] * S; dst[o + 2] = -(src[i + 1] - cy) * S;
    };
    let eo = 0, to = 0;
    _gcode.trvRanges = []; _gcode.zs = []; _gcode.vBase = [];
    for (const L of layers) {
        const t0 = to / 3;
        _gcode.vBase.push(eo / 3);
        for (let i = 0; i < L.extrude.length; i += 3) { put(ePos, eo, L.extrude, i); eo += 3; }
        for (let i = 0; i < L.travel.length; i += 3) { put(tPos, to, L.travel, i); to += 3; }
        _gcode.trvRanges.push([t0, to / 3]);
        _gcode.zs.push(L.z);
    }
    const posAttr = new THREE.BufferAttribute(ePos, 3), colAttr = new THREE.BufferAttribute(eCol, 3);
    const idxAttr = new THREE.BufferAttribute(new Uint32Array(nExt), 1);
    const mkGeo = () => {
        const g = new THREE.BufferGeometry();
        g.setAttribute('position', posAttr);
        g.setAttribute('color', colAttr);
        g.setIndex(idxAttr);
        return g;
    };
    const dim = new THREE.LineSegments(mkGeo(), new THREE.LineBasicMaterial({
        vertexColors: true, transparent: true, opacity: 0.3, depthWrite: false }));
    const bright = new THREE.LineSegments(mkGeo(), new THREE.LineBasicMaterial({ vertexColors: true }));
    const tGeo = new THREE.BufferGeometry();
    tGeo.setAttribute('position', new THREE.BufferAttribute(tPos, 3));
    const trv = new THREE.LineSegments(tGeo, new THREE.LineBasicMaterial({
        color: new THREE.Color(TRAVEL_COLOR), transparent: true, opacity: 0.7 }));
    for (const o of [dim, bright, trv]) o.frustumCulled = false;
    const group = new THREE.Group();
    group.name = 'V.gcodeGroup';
    group.add(dim, bright, trv);
    group.visible = V._gcodeMode;
    V.modelScene.add(group);
    V.gcodeGroup = group;
    Object.assign(_gcode, { dim, bright, trv, layers, colAttr, idxAttr });
    _recolorGcode();
    _rebuildGcodeIndex();
    const b = parsed.bounds;
    _gcode.box = b ? new THREE.Box3(
        new THREE.Vector3((b.min[0] - cx) * S, b.min[2] * S, -(b.max[1] - cy) * S),
        new THREE.Vector3((b.max[0] - cx) * S, b.max[2] * S, -(b.min[1] - cy) * S)) : null;
    setGcodeLayer(layers.length);
    if (V._gcodeMode) _fitCamera(_visibleBounds());
    return layers.length;
}

/** Line types shown: all but the switched-off ones, and only in Line type mode. */
function _gcodeHiddenIds() {
    if (_gcode.colorBy !== 'type') return null;
    const ids = TYPE_NAMES.map((n, i) => (_gcode.hidden.has(n) ? i : -1)).filter(i => i >= 0);
    return ids.length ? new Set(ids) : null;
}

/** Fill the shared index with the segments of the visible types and set each layer's index range. */
function _rebuildGcodeIndex() {
    if (!_gcode.idxAttr) return;
    const hid = _gcodeHiddenIds(), arr = _gcode.idxAttr.array;
    let o = 0;
    _gcode.extRanges = [];
    _gcode.layers.forEach((L, li) => {
        const start = o, base = _gcode.vBase[li], n = L.types.length;
        for (let i = 0; i < n; i++) {
            if (hid && hid.has(L.types[i])) continue;
            arr[o++] = base + 2 * i; arr[o++] = base + 2 * i + 1;
        }
        _gcode.extRanges.push([start, o]);
    });
    _gcode.idxAttr.needsUpdate = true;
    if (_gcode.layer) setGcodeLayer(_gcode.layer);
}

/** Rewrite the colour attribute for the current mode (palette, or ramp over the 2nd-98th percentile). */
function _recolorGcode() {
    const { layers, colAttr, colorBy } = _gcode;
    if (!colAttr) return;
    const col = colAttr.array;
    _gcode.range = null;
    if (colorBy === 'type') {
        const pal = TYPE_COLORS.map(h => new THREE.Color(h));
        layers.forEach((L, li) => {
            let o = _gcode.vBase[li] * 3;
            for (let i = 0; i < L.types.length; i++) {
                const c = pal[L.types[i]] || pal[pal.length - 1];
                for (let k = 0; k < 2; k++, o += 3) { col[o] = c.r; col[o + 1] = c.g; col[o + 2] = c.b; }
            }
        });
    } else {
        let n = 0;
        for (const L of layers) n += L.types.length;
        const all = new Float32Array(n);
        let k = 0;
        for (const L of layers) { all.set(segmentValues(L, colorBy), k); k += L.types.length; }
        const r = percentileRange(all) || [0, 0];
        _gcode.range = r;
        const span = r[1] - r[0];
        const lut = [];
        for (let i = 0; i <= 255; i++) lut.push(rampColor(i / 255));
        k = 0;
        layers.forEach((L, li) => {
            let o = _gcode.vBase[li] * 3;
            for (let i = 0; i < L.types.length; i++, k++) {
                const c = lut[span > 0 ? Math.round(Math.min(1, Math.max(0, (all[k] - r[0]) / span)) * 255) : 128];
                for (let j = 0; j < 2; j++, o += 3) { col[o] = c[0]; col[o + 1] = c[1]; col[o + 2] = c[2]; }
            }
        });
    }
    colAttr.needsUpdate = true;
    V.needsRender = true;
}

/** Colour the layers by 'type' | 'speed' | 'width' | 'height' | 'flow'. No re-parse; unknown ids are ignored. */
export function setGcodeColorBy(mode) {
    if (!COLOR_MODES.some(m => m.id === mode)) return;
    const typeChanged = (mode === 'type') !== (_gcode.colorBy === 'type');
    _gcode.colorBy = mode;
    _recolorGcode();
    if (typeChanged) _rebuildGcodeIndex();   // hidden types only apply in Line type mode
}

/** Show or hide one line type (a ";TYPE:" name such as 'SKIN'); takes effect in Line type mode. */
export function setGcodeTypeVisible(name, on) {
    const n = String(name || '').toUpperCase();
    if (!TYPE_NAMES.includes(n)) return;
    if (on) _gcode.hidden.delete(n); else _gcode.hidden.add(n);
    _rebuildGcodeIndex();
    V.needsRender = true;
}

/**
 * Legend of the current colouring, or null without gcode. Line type:
 * { mode: 'type', items: [{ name, label, color, visible }] } for the types present in the file.
 * Numeric: { mode, unit, min, mid, max (numbers), minText, midText, maxText, gradient (CSS) }.
 */
export function gcodeLegend() {
    if (!_gcode.layers.length) return null;
    const mode = _gcode.colorBy, def = COLOR_MODES.find(m => m.id === mode);
    if (mode === 'type') {
        const present = new Set();
        for (const L of _gcode.layers) for (let i = 0; i < L.types.length; i++) present.add(L.types[i]);
        return { mode, label: def.label, unit: '', items: TYPE_NAMES.map((name, id) => ({
            name, label: TYPE_LABELS[id], color: TYPE_COLORS[id], visible: !_gcode.hidden.has(name), id,
        })).filter(it => present.has(it.id)) };
    }
    const [min, max] = _gcode.range || [0, 0], mid = (min + max) / 2;
    return { mode, label: def.label, unit: def.unit, min, mid, max, minText: legendText(min),
        midText: legendText(mid), maxText: legendText(max), gradient: rampCss() };
}

/** Layers 1..n are drawn (clamped to what exists); layer n is bright, the earlier ones dimmed. */
export function setGcodeLayer(n) {
    const count = _gcode.extRanges.length;
    if (!V.gcodeGroup || !count) return;
    n = Math.min(Math.max(Math.round(Number(n)) || 1, 1), count);
    _gcode.layer = n;
    const [s, e] = _gcode.extRanges[n - 1];
    _gcode.dim.geometry.setDrawRange(0, s);
    _gcode.bright.geometry.setDrawRange(s, e - s);
    _applyGcodeTravel();
    V.needsRender = true;
}

function _applyGcodeTravel() {
    if (!_gcode.trv || !_gcode.layer) return;
    const [s, e] = _gcode.trvRanges[_gcode.layer - 1];
    _gcode.trv.geometry.setDrawRange(s, e - s);
    _gcode.trv.visible = _gcode.travel;
}

/** Show the travel (non-printing) moves of the current layer. */
export function setGcodeTravel(on) {
    _gcode.travel = !!on;
    _applyGcodeTravel();
    V.needsRender = true;
}

/** Print view on or off: on draws the gcode instead of the model and pieces and fits the camera to it. */
export function setGcodeMode(on) {
    on = !!on;
    if (on === V._gcodeMode) return;
    V._gcodeMode = on;
    if (V.gcodeGroup) V.gcodeGroup.visible = on;
    // Off: refit to what is shown again (the pieces or the model).
    if ((on && V.gcodeGroup) || !on) _fitCamera(_visibleBounds());
    V.needsRender = true;
}

/** Drop the gcode (no-op without any). */
export function clearGcode() {
    if (V.gcodeGroup) {
        V.modelScene?.remove(V.gcodeGroup);
        V.gcodeGroup.traverse(o => { o.geometry?.dispose(); o.material?.dispose(); });
        V.gcodeGroup = null;
    }
    Object.assign(_gcode, { extRanges: [], trvRanges: [], layer: 0, bright: null, dim: null, trv: null,
                            box: null, zs: [], layers: [], vBase: [], colAttr: null, idxAttr: null, range: null });
    V.needsRender = true;
}
