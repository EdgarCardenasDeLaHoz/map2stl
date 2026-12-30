/**
 * modules/export/puzzle-cuts.js — puzzle cut positions (pure, no DOM).
 *
 * Edges are mm from the model's west (columns) or south (rows) edge, the way
 * the server's puzzle spec takes them (`col_edges_mm` / `row_edges_mm`,
 * app/server/core/export/puzzle.py): `[0, e1, ..., size]`, strictly increasing.
 * The Extrude preview lets the user drag the interior ones
 * (model-viewer.js); this module holds the arithmetic so it is unit-tested.
 */

/** Even split of `size` into `n` pieces: n + 1 positions. */
export function evenEdges(size, n) {
    const k = Math.max(1, Math.round(n));
    return Array.from({ length: k + 1 }, (_, i) => (i === k ? size : (size * i) / k));
}

/**
 * Smallest piece the server accepts for these knobs:
 * knob_depth + knob_width / 2 + 2 * clearance < piece / 2 (numpy2stl jigsaw_outlines),
 * plus 1 mm of slack.
 */
export function minPieceMm(knobWidth, knobDepth, clearance) {
    return 2 * (knobDepth + knobWidth / 2 + 2 * clearance) + 1;
}

/** Smallest piece a dragged cut may leave when the knob scales with the piece. */
export const MIN_AUTO_PIECE_MM = 30;

/** Interior edge index nearest to `pos` within `tol`, or -1. */
export function nearestEdge(edges, pos, tol) {
    let best = -1;
    let bestD = tol;
    for (let i = 1; i < edges.length - 1; i++) {
        const d = Math.abs(edges[i] - pos);
        if (d <= bestD) { best = i; bestD = d; }
    }
    return best;
}

/** Copy of `edges` with interior edge `i` at `pos`, kept `minGap` from its neighbours. */
export function moveEdge(edges, i, pos, minGap = 0) {
    const out = edges.slice();
    if (i <= 0 || i >= edges.length - 1) return out;
    const lo = edges[i - 1] + minGap;
    const hi = edges[i + 1] - minGap;
    out[i] = lo > hi ? (edges[i - 1] + edges[i + 1]) / 2 : Math.min(hi, Math.max(lo, pos));
    return out;
}

/** Key identifying the grid an edge set belongs to (dragged edges reset when it changes). */
export function gridKey(cols, rows, widthMm, depthMm) {
    return `${cols}x${rows}@${widthMm.toFixed(1)}x${depthMm.toFixed(1)}`;
}

/** True when `edges` differ from the even split (worth sending with the export). */
export function isCustom(edges) {
    const even = evenEdges(edges[edges.length - 1], edges.length - 1);
    return edges.some((e, i) => Math.abs(e - even[i]) > 0.05);
}

/** Round to 0.1 mm for the request / display. */
export function roundEdges(edges) {
    return edges.map(e => Math.round(e * 10) / 10);
}

// ─────────────────────────────────────────────────────────────────────────────
// Jigsaw outline (the shape the server actually cuts)
// ─────────────────────────────────────────────────────────────────────────────

/**
 * The knob outlines numpy2stl offers (applications/puzzle.py KNOB_SHAPES), plus
 * `notched`: the server's name for a rectangular tab sized across most of the edge.
 * `legacy` is the April 2026 square notch: a fixed corner margin on every edge
 * (slot = edge - 2 * margin), tab narrowed by the clearance, no gap along the
 * rest of the edge.
 */
export const KNOB_SHAPES = ['classic', 'dovetail', 'rectangular', 'notched', 'legacy'];

/**
 * Tongue outline in the edge frame, as `[[u, v], ...]` from the root at
 * v < 0 round to the root at v > 0: `u` runs 0..`depth` away from the cut,
 * `v` across it. `halfWidth` is half the widest part.
 *
 * Same three shapes as numpy2stl's `_tongue`: `classic` is a rounded head
 * (an ellipse 0.9 * depth by the full width) on a neck half as wide,
 * `dovetail` widens from 0.75x at the cut to the full width at the tip,
 * `rectangular` (and `notched` / `legacy`, which only differ in size and
 * clearance) is a plain tab.
 */
