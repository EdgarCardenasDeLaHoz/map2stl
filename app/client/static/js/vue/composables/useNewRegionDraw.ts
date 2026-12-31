/**
 * vue/composables/useNewRegionDraw.ts — the new-region flow on the Explore map (F-DESIGN; mockup
 * claude/mockups/2026-10-02-newregion, approved 2026-10-02).
 *
 *   place    a searched place is framed, with a dashed suggested box and its size;
 *   drawing  "＋ New region" or "Draw my own": drag a box, its size shows as you drag;
 *   pending  the box (drawn, or made from the suggestion) has drag handles and a size label;
 *            NewRegionCard.vue names it and saves it.
 *
 * useNewRegionDraw() returns the one `newRegion` controller (module state: one flow at a time);
 * legacy modules import `newRegion` directly. The `map2stl:new-region` event detail
 * carries `drawing`, true while the rectangle tool is active; RegionList.vue binds the
 * "＋ New region" button's class to it. (No `vue` import: legacy tests load this module in node.)
 *
 * API:
 *   suggest(place)        — frame a searched place and suggest a box (placeBox)
 *   startDraw()           — rectangle draw mode
 *   fromSuggestion()      — the suggested box becomes the pending box
 *   onCreated(layer)      — a drawn rectangle becomes the pending box (Leaflet.draw CREATED)
 *   cancel()              — back to idle: no suggestion, no pending box, drawing stopped
 *   save(name, label)     — save the pending box as a region and select it
 *   requestSave()         — ask the card to save with its name (Ctrl+S)
 *   sizeText(box)         — "13.4 × 11.4 km · ≈ 210 × 178 mm on Ender 220×220 · 1 piece"
 *
 * Every change is announced as a `map2stl:new-region` event on window, detail
 * {phase, place, box, sizeText}; NewRegionCard.vue renders it.
 */
import type { BBox } from '../stores/types';
import { formatBboxDims, bboxSizeKm, placeBox } from '../lib/regions/region-geometry';
import { bedFitMm } from '../../modules/export/print-scale.js';
import { bedAspect, readBedPreference } from '../lib/map/bed-preference';
import { EV, events } from '../../modules/core/events.js';
import { saveCurrentRegion } from '../../modules/ui/view-management.js';
import { setBoundingBox, getMap, getDrawnItems } from '../../modules/core/app-accessors.js';
import { clearLandmarkSearch, getDrawControl } from '../../modules/core/vue-bridge.js';

const ACCENT = '#0a84ff';

type Phase = 'idle' | 'place' | 'drawing' | 'pending';
interface NrState { phase: Phase; place: any; box: BBox | null }

/** True while the rectangle draw tool is active. */
let _drawing = false;

let _state: NrState = { phase: 'idle', place: null, box: null };
let _suggestion: any = null;   // L.Rectangle, dashed
let _pending: any = null;      // L.Rectangle in the drawn-items group, editable

const _map = () => getMap();

// The bed chosen in Extrude (a persisted preference; square when none): it only shapes the
// dashed suggestion box and the printed-size hint. Explore has no bed control (2026-11-13).
const _bed = () => readBedPreference();

function _boxOf(bounds: any): BBox {
    return { north: bounds.getNorth(), south: bounds.getSouth(), east: bounds.getEast(), west: bounds.getWest() };
}

function sizeText(box: BBox | null): string {
    if (!box) return '';
    const { widthKm, heightKm } = bboxSizeKm(box);
    const bed = _bed();
    const mm = bedFitMm(widthKm, heightKm, bed);
    return `${formatBboxDims(box)} · ≈ ${mm.w} × ${mm.h} mm on ${bed.name} · 1 piece`;
}

function _emit(): void {
    window.dispatchEvent(new CustomEvent('map2stl:new-region', {
        detail: { ..._state, drawing: _drawing, sizeText: sizeText(_state.box) },
    }));
}

function _tag(layer: any, box: BBox, muted = false): void {
    const text = sizeText(box);
    if (layer.getTooltip()) layer.setTooltipContent(text);
    else layer.bindTooltip(text, { permanent: true, direction: 'top', className: `nr-size-tag${muted ? ' muted' : ''}`, offset: [0, -4] });
    // Centred over the box's top edge (a tooltip's default anchor is the box centre).
    layer.getTooltip()?.setLatLng([box.north, (box.east + box.west) / 2]);
}

function _clearSuggestion() {
    _suggestion?.remove();
    _suggestion = null;
}

function _removePending() {
    if (!_pending) return;
    _pending.editing?.disable();
    getDrawnItems()?.removeLayer(_pending);
    _pending.remove();
    _pending = null;
}

function _drawHandler(): any {
    return getDrawControl()?._toolbars?.draw?._modes?.rectangle?.handler || null;
}

