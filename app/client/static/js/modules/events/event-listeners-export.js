/**
 * modules/event-listeners-export.js
 *
 * Model export (STL/OBJ/3MF/cross-section) and city/puzzle/viewer listeners.
 *
 * Exposes on window:
 *   window._setupModelExportListeners()
 *   window._setupCityAndExportListeners()
 */
import { reloadBuildingsForRoofShapes } from '../layers/city-detail.js';
import { showToast } from '../core/ui-helpers.js';
import { updatePrintDimensions } from '../dem/dem-main.js';
import { _invalidateCityCache, clearCityOverlay, enhanceBuildingHeights, loadCityData } from '../layers/city-overlay.js';
import { renderCityOnDEM, renderCityOverlay } from '../layers/city-render.js';
import { downloadSTL, downloadModel, downloadCrossSection, downloadFitTest, exportCityModel, exportPuzzle } from '../export/export-handlers.js';
import { refreshCityLayers } from '../export/viewer/city.js';
import { updateBedOutline } from '../export/viewer/overlays.js';
import { updatePuzzlePreview } from '../export/viewer/pieces.js';
import { _rebuildColors as rebuildViewerColors, setViewerNormals, setViewerWireframe } from '../export/viewer/colors.js';
import { resetViewerCamera } from '../export/viewer/camera.js';
import { setViewerAutoRotate } from '../export/model-viewer.js';
import { syncSelectedCityBuilding, hideCityBuildingsPanel } from '../core/vue-bridge.js';

export function _setupModelExportListeners() {
    // Generate / Preview buttons removed — model auto-rebuilds via
    // _modelViewerAutoRebuild() (see model-viewer.js).
    document.getElementById('downloadSTLBtn')?.addEventListener('click', () => downloadSTL());
    document.getElementById('downloadOBJBtn')?.addEventListener('click', () => downloadModel('obj'));
    document.getElementById('download3MFBtn')?.addEventListener('click', () => downloadModel('3mf'));

    ['mmPerPixel', 'exportModelHeight', 'exportBaseHeight'].forEach(id => {
        document.getElementById(id)?.addEventListener('change', () => updatePrintDimensions());
    });
    const bedSel = document.getElementById('bedSizeSelect');
    if (bedSel) {
        // #bedCustomRow is shown by ModelContainer.vue from the select's value (v-show):
        // toggling it here missed a saved "Custom…" restored before this listener attached.
        bedSel.addEventListener('change', () => {
            updatePrintDimensions();
            updateBedOutline();
        });
    }
    ['bedCustomW', 'bedCustomH'].forEach(id => {
        document.getElementById(id)?.addEventListener('input', () => {
            updatePrintDimensions();
            updateBedOutline();
        });
    });

    // Contours and engrave-label toggle handlers are now wired in event-listeners-map.js
    // alongside the other exportContours/exportEngraveLabel listeners

    const _setMidVal = () => {
        const axis = document.getElementById('crossSectionAxis')?.value || 'lat';
        const r = window.appState?.selectedRegion;
        if (!r) { showToast('Select a region first', 'warning'); return; }
        const mid = axis === 'lat'
            ? ((r.north + r.south) / 2).toFixed(4)
            : ((r.east + r.west) / 2).toFixed(4);
        const el = document.getElementById('crossSectionValue');
        if (el) el.value = mid;
    };
    document.getElementById('crossSectionMidBtn')?.addEventListener('click', _setMidVal);
    document.getElementById('crossSectionAxis')?.addEventListener('change', () => {
        const el = document.getElementById('crossSectionValue');
        if (el && !el.value) _setMidVal();
    });
    document.getElementById('downloadCrossSectionBtn')
        ?.addEventListener('click', () => downloadCrossSection());
}

