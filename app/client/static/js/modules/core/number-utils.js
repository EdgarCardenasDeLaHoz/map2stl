/**
 * modules/core/number-utils.js — tiny numeric helpers shared by the layer loaders.
 */

/** parseFloat(raw) when it is a finite number (0 included), else `fallback`: an empty field is not NaN. */
export function finiteOr(raw, fallback) {
    const n = parseFloat(raw);
    return Number.isFinite(n) ? n : fallback;
}

/** Diagonal of a lat/lon box in km (flat-earth approximation at the box's mid-latitude). */
export function haversineDiagKm(north, south, east, west) {
    const R    = 6371;
    const dLat = (north - south) * Math.PI / 180;
    const mid  = ((north + south) / 2) * Math.PI / 180;
    const dLon = (east - west) * Math.PI / 180;
    const dy   = R * dLat;
    const dx   = R * Math.cos(mid) * dLon;
    return Math.sqrt(dx * dx + dy * dy);
}
