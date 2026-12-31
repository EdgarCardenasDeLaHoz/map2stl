import { newRegion } from '../map/new-region.js';
import { EV, events } from '../core/events.js';
import { emitStackUpdate } from '../core/ui-helpers.js';
import { showToast } from '../core/ui-helpers.js';
import { api } from '../core/api.js';
import { setBboxInputValues } from '../map/bbox-panel.js';
import { updateCompareCanvases } from '../map/compare-view.js';
import { selectCoordinate } from '../regions/regions.js';
import { loadDEM } from '../dem/dem-main.js';
// ============================================================
// VIEW MANAGEMENT — modules/ui/view-management.js
// Handles top-level tab switching, the new-region save, "Load DEM ›" and DEM sub-tab
// wiring. The region list, table, editor, delete and box visibility moved to Vue in
// F-UNIFY Phase 6 (vue/explore/, vue/stores/regions.ts).
//
// All functions exposed on window.*
// Closure vars accessed via window.appState.* or window.get*()/set*() getters.
// ============================================================

'use strict';

// ---------------------------------------------------------------------------
// switchView
// ---------------------------------------------------------------------------

// View name -> container id. 'globe' has no header tab (the globe is normally
// shown as an overlay by the floating Globe button); every lookup below is
// null-safe so a view without a tab or container cannot throw.
const VIEW_CONTAINERS = {
    map: 'mapContainer',
    globe: 'globeContainer',
    dem: 'demContainer',
    model: 'modelContainer',
    benchmark: 'benchmarkContainer',   // Tools menu page (BenchmarkPage.vue), no tab
    heights: 'heightsContainer',       // Tools menu page (HeightsPage.vue), no tab
    photo: 'photoContainer',           // Tools menu page (PhotoSolvePage.vue), no tab
    plate: 'plateContainer',           // Tools menu page (PlateAlignPage.vue), no tab
};

// Pages opened from the Tools menu: no header tab is current on them.
const TOOL_VIEW_NAMES = ['benchmark', 'heights', 'photo', 'plate'];

/**
 * Re-measure the Leaflet map after its container changed size or visibility.
 */
function _invalidateMapSize() {
    window.getMap?.()?.invalidateSize?.();
}

/**
 * Switch the main view to the specified tab.
 * Hides all containers then shows the selected one.
 * @param {'map'|'globe'|'dem'|'model'|'benchmark'|'heights'|'photo'|'plate'} view
 */
/**
 * Picking a region and opening Extrude is the whole job (user, 2026-10-02; replaced the
 * ✨ Make it printable button): when the loaded DEM is not the selected region's, load it
 * with the region's own settings. The new DEM is sized to fill the bed
 * (ModelContainer.vue) and the preview builds when it arrives (model-viewer.js).
 */
function _ensureDemForExtrude() {
    const region = window.appState?.selectedRegion;
    if (!region) return;
    const box = window.appState.currentDemBbox;
    const loaded = window.appState.lastDemData && box
        && ['north', 'south', 'east', 'west'].every((k) => Math.abs(box[k] - region[k]) < 1e-9);
    if (loaded) return;
    setBboxInputValues(region.north, region.south, region.east, region.west);
    loadDEM();
}

