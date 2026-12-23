<template>
  <!-- DEM/Edit view — IMPORTANT: never use v-if on canvas elements; use hidden class only -->
  <div id="demContainer" class="dem-container hidden">
    <!-- Layers of the print (F-DESIGN): replaces the region list on this page; the header's
         region pill goes back to Explore to switch regions. -->
    <EditLayersPanel />
    <div class="dem-image-section">

      <!-- Empty state when no DEM loaded -->
      <div id="demEmptyState" class="dem-empty-state">
        <span class="dem-empty-state-icon">🏔️</span>
        <span>Select a region, then load terrain data to begin</span>
        <button id="emptyStateLoadBtn" class="btn btn-primary empty-state-load-btn" title="Load terrain elevation data for the selected region">
          ↺ Load DEM
        </button>
      </div>

      <!-- Stacked Layers View (napari-style) with axis labels -->
      <div class="layers-container hidden" id="layersContainer">
        <div class="layers-main">
          <div class="layers-with-axes">
            <div class="layers-y-axis" id="layersYAxis"></div>
            <div class="layers-stack-wrapper">
              <div class="layers-stack" id="layersStack">
                <!-- Hidden source buffers — written to by layer renderers, never displayed directly -->
                <canvas class="layer-canvas hidden" id="layerDemCanvas"></canvas>
                <canvas class="layer-canvas hidden" id="layerWaterCanvas"></canvas>
                <canvas class="layer-canvas hidden" id="layerSatCanvas"></canvas>
                <canvas class="layer-canvas hidden" id="layerSatImgCanvas"></canvas>
                <canvas class="layer-canvas hidden" id="layerCityRasterCanvas"></canvas>
                <canvas class="layer-canvas hidden" id="layerCompositeDemCanvas"></canvas>
                <canvas class="layer-canvas hidden" id="layerHydroCanvas"></canvas>
                <canvas class="layer-canvas hidden" id="layerTrailsCanvas"></canvas>
                <!-- Single display canvas — shows the active view mode -->
                <canvas class="layer-canvas" id="stackViewCanvas"></canvas>
                <!-- Layers ordered above the buildings (.osm-overlay, z-index 10) draw here -->
                <canvas class="layer-canvas layer-top-overlay" id="stackViewCanvasTop" aria-hidden="true"></canvas>
                <!-- River lines (modules/layers/river-lines.js): screen space like the grid,
                     drawn only while #hydroShowLines is on -->
                <canvas class="layer-canvas river-lines-overlay" id="riverLinesCanvas" aria-hidden="true"></canvas>
                <!-- Grid overlay — always on top, exempt from zoom transform -->
                <canvas class="layer-canvas layer-grid-overlay" id="layerGridCanvas"></canvas>
                <!-- Projection preview: shown while a new projection's layers load
                     (modules/events/event-listeners-map.js, modules/dem/projection-preview.js) -->
                <div id="projectionPreviewStatus" class="map-status-pill hidden" role="status" aria-live="polite">
                  <span class="map-status-spin" aria-hidden="true"></span>Preview · loading layers…
                </div>
              </div>
              <div class="layers-x-axis" id="layersXAxis"></div>
            </div>
            <!-- Rotate the view (display only); outside #layersStack so it never turns -->
            <ViewRotateControl />
          </div>
        </div>
      </div>

      <!-- Compare View (inline) -->
      <div class="compare-inline-container hidden" id="compareInlineContainer">
        <div class="compare-inline-panels">
          <div class="compare-inline-panel">
            <div class="compare-inline-header">
              <select id="compareInlineLeft" class="compare-inline-select">
                <option value="dem">DEM (Elevation)</option>
                <option value="water">Water Mask</option>
                <option value="sat">Satellite / Land Cover</option>
                <option value="combined">Combined</option>
              </select>
            </div>
            <canvas id="compareInlineLeftCanvas" class="compare-inline-canvas"></canvas>
          </div>
          <div class="compare-inline-panel">
            <div class="compare-inline-header">
              <select id="compareInlineRight" class="compare-inline-select">
                <option value="dem">DEM (Elevation)</option>
                <option value="water">Water Mask</option>
                <option value="sat" selected>Satellite / Land Cover</option>
                <option value="combined">Combined</option>
              </select>
            </div>
            <canvas id="compareInlineRightCanvas" class="compare-inline-canvas"></canvas>
          </div>
        </div>
      </div>

      <!-- Hidden containers for legacy compatibility -->
      <div class="dem-image-container hidden" id="demSubtabContent">
        <div id="demImage"></div>
      </div>
      <div class="water-mask-container hidden" id="waterMaskContainer">
        <div id="waterMaskImage"></div>
        <div id="waterMaskStats" class="water-mask-stats"></div>
      </div>
      <div class="satellite-container hidden" id="satelliteContainer">
        <div id="satelliteImage"></div>
      </div>
      <div class="combined-container hidden" id="combinedContainer">
        <div id="combinedImage"></div>
      </div>
      <div class="dem-landuse-container hidden">
        <div id="demLanduse"></div>
      </div>

      <!-- BBox editor + colorbar. Overlays the bottom of the stack and
           slides up on hover, focus or a click on the handle. -->
      <div class="dem-info" id="demInfoBar">
        <!-- Area strip (mockup 01): one line, always visible: the area, then the colour bar.
             Opens upwards to the box edit (N/S/E/W, Reload, Map, Save) on hover, focus or a click. -->
        <div class="area-line">
          <button type="button" id="demInfoHandle" class="dem-info-handle"
                  aria-controls="bboxEditor" aria-expanded="false"
                  title="Bounding box: click to keep it open">
            <span class="area-caret" aria-hidden="true">▴</span> Area<template v-if="areaText"> · {{ areaText }}</template>
          </button>
          <span class="area-spacer"></span>
          <span id="bboxElevMin" class="bbox-elev-range bbox-elev-min"></span>
          <div id="colorbar" class="bbox-colorbar" title="Elevation colorbar"></div>
          <span id="bboxElevRange" class="bbox-elev-range"></span>
          <button id="settingsExternalBtn" class="bbox-settings-btn" aria-label="Toggle settings panel" title="Toggle settings panel">⚙</button>
        </div>
        <div class="bbox-editor" id="bboxEditor">
          <div class="bbox-coords-grid">
            <div class="bbox-coord-cell">
              <label class="bbox-lbl" for="bboxNorth">N</label>
              <input type="number" id="bboxNorth" class="bbox-input" step="0.01" min="-90" max="90" placeholder="North" title="Northern boundary">
            </div>
            <div class="bbox-coord-cell">
              <label class="bbox-lbl" for="bboxSouth">S</label>
              <input type="number" id="bboxSouth" class="bbox-input" step="0.01" min="-90" max="90" placeholder="South" title="Southern boundary">
            </div>
            <div class="bbox-coord-cell">
              <label class="bbox-lbl" for="bboxEast">E</label>
              <input type="number" id="bboxEast" class="bbox-input" step="0.01" min="-180" max="180" placeholder="East" title="Eastern boundary">
            </div>
            <div class="bbox-coord-cell">
              <label class="bbox-lbl" for="bboxWest">W</label>
              <input type="number" id="bboxWest" class="bbox-input" step="0.01" min="-180" max="180" placeholder="West" title="Western boundary">
            </div>
          </div>
          <div class="bbox-action-row">
            <button id="bboxReloadBtn"     class="bbox-reload-btn" title="Reload layers">↺ Reload</button>
            <button id="editBboxOnMapBtn"  class="bbox-reload-btn bbox-map-btn" title="Drag-edit bbox on mini-map">🗺 Map</button>
            <button id="saveBboxBtn"       class="bbox-reload-btn bbox-save-btn" title="Save bbox to region">💾 Save</button>
          </div>
        </div>
        <!-- Inline mini-map for drag-editing the bounding box -->
        <div id="bboxMiniMap" class="bbox-mini-map hidden"></div>
      </div>
    </div>

    <!-- City Buildings panel (left of settings panel) -->
    <CityBuildingsPanel />

    <!-- Stage 4: DEM Settings Panel rendered directly (not teleported — avoids timing issues) -->
    <DemSettingsPanel />
  </div>
