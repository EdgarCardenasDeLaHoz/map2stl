/**
 * modules/export/cut-map.js — F-CUT: the Cut card's mini Leaflet map (CutCard.vue).
 *
 * Shows the region outline (grey) and the active cut (blue, four corner handles, drag the
 * body to move it). In draw mode a drag on the map draws a new rectangle. Every box is
 * clamped inside the region (cut-state.js::clampBox / resizeBox / moveBox).
 *
 *   const m = createCutMap(el, { onEdit(box), onDraw(box), tagText(box) });
 *   m.setRegion(box); m.setCut(box | null); m.setDrawing(bool); m.setDraft(box | null);
 *   m.invalidate(); m.destroy();
 *
 * `onEdit` fires when a handle drag or a move ends, `onDraw` when a drawn rectangle is released.
 * Leaflet is the page's `window.L`; nothing here runs in tests (pure maths is in cut-state.js).
 */
import { clampBox, moveBox, resizeBox } from './cut-state.js';

const BLUE = '#1f6fd6';
const GREY = '#8a8a90';
const CORNERS = { nw: (b) => [b.north, b.west], ne: (b) => [b.north, b.east], sw: (b) => [b.south, b.west], se: (b) => [b.south, b.east] };

const _bounds = (b) => [[b.south, b.west], [b.north, b.east]];

