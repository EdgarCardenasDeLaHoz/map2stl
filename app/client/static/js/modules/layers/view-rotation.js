/**
 * view-rotation.js — rotate the Edit tab's 2D map view (display only).
 *
 * #layersStack carries a CSS `rotate(θ) scale(fit)` about its centre; the drawing code, the
 * model and every export stay north-up. Anything that turns a pointer position into stack
 * pixels (hover readout, pan, wheel zoom, building pick) goes through `stackPoint`, and any
 * code that needs the stack's size uses `stackLayoutRect`, because a rotated element's
 * getBoundingClientRect() is the bounding box of the rotated shape, not its layout box.
 *
 * Angle convention: degrees clockwise, in (-180, 180]; 0 = north up. The angle lives on
 * appState.viewRotation (Pinia) and in localStorage (per viewer).
 *
 * Pure helpers come first (unit-tested in tests/js/viewRotation.test.js); the DOM helpers and
 * window.setViewRotation / resetViewRotation / applyViewRotation follow.
 */

export const ROTATE_SNAP_DEG = 15;
const STORAGE_KEY = 'map2stl.viewRotation';
let _restored = false;

/** Fold any angle into (-180, 180]. */
export function normalizeAngle(deg) {
    if (!Number.isFinite(deg)) return 0;
    let a = deg % 360;
    if (a > 180) a -= 360;
    else if (a <= -180) a += 360;
    return a === 0 ? 0 : a;   // never -0
}

/**
 * The view angle a region's saved settings ask for: `view.rotation` (written by Save), or a bare
 * top-level `rotation` (a settings blob made by hand or by another tool). null when none is
 * stored, so the viewer's own angle is left alone.
 */
export function storedRotation(settings) {
    if (!settings || typeof settings !== 'object') return null;
    const raw = settings.view && settings.view.rotation != null ? settings.view.rotation : settings.rotation;
    if (raw == null || raw === '') return null;
    const n = Number(raw);
    return Number.isFinite(n) ? normalizeAngle(n) : null;
}

/** Snap to the nearest multiple of `step`, or to a whole degree when `free` (Shift held). */
export function snapAngle(deg, free = false, step = ROTATE_SNAP_DEG) {
    if (!Number.isFinite(deg)) return 0;
    return normalizeAngle(free ? Math.round(deg) : Math.round(deg / step) * step);
}

/**
 * Scale that keeps a w×h box, rotated by `deg`, inside its own w×h footprint, so the rotated
 * view never spills over the axes or neighbouring panels.
 */
export function fitScale(w, h, deg) {
    if (!(w > 0) || !(h > 0)) return 1;
    const r = (deg * Math.PI) / 180;
    const c = Math.abs(Math.cos(r));
    const s = Math.abs(Math.sin(r));
    return Math.min(w / (w * c + h * s), h / (w * s + h * c));
}

/** CSS transform string for the stack. Empty at 0 so an unrotated view is untouched. */
export function rotationCss(deg, w, h) {
    if (!deg) return '';
    return `rotate(${deg}deg) scale(${fitScale(w, h, deg)})`;
}

/**
 * Screen point -> stack layout pixels (origin top-left of the stack's border box, unrotated).
 * `aabb` is stack.getBoundingClientRect() as it is now (rotated); w/h the layout size.
 * Inverts rotate(deg) scale(fitScale) about the centre. At deg 0 it equals
 * clientX - rect.left, clientY - rect.top.
 */
export function unrotateClientPoint(clientX, clientY, aabb, w, h, deg) {
    const cx = aabb.left + aabb.width / 2;
    const cy = aabb.top + aabb.height / 2;
    const dx = clientX - cx;
    const dy = clientY - cy;
    const r = (deg * Math.PI) / 180;
    const cos = Math.cos(r);
    const sin = Math.sin(r);
    const k = fitScale(w, h, deg);
    return {
        x: (dx * cos + dy * sin) / k + w / 2,
        y: (-dx * sin + dy * cos) / k + h / 2,
    };
}

/** Pointer offset from a dial centre -> clockwise degrees from "up" (north). */
export function angleFromPointer(dx, dy) {
    return (Math.atan2(dx, -dy) * 180) / Math.PI;
}

// ---------------------------------------------------------------------------
// DOM helpers
// ---------------------------------------------------------------------------

/** Current rotation in degrees (0 when unset). */
export function currentRotation() {
    const v = Number(globalThis.window?.appState?.viewRotation);
    return Number.isFinite(v) ? v : 0;
}

/**
 * Drop-in for stack.getBoundingClientRect() in code that needs the stack's size or its
 * layout position: at 0 it is the real rect; rotated, a rect of the unrotated box around
 * the same centre.
 */
export function stackLayoutRect(stack) {
    const rect = stack.getBoundingClientRect();
    if (!currentRotation()) return rect;
    const w = stack.offsetWidth;
    const h = stack.offsetHeight;
    const left = rect.left + rect.width / 2 - w / 2;
    const top = rect.top + rect.height / 2 - h / 2;
    return { left, top, right: left + w, bottom: top + h, width: w, height: h, x: left, y: top };
}

/** Pointer event (or {clientX, clientY}) -> stack layout pixels, rotation undone. */
export function stackPoint(e, stack) {
    const deg = currentRotation();
    const rect = stack.getBoundingClientRect();
    if (!deg) return { x: e.clientX - rect.left, y: e.clientY - rect.top };
    return unrotateClientPoint(e.clientX, e.clientY, rect, stack.offsetWidth, stack.offsetHeight, deg);
}

function _store(deg) {
    try { globalThis.localStorage?.setItem(STORAGE_KEY, String(deg)); } catch { /* private mode */ }
}

function _load() {
    try {
        const raw = globalThis.localStorage?.getItem(STORAGE_KEY);
        return raw == null ? 0 : normalizeAngle(Number(raw));
    } catch { return 0; }
}

/** Write the CSS for the current angle onto the stack (no-op while it is not in the DOM). */
export function applyViewRotation() {
    const doc = globalThis.document;
    const stack = doc?.getElementById('layersStack');
    const deg = currentRotation();
    if (stack) {
        stack.style.transformOrigin = '50% 50%';
        stack.style.transform = rotationCss(deg, stack.offsetWidth, stack.offsetHeight);
    }
    // Axis ticks are lon/lat along the unrotated edges: meaningless once turned.
    doc?.getElementById('layersContainer')?.classList.toggle('view-rotated', deg !== 0);
}

/** Set the angle (degrees, any value; normalised), persist it and rotate the view. */
export function setViewRotation(deg) {
    _restored = true;   // an angle set on purpose (a region's saved one) beats the per-viewer restore
    const a = normalizeAngle(deg);
    if (globalThis.window?.appState) globalThis.window.appState.viewRotation = a;
    _store(a);
    applyViewRotation();
}

export function resetViewRotation() { setViewRotation(0); }

/** Read the saved angle once per page load (needs the appState bridge to exist). */
export function restoreViewRotation() {
    if (_restored || !globalThis.window?.appState) return;
    _restored = true;
    setViewRotation(_load());
}

if (typeof window !== 'undefined') {
    window.setViewRotation = setViewRotation;
    window.resetViewRotation = resetViewRotation;
    window.applyViewRotation = applyViewRotation;
    window.restoreViewRotation = restoreViewRotation;
}
