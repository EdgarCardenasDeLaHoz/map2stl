/**
 * tool-region.js — which item a Tools page opens on (UI audit 2026-12-24, issue 9). Photo solve,
 * Plate align and Benchmark each list their own sites; they should open on the region selected in
 * the header, and say so when that region has nothing for the tool instead of showing another
 * city under the header's name.
 */

/** Lowercase, accents and punctuation removed, single spaces: "Cartagena, Spain" -> "cartagena spain". */
export function normalizeName(s) {
    return String(s ?? '')
        .normalize('NFD').replace(/[\u0300-\u036f]/g, '')
        .toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
}

/** True when `needle` appears in `hay` as whole words. */
function hasWords(hay, needle) {
    return !!needle && (` ${hay} `).includes(` ${needle} `);
}

/**
 * The site for the selected region: an exact name match first, else the longest site name that the
 * region name contains (or that contains the region name) as whole words. Null when none fits.
 * @param {string} regionName  header region name, '' when none is selected
 * @param {object[]} items     the tool's sites
 * @param {{label: (x: object) => string, hasData?: (x: object) => boolean}} opts
 */
export function matchSite(regionName, items, { label, hasData = () => true }) {
    const want = normalizeName(regionName);
    if (!want) return null;
    let best = null;
    let bestScore = 0;
    for (const it of items || []) {
        if (!hasData(it)) continue;
        const have = normalizeName(label(it));
        if (!have) continue;
        let score = 0;
        if (have === want) score = 1e6;
        else if (hasWords(want, have) || hasWords(have, want)) score = Math.min(have.length, want.length);
        if (score > bestScore) { best = it; bestScore = score; }
    }
    return best;
}

/**
 * What a tool page should do for the current region: {item, note}. `item` is the site to open on
 * (null: leave the picker as it is); `note` is the line to show above the picker ('' when the
 * region matched, or when no region is selected).
 */
export function pickForRegion(regionName, items, { label, hasData, noun }) {
    const name = String(regionName ?? '').trim();
    const item = matchSite(name, items, { label, hasData });
    if (item || !name) return { item, note: '' };
    return { item: null, note: `No ${noun} for ${name} \u2014 pick a site.` };
}
