/**
 * dem-source.js - the DEM source a request should name.
 *
 * The client never hard-codes a source. It reads the #paramDemSource select (filled from
 * GET /api/terrain/sources), then the server's box-aware default (`appState.defaults.dem.dem_source`,
 * from GET /api/settings/default, loaded at startup and per region). When it is not known yet it
 * returns undefined, so JSON bodies
 * and query strings omit `dem_source` and the server applies geo2stl.dem.default_dem_source.
 */

/**
 * @param {Document} [doc]
 * @param {{defaults?: {dem?: {dem_source?: string}}}} [appState]
 * @returns {string|undefined}
 */
export function selectedDemSource(doc = globalThis.document, appState = globalThis.window?.appState) {
    const fromForm = doc?.getElementById?.('paramDemSource')?.value;
    return fromForm || appState?.defaults?.dem?.dem_source || undefined;
}
