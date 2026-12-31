/**
 * vue/lib/regions/printed-models.ts — the "Printed" flag for saved regions: pure helpers the
 * Explore list (vue/explore/RegionList.vue) and the header chip (MainHeader.vue) share: the
 * lookup, the tooltip text and the "differs from the printed file" comparison.
 *
 * The report itself (GET /api/regions/printed, polled every 3 s while the server is still
 * scanning the Final3mf folder) is loaded by stores/regions.ts::loadPrinted into
 * `useAppStore().printedModels`.
 */
import type { BBox, PrintedFile, PrintedModels } from '../../stores/types';

type PrintedEntry = PrintedModels['regions'][string];
export interface PrintedDiff {
    size: null | { now: number; printed: number };
    aspect: null | { now: number; printed: number };
}

/** Longest-side change that counts as "differs" (2 %). */
export const SIZE_TOLERANCE = 0.02;
/** Footprint aspect change that counts as "differs" (3 %). */
export const ASPECT_TOLERANCE = 0.03;

/** The printed entry ({files, primary}) for a region name, or null. */
export function printedEntry(name: string | null | undefined, data: PrintedModels | null | undefined): PrintedEntry | null {
    return (name && data?.regions?.[name]) || null;
}

/** The primary file record of an entry ({name, kind, mtime, size_mm}), or null. */
export function printedPrimary(entry: PrintedEntry | null | undefined): PrintedFile | null {
    return entry?.files?.find((f) => f.name === entry.primary) || entry?.files?.[0] || null;
}

/** "600 × 455 × 79 mm" for a [w, d, h] triple, '' when unknown. */
export function formatSizeMm(size: number[] | null | undefined): string {
    if (!Array.isArray(size) || size.length < 3) return '';
    return `${size.map((v) => Math.round(v)).join(' × ')} mm`;
}

function _date(mtime: number): string {
    return new Date(mtime * 1000).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

/** Plain tooltip: file name, date, size. */
export function printedTitle(entry: PrintedEntry | null | undefined): string {
    const f = printedPrimary(entry);
    if (!f) return 'Printed';
    return [`${f.name} · ${_date(f.mtime)}`, formatSizeMm(f.size_mm)].filter(Boolean).join('\n');
}

/** Short side over long side of the ground footprint (width scaled by cos of mid-latitude). */
export function regionAspect(b: BBox | null | undefined): number | null {
    if (!b || ![b.north, b.south, b.east, b.west].every(Number.isFinite)) return null;
    const midLat = ((b.north + b.south) / 2) * Math.PI / 180;
    const w = Math.abs(b.east - b.west) * Math.cos(midLat);
    const h = Math.abs(b.north - b.south);
    return Math.max(w, h) > 0 ? Math.min(w, h) / Math.max(w, h) : null;
}

/**
 * Compare the region as it would build now with its printed file.
 * @param entry     printedEntry(name)
 * @param region    {north, south, east, west}
 * @param longestMm current longest model side in mm (null: settings not loaded)
 * @returns null when the printed file has no dimensions; size/aspect are set only for what differs.
 */
export function printedDiff(
    entry: PrintedEntry | null | undefined, region: BBox | null | undefined, longestMm: number | null,
): PrintedDiff | null {
    const dims = printedPrimary(entry)?.size_mm;
    if (!dims) return null;
    const printedLongest = Math.max(dims[0], dims[1]);
    const printedAspect = Math.min(dims[0], dims[1]) / printedLongest;
    const out: PrintedDiff = { size: null, aspect: null };
    if (longestMm != null && longestMm > 0 && Math.abs(longestMm - printedLongest) / printedLongest > SIZE_TOLERANCE) {
        out.size = { now: longestMm, printed: printedLongest };
    }
    const aspect = regionAspect(region);
    if (aspect != null && Math.abs(aspect - printedAspect) / printedAspect > ASPECT_TOLERANCE) {
        out.aspect = { now: aspect, printed: printedAspect };
    }
    return out;
}

/** True when printedDiff found a size or aspect difference. */
export function hasDiff(diff: PrintedDiff | null | undefined): boolean {
    return !!(diff && (diff.size || diff.aspect));
}

/** Tooltip for the "Printed · differs" chip. */
export function printedDiffTitle(entry: PrintedEntry | null | undefined, diff: PrintedDiff | null | undefined): string {
    const lines = [printedTitle(entry)];
    if (diff?.size) {
        lines.push(`Size differs: now ${Math.round(diff.size.now)} mm longest side, printed ${Math.round(diff.size.printed)} mm`);
    }
    if (diff?.aspect) {
        lines.push(`Aspect differs: now ${diff.aspect.now.toFixed(2)}, printed ${diff.aspect.printed.toFixed(2)}`);
    }
    return lines.join('\n');
}
