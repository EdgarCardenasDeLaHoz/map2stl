/**
 * colormaps.js — pure colour math (HSL, named colormaps), shared by the DEM views and the
 * layer helpers. No DOM, so importing it is free.
 */

/**
 * Convert HSL colour values to an RGB triple.
 * All parameters and return values are normalised to [0, 1].
 * @param {number} h - Hue in [0, 1]
 * @param {number} s - Saturation in [0, 1]
 * @param {number} l - Lightness in [0, 1]
 * @returns {[number, number, number]} RGB values each in [0, 1]
 */
function hslToRgb(h, s, l) {
    let r, g, b;
    if (s === 0) {
        r = g = b = l; // achromatic
    } else {
        const hue2rgb = (p, q, t) => {
            if (t < 0) t += 1;
            if (t > 1) t -= 1;
            if (t < 1 / 6) return p + (q - p) * 6 * t;
            if (t < 1 / 2) return q;
            if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6;
            return p;
        };
        const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
        const p = 2 * l - q;
        r = hue2rgb(p, q, h + 1 / 3);
        g = hue2rgb(p, q, h);
        b = hue2rgb(p, q, h - 1 / 3);
    }
    return [r, g, b];
}

/**
 * Map a normalised elevation value (0–1) to an RGB triple using a named colormap.
 * Supports: 'jet', 'rainbow', 'viridis', 'hot', 'gray', and the default terrain scheme.
 * @param {number} t - Normalised elevation in [0, 1]
 * @param {string} cmap - Colormap name
 * @returns {[number, number, number]} RGB values each in [0, 1]
 */
const VIRIDIS = [
    [0.267, 0.005, 0.329], [0.283, 0.141, 0.458], [0.254, 0.265, 0.530],
    [0.207, 0.372, 0.553], [0.164, 0.471, 0.558], [0.128, 0.567, 0.551],
    [0.135, 0.659, 0.518], [0.478, 0.821, 0.318], [0.993, 0.906, 0.144],
];

export function mapElevationToColor(t, cmap) {
    t = Math.max(0, Math.min(1, t));
    // alias common misspelling
    if (cmap === 'raindow') cmap = 'rainbow';
    if (cmap === 'jet') {
        const clip = x => Math.max(0, Math.min(1, x));
        const r = clip(1.5 - Math.abs(4 * t - 3));
        const g = clip(1.5 - Math.abs(4 * t - 2));
        const b = clip(1.5 - Math.abs(4 * t - 1));
        return [r, g, b];
    }
    if (cmap === 'rainbow') {
        const h = 0.66 * (1 - t);
        return hslToRgb(h, 1, 0.5);
    }
    if (cmap === 'viridis') {
        // matplotlib viridis, 9 stops (was an HSL rainbow that only shared the name)
        const f = t * (VIRIDIS.length - 1);
        const i = Math.min(VIRIDIS.length - 2, Math.floor(f));
        const u = f - i, a = VIRIDIS[i], c = VIRIDIS[i + 1];
        return [a[0] + (c[0] - a[0]) * u, a[1] + (c[1] - a[1]) * u, a[2] + (c[2] - a[2]) * u];
    } else if (cmap === 'hot') {
        const r = Math.min(1, 3 * t);
        const g = Math.min(1, Math.max(0, 3 * t - 1));
        const b = Math.min(1, Math.max(0, 3 * t - 2));
        return [r, g, b];
    } else if (cmap === 'gray') {
        return [t, t, t];
    }
    // default: terrain-like (green → brown → white)
    if (t < 0.4) {
        const tt = t / 0.4;
        return [0.0 * (1 - tt) + 0.4 * tt, 0.3 * (1 - tt) + 0.25 * tt + 0.45 * tt, 0.0 + 0.0 * tt];
    } else if (t < 0.8) {
        const tt = (t - 0.4) / 0.4;
        return [0.4 * (1 - tt) + 0.55 * tt, 0.6 * (1 - tt) + 0.45 * tt, 0.2 * (1 - tt) + 0.15 * tt];
    } else {
        const tt = (t - 0.8) / 0.2;
        return [0.55 * (1 - tt) + 0.9 * tt, 0.45 * (1 - tt) + 0.9 * tt, 0.15 * (1 - tt) + 0.9 * tt];
    }
}
