/**
 * pano-heights.js: the Street View heights setting of the city requests, and the colour
 * classes of the Extrude preview (Phase 6, mockups 2026-11-21 / 2026-11-02-pano-heights).
 *
 * `window.appState.panoHeights` = { mode: 'auto' | 'off', report: '' (newest) | name, singles }.
 * The server (`city2stl.panorama_heights`) reads `panorama_heights` ("auto" | "off" | [report])
 * and applies the rows to the buildings: `height_source` `panorama_corroborated` /
 * `panorama_single` / `photo_solve`, with `height_tier` and the previous `height_prev_*`.
 * The server has no tier filter, so "Include single readings: off" is done here: single-tier
 * heights go back to the previous value (preview), and the export pins them with
 * `height_source: 'user_override'`, which the server never replaces (KEEP_SOURCES).
 *
 * Pure: vitest imports it.
 */

export const DEFAULT_PANO = Object.freeze({ mode: 'auto', report: '', singles: true });

/** The `panorama_heights` request field for a setting (undefined state = auto). */
export function panoramaHeightsParam(state) {
    const s = state || DEFAULT_PANO;
    if (s.mode === 'off') return 'off';
    return s.report ? [s.report] : 'auto';
}

const SINGLE = 'panorama_single';

/** Is this feature's height a single-panorama reading the setting excludes? */
function isExcludedSingle(props, singles) {
    return !singles && !!props && (props.height_source === SINGLE || props.height_tier === 'single');
}

/**
 * Buildings with single-panorama heights taken back (`singles` false). The preview gets the
 * previous height and source back and a `height_single_off` flag. The export (`pin`) marks the
 * flagged buildings `user_override` so the server, which would read the single report again,
 * keeps their height. Returns the same array when nothing changes.
 */
export function withoutSingles(features, singles, { pin = false } = {}) {
    if (singles || !features?.length) return features;
    let changed = false;
    const out = features.map((f) => {
        const p = f?.properties;
        if (pin && p?.height_single_off) {
            changed = true;
            return { ...f, properties: { ...p, height_source: 'user_override' } };
        }
        if (!isExcludedSingle(p, singles)) return f;
        changed = true;
        const props = { ...p, height_single_off: true };
        if (props.height_prev_m != null) props.height_m = props.height_prev_m; else delete props.height_m;
        props.height_source = pin ? 'user_override' : (props.height_prev_source ?? '');
        delete props.height_tier;
        delete props.height_report;
        delete props.height_prev_m;
        delete props.height_prev_source;
        return { ...f, properties: props };
    });
    return changed ? out : features;
}

/** Sources that are a tag, a survey or a user height (blue); the server keeps these (KEEP_SOURCES). */
const OSM_PREFIXES = ['osm_tag', 'osm_levels', 'landmark', 'survey', 'lidar', 'user_override'];

/** `'corroborated' | 'single' | 'photo' | 'osm' | 'estimate'`: the colour class of a building. */
export function heightClass(props) {
    const src = String(props?.height_source ?? '');
    if (src === 'panorama_corroborated') return 'corroborated';
    if (src === SINGLE) return 'single';
    if (src === 'photo_solve') return 'photo';
    if (OSM_PREFIXES.some((k) => src === k || src.startsWith(k))) return 'osm';
    return 'estimate';
}

/** Colours of the classes (legend, preview). Green / yellow / blue / grey. */
export const HEIGHT_CLASS_COLOURS = Object.freeze({
    corroborated: '#30d158', photo: '#30d158', single: '#ffd60a', osm: '#0a84ff', estimate: '#8e8e93',
});

/** Counts per class for a list of building features. */
export function heightClassCounts(features) {
    const n = { corroborated: 0, single: 0, photo: 0, osm: 0, estimate: 0 };
    for (const f of features || []) n[heightClass(f?.properties)]++;
    return n;
}

/** Features that carry a Street View or photo height (the status line and legend counts). */
export function streetViewCount(features) {
    const n = heightClassCounts(features);
    return n.corroborated + n.single + n.photo;
}

/** "#rrggbb" -> [r, g, b] in 0..1 (vertex colours). */
export function hexToRgb(hex) {
    const v = parseInt(String(hex).replace('#', ''), 16);
    return [((v >> 16) & 255) / 255, ((v >> 8) & 255) / 255, (v & 255) / 255];
}

/** The hover card of a building: name, height, source label, and the height it replaced. */
export function hoverCard(props) {
    const cls = heightClass(props);
    const label = {
        corroborated: 'Street View, 2 or more panoramas agree', single: 'Street View, one panorama',
        photo: 'Photo solve', osm: 'OSM height or floors', estimate: 'Estimate',
    }[cls];
    const prev = props?.height_prev_m != null && cls !== 'osm' && cls !== 'estimate'
        ? `Was ${Math.round(props.height_prev_m)} m (${props.height_prev_source === 'default' || !props.height_prev_source ? 'estimate' : String(props.height_prev_source).replace(/_/g, ' ')})`
            + (props.height_report ? ` · report ${String(props.height_report).replace(/_/g, ' ')}` : '')
        : '';
    return {
        name: props?.name || props?.['name:en'] || 'Building',
        height: props?.height_m != null ? `${Math.round(props.height_m * 10) / 10} m` : '',
        cls, label, prev, colour: HEIGHT_CLASS_COLOURS[cls],
    };
}

/** A server stat that is a number, or a {tier: count} / {reason: count} map, as one number. */
export function statTotal(v) {
    if (Number.isFinite(v)) return v;
    if (v && typeof v === 'object') {
        return Object.values(v).reduce((a, n) => a + (Number.isFinite(n) ? n : 0), 0);
    }
    return 0;
}

/** Buildings that got a Street View height: `buildings` (changed), else the applied tiers summed. */
export function panoAppliedCount(stats) {
    return Number.isFinite(stats?.buildings) ? stats.buildings : statTotal(stats?.applied);
}

/** Buildings that kept a tag / survey / lidar height: `skipped.kept_measured` (0 when absent). */
export function panoKeptCount(stats) {
    const k = stats?.skipped;
    return Number.isFinite(k) ? k : statTotal(k?.kept_measured);
}
