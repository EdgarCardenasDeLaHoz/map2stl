<template>
  <!-- Three.js model viewer — display:none toggled by switchView() -->
  <!-- input/change bubble up from every Extrude control (including preset and
       vanilla-module dispatches), which is when the scale/bed readouts recompute. -->
  <div id="modelContainer" class="model-container hidden" @input="onFormInput" @change="formTick++">
    <div class="model-layout">
      <div class="model-viewport">
        <div id="modelViewer"></div>
        <div id="modelEmptyState" class="model-empty-state">
          <span style="font-size:40px;">{{ emptyState.icon }}</span>
          <span>{{ emptyState.text }}</span>
        </div>
        <ViewerHeights />
        <div class="model-overlay">
          <!-- F-CUT: which cut the model shows (the Cut card picks it). Part of the caption, above its text, so it never covers it. -->
          <span v-if="activeCutItem && hasMesh" id="cutChip" class="cut-chip">✂ Cut: {{ activeCutItem.name }}</span>
          <span id="modelStatus">No model generated</span>
          <span v-if="scaleText" id="modelScaleInfo" class="model-scale-info"
                title="Horizontal scale from the DEM bbox and Resolution (mm/px); vertical relative to that scale (1× = true scale)">{{ scaleText }}</span>
        </div>

        <!-- Model | Pieces | Print views (F-VIEWMODES). Wrappers let drags through to the orbit
             controls; only the controls take pointer events. Hidden while there is no mesh. -->
        <div v-show="hasMesh" class="vm-layer">
          <div class="vm-switch vm-chip" role="radiogroup" aria-label="View">
            <button v-for="m in VIEW_MODES" :key="m.id" type="button" role="radio"
                    :aria-checked="viewMode === m.id" :class="{ on: viewMode === m.id }"
                    @click="viewMode = m.id">{{ m.label }}</button>
          </div>

          <PrintOverlay />
          <PiecesOverlay />
          <ModelOverlay />
        </div>
      </div>

      <div id="modelSidebarResizeHandle" class="settings-resize-handle" title="Drag to resize panel"></div>

      <!-- Right panel, top to bottom: Printed size, Size, Pieces, Layers (city), Download, More
           (F-EXTRUDEPANEL; docs/plans/active/F-EXTRUDEPANEL-extrude-panel-cleanup.md). Drill-ins and
           More sections hide with v-show, never v-if: control ids are the interface the modules read
           (model-viewer.js auto-rebuild, export-handlers.js): every id stays in the DOM. -->
      <div id="modelRightPanel" class="dem-right-panel model-sidebar">
        <div class="dem-controls" id="modelControls">
          <div class="dem-controls-inner model-cards">

            <!-- Progress bar (visible while a build or export is running) -->
            <div id="modelProgress" class="model-progress hidden">
              <div class="progress-bar-container">
                <div id="modelProgressBar" class="progress-bar"></div>
              </div>
              <span id="modelProgressText">Building...</span>
              <!-- Shown only while an export is polling; export-handlers.js
                   toggles it. The server has no cancel route, so this abandons
                   the task client-side and lets it expire. -->
              <button id="modelProgressCancel" type="button" class="dem-cancel-btn hidden"
                      aria-label="Cancel export"
                      title="Stop waiting for this export"
                      @click="cancelExport">✕ Cancel</button>
            </div>

            <PrintCards />

            <SizeCard />

            <PiecesCard />

            <BuildingHeightsCard v-if="isCity" />

            <CityLayersCard />

            <DownloadCard />

            <MoreSection />
          </div><!-- /dem-controls-inner -->
        </div><!-- /dem-controls -->

      </div><!-- /modelRightPanel -->
    </div><!-- /model-layout -->
  </div><!-- /modelContainer -->
</template>
<script setup lang="ts">
import { computed, ref } from 'vue';
import BuildingHeightsCard from './BuildingHeightsCard.vue';
import ViewerHeights from './ViewerHeights.vue';
import PrintOverlay from './model/PrintOverlay.vue';
import PiecesOverlay from './model/PiecesOverlay.vue';
import ModelOverlay from './model/ModelOverlay.vue';
import PrintCards from './model/PrintCards.vue';
import SizeCard from './model/SizeCard.vue';
import PiecesCard from './model/PiecesCard.vue';
import CityLayersCard from './model/CityLayersCard.vue';
import DownloadCard from './model/DownloadCard.vue';
import MoreSection from './model/MoreSection.vue';
import { useAppStore } from '../../stores/app';
import { useModelView } from './model/useModelView';
import { usePieces } from './model/usePieces';
import { useSlice } from './model/useSlice';
import { useViewerStyle } from './model/useViewerStyle';