export function tonguePath(shape, halfWidth, depth, segments = 16) {
    const k2 = halfWidth;
    const d = depth;
    if (shape === 'rectangular' || shape === 'notched' || shape === 'legacy') return [[0, -k2], [d, -k2], [d, k2], [0, k2]];
    if (shape === 'dovetail') return [[0, -0.75 * k2], [d, -k2], [d, k2], [0, 0.75 * k2]];
    if (shape !== 'classic') throw new Error(`unknown knob shape ${shape}`);
    // Neck out to u = 0.55 d at half width, then the head's ellipse from the
    // point where it leaves the neck (-150°) round the tip to +150°.
    const pts = [[0, -0.5 * k2]];
    const t0 = -Math.PI * 5 / 6;
    const n = Math.max(4, Math.round(segments));
    for (let i = 0; i <= n; i++) {
        const t = t0 + (2 * Math.PI * 5 / 6) * (i / n);
        pts.push([0.55 * d + 0.45 * d * Math.cos(t), k2 * Math.sin(t)]);
    }
    pts.push([0, 0.5 * k2]);
    return pts;
}

/**
 * The knob the server cuts (app/server/core/export/puzzle.py::knob_size): the
 * requested width and depth capped at 0.3x and 0.15x the smallest piece side;
 * 0 (or unset) means the cap itself, so the knob scales with the piece. A
 * `notched` tab's width cap is the widest the fit rule allows less a 5 %
 * corner margin: piece * 0.9 - 2 * depth - 4 * clearance. A `legacy` notch is
 * 10 mm deep by default (capped as above); its width follows each edge
 * (`legacyHalfWidth`), `knobWidth` is ignored and the width returned is the
 * slot on the shortest edge.
 */
export function knobSize(colEdges, rowEdges, knobWidth = 0, knobDepth = 0,
    shape = 'notched', clearance = 0, knobMargin = LEGACY_MARGIN_MM, limitMm = 0,
    tabsPerEdge = 0) {
    const minSpan = (e) => e.slice(1).reduce((m, v, i) => Math.min(m, v - e[i]), Infinity);
    const maxSpan = (e) => e.slice(1).reduce((m, v, i) => Math.max(m, v - e[i]), 0);
    const piece = Math.min(minSpan(colEdges), minSpan(rowEdges));
    const legacy = shape === 'legacy';
    let capD = 0.15 * piece;
    // Fit rule (server fit_depth): cell + tab within limitMm, never under MIN_TAB_MM;
    // a cell already over the limit cannot fit, so it keeps the full tab.
    // Only a cut axis carries tabs, so an uncut axis may use the whole limit.
    const cutSpans = [colEdges, rowEdges].filter(e => e.length > 2).map(maxSpan);
    const room = cutSpans.length ? limitMm - Math.max(...cutSpans) : Infinity;
    if (!legacy && limitMm > 0 && room >= 0) capD = Math.min(capD, Math.max(room, MIN_TAB_MM));
    // Automatic depth stops at MAX_TAB_DEPTH_MM (server knob_size); a typed depth may go deeper.
    const depth = Math.min(knobDepth > 0 ? knobDepth
        : (legacy ? LEGACY_DEPTH_MM : Math.min(capD, MAX_TAB_DEPTH_MM)), capD);
    if (legacy) {
        return { knobWidth: 2 * legacyHalfWidth(piece, knobMargin), knobDepth: depth, tabsPerEdge: 1 };
    }
    // Notched only: two tabs per shared edge on big cells (server knob_size).
    let n = 1;
    if (shape === 'notched') {
        n = tabsPerEdge >= 1 ? Math.min(Math.round(tabsPerEdge), 4) : (piece >= TWO_TABS_MIN_MM ? 2 : 1);
    }
    const capW = Math.min(shape === 'notched'
        ? Math.max(0.9 * (piece / n) - 2 * depth - 4 * clearance, 0)
        : 0.3 * piece, MAX_TAB_WIDTH_MM / n);   // n tabs share the 100 mm cap
    return { knobWidth: Math.min(knobWidth > 0 ? knobWidth : capW, capW), knobDepth: depth,
        tabsPerEdge: n };
}

