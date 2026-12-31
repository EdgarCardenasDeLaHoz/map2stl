/**
 * vue/lib/map/landmarks.ts — pure helpers for landmark search and the
 * POI-near-edge warning (F-UX batch 2).
 *
 * LandmarkSearch.vue calls GET /api/geocode and uses extendBboxToInclude() for
 * "extend the box to include it"; EdgeLandmarkWarnings.vue calls
 * GET /api/geocode/edge-landmarks and keys its memo with bboxKey().
 *
 * No window or DOM access here, so vitest imports it directly.
 */

import type { BBox } from '../../stores/types';

const M_PER_DEG_LAT = 110574;
const M_PER_DEG_LON_EQ = 111320;

/**
 * {north, south, east, west} from a region, a plain bbox or a Leaflet
 * LatLngBounds / rectangle. Returns null when the input has no usable extent.
 */
export function toBbox(src: any): BBox | null {
    if (!src) return null;
    const b = typeof src.getBounds === 'function' ? src.getBounds() : src;
    const box = typeof b.getNorth === 'function'
        ? { north: b.getNorth(), south: b.getSouth(), east: b.getEast(), west: b.getWest() }
        : { north: +b.north, south: +b.south, east: +b.east, west: +b.west };
    const ok = [box.north, box.south, box.east, box.west].every(Number.isFinite)
        && box.north > box.south && box.east > box.west;
    return ok ? box : null;
}

/**
 * Stable string for a bbox at *decimals* places (~11 m at 4), so an edit that
 * only nudges the box by float noise does not trigger another query.
 */
export function bboxKey(bbox: unknown, decimals = 4): string {
    const b = toBbox(bbox);
    if (!b) return '';
    return [b.north, b.south, b.east, b.west].map(v => v.toFixed(decimals)).join(',');
}

function _mPerDegLon(lat: number): number {
    return M_PER_DEG_LON_EQ * Math.cos((lat * Math.PI) / 180);
}

/**
 * The smallest box containing *bbox* and the search result *place*, plus a
 * margin of *marginM* metres around the place.
 *
 * The place's own extent is used when it is small (a building, a square: at most
 * *maxPlaceKm* across); a city or a country result contributes only its point,
 * or the region would jump to the size of Spain.
 *
 */
export function extendBboxToInclude(
    bbox: unknown, place: { lat: number; lon: number; bbox?: unknown } | null | undefined,
    { marginM = 100, maxPlaceKm = 3 }: { marginM?: number; maxPlaceKm?: number } = {},
): BBox | null {
    const b = toBbox(bbox);
    if (!b || !place || !Number.isFinite(+place.lat) || !Number.isFinite(+place.lon)) return null;
    let target: BBox = { north: +place.lat, south: +place.lat, east: +place.lon, west: +place.lon };
    const pb = place.bbox ? toBbox(place.bbox) : null;
    if (pb) {
        const midLat = (pb.north + pb.south) / 2;
        const wKm = ((pb.east - pb.west) * _mPerDegLon(midLat)) / 1000;
        const hKm = ((pb.north - pb.south) * M_PER_DEG_LAT) / 1000;
        if (Math.hypot(wKm, hKm) <= maxPlaceKm) target = pb;
    }
    const dLat = marginM / M_PER_DEG_LAT;
    const dLon = marginM / Math.max(_mPerDegLon((target.north + target.south) / 2), 1e-6);
    return {
        north: Math.min(90, Math.max(b.north, target.north + dLat)),
        south: Math.max(-90, Math.min(b.south, target.south - dLat)),
        east: Math.min(180, Math.max(b.east, target.east + dLon)),
        west: Math.max(-180, Math.min(b.west, target.west - dLon)),
    };
}

/** True when the point lies inside the bbox (edges included). */
export function bboxContains(bbox: unknown, lat: number, lon: number): boolean {
    const b = toBbox(bbox);
    return !!b && lat <= b.north && lat >= b.south && lon <= b.east && lon >= b.west;
}

/** "tourism · attraction" style caption for a search result. */
export function placeCaption(place: { class?: string; type?: string } | null | undefined): string {
    return [place?.class, place?.type].filter(v => v && v !== 'yes').join(' · ');
}

/** How long the place search waits before it reports a failure. */
export const SEARCH_TIMEOUT_MS = 15000;

/**
 * What the place search shows under its box, as {kind, text}: kind is 'busy' while a request runs,
 * 'error' (text says why, the panel offers Retry), 'empty' for a search with no matches, or ''
 * when there is nothing to say (idle, or the results list itself is showing).
 */
export function searchStatus(
    { loading = false, error = '', searched = false, count = 0, query = '' }:
        { loading?: boolean; error?: string; searched?: boolean; count?: number; query?: string } = {},
): { kind: string; text: string } {
    const q = String(query).trim();
    if (loading) return { kind: 'busy', text: q ? `Searching for \u201c${q}\u201d\u2026` : 'Searching\u2026' };
    if (error) return { kind: 'error', text: `Search failed: ${error}` };
    if (searched && !count) {
        return { kind: 'empty', text: `No places match \u201c${q}\u201d. Try a shorter name, or add the country.` };
    }
    return { kind: '', text: '' };
}

/** Reject after `ms` so a hung request ends as an error instead of waiting forever. */
export function withTimeout<T>(promise: Promise<T>, ms = SEARCH_TIMEOUT_MS): Promise<T> {
    let timer: ReturnType<typeof setTimeout>;
    const timeout = new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new Error('the search took too long')), ms);
    });
    return Promise.race([promise, timeout]).finally(() => clearTimeout(timer));
}
