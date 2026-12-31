/**
 * test-hooks.js — the one module that assigns test-facing names on window (F-GLOBALS step 3).
 *
 * Playwright (tests/e2e) and the screenshot scripts drive the page through these names; app code
 * never reads them (scripts/check-window-reads.mjs fails if it does). A name stays here only while
 * a test or script uses it: one comment per name says which.
 */
import { selectCoordinate } from '../../vue/composables/useRegionSelection';
import { _updateCitiesLoadButton } from '../layers/city-render.js';
import { loadWaterMask, renderCombinedView } from '../layers/water-mask.js';
import { CITY_MAX_DIAG_KM } from './constants.js';
import { haversineDiagKm } from './number-utils.js';
import { EV, events } from './events.js';
import { useUiModeStore } from '../../vue/stores/uiMode';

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
// tests/e2e/test_ui_correctness.py (the city size gate is built on it)
window.haversineDiagKm = haversineDiagKm;
// tests/e2e/test_ui_correctness.py (city size gate reads the shared constant)
window.CITY_MAX_DIAG_KM = CITY_MAX_DIAG_KM;
// tests/e2e/test_interactions.py (layer rail drives the map): how many times the stacked layers
// were told to redraw. Read-only counter; the rail's emit must raise it.
window.__stackedUpdateCount = 0;
events.on(EV.STACKED_UPDATE, () => { window.__stackedUpdateCount += 1; });
// Screenshot and SOP scripts (docs/issues.md): show every section of a page (or all pages) without clicking.
window.setUiTools = (on, page) => useUiModeStore().setAll(on, page);
