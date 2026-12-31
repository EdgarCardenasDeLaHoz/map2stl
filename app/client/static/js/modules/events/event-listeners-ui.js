/**
 * modules/event-listeners-ui.js
 *
 * Resizable settings panel and settings JSON view toggle.
 * (The region editor is Vue: vue/explore/RegionEditor.vue.)
 *
 * Exposes on window:
 *   _setupResizablePanel()
 *   _setupSettingsJsonToggle()
 */

import { EV, events } from '../core/events.js';
import { emitStackUpdate } from '../core/ui-helpers.js';
import { showToast } from '../core/ui-helpers.js';
import { api } from '../core/api.js';
import { recolorDEM } from '../dem/dem-gridlines.js';
import { drawCurve } from '../ui/curve-editor.js';
import { ensureDemViewportSpace } from '../ui/view-management.js';
import { getCurrentBboxObject } from '../layers/layer-cache.js';
export function _setupResizablePanel() {
    const resizeHandle = document.getElementById('settingsPanelResizeHandle');
    const rightPanel = document.getElementById('demRightPanel');
    if (!resizeHandle || !rightPanel) return;

    let resizing = false, startX, startW, rafPending = false;
    resizeHandle.addEventListener('mousedown', e => {
        resizing = true;
        startX = e.clientX;
        startW = rightPanel.offsetWidth;
        resizeHandle.classList.add('dragging');
        document.body.style.cursor = 'col-resize';
        document.body.style.userSelect = 'none';
        e.preventDefault();
    });
    document.addEventListener('mousemove', e => {
        if (!resizing) return;
        const newW = Math.max(200, Math.min(900, startW + (startX - e.clientX)));
        rightPanel.style.width = newW + 'px';
        if (!rafPending) {
            rafPending = true;
            requestAnimationFrame(() => {
                events.emit(EV.STACKED_UPDATE);
                if (window.appState.lastDemData?.values?.length) recolorDEM();
                rafPending = false;
            });
        }
    });
    document.addEventListener('mouseup', () => {
        if (!resizing) return;
        resizing = false;
        resizeHandle.classList.remove('dragging');
        document.body.style.cursor = '';
        document.body.style.userSelect = '';
        try { localStorage.setItem('map2stl_settingsPanelWidth', rightPanel.offsetWidth); } catch (_) { /* best-effort; failure is non-fatal */ }
        emitStackUpdate();
    });
    try {
        const savedW = localStorage.getItem('map2stl_settingsPanelWidth');
        if (savedW) {
            rightPanel.style.width = parseInt(savedW) + 'px';
        } else {
            requestAnimationFrame(() => {
                const controlsInner = document.getElementById('demControlsInner');
                const strip = document.getElementById('demStrip');
                const contentW = Math.max(
                    controlsInner?.scrollWidth || 0,
                    strip?.scrollWidth || 0,
                    260
                );
                const compactW = Math.max(260, Math.min(460, Math.ceil(contentW + 24)));
                rightPanel.style.width = compactW + 'px';
                ensureDemViewportSpace();
            });
        }
    } catch (_) { /* best-effort; failure is non-fatal */ }

    let _raf = null;
    new ResizeObserver(() => {
        if (_raf) return;
        _raf = requestAnimationFrame(() => {
            _raf = null;
            const cc = rightPanel.querySelector('#curveCanvas');
            if (cc) {
                const cont = cc.parentElement;
                if (cont.clientWidth > 0 && cont.clientHeight > 0) {
                    cc.width = cont.clientWidth;
                    cc.height = cont.clientHeight;
                    drawCurve();
                }
            }
            if (window.appState.lastDemData?.values?.length) recolorDEM();
        });
    }).observe(rightPanel);
}

export function _setupSettingsJsonToggle() {

    document.getElementById('clearRegionCacheBtn')?.addEventListener('click', async () => {
        const btn = document.getElementById('clearRegionCacheBtn');
        const bbox = getCurrentBboxObject();
        if (!bbox || !bbox.north) {
            showToast('No region loaded', 'warning');
            return;
        }
        btn.disabled = true;
        btn.textContent = '⏳ Clearing…';
        try {
            const { data, error } = await api.cache.clearRegion(bbox);
            if (error) {
                showToast(`Cache clear failed: ${error}`, 'error');
            } else {
                const n = data?.files_deleted ?? 0;
                const kept = Object.values(data?.skipped_no_bbox ?? {}).reduce((a, b) => a + b, 0);
                showToast(`Cleared ${n} cached files for this region` + (kept ? ` (${kept} files with no recorded region were kept)` : ''), 'success');
            }
        } catch (e) {
            showToast(`Cache clear error: ${e.message}`, 'error');
        } finally {
            btn.disabled = false;
            btn.textContent = '🗑️';
        }
    });
}