// While dragging, Leaflet.draw's tooltip shows the box's size and printed size.
function _onDrawMove() {
    const h = _drawHandler();
    const shape = h?._shape;
    if (!shape) return;
    h._tooltip?.updateContent({ text: sizeText(_boxOf(shape.getBounds())), subtext: 'Release to finish · Esc cancels' });
}

function _stopDrawing() {
    _map()?.off('mousemove', _onDrawMove);
    const h = _drawHandler();
    if (h?.enabled?.()) h.disable();
    _drawing = false;
}

function suggest(place: any): void {
    const map = _map();
    const L = (window as any).L;
    if (!map || !L || !place) return;
    _removePending();
    _clearSuggestion();
    const bed = _bed();
    const box = placeBox(place, bedAspect(bed));
    _suggestion = L.rectangle([[box.south, box.west], [box.north, box.east]], {
        color: ACCENT, weight: 2, dashArray: '6 6', fillColor: ACCENT, fillOpacity: 0.05, interactive: false,
    }).addTo(map);
    _tag(_suggestion, box, true);
    // Frame the box with room around it, not the place at street level.
    map.fitBounds([[box.south, box.west], [box.north, box.east]],
        { paddingTopLeft: [60, 90], paddingBottomRight: [60, 190] });   // clear of the card
    _state = { phase: 'place', place, box };
    _emit();
}

function startDraw() {
    const map = _map();
    const h = _drawHandler();
    if (!map || !h) return;
    _removePending();
    _clearSuggestion();
    h.enable();
    map.off('mousemove', _onDrawMove);
    map.on('mousemove', _onDrawMove);
    _drawing = true;
    _state = { phase: 'drawing', place: _state.place, box: null };
    _emit();
}

function _makePending(layer: any): void {
    _pending = layer;
    layer.setStyle?.({ color: ACCENT, weight: 2, fillColor: ACCENT, fillOpacity: 0.1, dashArray: null });
    layer.editing?.enable();
    const box = _boxOf(layer.getBounds());
    _tag(layer, box);
    setBoundingBox(layer.getBounds());
    events.emit(EV.BBOX_CHANGED, box);
    _state = { phase: 'pending', place: _state.place, box };
    _emit();
}

function onCreated(layer: any): void {
    _stopDrawing();
    _makePending(layer);
}

function fromSuggestion() {
    const L = (window as any).L;
    const map = _map();
    const box = _state.box;
    if (!L || !map || !box) return;
    _clearSuggestion();
    const rect = L.rectangle([[box.south, box.west], [box.north, box.east]]);
    getDrawnItems()?.addLayer(rect);
    _makePending(rect);
}

// Handles moved: keep the label, the working box and the card in step.
function _onEdited(e: any): void {
    if (!_pending || (e.layer && e.layer !== _pending)) return;
    const box = _boxOf(_pending.getBounds());
    _tag(_pending, box);
    setBoundingBox(_pending.getBounds());
    events.emit(EV.BBOX_CHANGED, box);
    _state = { ..._state, box };
    _emit();
}

function _onDrawStop() {
    // Esc or the toolbar's Cancel while drawing (a finished box goes through onCreated first).
    if (_state.phase !== 'drawing') return;
    _map()?.off('mousemove', _onDrawMove);
    _drawing = false;
    _state = { phase: 'idle', place: null, box: null };
    _emit();
}

function cancel() {
    const was = _state.phase;
    _stopDrawing();
    _clearSuggestion();
    if (_pending) {
        _removePending();
        setBoundingBox(null);
    }
    if (was === 'place' || was === 'pending') clearLandmarkSearch();
    _state = { phase: 'idle', place: null, box: null };
    _emit();
}

/** @returns whether it saved */
async function save(name: string, label: string): Promise<boolean> {
    if (_state.phase !== 'pending') return false;
    const saved = await saveCurrentRegion({ name, label });
    if (!saved) return false;
    _removePending();
    clearLandmarkSearch();
    _state = { phase: 'idle', place: null, box: null };
    _emit();
    return true;
}

function requestSave() {
    if (_state.phase !== 'pending') return false;
    window.dispatchEvent(new CustomEvent('map2stl:new-region-save'));
    return true;
}

function _wire() {
    const map = _map();
    const L = (window as any).L;
    if (!map || !L) { setTimeout(_wire, 200); return; }
    map.on('draw:editresize draw:editmove', _onEdited);
    map.on(L.Draw.Event.DRAWSTOP, _onDrawStop);
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', _wire);
else setTimeout(_wire, 0);

export const newRegion = {
    suggest, startDraw, fromSuggestion, onCreated, cancel, save, requestSave, sizeText,
    get phase() { return _state.phase; },
};

export function useNewRegionDraw() {
    return { newRegion };
}
