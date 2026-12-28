/**
 * modules/regions/printed-models.js — the "Printed" flag for saved regions.
 *
 * Loads GET /api/regions/printed once (polled every 3 s while the server is still scanning
 * the Final3mf folder) into window.appState.printedModels (the Pinia app store, so the Vue
 * views update on their own), and holds the pure helpers the Explore list
 * (vue/explore/RegionList.vue) and the header chip (vue MainHeader.vue) share: the lookup,
 * the tooltip text and the "differs from the printed file" comparison.
 */

/** Longest-side change that counts as "differs" (2 %). */
export const SIZE_TOLERANCE = 0.02;
/** Footprint aspect change that counts as "differs" (3 %). */
export const ASPECT_TOLERANCE = 0.03;
const POLL_MS = 3000;

/** The printed entry ({files, primary}) for a region name, or null. */
export function printedEntry(name, data = window.appState?.printedModels) {
    return (name && data?.regions?.[name]) || null;
}

/** The primary file record of an entry ({name, kind, mtime, size_mm}), or null. */
export function printedPrimary(entry) {
    return entry?.files?.find((f) => f.name === entry.primary) || entry?.files?.[0] || null;
}

/** "600 × 455 × 79 mm" for a [w, d, h] triple, '' when unknown. */
export function formatSizeMm(size) {
    if (!Array.isArray(size) || size.length < 3) return '';
    return `${size.map((v) => Math.round(v)).join(' × ')} mm`;
}

function _date(mtime) {
    return new Date(mtime * 1000).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

/** Plain tooltip: file name, date, size. */
export function printedTitle(entry) {
    const f = printedPrimary(entry);
    if (!f) return 'Printed';
    return [`${f.name} · ${_date(f.mtime)}`, formatSizeMm(f.size_mm)].filter(Boolean).join('\n');
}

/** Short side over long side of the ground footprint (width scaled by cos of mid-latitude). */
export function regionAspect(b) {
    if (!b || ![b.north, b.south, b.east, b.west].every(Number.isFinite)) return null;
    const midLat = ((b.north + b.south) / 2) * Math.PI / 180;
    const w = Math.abs(b.east - b.west) * Math.cos(midLat);
    const h = Math.abs(b.north - b.south);
    return Math.max(w, h) > 0 ? Math.min(w, h) / Math.max(w, h) : null;
}

/**
 * Compare the region as it would build now with its printed file.
 * @param {object} entry     printedEntry(name)
 * @param {object} region    {north, south, east, west}
 * @param {number|null} longestMm  current longest model side in mm (null: settings not loaded)
 * @returns {null | {size: null|{now:number, printed:number}, aspect: null|{now:number, printed:number}}}
 *   null when the printed file has no dimensions; size/aspect are set only for what differs.
 */
export function printedDiff(entry, region, longestMm) {
    const dims = printedPrimary(entry)?.size_mm;
    if (!dims) return null;
    const printedLongest = Math.max(dims[0], dims[1]);
    const printedAspect = Math.min(dims[0], dims[1]) / printedLongest;
    const out = { size: null, aspect: null };
    if (longestMm > 0 && Math.abs(longestMm - printedLongest) / printedLongest > SIZE_TOLERANCE) {
        out.size = { now: longestMm, printed: printedLongest };
    }
    const aspect = regionAspect(region);
    if (aspect != null && Math.abs(aspect - printedAspect) / printedAspect > ASPECT_TOLERANCE) {
        out.aspect = { now: aspect, printed: printedAspect };
    }
    return out;
}

/** True when printedDiff found a size or aspect difference. */
export function hasDiff(diff) {
    return !!(diff && (diff.size || diff.aspect));
}

/** Tooltip for the "Printed · differs" chip. */
export function printedDiffTitle(entry, diff) {
    const lines = [printedTitle(entry)];
    if (diff?.size) {
        lines.push(`Size differs: now ${Math.round(diff.size.now)} mm longest side, printed ${Math.round(diff.size.printed)} mm`);
    }
    if (diff?.aspect) {
        lines.push(`Aspect differs: now ${diff.aspect.now.toFixed(2)}, printed ${diff.aspect.printed.toFixed(2)}`);
    }
    return lines.join('\n');
}

// The request state lives on window, not in this module: the bundler can emit this module
// into more than one entry (main.js and vue-main.js), and each copy would otherwise fetch.
const _shared = (window.__printedModelsShared ||= { timer: null, promise: null });

/** Forget the loaded report so the next loadPrintedModels() asks the server again. */
export function invalidatePrintedModels() {
    clearTimeout(_shared.timer);
    _shared.promise = null;
}

async function _fetchOnce() {
    try {
        const res = await fetch('/api/regions/printed');
        if (res.ok) {
            const data = await res.json();
            (window.appState ||= {}).printedModels = data;
            // Still scanning: ask again every 3 s (the next call is a forced refetch).
            if (data.status === 'scanning') {
                _shared.timer = setTimeout(() => loadPrintedModels({ force: true }), POLL_MS);
            }
        } else {
            _shared.promise = null;
        }
    } catch {
        // Offline or server restarting: the flag is optional, leave it off.
        _shared.promise = null;
    }
}

/**
 * Fetch the printed-model report. Concurrent and later callers share one request (the
 * promise is memoised); pass {force: true}, or call invalidatePrintedModels(), when the
 * printed state may have changed.
 */
export function loadPrintedModels({ force = false } = {}) {
    if (force) invalidatePrintedModels();
    if (!_shared.promise) _shared.promise = _fetchOnce();
    return _shared.promise;
}

window.loadPrintedModels = loadPrintedModels;
loadPrintedModels();