export function _setupCityAndExportListeners() {
    document.getElementById('loadCityDataBtn')?.addEventListener('click', () => loadCityData());
    document.getElementById('cityRoofShapes')
        ?.addEventListener('change', () => reloadBuildingsForRoofShapes({ appState: window.appState, loadCityData }));
    document.getElementById('clearCityDataBtn')?.addEventListener('click', () => clearCityOverlay());
    document.getElementById('enhanceHeightsBtn')?.addEventListener('click', () => enhanceBuildingHeights());

    ['cityLayerBuildings', 'cityLayerRoads', 'cityLayerWaterways'].forEach(id => {
        const toggle = document.getElementById(id);
        if (toggle) toggle.addEventListener('change', () => {
            if (id === 'cityLayerBuildings' && !toggle.checked) {
                hideCityBuildingsPanel();
                window.appState.selectedCityBuildingIndex = null;
                syncSelectedCityBuilding(null);
            }
            _invalidateCityCache();
            renderCityOverlay();
            renderCityOnDEM();
        });
    });
    ['layerBuildingsColor', 'layerRoadsColor', 'layerWaterwaysColor'].forEach(id => {
        const swatch = document.getElementById(id);
        if (swatch) swatch.addEventListener('input', () => {
            _invalidateCityCache();
            renderCityOverlay();
            renderCityOnDEM();
        });
    });
    // "Colour buildings by" (#cityColormap; 'inherit' follows #demColormap) recolours the
    // Edit-map buildings (city-overlay.js::_buildingPalette).
    ['cityColormap', 'demColormap'].forEach(id => {
        document.getElementById(id)?.addEventListener('change', () => {
            if (id === 'demColormap' && document.getElementById('cityColormap')?.value !== 'inherit') return;
            _invalidateCityCache();
            renderCityOverlay();
            renderCityOnDEM();
        });
    });
    // cityRoadWidth removed — road canvas width is now a fixed default; road_depression_m is for 3D export

    document.getElementById('exportCityBtn')?.addEventListener('click', () => exportCityModel());

    // Knob, clearance and plate options apply to both puzzles, so the Puzzle details
    // card always shows them (no longer hidden while the terrain puzzle is off).
    document.getElementById('puzzleEnabled')
        ?.addEventListener('change', () => updatePuzzlePreview());
    // Every field that changes the drawn cut lines, the knob outline and the clearance
    // gap included (they were missing, so the preview kept the old shape).
    ['splitCols', 'splitRows', 'splitKnobWidth', 'splitKnobDepth', 'splitClearance', 'cityPieceMm']
        .forEach(id => {
            document.getElementById(id)?.addEventListener('input', () => updatePuzzlePreview());
        });
    ['splitKnobShape', 'splitTabsPerEdge'].forEach(id => {
        document.getElementById(id)
            ?.addEventListener('change', () => updatePuzzlePreview());
    });
    document.getElementById('cityPuzzleEnabled')
        ?.addEventListener('change', () => updatePuzzlePreview());

    // City Model layer table (ModelContainer.vue: cityLayer_<id>_enabled / _value / _mode).
    // Delegated because the rows are a Vue v-for; refreshCityLayers (model-viewer.js)
    // debounces, so a checkbox firing both input and change rebuilds once.
    const cityLayerControl = /^cityLayer_.+_(enabled|value|mode)$/;
    ['input', 'change'].forEach(type => document.addEventListener(type, e => {
        if (cityLayerControl.test(e.target?.id || '')) refreshCityLayers();
    }));

    // setViewerWireframe (model-viewer.js) covers every mesh in the scene and requests
    // a render; flipping terrainMesh's material alone left the view unchanged until
    // the next camera move, and city meshes never changed.
    document.getElementById('viewerWireframe')?.addEventListener('change', e => {
        setViewerWireframe(e.target.checked);
    });
    document.getElementById('viewerAutoRotate')?.addEventListener('change', e => {
        setViewerAutoRotate(e.target.checked);
    });
    document.getElementById('viewerColormap')?.addEventListener('change', e => {
        rebuildViewerColors(e.target.value);
    });
    document.getElementById('viewerResetCamera')?.addEventListener('click', () => {
        resetViewerCamera();
    });
    document.getElementById('viewerNormals')?.addEventListener('change', e => {
        setViewerNormals(e.target.checked);
    });

    document.getElementById('exportPuzzle3MFBtn')
        ?.addEventListener('click', () => exportPuzzle());
    document.getElementById('puzzleFitTestBtn')
        ?.addEventListener('click', () => downloadFitTest());
}
