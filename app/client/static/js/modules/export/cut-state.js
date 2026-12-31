/**
 * modules/export/cut-state.js — F-CUT: the region's named cuts, shared by the Cut card, the
 * export builders and the settings save (plan docs/plans/active/F-CUT-region-cuts.md).
 *
 * A cut is a named rectangle inside the region; "Whole region" (active null) is the default.
 * State lives on `window.appState.cuts` = {active: id|null, items: [{id, name, shape:
 * {type:'rect', north, south, east, west}}]}, saved in the region settings group `cuts`
 * (presets.js::collectAllSettings writes it, applyAllSettings reads it).
 *
 * Pure helpers (tested in tests/js/cutState.test.js): normalizeCuts, activeCut, clampBox,
 * resizeBox, moveBox, cropDemToCut, featuresInBox, cutShare, cutPrintMm, cutReadout, cutFilename, nextCutName,
 * decodeRecipeHeader, sidecarName, bboxEqual, mergeRecipeCuts, and the cutsWith* updaters.
 * Stateful: getCuts, setCuts, withCut (read window.appState and the registerCutHooks callbacks).
 */
import { bboxSizeKm } from '../../vue/lib/regions/region-geometry';
import { cutHooks } from './cut-hooks.js';
import { formatGroundLength } from './print-scale.js';
import { getProjectionParams } from '../core/ui-helpers.js';
import { refreshFinalHeight } from '../layers/final-height.js';
import { geoAtFrac, projectedShape } from '../dem/graticule.js';

/** Smallest cut edge, as a fraction of the region's edge (the server needs 4 grid cells). */
export const MIN_SPAN_FRAC = 0.02;

/** A cut must span at least this many grid cells on each side (cut.py::MIN_CELLS). */
export const MIN_CELLS = 4;

const KEYS = ['north', 'south', 'east', 'west'];

const _win = () => (typeof window !== 'undefined' ? window : globalThis);

export function emptyCuts() {
    return { active: null, items: [] };
}

function _validBox(b) {
    return !!b && KEYS.every((k) => Number.isFinite(b[k])) && b.north > b.south && b.east > b.west;
}

/** A tolerant copy of a stored `cuts` group: bad items dropped, `active` only if it exists. */
export function normalizeCuts(raw) {
    const items = [];
    for (const it of Array.isArray(raw?.items) ? raw.items : []) {
        if (!it || typeof it.id !== 'string' || !it.id || it.shape?.type !== 'rect' || !_validBox(it.shape)) continue;
        if (items.some((x) => x.id === it.id)) continue;
        items.push({
            id: it.id,
            name: String(it.name ?? '').trim() || 'Cut',
            shape: { type: 'rect', north: it.shape.north, south: it.shape.south, east: it.shape.east, west: it.shape.west },
        });
    }
    const active = typeof raw?.active === 'string' && items.some((x) => x.id === raw.active) ? raw.active : null;
    return { active, items };
}

/** The active item of a cuts group, or null (whole region). */
export function activeCut(cuts) {
    const c = normalizeCuts(cuts);
    return c.items.find((x) => x.id === c.active) || null;
}

/** The box (north/south/east/west) of a cut item. */
export function cutBox(cut) {
    return cut ? { north: cut.shape.north, south: cut.shape.south, east: cut.shape.east, west: cut.shape.west } : null;
}

// ── Updaters (pure: return a new cuts group) ─────────────────────────────────

export function cutsWithActive(cuts, id) {
    const c = normalizeCuts(cuts);
    return { ...c, active: c.items.some((x) => x.id === id) ? id : null };
}

export function cutsWithAdded(cuts, item, makeActive = true) {
    const c = normalizeCuts(cuts);
    const items = [...c.items.filter((x) => x.id !== item.id), item];
    return normalizeCuts({ active: makeActive ? item.id : c.active, items });
}

export function cutsWithRenamed(cuts, id, name) {
    const c = normalizeCuts(cuts);
    const clean = String(name ?? '').trim();
    if (!clean) return c;
    return { ...c, items: c.items.map((x) => (x.id === id ? { ...x, name: clean.slice(0, 80) } : x)) };
}

export function cutsWithBox(cuts, id, box) {
    const c = normalizeCuts(cuts);
    return normalizeCuts({
        ...c,
        items: c.items.map((x) => (x.id === id ? { ...x, shape: { type: 'rect', ...box } } : x)),
    });
}

export function cutsWithout(cuts, id) {
    const c = normalizeCuts(cuts);
    return { active: c.active === id ? null : c.active, items: c.items.filter((x) => x.id !== id) };
}

/** "Cut 1", "Cut 2", ...: the first number no cut uses. */
export function nextCutName(cuts) {
    const names = new Set(normalizeCuts(cuts).items.map((x) => x.name.toLowerCase()));
    let n = 1;
    while (names.has(`cut ${n}`)) n++;
    return `Cut ${n}`;
}

