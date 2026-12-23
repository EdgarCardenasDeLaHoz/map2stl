/**
 * modules/export/gcode-view.js — pure G-code parser and formatting helpers for the Print view
 * (F-VIEWMODES phase C). No DOM, no THREE: model-viewer.js draws what parseGcode returns.
 *
 * Reads Cura-flavour gcode (what /api/print/gcode serves): `;LAYER:n` and `;TYPE:X` comments,
 * absolute X/Y/Z, absolute E (M82; M83 relative is honoured; G92 E resets), G0 travel, G1 with a
 * rising E extrusion. A G1 that moves without extruding (or retracts) is a travel move.
 *
 * Exports:
 *   parseGcode(text, {minSegMm = 0.2, filamentMm = 1.75})  → { layers, bounds, layerCount, segments }
 *       layers[i] = { z, height (layer height, mm), extrude: Float32Array (6 floats per segment:
 *                     x0 y0 z0 x1 y1 z1, bed mm), travel: Float32Array (same),
 *                     types: Uint8Array (one TYPE id per extrude segment),
 *                     speed: Float32Array (mm/s from F), width: Float32Array (line width, mm, from E) }
 *       bounds = { min: [x, y, z], max: [x, y, z] } over the extruded segments, or null when none.
 *       Collinear runs of the same type merge into one segment; moves shorter than minSegMm merge
 *       into their neighbour, so a 50 MB file stays a light line list.
 *   TYPE_IDS / TYPE_NAMES / TYPE_COLORS / TRAVEL_COLOR — the type palette (Cura 5 line-type colours)
 *   COLOR_MODES, segmentValues(layer, mode), percentileRange(values), rampColor(t), rampCss(),
 *   lineWidth(), flowMm3s(), legendText() — the "Colour by" numeric modes (speed, width, height, flow)
 *   typeId(name)                 — id for a ";TYPE:" value (unknown names are 'other')
 *   formatPrintTime(seconds)     — "3 h 24 min", "45 min", "< 1 min"
 *   formatFilament(mm, g)        — "3.2 m · 9.6 g"
 *   layerText(layer, total, z)   — "Layer 12 / 80 · z 2.40 mm" (layer is 1-based)
 */

/**
 * ";TYPE:" names in id order; anything not listed is 'OTHER' (last). Colours are Cura 5.12's
 * SimulationView line-type colours (cura-light theme.json: layerview_inset_0, _inset_x, _skin,
 * _infill, _support, _support_interface, _skirt, _prime_tower, _move_combing); the support
 * alpha (127) is not applied, vertex colours are opaque.
 */
export const TYPE_NAMES = ['WALL-OUTER', 'WALL-INNER', 'SKIN', 'FILL', 'SUPPORT', 'SUPPORT-INTERFACE',
    'SKIRT', 'PRIME-TOWER', 'OTHER'];
export const TYPE_IDS = Object.fromEntries(TYPE_NAMES.map((n, i) => [n, i]));
export const TYPE_COLORS = ['#e60000', '#00e600', '#e6e600', '#e67300', '#00e6e6', '#3f7fff',
    '#00e6e6', '#00ffff', '#8e8e93'];
/** Names shown in the legend (Cura's wording). */
export const TYPE_LABELS = ['Outer wall', 'Inner wall', 'Top/bottom', 'Infill', 'Support',
    'Support interface', 'Skirt/brim', 'Prime tower', 'Other'];
export const TRAVEL_COLOR = '#0000ff';

const OTHER = TYPE_NAMES.length - 1;
/** Id for a ";TYPE:" value. */
export function typeId(name) {
    const id = TYPE_IDS[String(name || '').trim().toUpperCase()];
    return id === undefined ? OTHER : id;
}

/** "Colour by" modes: id, menu label and unit. 'type' uses the palette, the rest a ramp. */
export const COLOR_MODES = [
    { id: 'type', label: 'Line type', unit: '' },
    { id: 'speed', label: 'Speed', unit: 'mm/s' },
    { id: 'width', label: 'Line width', unit: 'mm' },
    { id: 'height', label: 'Layer height', unit: 'mm' },
    { id: 'flow', label: 'Flow', unit: 'mm³/s' },
];

