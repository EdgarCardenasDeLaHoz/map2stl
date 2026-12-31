<template>
  <!-- Edit page box editor: N/S/E/W fields, Reload / Map / Save, and the inline mini-map
       (useBboxEditor.ts holds the logic). The ids are read by e2e tests and legacy code. -->
  <div class="bbox-editor" id="bboxEditor">
    <div class="bbox-coords-grid">
      <div class="bbox-coord-cell">
        <label class="bbox-lbl" for="bboxNorth">N</label>
        <input type="number" id="bboxNorth" class="bbox-input" step="0.01" min="-90" max="90" placeholder="North"
               title="Northern boundary" v-model="bbox.north" :style="latStyle" @input="onInput" @keydown.enter="reloadFromInputs">
      </div>
      <div class="bbox-coord-cell">
        <label class="bbox-lbl" for="bboxSouth">S</label>
        <input type="number" id="bboxSouth" class="bbox-input" step="0.01" min="-90" max="90" placeholder="South"
               title="Southern boundary" v-model="bbox.south" :style="latStyle" @input="onInput" @keydown.enter="reloadFromInputs">
      </div>
      <div class="bbox-coord-cell">
        <label class="bbox-lbl" for="bboxEast">E</label>
        <input type="number" id="bboxEast" class="bbox-input" step="0.01" min="-180" max="180" placeholder="East"
               title="Eastern boundary" v-model="bbox.east" :style="lonStyle" @input="onInput" @keydown.enter="reloadFromInputs">
      </div>
      <div class="bbox-coord-cell">
        <label class="bbox-lbl" for="bboxWest">W</label>
        <input type="number" id="bboxWest" class="bbox-input" step="0.01" min="-180" max="180" placeholder="West"
               title="Western boundary" v-model="bbox.west" :style="lonStyle" @input="onInput" @keydown.enter="reloadFromInputs">
      </div>
    </div>
    <div class="bbox-action-row">
      <button id="bboxReloadBtn"     class="bbox-reload-btn" title="Reload layers" @click="reloadFromInputs">↺ Reload</button>
      <button id="editBboxOnMapBtn"  class="bbox-reload-btn bbox-map-btn" :class="{ 'mini-map-open': miniOpen }"
              title="Drag-edit bbox on mini-map" @click="toggleMiniMap">🗺 Map</button>
      <button id="saveBboxBtn"       class="bbox-reload-btn bbox-save-btn" title="Save bbox to region" @click="saveBboxToRegion">💾 Save</button>
    </div>
  </div>
  <!-- Inline mini-map for drag-editing the bounding box -->
  <div id="bboxMiniMap" ref="miniEl" class="bbox-mini-map" :class="{ hidden: !miniOpen }"></div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue';
import { bboxFields } from '../../lib/map/bbox-fields';
import {
  onBboxTyped, reloadFromInputs, saveBboxToRegion, useBboxMiniMap, useGridRedraw,
} from '../../composables/useBboxEditor';

const bbox = bboxFields;
const miniEl = ref<HTMLElement | null>(null);
const miniOpen = ref(false);
const miniMap = useBboxMiniMap();

// Red borders only after the user has typed something invalid (not on empty fields).
const latBad = ref(false);
const lonBad = ref(false);
const latStyle = computed(() => (latBad.value ? { borderColor: '#e74c3c' } : {}));
const lonStyle = computed(() => (lonBad.value ? { borderColor: '#e74c3c' } : {}));
function onInput() {
  const { latOk, lonOk } = onBboxTyped();
  latBad.value = !latOk;
  lonBad.value = !lonOk;
}

function toggleMiniMap() {
  miniOpen.value = !miniOpen.value;
  if (!miniOpen.value) return;
  // Wait for the div to become visible before Leaflet measures it.
  void nextTick(() => requestAnimationFrame(() => { if (miniEl.value && miniOpen.value) miniMap.show(miniEl.value); }));
}

let stopGrid: (() => void) | null = null;
onMounted(() => { stopGrid = useGridRedraw(); });
onBeforeUnmount(() => { stopGrid?.(); miniMap.dispose(); });
</script>
