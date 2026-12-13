/**
 * modules/core/number-utils.js — tiny numeric helpers shared by the layer loaders.
 */

/** parseFloat(raw) when it is a finite number (0 included), else `fallback`: an empty field is not NaN. */
export function finiteOr(raw, fallback) {
    const n = parseFloat(raw);
    return Number.isFinite(n) ? n : fallback;
}
