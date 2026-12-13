/**
 * modules/event-listeners-ui.js
 *
 * Resizable settings panel and settings JSON view toggle.
 * (The sidebar region editor is wired by modules/regions/region-editor.js.)
 *
 * Exposes on window:
 *   window._setupResizablePanel()
 *   window._setupSettingsJsonToggle()
 */

window._setupResizablePanel = function _setupResizablePanel() {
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
                window.events?.emit(window.EV?.STACKED_UPDATE);
                if (window.appState.lastDemData?.values?.length) window.recolorDEM?.();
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
        window.emitStackUpdate();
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
                window._ensureDemViewportSpace?.();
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
                    window.drawCurve?.();
                }
            }
            if (window.appState.lastDemData?.values?.length) window.recolorDEM?.();
        });
    }).observe(rightPanel);
};

window._setupSettingsJsonToggle = function _setupSettingsJsonToggle() {

    document.getElementById('clearRegionCacheBtn')?.addEventListener('click', async () => {
        const btn = document.getElementById('clearRegionCacheBtn');
        const bbox = window.getCurrentBboxObject?.();
        if (!bbox || !bbox.north) {
            window.showToast?.('No region loaded', 'warning');
            return;
        }
        btn.disabled = true;
        btn.textContent = '⏳ Clearing…';
        try {
            const { data, error } = await window.api.cache.clearRegion(bbox);
            if (error) {
                window.showToast?.(`Cache clear failed: ${error}`, 'error');
            } else {
                const n = data?.files_deleted ?? 0;
                const kept = Object.values(data?.skipped_no_bbox ?? {}).reduce((a, b) => a + b, 0);
                window.showToast?.(`Cleared ${n} cached files for this region` + (kept ? ` (${kept} files with no recorded region were kept)` : ''), 'success');
            }
        } catch (e) {
            window.showToast?.(`Cache clear error: ${e.message}`, 'error');
        } finally {
            btn.disabled = false;
            btn.textContent = '🗑️';
        }
    });

    const jsonToggleBtn = document.getElementById('jsonViewToggleBtn');
    const jsonView = document.getElementById('settingsJsonView');
    const demControlsInner = document.getElementById('demControlsInner');

    if (jsonToggleBtn && jsonView) {
        let jsonViewOpen = false;
        jsonToggleBtn.addEventListener('click', () => {
            jsonViewOpen = !jsonViewOpen;
            jsonToggleBtn.classList.toggle('active', jsonViewOpen);
            if (jsonViewOpen) {
                const editor = document.getElementById('settingsJsonEditor');
                if (editor) editor.value = JSON.stringify(window.collectAllSettings?.() ?? {}, null, 2);
                jsonView.classList.remove('hidden');
                if (demControlsInner) demControlsInner.classList.add('hidden');
            } else {
                jsonView.classList.add('hidden');
                if (demControlsInner) demControlsInner.classList.remove('hidden');
                document.getElementById('settingsJsonError')?.classList.add('hidden');
            }
        });
    }

    document.getElementById('applyJsonSettingsBtn')?.addEventListener('click', () => {
        const editor = document.getElementById('settingsJsonEditor');
        const errorEl = document.getElementById('settingsJsonError');
        try {
            window.applyAllSettings?.(JSON.parse(editor.value));
            document.getElementById('jsonViewToggleBtn')?.click();
            window.showToast?.('Settings applied from JSON', 'success');
        } catch (e) {
            if (errorEl) {
                errorEl.textContent = 'Invalid JSON: ' + e.message;
                errorEl.classList.remove('hidden');
            }
        }
    });

    document.getElementById('cancelJsonSettingsBtn')?.addEventListener('click', () => {
        document.getElementById('jsonViewToggleBtn')?.click();
    });
};