window.switchView = function switchView(view) {
    const containers = Object.fromEntries(
        Object.entries(VIEW_CONTAINERS).map(([name, id]) => [name, document.getElementById(id)]));
    const modelContainer = containers.model;

    // Restore sidebar visibility (may have been hidden in model view)
    const sidebar = document.querySelector('.sidebar');
    if (sidebar) sidebar.style.display = '';

    // Hide all
    Object.values(containers).forEach(el => el?.classList.add('hidden'));
    if (modelContainer) modelContainer.style.display = 'none';

    // A new region in progress belongs to the Explore map.
    if (view !== 'map' && newRegion && newRegion.phase !== 'idle') newRegion.cancel();

    // Remove active from tabs, then mark the selected one (if it has a tab)
    document.querySelectorAll('.tab').forEach(tab => tab.classList.remove('active'));
    document.querySelector(`[data-view="${view}"]`)?.classList.add('active');
    document.body.classList.toggle('dem-edit-mode', view === 'dem');
    document.body.classList.toggle('tool-view', TOOL_VIEW_NAMES.includes(view));
    // Which page is open, for readers such as EdgeLandmarkWarnings.vue.
    window.appState.activeView = view;

    containers[view]?.classList.remove('hidden');

    if (view === 'map') {
        // Force Leaflet to recalculate size after container becomes visible.
        // Two passes are used because panel transitions can lag one frame.
        requestAnimationFrame(_invalidateMapSize);
        setTimeout(_invalidateMapSize, 120);
    } else if (view === 'globe') {
        window.initGlobe?.();
    } else if (view === 'dem') {
        // Re-bind DEM subtab handlers in case Vue components mounted after initial setup.
        window.setupDemSubtabs?.();
        // The Layers panel takes the region list's place (F-DESIGN, 2026-10-02); the
        // header's region pill switches back to Explore to pick another region.
        if (sidebar) sidebar.style.display = 'none';
        window.setRegionEditorOpen?.(false);
        // Fill bbox inputs immediately if a region is selected (they're normally filled
        // after DEM loads, leaving them blank if the user arrives via the tab button)
        const selectedRegion = window.appState.selectedRegion;
        if (selectedRegion) {
            setBboxInputValues(selectedRegion.north, selectedRegion.south, selectedRegion.east, selectedRegion.west);
        }
        // NOTE: Do NOT auto-load layers here. Layer loading is triggered by goToEdit()
        // or explicit user action. Auto-loading here causes duplicate requests when
        // goToEdit() calls switchView() and then loadDEM() itself.
    } else if (view === 'benchmark' || view === 'heights' || view === 'photo' || view === 'plate') {
        // The page has its own region list; the sidebar's would sit beside it twice.
        if (sidebar) sidebar.style.display = 'none';
    } else if (view === 'model') {
        if (modelContainer) modelContainer.style.display = 'flex';
        // Auto-collapse sidebar so the 3D viewport gets full width
        if (sidebar) sidebar.style.display = 'none';
        _ensureDemForExtrude();
    }
    events.emit(EV.VIEW_CHANGED, view);
};

// ---------------------------------------------------------------------------
// loadSelectedRegionDem
// ---------------------------------------------------------------------------

/**
 * "Load DEM ›" on the Explore map: switch to the Edit tab and load the selected
 * region's DEM. Clicks the existing controls (#tabEdit, then #loadDemBtn) so it
 * is exactly what the user would do by hand, busy state of the button included.
 */
window.loadSelectedRegionDem = function loadSelectedRegionDem() {
    if (!window.appState.selectedRegion) {
        showToast('Select a region first', 'warning');
        return;
    }
    document.getElementById('tabEdit')?.click();
    document.getElementById('loadDemBtn')?.click();
};

// ---------------------------------------------------------------------------
// saveCurrentRegion
// ---------------------------------------------------------------------------

/**
 * Save the working box as a new region named `name` (in group `label`), then list and
 * select it. Called by the new-region card (modules/map/new-region.js::save).
 * @param {{name?: string, label?: string}} [opts]
 * @returns {Promise<boolean>} saved
 */
window.saveCurrentRegion = async function saveCurrentRegion(opts = {}) {
    const boundingBox = window.getBoundingBox?.();
    if (!boundingBox) {
        showToast('Draw a box on the map first.', 'warning');
        return false;
    }
    const regionName = String(opts.name || '').trim();
    if (!regionName) {
        showToast('Give the region a name.', 'warning');
        return false;
    }
    const bounds = typeof boundingBox.getBounds === 'function' ? boundingBox.getBounds() : boundingBox;
    const regionData = {
        name: regionName,
        label: String(opts.label || '').trim() || undefined,
        north: bounds.getNorth(),
        south: bounds.getSouth(),
        east: bounds.getEast(),
        west: bounds.getWest(),
        // No description: the old "Custom region: <name>" repeated the name in every row.
        parameters: {
            dim: parseInt(document.getElementById('paramDim').value),
            depth_scale: window.appState.demParams.depthScale,
            water_scale: window.appState.demParams.waterScale,
            height: window.appState.demParams.height,
            base: window.appState.demParams.base,
            subtract_water: window.appState.demParams.subtractWater
        }
    };
    try {
        const { data: result, error } = await api.regions.create(regionData);
        if (error) {
            showToast('Could not save the region: ' + (result?.error || result?.detail || error), 'error');
            return false;
        }
        showToast(`Saved "${regionName}"`, 'success');
        await window.loadCoordinates?.();
        // Select it, so the next step (Load DEM ›, or Extrude) is one click away.
        const i = (window.getCoordinatesData?.() || []).findIndex((r) => r.name === regionName);
        if (i >= 0) selectCoordinate(i);
        return true;
    } catch (err) {
        console.error('Error:', err);
        showToast('Could not save the region', 'error');
        return false;
    }
};