/** Line width (mm) of a bead: filament volume (mm³) over length (mm) x layer height (mm). */
export function lineWidth(volMm3, lenMm, heightMm) {
    return lenMm > 0 && heightMm > 0 ? volMm3 / (lenMm * heightMm) : 0;
}
/** Volumetric flow (mm³/s) of a bead of this width and layer height (mm) at this speed (mm/s). */
export function flowMm3s(widthMm, heightMm, speedMmS) { return widthMm * heightMm * speedMmS; }

/** One value per extrude segment of a layer for a numeric mode (speed, width, height, flow). */
export function segmentValues(layer, mode) {
    const n = layer.types.length;
    if (mode === 'speed') return layer.speed;
    if (mode === 'width') return layer.width;
    const out = new Float32Array(n);
    if (mode === 'height') { out.fill(layer.height); return out; }
    if (mode === 'flow') {
        for (let i = 0; i < n; i++) out[i] = flowMm3s(layer.width[i], layer.height, layer.speed[i]);
    }
    return out;
}

/** [lo, hi] at the given percentiles (default 2nd-98th) of the finite values; null when none. */
export function percentileRange(values, lo = 0.02, hi = 0.98) {
    let n = 0;
    for (let i = 0; i < values.length; i++) if (Number.isFinite(values[i])) n++;
    if (!n) return null;
    const a = new Float32Array(n);
    for (let i = 0, k = 0; i < values.length; i++) if (Number.isFinite(values[i])) a[k++] = values[i];
    a.sort();
    return [a[Math.min(n - 1, Math.floor(lo * (n - 1)))], a[Math.min(n - 1, Math.ceil(hi * (n - 1)))]];
}

/** Ramp stops like Cura's: blue, green, yellow, red (evenly spaced). */
export const RAMP_STOPS = [[0, 0, 1], [0, 1, 0], [1, 1, 0], [1, 0, 0]];
/** [r, g, b] (0..1) at t in 0..1 (clamped) along the ramp. */
export function rampColor(t) {
    const x = Math.min(1, Math.max(0, Number.isFinite(t) ? t : 0)) * (RAMP_STOPS.length - 1);
    const i = Math.min(RAMP_STOPS.length - 2, Math.floor(x)), f = x - i;
    const a = RAMP_STOPS[i], b = RAMP_STOPS[i + 1];
    return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f];
}
/** CSS gradient for the legend bar (low at the left). */
export function rampCss() {
    return 'linear-gradient(to right, ' + RAMP_STOPS.map((c, i) =>
        `rgb(${c.map(v => Math.round(v * 255)).join(',')}) ${Math.round(i * 100 / (RAMP_STOPS.length - 1))}%`).join(', ') + ')';
}
/** A legend number: 2 decimals under 10 (widths, heights), 1 decimal otherwise. */
export function legendText(v) {
    if (!Number.isFinite(v)) return '—';
    return Math.abs(v) < 10 ? v.toFixed(2) : v.toFixed(1);
}

// Collinear when the cross product of the two directions, over their lengths, is below this (~0.6 deg).
const COLLINEAR_SIN = 0.01;

/** Growing list of segments for one layer and one kind (extrude or travel). */
class SegList {
    constructor(withTypes) {
        this.p = [];
        this.t = withTypes ? [] : null;
        // Per-segment extrusion bookkeeping: filament volume (mm³), length (mm), time (s).
        this.vol = withTypes ? [] : null;
        this.len = withTypes ? [] : null;
        this.time = withTypes ? [] : null;
        this.minSeg = 0.2;
    }

    get length() { return this.p.length / 6; }

