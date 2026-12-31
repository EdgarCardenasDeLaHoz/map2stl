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
        <button id="emptyStateLoadBtn" class="btn btn-primary empty-state-load-btn" @click="reloadFromInputs" title="Load terrain elevation data for the selected region">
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
      <CompareView />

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
        <BboxPanel />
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
import BboxPanel from './BboxPanel.vue';
import CompareView from './CompareView.vue';
import { computed } from 'vue';
import { bboxNumbers } from '../../lib/map/bbox-fields';
import { reloadFromInputs } from '../../composables/useBboxEditor';

// The Area strip's size, from the box fields (lib/map/bbox-fields.ts).
const areaText = computed(() => {
  const { n, s, e, w } = bboxNumbers();
  if ([n, s, e, w].some((x) => Number.isNaN(x))) return '';
  const h = Math.abs(n - s) * 111.32;
  const wd = Math.abs(e - w) * 111.32 * Math.cos(((n + s) / 2) * Math.PI / 180);
  return `${wd.toFixed(1)} × ${h.toFixed(1)} km`;
});
import ViewRotateControl from '../dem/ViewRotateControl.vue';
// All canvas elements are never conditionally unmounted — JS modules hold direct refs
</script>