</template>
<script setup lang="ts">
import DemSettingsPanel from '../dem/DemSettingsPanel.vue';
import CityBuildingsPanel from '../dem/CityBuildingsPanel.vue';
import EditLayersPanel from '../dem/EditLayersPanel.vue';
import { onBeforeUnmount, onMounted, ref } from 'vue';

// The Area strip's size, from the box inputs the modules fill (N/S/E/W by id).
const areaText = ref('');
function readArea() {
  const g = (id: string) => parseFloat((document.getElementById(id) as HTMLInputElement | null)?.value ?? '');
  const n = g('bboxNorth'), s = g('bboxSouth'), e = g('bboxEast'), w = g('bboxWest');
  if ([n, s, e, w].some((x) => Number.isNaN(x))) { areaText.value = ''; return; }
  const h = Math.abs(n - s) * 111.32;
  const wd = Math.abs(e - w) * 111.32 * Math.cos(((n + s) / 2) * Math.PI / 180);
  areaText.value = `${wd.toFixed(1)} × ${h.toFixed(1)} km`;
}
let timer: number | undefined;
onMounted(() => { readArea(); timer = window.setInterval(readArea, 1000); document.addEventListener('input', readArea, true); });
onBeforeUnmount(() => { clearInterval(timer); document.removeEventListener('input', readArea, true); });
import ViewRotateControl from '../dem/ViewRotateControl.vue';
// All canvas elements are never conditionally unmounted — JS modules hold direct refs
</script>