/** `legacy` defaults (app/server/core/export/puzzle.py LEGACY_MARGIN_MM / LEGACY_DEPTH_MM). */
export const LEGACY_MARGIN_MM = 50;
export const LEGACY_DEPTH_MM = 10;
/** Shallowest tab the fit rule cuts (app/server/core/export/puzzle.py MIN_TAB_MM). */
export const MIN_TAB_MM = 10;
/** Deepest automatic tab (app/server/core/export/puzzle.py MAX_TAB_DEPTH_MM). */
export const MAX_TAB_DEPTH_MM = 15;
/** Widest tab of any shape but legacy; n tabs on an edge get 1/n each
 * (app/server/core/export/puzzle.py MAX_TAB_WIDTH_MM). */
export const MAX_TAB_WIDTH_MM = 100;
/** Smallest cell that gets two notched tabs per shared edge (server TWO_TABS_MIN_MM). */
export const TWO_TABS_MIN_MM = 120;

/** Corner margin of a `legacy` notch on an `edge` mm cut: `margin`, or edge / 4
 * when that would leave a slot under 10 mm (numpy2stl `_legacy_half_width`). */
export function legacyMargin(edge, margin = LEGACY_MARGIN_MM) {
    return edge - 2 * margin < 10 ? edge / 4 : margin;
}

/** Half the `legacy` slot on an `edge` mm cut: edge / 2 - margin. */
export function legacyHalfWidth(edge, margin = LEGACY_MARGIN_MM) {
    return edge / 2 - legacyMargin(edge, margin);
}

/**
 * True when the server would accept this knob on pieces `pieceW` × `pieceH` mm
 * (numpy2stl `jigsaw_outlines`: depth + width / 2 + 2 * clearance < min / 2).
 */
export function knobFits(knobWidth, knobDepth, clearance, pieceW, pieceH) {
    const k2 = knobWidth / 2;
    return Math.min(k2, knobDepth) > 0
        && knobDepth + k2 + 2 * clearance < Math.min(pieceW, pieceH) / 2;
}

/**
 * One cut as a model-mm polyline: the shared edge from `lo` to `hi` with the
 * tongue crossing it at `centre`.
 *
 * `axis` 0 is a vertical cut at x = `at` (`lo`/`hi` are y), axis 1 a horizontal
 * cut at y = `at` (`lo`/`hi` are x); `sign` is the direction the tongue points
 * along that axis. A zero-size knob gives the straight edge.
 */
export function cutPolyline({ axis, at, lo, hi, centre, sign, shape = 'notched',
    halfWidth = 0, depth = 0, segments = 16 }) {
    const frame = axis === 0
        ? ([u, v]) => [at + sign * u, centre + v]
        : ([u, v]) => [centre + v, at + sign * u];
    if (Math.min(halfWidth, depth) <= 0) return [frame([0, lo - centre]), frame([0, hi - centre])];
    return [frame([0, lo - centre]),
        ...tonguePath(shape, halfWidth, depth, segments).map(frame),
        frame([0, hi - centre])];
}

/**
 * Centres of `n` tongues on the edge lo..hi, spaced evenly (numpy2stl
 * `tab_centres`): grooves are knobWidth + 2 * clearance wide, the
 * perpendicular edges' grooves reach knobDepth + 2 * clearance in from each
 * end, and the rest splits into n + 1 equal solid strips (corner necks and
 * the gaps between grooves). One tongue lands on the middle.
 */
export function tabCentres(lo, hi, n, knobWidth, knobDepth, clearance) {
    const slot = knobWidth + 2 * clearance;
    const reach = knobDepth + 2 * clearance;
    const gap = Math.max((hi - lo - 2 * reach - n * slot) / (n + 1), 0);
    const first = gap > 0 ? lo + reach + gap + slot / 2 : lo + (hi - lo) / (2 * n);
    const step = gap > 0 ? slot + gap : (hi - lo) / n;
    return Array.from({ length: n }, (_, k) => first + k * step);
}