    /**
     * Add a segment, or extend the last one when this continues it (same type, starts where it
     * ended, and the last is shorter than minSeg or the two are collinear).
     */
    add(x0, y0, z0, x1, y1, z1, type, vol = 0, time = 0) {
        const p = this.p, n = p.length;
        if (n) {
            const ex = p[n - 3], ey = p[n - 2], ez = p[n - 1];
            const same = this.t ? this.t[this.t.length - 1] === type : true;
            if (same && ex === x0 && ey === y0 && ez === z0) {
                const sx = p[n - 6], sy = p[n - 5], sz = p[n - 4];
                const ax = ex - sx, ay = ey - sy, az = ez - sz;
                const bx = x1 - x0, by = y1 - y0, bz = z1 - z0;
                const la = Math.hypot(ax, ay, az), lb = Math.hypot(bx, by, bz);
                let merge = la < this.minSeg;
                if (!merge && lb > 0) {
                    const cx = ay * bz - az * by, cy = az * bx - ax * bz, cz = ax * by - ay * bx;
                    merge = Math.hypot(cx, cy, cz) / (la * lb) < COLLINEAR_SIN && ax * bx + ay * by + az * bz > 0;
                }
                if (merge) {
                    p[n - 3] = x1; p[n - 2] = y1; p[n - 1] = z1;
                    if (this.vol) {
                        const k = this.vol.length - 1;
                        this.vol[k] += vol; this.len[k] += lb; this.time[k] += time;
                    }
                    return;
                }
            }
        }
        p.push(x0, y0, z0, x1, y1, z1);
        if (this.t) {
            this.t.push(type);
            this.vol.push(vol);
            this.len.push(Math.hypot(x1 - x0, y1 - y0, z1 - z0));
            this.time.push(time);
        }
    }
}

function _newLayer(z, minSeg) {
    const extrude = new SegList(true), travel = new SegList(false);
    extrude.minSeg = travel.minSeg = minSeg;
    return { z, extrude, travel };
}

/**
 * Parse Cura-flavour gcode text into layers (see the file header). Layers follow the ";LAYER:n"
 * comments; gcode without them is split where an extruding move rises to a new Z.
 */