// ---------------------------------------------------------------------------
// setupDemSubtabs
// ---------------------------------------------------------------------------

/**
 * Wire click listeners on the DEM strip sub-tab buttons.
 * Also handles the settings panel collapse/expand toggle.
 */
window.setupDemSubtabs = function setupDemSubtabs() {
    const rightPanel = document.getElementById('demRightPanel');
    // Delegate subtab clicks so late-mounted Vue children still work.
    if (rightPanel && rightPanel.dataset.subtabBound !== '1') {
        rightPanel.addEventListener('click', (event) => {
            const btn = event.target.closest?.('[data-subtab]');
            if (!btn || btn.disabled) return;
            window.switchDemSubtab?.(btn.dataset.subtab);
        });
        rightPanel.dataset.subtabBound = '1';
    }

    /**
     * Collapse or expand the right settings panel and restore the terrain canvas.
     */
    function toggleSettingsPanel(forceCollapsed = null) {
        const wrapper = document.getElementById('demRightPanel');
        if (!wrapper) return;
        const collapsed = (typeof forceCollapsed === 'boolean')
            ? forceCollapsed
            : !wrapper.classList.contains('settings-collapsed');
        wrapper.classList.toggle('settings-collapsed', collapsed);

        // A dragged, restored, or auto-clamped panel carries an inline width,
        // and an inline declaration outranks the collapsed rule's width:0, so
        // the panel would stay open as an empty gap with its contents hidden.
        // Stash the width on collapse and put it back on expand. The resize
        // handle goes with it; a 5px col-resize sliver against a closed panel
        // is dead weight.
        if (collapsed) {
            if (wrapper.style.width) wrapper.dataset.expandedWidth = wrapper.style.width;
            wrapper.style.width = '';
        } else if (wrapper.dataset.expandedWidth) {
            wrapper.style.width = wrapper.dataset.expandedWidth;
        }
        document.getElementById('settingsPanelResizeHandle')
            ?.classList.toggle('hidden', collapsed);

        document.getElementById('layersContainer')?.classList.remove('hidden');
        document.getElementById('compareInlineContainer')?.classList.add('hidden');
        document.getElementById('combinedContainer')?.classList.add('hidden');
        document.getElementById('demControlsInner')?.classList.remove('hidden');
        events.emit(EV.STACKED_UPDATE);
        emitStackUpdate();
        _invalidateMapSize();
        window.dispatchEvent(new Event('resize'));
        requestAnimationFrame(() => window._ensureDemViewportSpace?.());
    }

    window.toggleDemSettingsPanel = toggleSettingsPanel;

    // setupDemSubtabs re-runs on every entry into the Edit view so that Vue
    // children mounted after the first pass still get wired. addEventListener
    // does not deduplicate a fresh closure, so binding here unguarded stacked
    // one handler per entry, and with an even number of them a single click
    // toggled the panel shut and open again: the reopen tab looked dead on a
    // fresh session and alive after a layer load, purely on parity. Guard each
    // element with a dataset flag, and give every button whose intent is fixed
    // an explicit boolean so it stays correct even if one ever slips through.
    const bindSettingsToggle = (id, handler) => {
        const el = document.getElementById(id);
        if (!el || el.dataset.settingsToggleBound === '1') return;
        el.addEventListener('click', handler);
        el.dataset.settingsToggleBound = '1';
    };

    // The bbox bar hover-reveals; clicking its handle pins it open so that a
    // user reading coordinates does not lose them to a stray mouse move.
    bindSettingsToggle('demInfoHandle', () => {
        const bar = document.getElementById('demInfoBar');
        if (!bar) return;
        const pinned = bar.classList.toggle('dem-info-pinned');
        document.getElementById('demInfoHandle')
            ?.setAttribute('aria-expanded', String(pinned));
    });

    bindSettingsToggle('settingsExternalBtn', () => toggleSettingsPanel());
    bindSettingsToggle('settingsHideBtn', () => toggleSettingsPanel(true));
    bindSettingsToggle('settingsCollapsedTab', () => toggleSettingsPanel(false));

    // Keep DEM viewport usable when side panels consume too much width.
    window._ensureDemViewportSpace = function _ensureDemViewportSpace() {
        const demContainer = document.getElementById('demContainer');
        const center = document.querySelector('.dem-image-section');
        if (!demContainer || !center) return;
        if (demContainer.classList.contains('hidden')) return;

        const minCenter = window.innerWidth <= 1200 ? 180 : 280;
        const centerW = center.getBoundingClientRect().width;
        if (centerW >= minCenter) return;

        // First recovery step: collapse the city buildings table if it is open.
        const cityCollapsed = window.isCityBuildingsPanelCollapsed?.() ?? true;
        if (!cityCollapsed && typeof window.toggleCityBuildingsPanel === 'function') {
            window.toggleCityBuildingsPanel();
        }

        const centerW2 = center.getBoundingClientRect().width;
        if (centerW2 >= minCenter) return;

        // Second recovery step: clamp settings width so center gets breathing room.
        const right = document.getElementById('demRightPanel');
        if (!right || right.classList.contains('settings-collapsed')) return;

        const cityCollapsedTabW = document.getElementById('cityTableCollapsedTab')?.getBoundingClientRect().width || 0;
        const settingsHandleW = document.getElementById('settingsPanelResizeHandle')?.getBoundingClientRect().width || 0;
        // Collapsed (#layersHideBtn), the Layers panel is only its reopen tab, so this is the tab's width.
        const layersPanelW = document.getElementById('editLayersPanel')?.getBoundingClientRect().width || 0;
        const targetMax = Math.max(220, demContainer.clientWidth - minCenter - cityCollapsedTabW - settingsHandleW - layersPanelW);
        const currentW = right.getBoundingClientRect().width;
        right.style.width = `${Math.max(220, Math.min(currentW, targetMax))}px`;

        if (center.getBoundingClientRect().width < (minCenter - 20)) {
            window.toggleDemSettingsPanel?.(true);
        }
    };

    if (!window.appState._demViewportGuardBound) {
        window.addEventListener('resize', () => window._ensureDemViewportSpace?.());
        window.appState._demViewportGuardBound = true;
    }

    // Recovery guard: if all render panes are hidden, force a safe default subtab.
    requestAnimationFrame(() => {
        const layersHidden = document.getElementById('layersContainer')?.classList.contains('hidden') ?? true;
        const compareHidden = document.getElementById('compareInlineContainer')?.classList.contains('hidden') ?? true;
        const combinedHidden = document.getElementById('combinedContainer')?.classList.contains('hidden') ?? true;
        if (layersHidden && compareHidden && combinedHidden) {
            window.switchDemSubtab?.(window.appState?.activeDemSubtab || 'layers');
        }
        window._ensureDemViewportSpace?.();
    });
};

