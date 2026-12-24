/**
 * keys-banner.js — logic for the slim "source not set up" banner under the header (MainHeader.vue).
 * It replaced the modal that opened ~5 s after load (UI audit 2026-12-24, option A): it names only
 * the sources /api/auth/status reports as not working, never blocks, and an x hides it for the session.
 */

export const KEYS_BANNER_DISMISSED = 'map2stl_keysBannerDismissed';

/** Names of the sources /api/auth/status says are not working (empty when all are set up). */
export function missingSources(status) {
    const out = [];
    if (!status?.earth_engine?.authenticated) out.push('Earth Engine');
    if (!status?.opentopo?.authenticated) out.push('OpenTopography');
    return out;
}

/** "Earth Engine not set up" / "Earth Engine and OpenTopography not set up". */
export function bannerText(names) {
    return `${names.join(' and ')} not set up \u2014 some layers unavailable`;
}

export function isDismissed(storage = globalThis.sessionStorage) {
    try { return !!storage.getItem(KEYS_BANNER_DISMISSED); } catch { return false; }
}

export function dismiss(storage = globalThis.sessionStorage) {
    try { storage.setItem(KEYS_BANNER_DISMISSED, '1'); } catch { /* storage blocked: hides for this page only */ }
}
