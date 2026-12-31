/**
 * modules/event-listeners.js
 * ==========================
 * Orchestrator: wires all UI event listeners by calling domain modules.
 *
 * Domain modules (loaded before this file):
 *   event-listeners-map.js     — map, DEM, terrain overlays, draw tool, bbox
 *   event-listeners-export.js  — model export, city, puzzle, 3D viewer
 *   event-listeners-ui.js      — resizable panel, JSON toggle, sidebar edit view
 *   keyboard-shortcuts.js      — global keyboard shortcuts
 *
 * Exposes on window:
 *   setupEventListeners()
 */

// Named so addEventListener deduplicates if setupEventListeners is called more than once
import { toggleCollapsible } from '../core/ui-helpers.js';
import { enableStackedZoomPan } from '../layers/stacked-layers.js';
import { clearWaterHydrology, loadWaterHydrology } from '../layers/water-hydrology-combined.js';
import { clearTrails, loadTrails, refreshTrailsCategories } from '../layers/trails-overlay.js';
import { setupStackedLayers, setupAutoReload } from '../ui/app-setup.js';
import { initCurveEditor } from '../ui/curve-editor.js';
import { setupKeyboardShortcuts } from '../ui/keyboard-shortcuts.js';
import { initPresetProfiles } from '../ui/presets.js';
import { switchView } from '../ui/view-management.js';
import { _setupModelExportListeners, _setupCityAndExportListeners } from './event-listeners-export.js';
import { _setupMapAndDemListeners, _setupBboxListeners } from './event-listeners-map.js';
import { _setupResizablePanel, _setupSettingsJsonToggle } from './event-listeners-ui.js';
function _onCollapsibleClick(e) {
    const header = e.target.closest('.collapsible-header');
    if (header) toggleCollapsible(header);
}

let _listenersWired = false;
export function setupEventListeners() {
    if (_listenersWired) return;
    _listenersWired = true;
    // Tab buttons
    document.querySelectorAll('.tab').forEach(tab => {
        tab.addEventListener('click', () => switchView(tab.dataset.view));
    });

    // Collapsible section headers — event delegation replaces inline onclick="toggleCollapsible(this)"
    document.addEventListener('click', _onCollapsibleClick);

    // Control buttons

    _setupBboxListeners();

    // sidebarToggleBtn is handled by the Vue SidebarPanel component's @click="cycleSidebar"
    // bboxVisToggleBtn is handled by SidebarPanel.vue's @click="toggleBboxVis"; a
    // second listener here toggled twice per click, so the button did nothing.

    _setupModelExportListeners();
    _setupMapAndDemListeners();

    setupAutoReload();
    setupStackedLayers();
    setupKeyboardShortcuts();

    _setupResizablePanel();

    initCurveEditor();
    initPresetProfiles();
    enableStackedZoomPan();

    _setupSettingsJsonToggle();
    _setupCityAndExportListeners();

    // Combined Water + Hydrology section
    document.getElementById('loadWaterHydrologyBtn')?.addEventListener('click', () => loadWaterHydrology());
    document.getElementById('clearWaterHydrologyBtn')?.addEventListener('click', () => clearWaterHydrology());
    // Min order and Width x apply to both river sources (Natural Earth gets a
    // pseudo order), so #hydroSource no longer hides them.

    // Trails section. Only the two buttons here are fetch controls; everything
    // below repaints from the retained payload rather than refetching, since one
    // response already carries both categories, the area masks, and the piste
    // grades. Those controls live in the Trails Display view section.
    document.getElementById('loadTrailsBtn')?.addEventListener('click', () => loadTrails());
    document.getElementById('clearTrailsBtn')?.addEventListener('click', () => clearTrails());
    for (const id of ['trailsShowSki', 'trailsShowHiking', 'trailsShowAreas',
                      'trailsColorByDifficulty']) {
        document.getElementById(id)?.addEventListener(
            'change', () => refreshTrailsCategories());
    }
    // Colour pickers fire `input` continuously while dragging; the repaint is a
    // canvas rewrite of a grid already in memory, so it keeps up.
    for (const id of ['trailsSkiColor', 'trailsHikingColor']) {
        document.getElementById(id)?.addEventListener(
            'input', () => refreshTrailsCategories());
    }
}
