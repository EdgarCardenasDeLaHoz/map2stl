/**
 * modules/dem/projection-switch.js — timing helpers for a projection switch on the Edit tab.
 *
 * events/event-listeners-map.js `_switchProjection` uses them to:
 *
 * - **Paint the preview first.** The in-browser warp (projection-preview.js) is drawn and painted
 *   before the other layers' loaders start, because some of them do their work synchronously
 *   (layers/water-mask.js `loadEsaLandCover` re-renders a cached grid for about 1 s on Europa,
 *   and that used to hold back the preview by the same second). See `afterPaint`.
 * - **Survive a newer DEM load.** A second `loadDEM` during the switch (a Detail change with
 *   auto-reload, the Load button, a layer autoload) aborts the switch's own request. The switch
 *   then waits for the load that replaced it, instead of ending the preview while that load is
 *   still running. See `awaitNewestDemLoad`.
 *
 * Pure: no DOM, no window state beyond what the caller passes in, so tests/js can drive it.
 */

/**
 * Resolve once the browser has painted the frame that is queued now: after the next
 * animation frame (which runs window.emitStackUpdate's redraw, queued earlier), then one task
 * later, when that frame is on screen. Falls back to `timeoutMs` where frames do not run (a
 * hidden tab).
 * @param {number} [timeoutMs=50]
 * @param {{raf?: Function, setTimer?: Function}} [clock] - for tests.
 * @returns {Promise<void>}
 */
export function afterPaint(timeoutMs = 50, clock = {}) {
    const raf = clock.raf || globalThis.requestAnimationFrame;
    const setTimer = clock.setTimer || globalThis.setTimeout;
    return new Promise((resolve) => {
        let done = false;
        const go = () => { if (!done) { done = true; resolve(); } };
        if (typeof raf === 'function') raf(() => setTimer(go, 0));
        setTimer(go, timeoutMs);
    });
}

/**
 * Wait for the DEM load a projection switch started, or for whichever `loadDEM` replaced it.
 *
 * `loader` is window.loadDEM: `loader._controller` is the AbortController of its newest call
 * and `loader._promise` that call's promise (both set synchronously by dem-main.js). A cancel
 * (the spinner's ✕) aborts the controller without replacing it; a newer call replaces it.
 *
 * @param {Promise} first - the promise of the switch's own loadDEM call.
 * @param {AbortController|undefined} controller - `loader._controller` read right after that call.
 * @param {{loader: object, hasDem: () => boolean, isCurrent: () => boolean}} opts
 *   hasDem: a DEM is loaded (appState.lastDemData); isCurrent: the switch is still the newest pick.
 * @returns {Promise<'landed'|'stale'|'failed'>} landed: a DEM in this pick's projection is loaded;
 *   stale: a newer pick owns the map (do nothing); failed: the load failed or was cancelled.
 */
export async function awaitNewestDemLoad(first, controller, { loader, hasDem, isCurrent }) {
    let run = first;
    let mine = controller;
    for (;;) {
        try { await run; } catch { /* loadDEM reports its own errors */ }
        if (!isCurrent()) return 'stale';
        if (hasDem()) return 'landed';
        const newest = loader?._controller;
        // Not replaced: our own load failed, or the user cancelled it.
        if (!newest || newest === mine || !loader._promise) return 'failed';
        // Replaced by a newer loadDEM, which reads the same (new) projection from the form.
        mine = newest;
        run = loader._promise;
    }
}

/**
 * Is a DEM response still for the box the map shows now?
 *
 * `loadDEM` captures its bbox when it starts. A region switch only aborts that request if
 * another `loadDEM` follows, so a slow load could land after the user picked another region
 * and be applied anyway: Mexico's DEM (158 s, 2026-12-23 perf audit) arrived after the switch
 * back to Colombia, and its composite carved Mexico's rivers with Colombia's river width and
 * projection from the form. That wasted carve sat in the cache under a key nobody asks for
 * again, so Mexico's real carve was built from scratch on the next visit.
 *
 * @param {{north:number, south:number, east:number, west:number}} requested - the load's bbox.
 * @param {{north:number, south:number, east:number, west:number}|null} current - the bbox now
 *   (window.getBboxCoords of the drawn box or the selected region).
 * @returns {boolean} true when both boxes agree to ~1e-6 deg.
 */
export function isDemResponseCurrent(requested, current) {
    if (!requested || !current) return false;
    return ['north', 'south', 'east', 'west'].every(
        (k) => Math.abs(Number(requested[k]) - Number(current[k])) < 1e-6);
}