/** `cutPolyline` with `n` knobs along the edge, spaced by `tabCentres`. */
function cutPolylineN(opts, n, clearance = 0) {
    if (n <= 1 || Math.min(opts.halfWidth || 0, opts.depth || 0) <= 0) {
        return cutPolyline({ ...opts, centre: (opts.lo + opts.hi) / 2 });
    }
    const cs = tabCentres(opts.lo, opts.hi, n, 2 * opts.halfWidth, opts.depth, clearance);
    const pts = [];
    for (let k = 0; k < n; k++) {
        const lo = k ? (cs[k - 1] + cs[k]) / 2 : opts.lo;
        const hi = k < n - 1 ? (cs[k] + cs[k + 1]) / 2 : opts.hi;
        const seg = cutPolyline({ ...opts, lo, hi, centre: cs[k] });
        pts.push(...(k ? seg.slice(1) : seg));
    }
    return pts;
}

/**
 * Every interior cut of the grid as a model-mm polyline, following the
 * server's checkerboard tongue direction (numpy2stl `jigsaw_outlines`):
 * vertical cuts point +x in even rows and -x in odd rows, horizontal cuts
 * +y in even columns and -y in odd columns.
 *
 * The knob is sized as the server sizes it (`knobSize`: 0 = scale to the
 * piece). `{ polylines, knobs }` — `knobs` is false when even that knob does
 * not fit the smallest piece, in which case the cuts are straight lines.
 */
export function jigsawCuts(colEdges, rowEdges, { shape = 'notched', knobWidth = 0,
    knobDepth = 0, clearance = 0, segments = 16, knobMargin = LEGACY_MARGIN_MM, limitMm = 0, tabsPerEdge = 0 } = {}) {
    const cols = colEdges.length - 1;
    const rows = rowEdges.length - 1;
    const minSpan = (e) => e.slice(1).reduce((m, v, i) => Math.min(m, v - e[i]), Infinity);
    const size = knobSize(colEdges, rowEdges, knobWidth, knobDepth, shape, clearance, knobMargin,
        limitMm, tabsPerEdge);
    const n = size.tabsPerEdge || 1;
    const legacy = shape === 'legacy';
    const piece = Math.min(minSpan(colEdges), minSpan(rowEdges));
    // legacy (numpy2stl _legacy_half_width): the corner margin must clear the depth
    const knobs = KNOB_SHAPES.includes(shape) && (legacy
        ? size.knobDepth > 0 && size.knobWidth > 2 * clearance
            && legacyMargin(piece, knobMargin) > size.knobDepth + 2 * clearance
        : knobFits(size.knobWidth, size.knobDepth, clearance, minSpan(colEdges) / n,
            minSpan(rowEdges) / n));
    const base = knobs ? { shape, halfWidth: size.knobWidth / 2, depth: size.knobDepth, segments } : {};
    // A legacy slot follows its own edge's length.
    const knob = (lo, hi) => (knobs && legacy
        ? { ...base, halfWidth: legacyHalfWidth(hi - lo, knobMargin) } : base);
    const polylines = [];
    for (let r = 0; r < rows; r++) {
        for (let q = 0; q < cols - 1; q++) {
            polylines.push(cutPolylineN({
                axis: 0, at: colEdges[q + 1], lo: rowEdges[r], hi: rowEdges[r + 1],
                sign: r % 2 === 0 ? 1 : -1, ...knob(rowEdges[r], rowEdges[r + 1]),
            }, n, clearance));
        }
    }
    for (let q = 0; q < cols; q++) {
        for (let r = 0; r < rows - 1; r++) {
            polylines.push(cutPolylineN({
                axis: 1, at: rowEdges[r + 1], lo: colEdges[q], hi: colEdges[q + 1],
                sign: q % 2 === 0 ? 1 : -1, ...knob(colEdges[q], colEdges[q + 1]),
            }, n, clearance));
        }
    }
    return { polylines, knobs };
}