export function createCutMap(el, { onEdit, onDraw, tagText } = {}) {
    const L = window.L;
    const map = L.map(el, {
        zoomControl: false, attributionControl: false, scrollWheelZoom: false,
        doubleClickZoom: false, boxZoom: false, keyboard: false,
        zoomSnap: 0.25,   // fractional zoom so the region fills the small map
    });
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 18, opacity: 0.85 }).addTo(map);

    let region = null;
    let regionRect = null;
    let cutRect = null;
    let box = null;
    let handles = {};
    let drawing = false;
    let draft = null;
    let draftRect = null;
    let drawStart = null;
    let moveStart = null;
    let resizeCorner = null;   // 'nw' | 'ne' | 'sw' | 'se' while a corner is held

    const tag = (layer, b) => {
        if (!tagText) return;
        const text = tagText(b);
        if (layer.getTooltip()) layer.setTooltipContent(text);
        else layer.bindTooltip(text, { permanent: true, direction: 'center', className: 'cutmap-tag' });
    };

    function clearCut() {
        cutRect?.remove();
        Object.values(handles).forEach((h) => h.remove());
        cutRect = null;
        handles = {};
    }

    function paint(b) {
        box = b;
        cutRect?.setBounds(_bounds(b));
        if (cutRect) tag(cutRect, b);
        for (const [k, h] of Object.entries(handles)) h.setLatLng(CORNERS[k](b));
    }

    function setRegion(b) {
        region = b;
        regionRect?.remove();
        regionRect = null;
        if (!b) return;
        regionRect = L.rectangle(_bounds(b), { color: GREY, weight: 2, fillColor: GREY, fillOpacity: 0.06, interactive: false }).addTo(map);
        map.fitBounds(_bounds(b), { padding: [10, 10], animate: false });
    }

    function setCut(b) {
        clearCut();
        box = b ? { ...b } : null;
        if (!b || !region || drawing) return;
        cutRect = L.rectangle(_bounds(b), { color: BLUE, weight: 2, fillColor: BLUE, fillOpacity: 0.22, className: 'cutmap-body' }).addTo(map);
        tag(cutRect, b);
        cutRect.on('mousedown', (e) => {
            L.DomEvent.stop(e.originalEvent);
            map.dragging.disable();
            moveStart = { pt: e.latlng, box: { ...box } };
        });
        // Corners are dragged by the map's own mouse events (like the body and drawing), not by
        // Leaflet's marker drag: that one moved the icon only in animation frames, and re-placing
        // the held marker from its own 'drag' event fought it, so the corner did not follow.
        for (const k of Object.keys(CORNERS)) {
            const h = L.marker(CORNERS[k](b), {
                keyboard: false, interactive: true, bubblingMouseEvents: false,
                icon: L.divIcon({ className: `cutmap-handle cutmap-handle-${k}`, iconSize: [12, 12] }),
            }).addTo(map);
            h.on('mousedown', (e) => {
                L.DomEvent.stop(e.originalEvent);
                map.dragging.disable();
                resizeCorner = k;
            });
            handles[k] = h;
        }
    }

    function setDraft(b) {
        draft = b;
        draftRect?.remove();
        draftRect = null;
        if (!b) return;
        draftRect = L.rectangle(_bounds(b), { color: BLUE, weight: 2, dashArray: '6 4', fillColor: BLUE, fillOpacity: 0.12, interactive: false }).addTo(map);
        tag(draftRect, b);
    }

    function setDrawing(on) {
        drawing = on;
        el.style.cursor = on ? 'crosshair' : '';
        if (on) { clearCut(); map.dragging.disable(); } else { map.dragging.enable(); setDraft(null); }
    }

    const pt = (e) => ({
        lat: Math.min(region.north, Math.max(region.south, e.latlng.lat)),
        lng: Math.min(region.east, Math.max(region.west, e.latlng.lng)),
    });

    map.on('mousedown', (e) => {
        if (!drawing || !region) return;
        drawStart = pt(e);
    });
    map.on('mousemove', (e) => {
        if (drawing && drawStart) {
            const p = pt(e);
            setDraft(clampBox({ north: Math.max(drawStart.lat, p.lat), south: Math.min(drawStart.lat, p.lat), east: Math.max(drawStart.lng, p.lng), west: Math.min(drawStart.lng, p.lng) }, region, 0));
        } else if (resizeCorner && region && box) {
            paint(resizeBox(box, resizeCorner, e.latlng, region));
        } else if (moveStart && region) {
            paint(moveBox(moveStart.box, e.latlng.lat - moveStart.pt.lat, e.latlng.lng - moveStart.pt.lng, region));
        }
    });
    // A drag with no mousemove in between (a fast flick) still draws: the release point closes it.
    map.on('mouseup', (e) => {
        // The release point counts too, so a drag with few or no mousemoves still lands there.
        if (resizeCorner && region && box) paint(resizeBox(box, resizeCorner, e.latlng, region));
        else if (moveStart && region) paint(moveBox(moveStart.box, e.latlng.lat - moveStart.pt.lat, e.latlng.lng - moveStart.pt.lng, region));
        if (!drawing || !drawStart) return;
        const p = pt(e);
        setDraft(clampBox({ north: Math.max(drawStart.lat, p.lat), south: Math.min(drawStart.lat, p.lat), east: Math.max(drawStart.lng, p.lng), west: Math.min(drawStart.lng, p.lng) }, region, 0));
    });
    const finish = () => {
        if (drawStart) {
            drawStart = null;
            if (draft && region) {
                const b = clampBox(draft, region);   // too thin a drag grows to the minimum
                setDraft(b);
                onDraw?.(b);
            }
        }
        if (resizeCorner) {
            resizeCorner = null;
            map.dragging.enable();
            if (box) onEdit?.({ ...box });
        }
        if (moveStart) {
            moveStart = null;
            map.dragging.enable();
            if (box) onEdit?.({ ...box });
        }
    };
    document.addEventListener('mouseup', finish);

    return {
        setRegion, setCut, setDraft, setDrawing,
        invalidate() {
            map.invalidateSize({ pan: false });
            // After the panel's layout settles (it starts hidden), so the fit uses the real size.
            requestAnimationFrame(() => {
                map.invalidateSize({ pan: false });
                if (region) map.fitBounds(_bounds(region), { padding: [10, 10], animate: false });
            });
        },
        destroy() {
            document.removeEventListener('mouseup', finish);
            map.remove();
        },
    };
}
