/**
 * test-hooks.js — the one module that assigns test-facing names on window (F-GLOBALS step 3).
 *
 * Playwright (tests/e2e) drives the page through these names, and app modules that have not
 * moved to imports yet still read them as window.X (those readers are removed by the later
 * F-GLOBALS steps; the name then stays here only if a test uses it).
 * One comment per name: which test uses it.
 */
import { selectCoordinate } from '../regions/regions.js';
import { _updateCitiesLoadButton } from '../layers/city-render.js';
import { loadWaterMask, renderCombinedView } from '../layers/water-mask.js';
import { clearAllLayerBuffers } from '../layers/stacked-layers.js';
import { _scheduleRebuild } from '../export/model-viewer.js';
import { renderDEMCanvas } from '../dem/dem-main.js';
import { CITY_MAX_DIAG_KM } from './constants.js';
import { EV, events } from './events.js';

// tests/e2e/test_region_workflows.py, test_workflow_paths.py, test_mesh_import.py
window.getCoordinatesData = () => window.appState.coordinatesData;
// tests/e2e/test_export_pipeline.py, test_region_workflows.py, test_mesh_import.py, screens.py
window.selectCoordinate = selectCoordinate;
// tests/e2e/test_ui_correctness.py
window._updateCitiesLoadButton = _updateCitiesLoadButton;
// tests/e2e/test_interactions.py
window.loadWaterMask = loadWaterMask;
// tests/e2e/test_interactions.py
window.renderCombinedView = renderCombinedView;
// tests/js/stackedLayersCanvas.test.js imports the module directly; kept for e2e probing
window.clearAllLayerBuffers = clearAllLayerBuffers;
// tests/js/cutState.test.js, tests/js/renderDemCanvas.test.js stub it; rebuild trigger for e2e
window._modelViewerAutoRebuild = _scheduleRebuild;
// tests/js/renderDemCanvas.test.js imports the function directly; e2e screens render through it
window.renderDEMCanvas = renderDEMCanvas;
// tests/e2e/test_ui_correctness.py (city size gate reads the shared constant)
window.CITY_MAX_DIAG_KM = CITY_MAX_DIAG_KM;
// tests/e2e/test_interactions.py (layer rail drives the map): how many times the stacked layers
// were told to redraw. Read-only counter; the rail's emit must raise it.
window.__stackedUpdateCount = 0;
events.on(EV.STACKED_UPDATE, () => { window.__stackedUpdateCount += 1; });
