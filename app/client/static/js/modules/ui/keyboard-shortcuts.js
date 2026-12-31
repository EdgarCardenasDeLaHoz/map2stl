/**
 * modules/keyboard-shortcuts.js
 *
 * Global keyboard shortcuts:
 *   Ctrl+1/2/3    — switch to the Explore / Edit / Extrude tabs
 *   Ctrl+S        — save region
 *   Ctrl+R        — reload layers
 *   Escape        — clear all bounding boxes
 *   (Arrow Up/Down are handled by the region list rows, not here)
 *
 * Exposes on window:
 *   setupKeyboardShortcuts()
 */

import { newRegion } from '../../vue/composables/useNewRegionDraw';
import { showToast } from '../core/ui-helpers.js';
import { loadAllLayers } from './app-setup.js';
import { switchView } from './view-management.js';
export function setupKeyboardShortcuts() {
    document.addEventListener('keydown', (e) => {
        if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA') return;

        if (e.ctrlKey || e.metaKey) {
            switch (e.key) {
                // One shortcut per header tab (MainHeader.vue data-view), in
                // tab order. There is no Globe tab (the globe is an overlay
                // toggled from the map), so it has no shortcut.
                case '1':
                    e.preventDefault();
                    switchView('map');
                    showToast('Explore (Ctrl+1)', 'info');
                    break;
                case '2':
                    e.preventDefault();
                    switchView('dem');
                    showToast('Edit (Ctrl+2)', 'info');
                    break;
                case '3':
                    e.preventDefault();
                    switchView('model');
                    showToast('Extrude (Ctrl+3)', 'info');
                    break;
                case 's': case 'S':
                    e.preventDefault();
                    // Saves a new region being named; region settings save themselves.
                    newRegion.requestSave();
                    break;
                case 'r': case 'R':
                    e.preventDefault();
                    if (window.appState.selectedRegion) loadAllLayers();
                    break;
            }
        }

        if (e.key === 'Escape') {
            // Cancels drawing or a new region. It used to clear every region box from the
            // map, even when pressed only to stop drawing (roadmap UI item 3, fixed 2026-10-02).
            if (newRegion && newRegion.phase !== 'idle') newRegion.cancel();
        }

        // No global ↑/↓: the region list rows move focus themselves (RegionList.vue). A
        // page-wide handler looked up a missing #coordinateList, threw, and stopped
        // arrow-key scrolling everywhere (removed 2026-10-01).
    });
}
