/**
 * modules/layers/final-height.js — the "Final height" layer on the Edit map (F-FINALHEIGHT).
 *
 * Imported by main.js. Draws the height grid the printed terrain is built from (water
 * subtracted, rivers carved, sea cap, and the tree canopy when Trees is on). Buildings and
 * roads are not in it.
 *
 * POST /api/export/terrain-height takes the city export body and returns
 * {values_b64 (float32 mm, row 0 north), rows, cols, min_mm, max_mm, notes}.
 * On by default (stacked-layers.js): fetched once the region's DEM arrives (DEM_LOADED), when
 * the layer is switched on, and again when the export body changes (debounced, a stale
 * request aborted). The server caches the grid on disk (terrain_height.py), so a reload or
 * an unchanged body answers at once ({..., cached: true}).
 *
 * Public API (on window):
 *   refreshFinalHeight({force})  — fetch now (when the layer is on) and repaint
 *   renderFinalHeight()          — repaint from the kept grid (colour map changed)
 *   finalHeightSubtitle()        — "min–max mm", "computing…" or a failure line
 *
 * Reads: #finalHeightColormap, cityExportBody(), getActiveLayers().
 * Writes: window.appState.finalHeightSourceCanvas (stacked-layers.js draws it, key
 * 'FinalHeight'), window.appState.finalHeightStatus.
 */

import { buildColorLUT, emitStackUpdate } from '../core/ui-helpers.js';
import { EV, events } from '../core/events.js';
import { getActiveLayers } from './stacked-layers.js';
import { cityExportBody } from '../export/export-handlers.js';
const DEBOUNCE_MS = 1500;

let _timer = null;
let _abort = null;
let _lastKey = null;   // the body last fetched (or being fetched)
let _grid = null;      // { values, rows, cols, min, max }
let _status = '';      // '' | 'computing' | 'failed: …'
let _notes = [];

/** Decode base64 float32 (little endian) into a Float32Array. */
export function decodeFloat32(b64) {
    const bin = atob(b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return new Float32Array(bytes.buffer);
}

function _isOn() {
    return !!getActiveLayers().has('FinalHeight');
}

function _setStatus(s) {
    _status = s;
    if (window.appState) window.appState.finalHeightStatus = s;
    window.dispatchEvent(new CustomEvent('layer-stack-changed'));
}

/** The request body: the city export body (the live form when no model is built yet). */
function _body() {
    if (!window.appState?.lastDemData) return null;
    try {
        return cityExportBody();
    } catch (_) {
        return null;
    }
}

/** Subtitle of the Edit rail row. */
export function finalHeightSubtitle() {
    if (!_isOn()) return 'Off';
    if (_status === 'computing') return 'computing…';
    if (_status) return _status;
    if (_grid) {
        const r = `${_grid.min.toFixed(1)}–${_grid.max.toFixed(1)} mm`;
        return _notes.length ? `${r} · ${_notes[0]}` : r;
    }
    return 'Waiting for the terrain';
}

/** Repaint the canvas from the kept grid with the chosen colour map. */
export function renderFinalHeight() {
    if (!_grid) return null;
    const { values, rows, cols, min, max } = _grid;
    const map = document.getElementById('finalHeightColormap')?.value || 'gray';
    const lut = buildColorLUT(map) || null;
    const canvas = document.createElement('canvas');
    canvas.width = cols;
    canvas.height = rows;
    const ctx = canvas.getContext('2d');
    const img = ctx.createImageData(cols, rows);
    const px = img.data;
    const span = max - min || 1;
    const top = lut ? lut.length / 3 - 1 : 255;
    for (let i = 0; i < values.length; i++) {
        const t = Math.min(1, Math.max(0, (values[i] - min) / span));
        const k = Math.round(t * top);
        const o = i * 4;
        if (lut) { px[o] = lut[k * 3]; px[o + 1] = lut[k * 3 + 1]; px[o + 2] = lut[k * 3 + 2]; }
        else { px[o] = px[o + 1] = px[o + 2] = k; }
        px[o + 3] = 255;
    }
    ctx.putImageData(img, 0, 0);
    window.appState.finalHeightSourceCanvas = canvas;
    emitStackUpdate();
    return canvas;
}

async function _fetch(force) {
    if (!_isOn()) return;
    const body = _body();
    if (!body) return;
    const key = JSON.stringify(body);
    if (!force && key === _lastKey) return;   // same body: fetched, fetching or failed
    _lastKey = key;
    if (_abort) _abort.abort();
    const ctl = new AbortController();
    _abort = ctl;
    _setStatus('computing');
    try {
        const resp = await fetch('/api/export/terrain-height', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: key, signal: ctl.signal,
        });
        const js = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(js.error || `HTTP ${resp.status}`);
        _grid = {
            values: decodeFloat32(js.values_b64), rows: js.rows, cols: js.cols,
            min: js.min_mm, max: js.max_mm,
        };
        _notes = js.notes || [];
        _setStatus('');
        renderFinalHeight();
    } catch (e) {
        if (e.name === 'AbortError') return;   // superseded: the newer request owns the status
        _setStatus('failed: ' + e.message);
    }
}

export function refreshFinalHeight({ force = false } = {}) {
    clearTimeout(_timer);
    return _fetch(force);
}

function _schedule() {
    if (!_isOn()) return;
    clearTimeout(_timer);
    _timer = setTimeout(() => { _fetch(false); }, DEBOUNCE_MS);
}

// The DEM arrived (or changed): the layer is on by default, so fetch without a click.
function _listenForDem() {
    events.on(EV.DEM_LOADED, () => { if (_isOn()) _fetch(false); });
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', _listenForDem);
else setTimeout(_listenForDem, 0);

// Switched on (or reordered) or any control changed: the body may differ.
window.addEventListener('layer-stack-changed', _schedule);
['input', 'change'].forEach((t) => document.addEventListener(t, (e) => {
    if (e.target?.id === 'finalHeightColormap') renderFinalHeight();
    else _schedule();
}));
