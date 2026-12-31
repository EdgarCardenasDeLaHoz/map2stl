/**
 * vue/composables/useBboxEditor.ts - the Edit page's box editor logic (BboxPanel.vue owns the
 * markup): the working rectangle on the map, Reload / Save, the inline mini-map and the
 * gridline redraw.
 *
 * Exports (legacy modules import the plain functions):
 *   setBboxInputValues(n, s, e, w)   - fill the N/S/E/W fields (lib/map/bbox-fields.ts)
 *   setBboxRectangle(n, s, e, w)     - point appState.boundingBox at a box (map rectangle)
 *   reloadFromInputs()               - validate the fields, select that box, reload layers
 *   saveBboxToRegion()               - PUT the fields to the selected region
 *   syncBboxMiniMap()                - re-fit the mini-map after a DEM load or region change
 *   useBboxMiniMap(), useGridRedraw() - engines BboxPanel.vue starts on mount
 */
import { REGION_ACCENT } from '../lib/regions/region-geometry';
import { bboxNumbers, setBboxFields } from '../lib/map/bbox-fields';
import { EV, events } from '../../modules/core/events.js';
import { showToast } from '../../modules/core/ui-helpers.js';
import { api } from '../../modules/core/api.js';
import { loadSatelliteImage, loadDEM } from '../../modules/dem/dem-main.js';
import { drawGridlinesOverlay } from '../../modules/dem/dem-gridlines.js';
import { loadWaterMask } from '../../modules/layers/water-mask.js';
import { loadAllLayers } from '../../modules/ui/app-setup.js';
import { getBoundingBox, setBoundingBox, setSelectedRegion, getMap } from '../../modules/core/app-accessors.js';
import { clearLayerCache } from '../../modules/layers/layer-cache.js';
import { loadCoordinates } from '../../modules/core/vue-bridge.js';

declare const L: any;

// === Constants ===
// Shared by every caller of setBboxRectangle, so the box looks the same however
// the user got to it. The working extent: a dashed accent outline that sits on
// the selected region's solid box (vue/explore/regionBoxes.ts) and moves off it while the
// region editor's N/S/E/W fields are edited. Not interactive, so hovers and
// clicks reach the saved-region boxes underneath.
const BBOX_RECT_STYLE: Record<string, unknown> = { color: REGION_ACCENT, weight: 2, dashArray: '6 4', fill: false, interactive: false };

// ─── setBboxInputValues ───────────────────────────────────────────────────────

/** Fill the N/S/E/W coordinate fields with values rounded to 5 decimals. */
export function setBboxInputValues(n: unknown, s: unknown, e: unknown, w: unknown): void {
    setBboxFields(n, s, e, w);
}

// ─── setBboxRectangle ─────────────────────────────────────────────────────────

/**
 * Point `appState.boundingBox` at the given coordinates.
 *
 * `appState.boundingBox` is the Leaflet rectangle every layer fetch reads its
 * extent from, so anything that changes which area the app is looking at has to
 * come through here. Setting only the coordinate input fields is not enough:
 * the fields are display, this is the value.
 *
 * The rectangle is updated in place when one already exists, because the bbox
 * inputs call this on every keystroke and re-adding a map layer per character
 * is visible churn.
 *
 * @returns The rectangle, or null when there is no map yet.
 */
export function setBboxRectangle(n: number, s: number, e: number, w: number): any {
    const map = getMap();
    if (!map) return null;
    const bounds = [[s, w], [n, e]];
    let bb = getBoundingBox();
    if (bb?.setBounds) {
        bb.setBounds(bounds);
        // A previous caller may have detached it from the map.
        if (!map.hasLayer(bb)) bb.addTo(map);
    } else {
        bb = L.rectangle(bounds, BBOX_RECT_STYLE);
        bb.addTo(map);
    }
    setBoundingBox(bb);
    events.emit(EV.BBOX_CHANGED, { north: n, south: s, east: e, west: w });
    return bb;
}

// ─── Reload / Save ────────────────────────────────────────────────────────────

