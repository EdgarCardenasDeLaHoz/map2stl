<template>
  <!-- ═══ MORE ═══ -->
  <!-- One row per optional section; the open one shows right under its row (v-show, so every
       id stays in the DOM). One open at a time: stores/uiMode.ts::openOnly. -->
  <section v-show="panelMode === 'model'" class="mcard mgroup">
    <div class="mcap">More</div>

    <button type="button" class="grow grow-btn" :aria-expanded="ui.shows('vertical')" @click="toggleMore('vertical')">
      <span class="lbl"><span class="ic">↕</span><span class="mname">Vertical &amp; surface</span></span>
      <span class="chev">{{ ui.shows('vertical') ? '⌄' : '›' }}</span>
    </button>
    <div v-show="ui.shows('vertical')" class="msection">
      <div class="param-grid">
        <label for="mmPerPixel" title="Horizontal scale: millimetres per DEM pixel. Max size above sets it.">Resolution (mm/px)</label>
        <!-- Ranges come from FIELD_RANGE, which the Max size and Height sliders share. -->
        <input type="number" id="mmPerPixel" value="1.0" :min="FIELD_RANGE.mmPerPx.min" :max="FIELD_RANGE.mmPerPx.max" step="0.01" class="ctrl-input-sm">

        <label for="exportExaggeration" title="Vertical exaggeration multiplier (1 = true scale). Height above sets it.">Exaggeration</label>
        <input type="number" id="exportExaggeration" value="1.0" :step="FIELD_RANGE.exaggeration.step" :min="FIELD_RANGE.exaggeration.min" :max="FIELD_RANGE.exaggeration.max" class="ctrl-input-sm">

        <label for="exportModelHeight" title="Relief height in mm when the vertical scale is Fit (and Auto on regions over 20 km diagonal).">Fit height (mm)</label>
        <input type="number" id="exportModelHeight" value="20" :min="FIELD_RANGE.fitHeight.min" :max="FIELD_RANGE.fitHeight.max" :step="FIELD_RANGE.fitHeight.step" class="ctrl-input-sm">

        <label for="exportZMode" title="Auto: true scale x exaggeration when the region diagonal is under 20 km (buildings and terrain share it), otherwise the relief is fitted to Fit height.">Vertical</label>
        <select id="exportZMode" class="ctrl-input-sm" style="width:auto;">
          <option value="auto" selected>Auto</option>
          <option value="true">True scale × exag.</option>
          <option value="fit">Fit to height</option>
        </select>

        <label for="exportMedian" title="Median filter on the DEM: removes the blocky steps of an upsampled DEM.">Smoothing</label>
        <select id="exportMedian" class="ctrl-input-sm" style="width:auto;">
          <option value="0">Off</option>
          <option value="3" selected>3×3 median</option>
          <option value="5">5×5 median</option>
        </select>
      </div>
      <div class="mchecks">
        <label title="Clamp all ocean surfaces to z=0 (prevents deep-trench artefacts).">
          <input type="checkbox" id="exportSeaLevelCap"> Sea-level cap
        </label>
        <label title="Render the full solid mesh (walls + floor) — matches what export will produce. Slower.">
          <input type="checkbox" id="viewerSolidPreview" checked> Solid mesh
        </label>
      </div>
      <!-- Footprint / scale / peak / bed-fit readouts and the bed optimizer, written
           by dem-main.js (updatePrintDimensions). -->
      <div id="printDimensions" class="print-dimensions-panel hidden">
        <div class="dim-row"><span class="dim-label">Real area:</span><span id="dimRealArea">—</span></div>
        <div class="dim-row"><span class="dim-label">Footprint:</span><span id="dimFootprint">—</span></div>
        <div class="dim-row"><span class="dim-label">Scale:</span><span id="dimScale">—</span></div>
        <div class="dim-row"><span class="dim-label">Peak height:</span><span id="dimHeight">—</span></div>
        <div class="dim-row" id="dimBedFitRow"><span class="dim-label">Bed fit:</span><span id="dimBedFitText">—</span></div>
        <div id="bedOptimizerResult" class="mhint"></div>
      </div>
    </div>

    <button type="button" class="grow grow-btn" :aria-expanded="ui.shows('engraving')" @click="toggleMore('engraving')">
      <span class="lbl"><span class="ic">🖋</span><span class="mname">Engraving &amp; contours</span></span>
      <span class="chev">{{ ui.shows('engraving') ? '⌄' : '›' }}</span>
    </button>
    <div v-show="ui.shows('engraving')" class="msection">
      <div class="mchecks">
        <label title="Engrave region name into the base.">
          <input type="checkbox" id="exportEngraveLabel"> Engrave label
        </label>
        <label title="Add topo contour lines engraved into model.">
          <input type="checkbox" id="exportContours"> Contours
        </label>
      </div>
      <div id="exportLabelTextRow" style="display:none;margin-top:6px;">
        <input type="text" id="exportLabelText" aria-label="Label text" placeholder="Label text (blank = region name)" class="ctrl-input" style="width:100%;box-sizing:border-box;">
      </div>
      <div id="exportContoursParams" style="display:none;margin-top:6px;">
        <div class="param-grid">
          <label for="exportContourInterval" title="Contour interval in metres.">Interval (m)</label>
          <select id="exportContourInterval" class="ctrl-input-sm" style="width:auto;">
            <option value="50">50 m</option>
            <option value="100" selected>100 m</option>
            <option value="250">250 m</option>
            <option value="500">500 m</option>
            <option value="1000">1000 m</option>
          </select>
          <label for="exportContourStyle" title="Raised or engraved contours.">Style</label>
          <select id="exportContourStyle" class="ctrl-input-sm" style="width:auto;">
            <option value="engraved" selected>Engraved</option>
            <option value="raised">Raised</option>
          </select>
        </div>
      </div>
    </div>

    <button type="button" class="grow grow-btn" :aria-expanded="ui.shows('crossSection')" @click="toggleMore('crossSection')">
      <span class="lbl"><span class="ic">✂️</span><span class="mname">Cross-section</span></span>
      <span class="chev">{{ ui.shows('crossSection') ? '⌄' : '›' }}</span>
    </button>
    <div v-show="ui.shows('crossSection')" class="msection" id="crossSectionSection">
      <div class="param-group">
        <label for="crossSectionAxis" title="Cut along a latitude or longitude line">Cut along:</label>
        <select id="crossSectionAxis">
          <option value="lat">Latitude (horizontal)</option>
          <option value="lon">Longitude (vertical)</option>
        </select>
      </div>
      <div class="param-group">
        <label for="crossSectionValue" title="Exact coordinate value for the cut">Cut at:</label>
        <input type="number" id="crossSectionValue" step="0.0001" placeholder="e.g. 40.7128" style="width:120px;">
        <button id="crossSectionMidBtn" type="button" class="btn btn-xs" style="margin-left:4px;"
                title="Cut through the middle of the region">Mid</button>
      </div>
      <div class="param-group">
        <label for="crossSectionThickness" title="Thickness of the slab in mm">Slab depth (mm):</label>
        <input type="number" id="crossSectionThickness" value="5" min="2" max="20" step="1" style="width:60px;">
      </div>
      <button id="downloadCrossSectionBtn" type="button" class="btn btn-secondary btn-sm" style="margin-top:6px;">
        ✂️ Download cross-section STL
      </button>
      <div id="crossSectionStatus" class="mhint"></div>
    </div>

    <button type="button" class="grow grow-btn" :aria-expanded="ui.shows('modelScore')" @click="toggleMore('modelScore')">
      <span class="lbl"><span class="ic">📏</span><span class="mname">Model score</span></span>
      <span class="chev">{{ ui.shows('modelScore') ? '⌄' : '›' }}</span>
    </button>
    <div v-show="ui.shows('modelScore')" class="msection">
      <ModelScorePanel />
    </div>

    <button type="button" class="grow grow-btn" :aria-expanded="ui.shows('viewer')" @click="toggleMore('viewer')">
      <span class="lbl"><span class="ic">👁</span><span class="mname">3D view</span></span>
      <span class="chev">{{ ui.shows('viewer') ? '⌄' : '›' }}</span>
    </button>
    <div v-show="ui.shows('viewer')" class="msection">
      <div class="param-grid">
        <label for="viewerColormap">Colours</label>
        <select id="viewerColormap" v-model="viewerCmap" class="ctrl-input-sm" style="width:auto;">
          <option value="terrain" selected>Terrain</option>
          <option value="viridis">Viridis</option>
          <option value="gray">Gray</option>
          <option value="satellite">Satellite image</option>
          <option value="none">Layers (one colour each)</option>
        </select>
      </div>
      <!-- Only for the Satellite image colour (F-VIEW-SATPARTS): off keeps buildings in their own colour. -->
      <div v-if="viewerCmap === 'satellite'" class="msat">
        <div class="mrow mswitch-row">
          <div><div class="mname">Satellite image on roofs</div>
            <div class="mhint">Off: buildings keep their own colour</div></div>
          <input type="checkbox" id="viewerSatRoofs" class="mswitch" role="switch" aria-label="Satellite image on roofs"
                 :checked="store.viewerSatRoofs" @change="onSatRoofs">
        </div>
        <div class="mhint msat-note">Roofs in a satellite image lean and carry shadows, so they look smeared.</div>
      </div>
      <div class="mchecks">
        <label title="Overlay mesh wireframe"><input type="checkbox" id="viewerWireframe"> Wireframe</label>
        <label title="Show vertex normals debug material"><input type="checkbox" id="viewerNormals"> Normals</label>
        <label><input type="checkbox" id="viewerAutoRotate"> Auto-rotate</label>
        <button id="viewerResetCamera" type="button" class="btn btn-secondary btn-sm">Reset view</button>
      </div>
    </div>
  </section>
