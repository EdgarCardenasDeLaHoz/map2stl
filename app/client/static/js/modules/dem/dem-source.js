/**
 * dem-source.js - the DEM source a request should name.
 *
 * The client never hard-codes a source. It reads the #paramDemSource select (filled from
 * GET /api/terrain/sources), then the server's own default (`appState.defaultDemSource`,
 * set from that same response). When neither is known it returns undefined, so JSON bodies
 * and query strings omit `dem_source` and the server applies geo2stl.dem.default_dem_source.
 */

/**
 * @param {Document} [doc]
 * @param {{defaultDemSource?: string}} [appState]
 * @returns {string|undefined}
 */
export function selectedDemSource(doc = globalThis.document, appState = globalThis.window?.appState) {
    const fromForm = doc?.getElementById?.('paramDemSource')?.value;
    return fromForm || appState?.defaultDemSource || undefined;
}