/** Validate the fields, make that box the selected region's, and reload every layer. */
export function reloadFromInputs(): void {
    const { n, s, e, w } = bboxNumbers();
    if (isNaN(n) || isNaN(s) || isNaN(e) || isNaN(w)) {
        showToast('Invalid coordinates', 'error'); return;
    }
    const nc = Math.max(-90, Math.min(90, n));
    const sc = Math.max(-90, Math.min(90, s));
    const ec = Math.max(-180, Math.min(180, e));
    const wc = Math.max(-180, Math.min(180, w));
    if (nc !== n || sc !== s || ec !== e || wc !== w) {
        showToast('Coordinates clamped to valid range', 'warning');
    }
    setBboxInputValues(nc, sc, ec, wc);
    if (nc <= sc) {
        showToast('North must be greater than South', 'error'); return;
    }
    if (ec <= wc) {
        showToast('East must be greater than West', 'error'); return;
    }
    const st = window.appState as any;
    let selectedRegion = st.selectedRegion;
    if (!selectedRegion) selectedRegion = { name: null };
    selectedRegion = { ...selectedRegion, north: nc, south: sc, east: ec, west: wc };
    setSelectedRegion(selectedRegion);
    st.selectedRegion = selectedRegion;
    st.currentDemBbox = { north: nc, south: sc, east: ec, west: wc };
    setBboxRectangle(nc, sc, ec, wc);
    clearLayerCache();
    loadAllLayers();
}

/** Live feedback while typing: update the map rectangle (no reload) and report which axes are valid. */
export function onBboxTyped(): { latOk: boolean; lonOk: boolean } {
    const { n, s, e, w } = bboxNumbers();
    const latOk = !isNaN(n) && !isNaN(s) && n > s
        && n >= -90 && n <= 90 && s >= -90 && s <= 90;
    const lonOk = !isNaN(e) && !isNaN(w) && e > w
        && e >= -180 && e <= 180 && w >= -180 && w <= 180;
    // Updates the rectangle in place, so typing does not churn a layer per keystroke.
    if (latOk && lonOk) setBboxRectangle(n, s, e, w);
    return { latOk, lonOk };
}

/** Save the fields as the selected region's box (PUT). */
export async function saveBboxToRegion(): Promise<void> {
    const selectedRegion = (window.appState as any).selectedRegion;
    if (!selectedRegion?.name) { showToast('No region selected', 'error'); return; }
    const { n, s, e, w } = bboxNumbers();
    if (isNaN(n) || isNaN(s) || isNaN(e) || isNaN(w)) {
        showToast('Invalid coordinates', 'error'); return;
    }
    try {
        const { error } = await api.regions.update(selectedRegion.name, {
            name: selectedRegion.name,
            label: selectedRegion.label || '',
            // The server writes every column: omitting this would null the description.
            description: selectedRegion.description ?? null,
            north: n, south: s, east: e, west: w,
        });
        if (error) throw new Error(error);
        selectedRegion.north = n; selectedRegion.south = s;
        selectedRegion.east = e; selectedRegion.west = w;
        showToast('Bbox saved', 'success');
        await loadCoordinates();
    } catch (err: any) {
        showToast('Save failed: ' + err.message, 'error');
    }
}

// ─── Mini-map ─────────────────────────────────────────────────────────────────

const MINI_RECT_STYLE = { color: '#ff9900', weight: 2, fillOpacity: 0.15 };
let _mini: any = null;            // the Leaflet map
let _miniRect: any = null;        // the draggable rectangle
let _miniDragging = false;
let _miniReloadTimeout: ReturnType<typeof setTimeout> | undefined;
let _miniEl: HTMLElement | null = null;
let _miniOnMouseUp: (() => void) | null = null;

function _currentBox(): { north: number; south: number; east: number; west: number } | null {
    const st = window.appState as any;
    const sel = st.selectedRegion;
    return st.currentDemBbox || (sel ? {
        north: sel.north, south: sel.south, east: sel.east, west: sel.west,
    } : null);
}

function _onMiniMouseMove(): void {
    if (!_miniDragging || !_miniRect) return;
    const b = _miniRect.getBounds();
    setBboxInputValues(b.getNorth(), b.getSouth(), b.getEast(), b.getWest());
}