export function parseGcode(text, { minSegMm = 0.2, filamentMm = 1.75 } = {}) {
    const area = Math.PI * (filamentMm / 2) ** 2;   // filament cross-section, mm²
    let feed = 0;                                   // mm/s, from the last F word
    const layers = [];
    let cur = null;
    let x = 0, y = 0, z = 0, e = 0;
    let relativeE = false;
    let type = OTHER;
    const min = [Infinity, Infinity, Infinity], max = [-Infinity, -Infinity, -Infinity];
    let segments = 0;

    const ensure = () => {
        if (!cur) { cur = _newLayer(z, minSegMm); layers.push(cur); }
        return cur;
    };

    const src = String(text || '');
    const hasLayerComments = src.includes(';LAYER:');
    const lines = src.split('\n');
    for (let li = 0; li < lines.length; li++) {
        const raw = lines[li];
        if (!raw) continue;
        const semi = raw.indexOf(';');
        if (semi === 0) {
            if (raw.startsWith(';LAYER:')) {
                const n = parseInt(raw.slice(7), 10);
                // Negative layers (Cura's start gcode) are not part of the print.
                if (n >= 0) { cur = _newLayer(z, minSegMm); layers.push(cur); } else cur = null;
            } else if (raw.startsWith(';TYPE:')) {
                type = typeId(raw.slice(6));
            }
            continue;
        }
        const code = (semi > 0 ? raw.slice(0, semi) : raw).trim();
        if (!code) continue;
        const sp = code.indexOf(' ');
        const cmd = sp < 0 ? code : code.slice(0, sp);
        if (cmd === 'M82') { relativeE = false; continue; }
        if (cmd === 'M83') { relativeE = true; continue; }
        const isMove = cmd === 'G0' || cmd === 'G1' || cmd === 'G00' || cmd === 'G01';
        if (!isMove && cmd !== 'G92') continue;

        let nx = x, ny = y, nz = z, ne = null, nf = null;
        const words = code.split(/\s+/);
        for (let i = 1; i < words.length; i++) {
            const w = words[i];
            const v = parseFloat(w.slice(1));
            if (Number.isNaN(v)) continue;
            switch (w.charCodeAt(0) | 32) {   // lower-case letter
                case 120: nx = v; break;        // x
                case 121: ny = v; break;        // y
                case 122: nz = v; break;        // z
                case 101: ne = v; break;        // e
                case 102: nf = v; break;        // f (mm/min)
                default: break;
            }
        }
        if (nf !== null) feed = nf / 60;
        if (cmd === 'G92') {
            if (ne !== null) e = ne;
            if (nx !== x) x = nx;
            if (ny !== y) y = ny;
            if (nz !== z) z = nz;
            continue;
        }

        const de = ne === null ? 0 : (relativeE ? ne : ne - e);
        if (ne !== null) e = relativeE ? e + ne : ne;
        const moved = nx !== x || ny !== y || nz !== z;
        const extruding = cmd !== 'G0' && cmd !== 'G00' && de > 0 && moved;

        if (moved) {
            // Without layer comments a new layer starts when extrusion rises to a new Z.
            if (!hasLayerComments && extruding && nz > (cur ? cur.z : -Infinity) + 1e-6) {
                cur = _newLayer(nz, minSegMm);
                layers.push(cur);
            }
            if (cur || (extruding && !hasLayerComments)) {
                const L = ensure();
                if (extruding) {
                    L.z = L.extrude.length ? L.z : nz;
                    const len = Math.hypot(nx - x, ny - y, nz - z);
                    L.extrude.add(x, y, z, nx, ny, nz, type, de * area, feed > 0 ? len / feed : 0);
                    segments++;
                    if (x < min[0]) min[0] = x; if (nx < min[0]) min[0] = nx;
                    if (y < min[1]) min[1] = y; if (ny < min[1]) min[1] = ny;
                    if (z < min[2]) min[2] = z; if (nz < min[2]) min[2] = nz;
                    if (x > max[0]) max[0] = x; if (nx > max[0]) max[0] = nx;
                    if (y > max[1]) max[1] = y; if (ny > max[1]) max[1] = ny;
                    if (z > max[2]) max[2] = z; if (nz > max[2]) max[2] = nz;
                } else {
                    L.travel.add(x, y, z, nx, ny, nz, 0);
                }
            }
        }
        x = nx; y = ny; z = nz;
    }

    let prevZ = 0;
    const out = layers.map(L => {
        const height = Math.max(L.z - prevZ, 0);
        if (L.extrude.length) prevZ = L.z;
        const { vol, len, time } = L.extrude, n = L.extrude.length;
        const speed = new Float32Array(n), width = new Float32Array(n);
        for (let i = 0; i < n; i++) {
            speed[i] = time[i] > 0 ? len[i] / time[i] : 0;
            width[i] = lineWidth(vol[i], len[i], height);
        }
        return {
            z: L.z,
            height,
            extrude: Float32Array.from(L.extrude.p),
            travel: Float32Array.from(L.travel.p),
            types: Uint8Array.from(L.extrude.t),
            speed,
            width,
        };
    });
    const hasAny = min[0] !== Infinity;
    return {
        layers: out,
        layerCount: out.length,
        segments,
        bounds: hasAny ? { min, max } : null,
    };
}

/** "3 h 24 min", "45 min", "< 1 min" from seconds; "—" when unknown. */
export function formatPrintTime(seconds) {
    const s = Number(seconds);
    if (!Number.isFinite(s) || s <= 0) return '—';
    const min = Math.round(s / 60);
    if (min < 1) return '< 1 min';
    const h = Math.floor(min / 60), m = min % 60;
    return h ? `${h} h ${m} min` : `${m} min`;
}

/** "3.2 m · 9.6 g" from filament length in mm and mass in g; "—" when both are unknown. */
export function formatFilament(mm, g) {
    const parts = [];
    if (Number.isFinite(Number(mm)) && Number(mm) > 0) parts.push(`${(Number(mm) / 1000).toFixed(1)} m`);
    if (Number.isFinite(Number(g)) && Number(g) > 0) parts.push(`${Number(g).toFixed(1)} g`);
    return parts.length ? parts.join(' · ') : '—';
}

/** "Layer 12 / 80 · z 2.40 mm" (layer is 1-based; z in mm, omitted when unknown). */
export function layerText(layer, total, z) {
    const zt = Number.isFinite(Number(z)) ? ` · z ${Number(z).toFixed(2)} mm` : '';
    return `Layer ${layer} / ${total}${zt}`;
}
