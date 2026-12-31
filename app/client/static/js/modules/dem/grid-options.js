/**
 * modules/dem/grid-options.js: the Canvas grid controls read as plain values, plus the
 * spacing arithmetic the Edit map (stacked-layers.js drawLayerGrid) and the height-map
 * overlay (dem-gridlines.js) share. Pure: every function takes its inputs, and
 * readGridSettings takes the document, so tests pass a stub.
 *
 * Spacing modes (straight and true grid): 'auto' (a line count, or about eight lines for the
 * true grid), 'km' (real distance), 'degrees'. The pixel grid is always DEM pixels.
 */

export const KM_PER_DEG = 111.32;

/** One place for every default, so the HTML, the Edit map, the overlay and presets agree. */
export const GRID_DEFAULTS = Object.freeze({
    count: 10,            // straight grid, "Dense": the select's default
    pixelSpacing: 100,    // DEM pixels; the HTML default (the old JS fallbacks said 1000)
    straightColor: '#ffffff',
    straightOpacity: 20,  // percent: the Edit map's old hard-coded rgba(255,255,255,0.2)
    realColor: '#ffd60a',
    realOpacity: 100,
    pixelColor: '#ff0000',
    pixelOpacity: 100,
    kmPreset: 5,
    customSpacing: 1,
});

const MODES = ['auto', 'km', 'degrees'];

/** @param {unknown} v @returns {'auto'|'km'|'degrees'} ('meters' is the old name of 'km') */
export function normalizeSpacingMode(v) {
    if (v === 'meters') return 'km';
    return MODES.includes(v) ? v : 'auto';
}

/** @param {unknown} v @param {number} fallback @returns {number} a positive finite number */
export function positiveNumber(v, fallback) {
    const n = parseFloat(v);
    return Number.isFinite(n) && n > 0 ? n : fallback;
}

/** @param {unknown} v @returns {number} DEM pixels between pixel-grid lines (>= 1) */
export function parsePixelSpacing(v) {
    const n = parseInt(v, 10);
    return Number.isFinite(n) && n >= 1 ? n : GRID_DEFAULTS.pixelSpacing;
}

/** @param {unknown} v @returns {number} target line count (>= 2) */
export function parseCount(v) {
    const n = parseInt(v, 10);
    return Number.isFinite(n) ? Math.max(2, n) : GRID_DEFAULTS.count;
}

/** @param {unknown} percent 0-100 @param {number} fallbackPercent @returns {number} 0-1 */
export function opacityFraction(percent, fallbackPercent) {
    const n = parseFloat(percent);
    const p = Number.isFinite(n) ? n : fallbackPercent;
    return Math.min(100, Math.max(0, p)) / 100;
}