/** On drag end: update the fields and debounce a DEM reload (400 ms). */
function _onMiniMouseUp(): void {
    if (!_miniDragging) return;
    _miniDragging = false;
    if (!_miniRect) return;

    const b = _miniRect.getBounds();
    const n = parseFloat(b.getNorth().toFixed(5));
    const s = parseFloat(b.getSouth().toFixed(5));
    const e = parseFloat(b.getEast().toFixed(5));
    const w = parseFloat(b.getWest().toFixed(5));

    setBboxInputValues(n, s, e, w);

    clearTimeout(_miniReloadTimeout);
    _miniReloadTimeout = setTimeout(() => {
        const st = window.appState as any;
        let selectedRegion = st.selectedRegion;
        if (!selectedRegion) selectedRegion = {};
        selectedRegion.north = n; selectedRegion.south = s;
        selectedRegion.east = e; selectedRegion.west = w;
        st.selectedRegion = selectedRegion;
        setSelectedRegion(selectedRegion);

        const currentDemBbox = { north: n, south: s, east: e, west: w };
        st.currentDemBbox = currentDemBbox;
        events.emit(EV.BBOX_CHANGED, currentDemBbox);

        clearLayerCache();
        loadDEM().then(() => {
            loadWaterMask();
            loadSatelliteImage();
        });
    }, 400);
}

function _initMiniMap(container: HTMLElement): void {
    _miniEl = container;
    _mini = L.map(container, { zoomControl: true, attributionControl: false, scrollWheelZoom: true });
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 18, opacity: 0.85 }).addTo(_mini);

    const bbox = _currentBox();
    if (bbox) {
        _miniRect = L.rectangle([[bbox.south, bbox.west], [bbox.north, bbox.east]], MINI_RECT_STYLE).addTo(_mini);
        _mini.fitBounds(_miniRect.getBounds(), { padding: [30, 30] });
        _miniRect.editing.enable();
    } else {
        _mini.setView([20, 0], 2);
    }

    // Live-update the fields while dragging a handle
    container.addEventListener('mousedown', () => { _miniDragging = true; });
    _miniOnMouseUp = _onMiniMouseUp;
    document.addEventListener('mouseup', _miniOnMouseUp);
    container.addEventListener('mousemove', _onMiniMouseMove);
}

/** Sync the mini-map rectangle to `currentDemBbox`. Called after a DEM load or region change. */
export function syncBboxMiniMap(): void {
    if (!_mini) return;
    const bbox = _currentBox();
    if (!bbox) return;

    if (_miniRect) {
        _miniRect.editing.disable();
        _miniRect.setBounds([[bbox.south, bbox.west], [bbox.north, bbox.east]]);
        _miniRect.editing.enable();
    } else {
        _miniRect = L.rectangle([[bbox.south, bbox.west], [bbox.north, bbox.east]], MINI_RECT_STYLE).addTo(_mini);
        _miniRect.editing.enable();
    }
    _mini.fitBounds(_miniRect.getBounds(), { padding: [30, 30] });
}

/**
 * The inline mini-map for drag-editing the box. `show(container)` is called after the container
 * became visible (a frame later): it creates the Leaflet map on first use, else re-syncs.
 * `dispose()` removes it.
 */
export function useBboxMiniMap() {
    return {
        show(container: HTMLElement): void {
            if (!_mini || _miniEl !== container) {
                if (_mini) dispose();
                _initMiniMap(container);
            } else {
                syncBboxMiniMap();
                _mini.invalidateSize();
            }
        },
        dispose,
    };
    function dispose(): void {
        if (_miniOnMouseUp) document.removeEventListener('mouseup', _miniOnMouseUp);
        _miniOnMouseUp = null;
        clearTimeout(_miniReloadTimeout);
        _mini?.remove();
        _mini = null;
        _miniRect = null;
        _miniEl = null;
        _miniDragging = false;
    }
}

// ─── Gridlines ────────────────────────────────────────────────────────────────

function redrawAllGridlines(): void {
    drawGridlinesOverlay('demImage');
    drawGridlinesOverlay('inlineLayersCanvas');
}

/**
 * Redraw the gridline overlays on the DEM and stacked-layer canvases when `#showGridlines` or
 * `#gridlineCount` (VisualizationSection.vue) change, and on window resize (debounced).
 * Returns the stop function.
 */
export function useGridRedraw(): () => void {
    const onChange = (ev: Event) => {
        const id = (ev.target as HTMLElement | null)?.id;
        if (id === 'showGridlines' || id === 'gridlineCount') redrawAllGridlines();
    };
    let timer: ReturnType<typeof setTimeout> | undefined;
    const onResize = () => {
        clearTimeout(timer);
        timer = setTimeout(() => {
            if ((window.appState as any)?.currentDemBbox) redrawAllGridlines();
        }, 200);
    };
    document.addEventListener('change', onChange);
    window.addEventListener('resize', onResize);
    return () => {
        document.removeEventListener('change', onChange);
        window.removeEventListener('resize', onResize);
        clearTimeout(timer);
    };
}
