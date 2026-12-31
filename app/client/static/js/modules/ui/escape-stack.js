/**
 * escape-stack.js — one Escape handler for the app's dialogs and popup menus (UI audit 2026-12-24,
 * issue 10). An open dialog registers a close function; Escape runs the most recently opened one
 * only, so a menu over a dialog closes first and the dialog on the next press.
 *
 * Skipped when something already used the key: a handler that called preventDefault (the new
 * region card, the cut rename box), or a focused field marked `data-escape-own` (an input whose
 * own Escape means "clear this field"). The vue wrapper is vue/composables/useEscapeClose.ts.
 */

const stack = [];
let installed = false;

/** True when the event should be left to whoever is handling it. */
export function escapeIsOwned(e) {
    if (e.defaultPrevented) return true;
    const t = e.target;
    return !!(t && typeof t.closest === 'function' && t.closest('[data-escape-own]'));
}

/** Handle one keydown; returns true when it closed something. Exported for tests. */
export function handleEscape(e) {
    if (e.key !== 'Escape' || !stack.length || escapeIsOwned(e)) return false;
    const top = stack[stack.length - 1];
    e.preventDefault?.();
    top.close();
    return true;
}

/**
 * Register `close` as the newest dismissable; returns the function that unregisters it.
 * `{ menu: true }` marks a popup menu: opening a dialog (a non-menu entry) closes every open menu,
 * so a menu is never left floating under an overlay.
 */
export function pushEscape(close, { menu = false, doc = globalThis.document } = {}) {
    if (!menu) for (const m of stack.filter((x) => x.menu)) m.close();
    const entry = { close, menu };
    stack.push(entry);
    if (!installed && doc?.addEventListener) {
        doc.addEventListener('keydown', handleEscape);
        installed = true;
    }
    return () => {
        const i = stack.indexOf(entry);
        if (i >= 0) stack.splice(i, 1);
    };
}

export function escapeDepth() { return stack.length; }
