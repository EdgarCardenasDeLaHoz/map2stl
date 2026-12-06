/**
 * modules/export/gcode-view.js — pure G-code parser and formatting helpers for the Print view
 * (F-VIEWMODES phase C). No DOM, no THREE: model-viewer.js draws what parseGcode returns.
 *
 * Reads Cura-flavour gcode (what /api/print/gcode serves): `;LAYER:n` and `;TYPE:X` comments,
 * absolute X/Y/Z, absolute E (M82; M83 relative is honoured; G92 E resets), G0 travel, G1 with a
 * rising E extrusion. A G1 that moves without extruding (or retracts) is a travel move.
 *
 * Exports:
 *   parseGcode(text, {minSegMm = 0.2})  → { layers, bounds, layerCount, segments }
 *       layers[i] = { z, extrude: Float32Array (6 floats per segment: x0 y0 z0 x1 y1 z1, bed mm),
 *                     travel: Float32Array (same), types: Uint8Array (one TYPE id per extrude segment) }
 *       bounds = { min: [x, y, z], max: [x, y, z] } over the extruded segments, or null when none.
 *       Collinear runs of the same type merge into one segment; moves shorter than minSegMm merge
 *       into their neighbour, so a 50 MB file stays a light line list.
 *   TYPE_IDS / TYPE_NAMES / TYPE_COLORS / TRAVEL_COLOR — the type palette (ids index the arrays)
 *   typeId(name)                 — id for a ";TYPE:" value (unknown names are 'other')
 *   formatPrintTime(seconds)     — "3 h 24 min", "45 min", "< 1 min"
 *   formatFilament(mm, g)        — "3.2 m · 9.6 g"
 *   layerText(layer, total, z)   — "Layer 12 / 80 · z 2.40 mm" (layer is 1-based)
 */

/** ";TYPE:" names in id order; anything else (SKIRT, SUPPORT, PRIME-TOWER, ...) is 'OTHER' (4). */
export const TYPE_NAMES = ['WALL-OUTER', 'WALL-INNER', 'SKIN', 'FILL', 'OTHER'];
export const TYPE_IDS = { 'WALL-OUTER': 0, 'WALL-INNER': 1, 'SKIN': 2, 'FILL': 3, 'OTHER': 4 };
/** Outer wall orange, inner wall yellow, skin red, fill amber, skirt/other grey. */
export const TYPE_COLORS = ['#ff8a1f', '#ffd60a', '#ff453a', '#c98a1a', '#8e8e93'];
export const TRAVEL_COLOR = '#0a84ff';

const OTHER = 4;
/** Id for a ";TYPE:" value. */
export function typeId(name) {
    const id = TYPE_IDS[String(name || '').trim().toUpperCase()];
    return id === undefined ? OTHER : id;
}

// Collinear when the cross product of the two directions, over their lengths, is below this (~0.6 deg).
const COLLINEAR_SIN = 0.01;

/** Growing list of segments for one layer and one kind (extrude or travel). */
class SegList {
    constructor(withTypes) {
        this.p = [];
        this.t = withTypes ? [] : null;
        this.minSeg = 0.2;
    }

    get length() { return this.p.length / 6; }

    /**
     * Add a segment, or extend the last one when this continues it (same type, starts where it
     * ended, and the last is shorter than minSeg or the two are collinear).
     */
    add(x0, y0, z0, x1, y1, z1, type) {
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
                if (merge) { p[n - 3] = x1; p[n - 2] = y1; p[n - 1] = z1; return; }
            }
        }
        p.push(x0, y0, z0, x1, y1, z1);
        if (this.t) this.t.push(type);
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
export function parseGcode(text, { minSegMm = 0.2 } = {}) {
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

        let nx = x, ny = y, nz = z, ne = null;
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
                default: break;
            }
        }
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
                    L.extrude.add(x, y, z, nx, ny, nz, type);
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

    const out = layers.map(L => ({
        z: L.z,
        extrude: Float32Array.from(L.extrude.p),
        travel: Float32Array.from(L.travel.p),
        types: Uint8Array.from(L.extrude.t),
    }));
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