</template>
<script setup lang="ts">
import { useAppStore } from '../../../stores/app';
import { useUiModeStore, type UiTool } from '../../../stores/uiMode';
import { FIELD_RANGE, injectModelView } from './useModelView';
import { injectViewerStyle } from './useViewerStyle';
import { setViewerSatRoofs } from '../../../../modules/export/viewer/colors.js';

const store = useAppStore();
const ui = useUiModeStore();
const { panelMode } = injectModelView();
const { viewerCmap } = injectViewerStyle();
function onSatRoofs(e: Event) {
  setViewerSatRoofs((e.target as HTMLInputElement).checked);
}

// ── More card: one open section at a time ────────────────────────────────────
function toggleMore(id: string) {
  ui.openOnly(id, 'extrude' as UiTool['page']);
}
</script>
<style scoped>
.mcard { background: var(--panel-card, #232326); border-radius: 18px; padding: 14px 16px; }
.mcap {
  display: flex; align-items: center; gap: 6px; margin-bottom: 8px;
  font-size: 11px; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--text-muted);
}
.mhint { font-size: 12px; color: var(--text-muted); line-height: 1.4; }
.mrow { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin: 6px 0 10px; }
.mname { font-weight: 600; font-size: 13px; color: var(--text, #e0e0e0); }
.mswitch-row { margin-top: 14px; margin-bottom: 0; }
.msat .mswitch-row { margin-top: 10px; }
.msat-note { margin-top: 6px; }
.mswitch {
  appearance: none; -webkit-appearance: none; flex: none; position: relative; cursor: pointer;
  width: 40px; height: 24px; border-radius: 999px; background: #3a3a3c; margin: 0; transition: background .15s;
}
.mswitch::after {
  content: ""; position: absolute; top: 2px; left: 2px; width: 20px; height: 20px;
  border-radius: 50%; background: #fff; transition: left .15s;
}
.mswitch:checked { background: #30d158; }
.mswitch:checked::after { left: 18px; }
.mswitch:focus-visible { outline: 2px solid #0a84ff; outline-offset: 2px; }
.mchecks { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 14px; margin: 10px 0 4px; font-size: 12px; }
.mchecks label { display: flex; align-items: center; gap: 4px; cursor: pointer; }
/* Grouped rows (iOS-style): a hairline above every row but the first, chevrons in muted colour. */
.mgroup .grow {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  width: 100%; min-height: 38px; padding: 8px 0; border-top: 1px solid var(--border-color, #2c2c31);
  background: none; border-left: 0; border-right: 0; border-bottom: 0; color: inherit; font: inherit; text-align: left;
}
.grow-btn { cursor: pointer; }
.chev { color: var(--text-muted); font-size: 13px; }
.lbl { display: flex; align-items: center; gap: 9px; }
.ic { width: 22px; text-align: center; font-size: 13px; }
.msection { padding: 6px 0 10px; border-top: 1px solid var(--border-color, #2c2c31); }
.mgroup .grow .mhint { text-align: right; }
</style>
