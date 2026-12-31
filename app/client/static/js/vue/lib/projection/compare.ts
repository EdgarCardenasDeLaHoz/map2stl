/**
 * Projection compare (F-PROJCOMPARE): the pure parts of the full-screen view.
 *
 * Contract: GET /api/terrain/projection-preview?region=&projection=&width= answers a PNG with
 * X-Scale-Error-Max, X-Area-Error-Max, X-Print-Width-Mm, X-Print-Height-Mm and X-Aspect headers.
 * 404 unknown region, 409 no DEM cached for it yet, 422 unknown projection.
 */
import { api } from '../../../modules/core/api.js';

export interface ProjectionInfo { id: string; name?: string; description?: string }

/** What a panel shows once its preview arrived. */
export interface PreviewStats {
    scaleErrorMax: number;   // fraction, 0.206 = 20.6 %
    areaErrorMax: number;
    widthMm: number;
    heightMm: number;
    aspect: number;          // projected width / height
}

export type PanelState =
    | { status: 'loading' }
    | { status: 'ready'; url: string; stats: PreviewStats }
    | { status: 'error'; message: string; noDem: boolean };

export interface Panel {
    id: string;
    name: string;
    description: string;
    current: boolean;
    state: PanelState;
}

/** Errors above this fraction are drawn red, the rest green (the mockup's split). */
export const ERROR_RED_ABOVE = 0.05;

export function previewUrl(region: string, projection: string, width = 400): string {
    const q = new URLSearchParams({ region, projection, width: String(width) });
    return `/api/terrain/projection-preview?${q}`;
}

/** Read the stats headers of a preview response; null when one is missing or not a number. */
export function parsePreviewHeaders(h: { get(name: string): string | null }): PreviewStats | null {
    const num = (k: string) => {
        const raw = h.get(k);
        const v = raw == null || raw === '' ? NaN : Number(raw);
        return Number.isFinite(v) ? v : null;
    };
    const scaleErrorMax = num('X-Scale-Error-Max');
    const areaErrorMax = num('X-Area-Error-Max');
    const widthMm = num('X-Print-Width-Mm');
    const heightMm = num('X-Print-Height-Mm');
    const aspect = num('X-Aspect');
    if (scaleErrorMax == null || areaErrorMax == null || widthMm == null || heightMm == null || aspect == null) {
        return null;
    }
    return { scaleErrorMax, areaErrorMax, widthMm, heightMm, aspect };
}

export const fmtPct = (f: number) => `${(f * 100).toFixed(1)}%`;
export const fmtSize = (w: number, h: number) => `${Math.round(w)} × ${Math.round(h)} mm`;
export const errorTone = (f: number): 'bad' | 'good' => (f > ERROR_RED_ABOVE ? 'bad' : 'good');

/**
 * Panel order: the current projection first, then the rest by ascending max scale error.
 * Panels still loading (or failed) keep the server's order after the ones that have a number.
 */
export function orderPanels(panels: Panel[]): Panel[] {
    const rank = (p: Panel) => (p.state.status === 'ready' ? p.state.stats.scaleErrorMax : Infinity);
    const index = new Map(panels.map((p, i) => [p.id, i]));
    return [...panels].sort((a, b) => {
        if (a.current !== b.current) return a.current ? -1 : 1;
        const d = rank(a) - rank(b);
        if (d !== 0 && !Number.isNaN(d)) return d;
        return (index.get(a.id) ?? 0) - (index.get(b.id) ?? 0);
    });
}

/**
 * "same as X here": a panel whose numbers equal an earlier panel's (equal_area and lambert are
 * one map in a region where the formulas coincide). Maps panel id to the earlier panel's name.
 */
export function sameAs(ordered: Panel[]): Record<string, string> {
    const out: Record<string, string> = {};
    const seen = new Map<string, string>();
    for (const p of ordered) {
        if (p.state.status !== 'ready') continue;
        const s = p.state.stats;
        const key = [s.scaleErrorMax, s.areaErrorMax, s.widthMm, s.heightMm].map((v) => v.toFixed(4)).join('|');
        const first = seen.get(key);
        if (first) out[p.id] = first; else seen.set(key, p.name);
    }
    return out;
}

/** The server's one-line reason for a failed preview, or a plain fallback. */
export async function failureText(resp: Response): Promise<{ message: string; noDem: boolean }> {
    if (resp.status === 409) return { message: 'Load the DEM in Edit first.', noDem: true };
    let detail = '';
    try {
        const body = await resp.json();
        detail = body?.error || body?.detail || '';
    } catch { /* not JSON */ }
    return { message: detail || `The server could not render this one (${resp.status}).`, noDem: false };
}

/** Set `projection.projection` in a saved settings blob without touching anything else. */
export function mergeProjection(saved: Record<string, any> | null | undefined, id: string): Record<string, any> {
    const base = saved && typeof saved === 'object' ? { ...saved } : {};
    const proj = base.projection && typeof base.projection === 'object' ? base.projection : {};
    base.projection = { ...proj, projection: id };
    return base;
}

/**
 * Save `id` as the region's projection through the normal settings route: GET what is stored,
 * merge, PUT it back. Resolves to an error text, or null when saved.
 */
export async function applyProjection(region: string, id: string): Promise<string | null> {
    const got = await api.regions.getSettings(region);
    if (got.error && !/\b404\b|not found/i.test(String(got.error))) return String(got.error);
    const merged = mergeProjection(got.data?.settings, id);
    const put = await api.regions.saveSettings(region, merged);
    return put.error ? String(put.error) : null;
}

/**
 * One print scale for every panel: pixels per printed millimetre such that the LARGEST printed
 * width and the LARGEST printed height among the loaded panels both fit the panel box.
 * Null until a panel has loaded (or when the box or the sizes are unusable).
 */
export function pxPerMm(panels: Panel[], boxW: number, boxH: number): number | null {
    let maxW = 0;
    let maxH = 0;
    for (const p of panels) {
        if (p.state.status !== 'ready') continue;
        maxW = Math.max(maxW, p.state.stats.widthMm);
        maxH = Math.max(maxH, p.state.stats.heightMm);
    }
    if (!(maxW > 0) || !(maxH > 0) || !(boxW > 0) || !(boxH > 0)) return null;
    return Math.min(boxW / maxW, boxH / maxH);
}

/** A panel's picture size in px at the common scale; null when there is no scale yet. */
export function frameSize(stats: PreviewStats, scale: number | null): { width: number; height: number } | null {
    if (scale == null) return null;
    return { width: stats.widthMm * scale, height: stats.heightMm * scale };
}