export function newCutId() {
    return `cut-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
}

// ── Geometry ─────────────────────────────────────────────────────────────────

const _clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

/**
 * `box` ordered, clipped into `region`, and at least `minFrac` of the region wide and tall
 * (grown around its centre, then shifted back inside).
 */
export function clampBox(box, region, minFrac = MIN_SPAN_FRAC) {
    const fix = (lo, hi, rlo, rhi) => {
        let a = _clamp(Math.min(lo, hi), rlo, rhi);
        let b = _clamp(Math.max(lo, hi), rlo, rhi);
        const min = (rhi - rlo) * minFrac;
        if (b - a < min) {
            const mid = (a + b) / 2;
            a = mid - min / 2;
            b = mid + min / 2;
            if (a < rlo) { b += rlo - a; a = rlo; }
            if (b > rhi) { a -= b - rhi; b = rhi; }
        }
        return [a, b];
    };
    const [south, north] = fix(box.south, box.north, region.south, region.north);
    const [west, east] = fix(box.west, box.east, region.west, region.east);
    return { north, south, east, west };
}

/** The box after dragging `corner` ('nw'|'ne'|'sw'|'se') to `pt` {lat, lng}; the opposite corner stays. */
export function resizeBox(box, corner, pt, region, minFrac = MIN_SPAN_FRAC) {
    const minLat = (region.north - region.south) * minFrac;
    const minLng = (region.east - region.west) * minFrac;
    const lat = _clamp(pt.lat, region.south, region.north);
    const lng = _clamp(pt.lng, region.west, region.east);
    let { north, south, east, west } = box;
    if (corner[0] === 'n') north = Math.max(lat, south + minLat);
    else south = Math.min(lat, north - minLat);
    if (corner[1] === 'e') east = Math.max(lng, west + minLng);
    else west = Math.min(lng, east - minLng);
    return clampBox({ north, south, east, west }, region, minFrac);
}

/** The box moved by (dLat, dLng), its size kept, held inside `region`. */
export function moveBox(box, dLat, dLng, region) {
    const h = box.north - box.south;
    const w = box.east - box.west;
    const south = _clamp(box.south + dLat, region.south, Math.max(region.south, region.north - h));
    const west = _clamp(box.west + dLng, region.west, Math.max(region.west, region.east - w));
    return { north: south + h, south, east: west + w, west };
}

/** Cells [i0, i1) of n overlapping a fraction range, snapped outward (cut.py::_linear_range). */
function _linearRange(n, loFrac, hiFrac) {
    const i0 = Math.floor(loFrac * n + 1e-6);
    const i1 = Math.ceil(hiFrac * n - 1e-6);
    return [Math.max(0, i0), Math.min(n, Math.max(i1, i0 + 1))];
}

/**
 * Bounding rows / cols [r0, r1, c0, c1] of the cells whose centre is inside the cut, through
 * the projection the DEM took (cut.py::_projected_range, which probes the server's warp; here
 * the inverse mapping graticule.js::geoAtFrac gives the same cell-centre coordinates). Null
 * when the grid is not the projection's shape (the server's probe then falls back to the
 * linear rule too). [0, 0, 0, 0] when no cell is inside.
 */
function _projectedRange(width, height, region, cut, proj) {
    const shape = projectedShape(region, proj.projection, Math.max(width, height), !!proj.maintainDimensions);
    if (shape.width !== width || shape.height !== height) return null;
    const geo = geoAtFrac(region, proj.projection, !!proj.maintainDimensions);
    const dlat = region.north - region.south, dlon = region.east - region.west;
    let r0 = Infinity, r1 = -1, c0 = Infinity, c1 = -1;
    for (let r = 0; r < height; r++) {
        for (let c = 0; c < width; c++) {
            const g = geo((c + 0.5) / width, (r + 0.5) / height);
            // The server warps ramps sampled at the grid's cell centres, so a cell's probed
            // value is the true coordinate read back on the [first, last] centre ramp.
            const py = (region.north - g.lat) / dlat * height - 0.5;
            const px = (g.lon - region.west) / dlon * width - 0.5;
            // Within half a cell of the grid the warp holds the edge value; further out is empty.
            if (!(py >= -0.5 && py <= height - 0.5 && px >= -0.5 && px <= width - 0.5)) continue;
            const lat = region.north - dlat * _clamp(py, 0, height - 1) / (height - 1);
            const lon = region.west + dlon * _clamp(px, 0, width - 1) / (width - 1);
            if (lat <= cut.north && lat >= cut.south && lon <= cut.east && lon >= cut.west) {
                if (r < r0) r0 = r;
                if (r > r1) r1 = r;
                if (c < c0) c0 = c;
                if (c > c1) c1 = c;
            }
        }
    }
    return r1 < 0 ? [0, 0, 0, 0] : [r0, r1 + 1, c0, c1 + 1];
}

/**
 * The part of a DEM grid ({values, width, height}, row 0 north, covering `regionBbox`) the
 * server keeps for a cut (cut.py::crop_grid): the linear lat/lon fraction rule for the plate
 * carree, the cells whose centre lies in the cut through the projection otherwise (`proj`
 * {projection, maintainDimensions}, default the UI's window.getProjectionParams()). Returns
 * {values, width, height, bbox} where `bbox` is the kept cells' box; the input itself when
 * there is no usable cut or it covers fewer than MIN_CELLS cells on a side (the export refuses
 * such a cut).
 */
export function cropDemToCut(dem, regionBbox, cutBbox, proj = getProjectionParams()) {
    if (!dem?.values || !cutBbox || !_validBox(regionBbox) || !_validBox(cutBbox)) return dem;
    const { width, height } = dem;
    if (!(width > 0) || !(height > 0) || dem.values.length !== width * height) return dem;
    const dlat = regionBbox.north - regionBbox.south;
    const dlon = regionBbox.east - regionBbox.west;
    let rng = null;
    if (proj?.projection && proj.projection !== 'none') rng = _projectedRange(width, height, regionBbox, cutBbox, proj);
    let r0, r1, c0, c1;
    if (rng) [r0, r1, c0, c1] = rng;
    else {
        [r0, r1] = _linearRange(height, (regionBbox.north - cutBbox.north) / dlat, (regionBbox.north - cutBbox.south) / dlat);
        [c0, c1] = _linearRange(width, (cutBbox.west - regionBbox.west) / dlon, (cutBbox.east - regionBbox.west) / dlon);
    }
    const w = c1 - c0, h = r1 - r0;
    if (w < MIN_CELLS || h < MIN_CELLS) return dem;
    const src = dem.values;
    const values = new (src.constructor === Array ? Array : src.constructor)(w * h);
    for (let r = 0; r < h; r++) {
        for (let c = 0; c < w; c++) values[r * w + c] = src[(r0 + r) * width + c0 + c];
    }
    const cellLon = dlon / width, cellLat = dlat / height;
    return {
        ...dem, values, width: w, height: h,
        bbox: {
            west: regionBbox.west + c0 * cellLon, east: regionBbox.west + c1 * cellLon,
            north: regionBbox.north - r0 * cellLat, south: regionBbox.north - r1 * cellLat,
        },
    };
}

/** GeoJSON features with a polygon vertex inside `box` (the quick view's cut filter). */
export function featuresInBox(features, box) {
    if (!box) return features;
    const inside = ([lon, lat]) => lat <= box.north && lat >= box.south && lon <= box.east && lon >= box.west;
    return (features || []).filter((f) => {
        const g = f?.geometry;
        const polys = g?.type === 'Polygon' ? [g.coordinates] : g?.type === 'MultiPolygon' ? g.coordinates : [];
        return polys.some((p) => (p?.[0] || []).some(inside));
    });
}

/** Share of the region's width (longitude) and depth (latitude) a cut covers: {fx, fy} in 0..1. */
export function cutShare(region, box) {
    const w = region.east - region.west;
    const h = region.north - region.south;
    if (!(w > 0) || !(h > 0)) return { fx: 1, fy: 1 };
    return { fx: _clamp((box.east - box.west) / w, 0, 1), fy: _clamp((box.north - box.south) / h, 0, 1) };
}

/**
 * Printed size of a cut at the whole region's scale (same mm per metre):
 * the whole print's width and depth times the cut's share.
 */
export function cutPrintMm(wholeWidthMm, wholeDepthMm, region, box) {
    const { fx, fy } = cutShare(region, box);
    return { widthMm: wholeWidthMm * fx, depthMm: wholeDepthMm * fy };
}

function _km(v) {
    if (v < 10) return v.toFixed(2);
    if (v < 100) return v.toFixed(1);
    return String(Math.round(v));
}

/** "0.90 × 0.45 km" for a box. */
export function formatKmDims(box) {
    const { widthKm, heightKm } = bboxSizeKm(box);
    return `${_km(widthKm)} × ${_km(heightKm)} km`;
}

/** "321 × 161 mm" */
export function formatMm(widthMm, depthMm) {
    return `${Math.round(widthMm)} × ${Math.round(depthMm)} mm`;
}

/** "0.90 × 0.45 km · prints 321 × 161 mm at 1 mm = 2.8 m" ('' while the scale is unknown). */
export function cutReadout({ box, region, wholeWidthMm, wholeDepthMm, mPerMm }) {
    const dims = formatKmDims(box);
    if (!(wholeWidthMm > 0) || !(wholeDepthMm > 0) || !(mPerMm > 0)) return dims;
    const p = cutPrintMm(wholeWidthMm, wholeDepthMm, region, box);
    return `${dims} · prints ${formatMm(p.widthMm, p.depthMm)} at 1 mm = ${formatGroundLength(mPerMm)}`;
}

/** "1 mm = 2.8 m · same scale as the full 1000 × 722 mm print" */
export function cutScaleNote({ wholeWidthMm, wholeDepthMm, mPerMm }) {
    return `1 mm = ${formatGroundLength(mPerMm)} · same scale as the full ${formatMm(wholeWidthMm, wholeDepthMm)} print`;
}

export function bboxEqual(a, b, eps = 1e-6) {
    return !!a && !!b && KEYS.every((k) => Math.abs(Number(a[k]) - Number(b[k])) <= eps);
}

// ── Names and recipes ────────────────────────────────────────────────────────

/** `<Region>_<Cut>` like the server (app/server/core/export/cut.py::cut_filename); `base` is the safe region name. */
export function cutFilename(base, cut) {
    if (!cut) return base;
    const part = String(cut.name ?? '').replace(/[^A-Za-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
    return part ? `${base}_${part}` : base;
}

/** "Granada_Alhambra.3mf" -> "Granada_Alhambra.json" */
export function sidecarName(filename) {
    const i = String(filename).lastIndexOf('.');
    return `${i > 0 ? filename.slice(0, i) : filename}.json`;
}

/** The recipe in an `X-Recipe` response header (base64url JSON), or null. */
export function decodeRecipeHeader(value) {
    if (!value) return null;
    try {
        let b64 = String(value).replace(/-/g, '+').replace(/_/g, '/');
        while (b64.length % 4) b64 += '=';
        const bin = atob(b64);
        const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0));
        return JSON.parse(new TextDecoder().decode(bytes));
    } catch {
        return null;
    }
}

/**
 * The `cuts` group to apply with an imported recipe: the settings' items, plus the recipe's
 * cut when absent, with that cut active (null when the recipe had none).
 */
export function mergeRecipeCuts(settingsCuts, recipeCut) {
    const c = normalizeCuts(settingsCuts);
    if (!recipeCut) return { ...c, active: null };
    const one = normalizeCuts({ active: null, items: [{ id: recipeCut.id || newCutId(), name: recipeCut.name, shape: recipeCut.shape }] });
    if (!one.items.length) return { ...c, active: null };
    const item = one.items[0];
    const items = c.items.some((x) => x.id === item.id)
        ? c.items.map((x) => (x.id === item.id ? item : x))
        : [...c.items, item];
    return { active: item.id, items };
}

// ── State and request bodies ─────────────────────────────────────────────────

export function getCuts() {
    return normalizeCuts(_win().appState?.cuts);
}

/** The active cut of the current region, or null. */
export function getActiveCut() {
    return activeCut(getCuts());
}

/** What collectAllSettings writes for the `cuts` group. */
export function cutsForSave() {
    return JSON.parse(JSON.stringify(getCuts()));
}

/** The selected region's box, or null. */
export function regionBox() {
    const w = _win();
    const r = w.appState?.selectedRegion || w.appState?.currentDemBbox;
    return r && _validBox(r) ? { north: r.north, south: r.south, east: r.east, west: r.west } : null;
}

/**
 * Store a new cuts group. `rebuild` re-runs the 3D preview and the Final height layer (both
 * read the active cut through withCut); `save` schedules the region-settings autosave.
 */
export function setCuts(next, { rebuild = true, save = true } = {}) {
    const w = _win();
    if (!w.appState) return;
    w.appState.cuts = normalizeCuts(next);
    if (save) cutHooks.scheduleSave?.();
    if (rebuild) {
        cutHooks.rebuild?.();
        refreshFinalHeight();
    }
}

/** The cut payload of a request body: {id, name, shape}. */
export function cutPayload(cut) {
    return cut ? { id: cut.id, name: cut.name, shape: { ...cut.shape } } : null;
}

/**
 * `body` plus the F-CUT fields every export request carries: `cut` (the active item or null),
 * `region_name` (the real name) and, with `settings`, `region_settings` (the whole form, for
 * the recipe). The preview and the viewer's keys leave `settings` out: view-only edits must
 * not look like a new model.
 */
export function withCut(body, { settings = false } = {}) {
    const w = _win();
    const out = { ...body, cut: cutPayload(getActiveCut()), region_name: w.appState?.selectedRegion?.name || body?.name || 'terrain' };
    if (settings) {
        const s = cutHooks.collectSettings?.();
        if (s) out.region_settings = s;
    }
    return out;
}