// The cards live in ./model/: the shared readouts are useModelView, the Pieces view usePieces, the
// Print view useSlice and the Model view's style useViewerStyle. Each provides itself; the cards inject.
const store = useAppStore();

// ── Empty state ──────────────────────────────────────────────────────────────
// The overlay is hidden by export-handlers.js:_setExportButtonsEnabled once a
// mesh exists; while it shows, say why: no DEM yet, mesh on its way, or failed.
const emptyState = computed(() => {
  const dem = store.lastDemData as { values?: ArrayLike<number> } | null;
  if (!dem?.values?.length) {
    return store.selectedRegion
      ? { icon: '⏳', text: 'Loading the terrain…' }
      : { icon: '🗺️', text: 'Pick a region in Explore to see it in 3D' };
  }
  if (store.modelPreviewState === 'error') return { icon: '⚠️', text: 'Mesh build failed — see the status line below' };
  return { icon: '⏳', text: 'Building mesh…' };
});

// ── Form readouts (scale, bed fit) ───────────────────────────────────────────
// Extrude inputs are plain DOM controls read by the vanilla modules; formTick
// makes these computeds re-read them after any input/change inside the view.
const formTick = ref(0);
/** A select fires `input` then `change`; a re-render between them puts every
 *  :value / v-model select back to its old value before `change` reads it, so no
 *  dropdown in this view could be changed by hand (Height ramp, Print profile,
 *  Colour by). Selects bump formTick on `change` only. */
function onFormInput(e: Event) {
  if (e.target instanceof HTMLSelectElement) return;
  formTick.value++;
}

const mv = useModelView(formTick);
const { VIEW_MODES, viewMode, hasMesh, activeCutItem, scaleText, isCity } = mv;
const pieces = usePieces(mv);
useSlice(mv, pieces);
useViewerStyle(mv);

// Auto-rebuild wiring lives in modules/export/model-viewer.js (attached to the build
// inputs by id and to modelContainer visibility changes).

// The export lifecycle lives in modules/export/export-handlers.js, which is a
// plain ES module loaded outside the Vue bundle; reach it through window.
function cancelExport() {
    (window as any).cancelExport?.();
}
</script>
<style scoped>
/* Extrude cards (design guidelines §4: cards 18 px radius, background steps, 11 px floor). */
.model-cards { display: flex; flex-direction: column; gap: 12px; }
.model-progress { margin-bottom: 0; }
.model-scale-info { display: block; font-size: 11px; color: #9cc; margin-top: 2px; }
/* Cards sit on the page background (guidelines §4: background steps, no frame around cards). */
#modelRightPanel.model-sidebar { background: transparent; border: 0; box-shadow: none; padding: 0; }

/* Model | Pieces | Print overlays (F-VIEWMODES). Wrappers pass drags to the orbit controls. */
.vm-layer { position: absolute; inset: 0; pointer-events: none; z-index: 5; font-size: 12px; color: #f5f5f7; }
.vm-chip { background: rgba(44, 44, 46, 0.92); border-radius: 10px; pointer-events: auto; }
/* Top right and below the viewer's stats lines (top left), so neither covers the other. */
.vm-switch { position: absolute; top: 10px; right: 10px; display: flex; padding: 3px; gap: 2px; }
.vm-switch button {
  border: 0; background: none; color: var(--text-muted, #98989d); cursor: pointer; border-radius: 8px; font-size: 12px;
}
.vm-switch button { flex: 1 1 0; min-width: 64px; padding: 5px 14px; text-align: center; }
.vm-switch button.on { background: #3a3a3c; color: #f5f5f7; font-weight: 600; }
/* F-CUT: chip naming the cut on show, the first line of the bottom-left caption (.model-overlay). */
.cut-chip { display: block; width: max-content; margin-bottom: 5px; pointer-events: none;
  background: rgba(31, 111, 214, 0.95); color: #fff; font-weight: 600; font-size: 12px; padding: 4px 10px; border-radius: 10px; }
</style>