/** @param {string} hex '#rrggbb' @param {number} alpha 0-1 @returns {string} rgba() */
export function withAlpha(hex, alpha) {
    const m = /^#?([0-9a-f]{6})$/i.exec(String(hex || ''));
    if (!m) return `rgba(255,255,255,${alpha})`;
    const n = parseInt(m[1], 16);
    return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${alpha})`;
}

/** Degrees of latitude in `km`. @param {number} km */
export function kmToDegLat(km) { return km / KM_PER_DEG; }

/** Degrees of longitude in `km` at latitude `lat` (clamped near the poles). */
export function kmToDegLon(km, lat) {
    const c = Math.max(0.01, Math.cos(lat * Math.PI / 180));
    return km / (KM_PER_DEG * c);
}

/**
 * Explicit spacing as degrees per line, or null for 'auto'.
 * @param {'auto'|'km'|'degrees'} mode
 * @param {number} value km or degrees, by mode
 * @param {number} midLat latitude used to turn km into degrees of longitude
 * @returns {{lon:number, lat:number}|null}
 */
export function explicitStepDeg(mode, value, midLat) {
    if (mode === 'km') return { lon: kmToDegLon(value, midLat), lat: kmToDegLat(value) };
    if (mode === 'degrees') return { lon: value, lat: value };
    return null;
}

/** Widen `step` by whole multiples until `span` holds at most `maxLines` lines. */
export function capStep(step, span, maxLines = 250) {
    if (!(step > 0) || !(span > 0)) return step;
    return span / step > maxLines ? step * Math.ceil(span / step / maxLines) : step;
}

/** Auto degree step: the first nice value giving at most `count` lines over `spanDeg`. */
export function autoDegreeStep(spanDeg, count) {
    const candidates = [0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 45, 90];
    for (const c of candidates) if (spanDeg / c <= count) return c;
    return candidates[candidates.length - 1];
}

/**
 * Read every grid control. `doc` is the document (or a stub with getElementById).
 * @returns {{straight:object, real:object, pixel:object}}
 */
export function readGridSettings(doc = document) {
    const el = (id) => doc.getElementById(id);
    const val = (id) => el(id)?.value;
    const on = (id) => el(id)?.checked ?? true;
    const D = GRID_DEFAULTS;

    const sMode = normalizeSpacingMode(val('gridUnitMode'));
    let sValue = null;
    if (sMode === 'km') {
        const preset = val('gridMetersSpacing');
        sValue = preset === 'custom'
            ? positiveNumber(val('gridSpacingValue'), D.customSpacing)
            : positiveNumber(preset, D.kmPreset);
    } else if (sMode === 'degrees') {
        sValue = positiveNumber(val('gridSpacingValue'), D.customSpacing);
    }
    const rMode = normalizeSpacingMode(val('realGridMode'));
    return {
        straight: {
            on: on('showGridlines'),
            count: parseCount(val('gridlineCount')),
            mode: sMode,
            value: sValue,
            color: val('gridLineColor') || D.straightColor,
            alpha: opacityFraction(val('gridLineOpacity'), D.straightOpacity),
        },
        real: {
            on: on('showRealGrid'),
            mode: rMode,
            value: rMode === 'auto' ? null : positiveNumber(val('realGridSpacing'), D.customSpacing),
            color: val('realGridColor') || D.realColor,
            alpha: opacityFraction(val('realGridOpacity'), D.realOpacity),
        },
        pixel: {
            on: on('showPixelGrid'),
            spacing: parsePixelSpacing(val('pixelGridSpacing')),
            color: val('pixelGridColor') || D.pixelColor,
            alpha: opacityFraction(val('pixelGridOpacity'), D.pixelOpacity),
        },
    };
}

/** Control id -> preset key, shared by presets.js save and restore. */
export const GRID_PRESET_FIELDS = Object.freeze({
    gridUnitMode: 'gridlines_spacing_mode',
    gridMetersSpacing: 'gridlines_km',
    gridSpacingValue: 'gridlines_custom',
    gridLineColor: 'gridlines_color',
    gridLineOpacity: 'gridlines_opacity',
    realGridMode: 'real_grid_mode',
    realGridSpacing: 'real_grid_spacing',
    realGridColor: 'real_grid_color',
    realGridOpacity: 'real_grid_opacity',
    pixelGridSpacing: 'pixel_grid_spacing',
    pixelGridColor: 'pixel_grid_color',
    pixelGridOpacity: 'pixel_grid_opacity',
});

// Show which spacing inputs apply: Auto -> line count; Kilometres -> preset (+ custom);
// Degrees -> custom number. Same for the true grid's mode.
export function syncGridSpacingRows() {
    const mode = document.getElementById('gridUnitMode')?.value;
    const km = mode === 'km' || mode === 'meters';
    const preset = document.getElementById('gridMetersSpacing')?.value;
    document.getElementById('gridCountRow')?.classList.toggle('hidden', mode !== 'auto');
    document.getElementById('gridMetersSpacingRow')?.classList.toggle('hidden', !km);
    document.getElementById('gridCustomRow')?.classList.toggle('hidden', !(mode === 'degrees' || (km && preset === 'custom')));
    const unit = document.getElementById('gridSpacingUnit');
    if (unit) unit.textContent = km ? 'km' : '°';
    const rMode = document.getElementById('realGridMode')?.value;
    const rFixed = rMode === 'km' || rMode === 'degrees';
    document.getElementById('realGridSpacing')?.classList.toggle('hidden', !rFixed);
    const rUnit = document.getElementById('realGridUnit');
    if (rUnit) { rUnit.classList.toggle('hidden', !rFixed); rUnit.textContent = rMode === 'km' ? 'km' : '°'; }
}
