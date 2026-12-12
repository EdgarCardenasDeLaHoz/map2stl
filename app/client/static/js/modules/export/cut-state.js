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
 * resizeBox, moveBox, cutShare, cutPrintMm, cutReadout, cutFilename, nextCutName,
 * decodeRecipeHeader, sidecarName, bboxEqual, mergeRecipeCuts, and the cutsWith* updaters.
 * Stateful: getCuts, setCuts, withCut (reads window.appState / window.collectAllSettings).
 */
import { bboxSizeKm } from '../regions/region-geometry.js';
import { formatGroundLength } from './print-scale.js';

/** Smallest cut edge, as a fraction of the region's edge (the server needs 4 grid cells). */
export const MIN_SPAN_FRAC = 0.02;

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

/** `<Region>_<Cut>` like the server (app/server/core/cut.py::cut_filename); `base` is the safe region name. */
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
    if (save) w.scheduleSettingsAutoSave?.();
    if (rebuild) {
        w._modelViewerAutoRebuild?.();
        w.refreshFinalHeight?.();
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
        const s = w.collectAllSettings?.();
        if (s) out.region_settings = s;
    }
    return out;
}
