/**
 * modules/export/colorbar-utils.js — pure helpers for the Model view's colour bar
 * (ModelContainer.vue). Takes the data of window.viewerColorbar() (model-viewer.js).
 */

/** CSS gradient for a ramp [[t, r, g, b], ...] (t 0..1, rgb 0..255), lowest at the bottom. */
export function rampToCss(ramp) {
    const stops = (ramp || []).map(([t, r, g, b]) =>
        `rgb(${r}, ${g}, ${b}) ${(t * 100).toFixed(1)}%`);
    return `linear-gradient(to top, ${stops.join(', ')})`;
}

/** `n` labels from max (first, top) to min (last, bottom), in mm. */
export function colorbarTicks(minMm, maxMm, n = 5) {
    const out = [];
    for (let i = 0; i < n; i++) {
        const v = maxMm - ((maxMm - minMm) * i) / Math.max(n - 1, 1);
        out.push(`${v.toFixed(Math.abs(maxMm - minMm) < 10 ? 1 : 0)} mm`);
    }
    return out;
}