// ---------------------------------------------------------------------------
// switchDemSubtab
// ---------------------------------------------------------------------------

/**
 * Switch the active DEM sub-tab, showing/hiding the appropriate container.
 * @param {'dem'|'water'|'landcover'|'combined'|'satellite'|'cities'|'compare'} subtab
 */
window.switchDemSubtab = function switchDemSubtab(subtab) {
    window.appState.activeDemSubtab = subtab;

    // Update active state on strip buttons
    document.querySelectorAll('#demRightPanel [data-subtab]').forEach(t => {
        t.classList.toggle('active', t.dataset.subtab === subtab);
    });

    // Hide all containers, restore settings form
    document.getElementById('layersContainer')?.classList.add('hidden');
    document.getElementById('compareInlineContainer')?.classList.add('hidden');
    document.getElementById('combinedContainer')?.classList.add('hidden');
    document.getElementById('demControlsInner')?.classList.remove('hidden');

    // Show selected container
    switch (subtab) {
        case 'dem':
            document.getElementById('layersContainer')?.classList.remove('hidden');
            events.emit(EV.STACKED_UPDATE);
            break;
        case 'layers':
            document.getElementById('layersContainer')?.classList.remove('hidden');
            events.emit(EV.STACKED_UPDATE);
            break;
        case 'combined':
            document.getElementById('combinedContainer')?.classList.remove('hidden');
            break;
        case 'compare':
            document.getElementById('compareInlineContainer')?.classList.remove('hidden');
            updateCompareCanvases();
            break;
        default:
            // Default: show layers stack
            document.getElementById('layersContainer')?.classList.remove('hidden');
            events.emit(EV.STACKED_UPDATE);
            break;
    }

    requestAnimationFrame(() => window._ensureDemViewportSpace?.());
};
