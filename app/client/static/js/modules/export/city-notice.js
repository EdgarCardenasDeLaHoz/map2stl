/**
 * city-notice.js: why the Extrude preview shows no buildings, as one short line for the
 * status line under the viewer (viewer/city.js, the preview's statusFor). Pure: vitest imports it.
 *
 * Only asked when the quick view drew nothing. Empty text means "nothing to say" (the
 * Buildings layer is off, or buildings are on screen).
 */

/**
 * @param {object} s
 * @param {boolean} s.layerOn      the Buildings layer is in the model
 * @param {number|null} s.diagKm   box diagonal in km, or null when unknown
 * @param {number} s.maxKm         the city-data cap (CITY_COARSE_MAX_DIAG_KM)
 * @param {object|null} s.cityData appState.osmCityData
 * @param {object|null} s.fetch    appState.cityFetch (status: running | done | error | cancelled)
 * @returns {string}
 */
export function noBuildingsNotice({ layerOn, diagKm, maxKm, cityData, fetch }) {
    if (!layerOn) return '';
    if (Number.isFinite(diagKm) && Number.isFinite(maxKm) && diagKm > maxKm) {
        return `No buildings: area too large for city detail (${diagKm.toFixed(1)} km across, limit ${maxKm} km)`;
    }
    const feats = cityData?.buildings?.features;
    if (cityData) {
        return feats?.length ? '' : 'No building data for this area';
    }
    if (fetch?.status === 'running') return 'Loading buildings from OpenStreetMap…';
    if (fetch?.status === 'error') {
        return `No buildings: the OpenStreetMap fetch failed${fetch.error ? ` (${String(fetch.error).slice(0, 80)})` : ''}`;
    }
    if (fetch?.status === 'cancelled') return 'No buildings: the OpenStreetMap fetch was cancelled';
    return '';   // never asked for (a terrain region): nothing to say
}
