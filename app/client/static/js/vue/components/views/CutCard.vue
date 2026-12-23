<template>
  <!-- F-CUT: the Cut card (mockup claude/mockups/2026-12-11-region-cut). Picker, mini map, readout,
       Rename / Delete. State is window.appState.cuts (modules/export/cut-state.js), saved with the
       region settings; a change re-runs the 3D preview and the Final height layer. -->
  <section id="cutCard" class="mcard cutcard" aria-label="Cut">
    <div class="mcap">Cut<span class="cc-region">{{ regionName }}</span></div>

    <div class="cc-seg" role="radiogroup" aria-label="Cut">
      <button type="button" role="radio" :aria-checked="!drawing && !cuts.active" :class="{ on: !drawing && !cuts.active }"
              @click="pickWhole">Whole region</button>
      <button v-for="c in cuts.items" :key="c.id" type="button" role="radio"
              :aria-checked="!drawing && cuts.active === c.id" :class="{ on: !drawing && cuts.active === c.id }"
              :title="c.name" @click="pickCut(c.id)">{{ c.name }}</button>
      <button type="button" :class="{ on: drawing }" @click="startNew">+ New cut</button>
    </div>

    <div ref="mapEl" class="cc-map" aria-label="Region map with the cut"></div>

    <template v-if="drawing">
      <div class="cc-hint">Drag on the map to draw a cut</div>
      <div class="mhint cc-center">Prints at the same scale as the full region.</div>
      <div v-if="draft" class="cc-readout">{{ draftReadout }}</div>
      <input v-model="draftName" class="cc-name" type="text" maxlength="80" aria-label="Cut name" placeholder="Cut name">
      <div class="cc-btns">
        <button type="button" class="cc-btn" @click="cancelDraw">Cancel</button>
        <button type="button" class="cc-btn cc-primary" :disabled="!draft" @click="saveDraft">Save cut</button>
      </div>
    </template>

    <template v-else-if="active">
      <div class="cc-readout">{{ readout }}</div>
      <div v-if="renaming" class="cc-rename">
        <input ref="renameEl" v-model="renameText" class="cc-name" type="text" maxlength="80" aria-label="Cut name"
               @keydown.enter.prevent="commitRename" @keydown.esc.prevent="renaming = false" @blur="commitRename">
      </div>
      <div v-else-if="confirming" class="cc-confirm">
        <span>Delete “{{ active.name }}”?</span>
        <button type="button" class="cc-link cc-danger" @click="doDelete">Delete</button>
        <button type="button" class="cc-link" @click="confirming = false">Keep</button>
      </div>
      <div v-else class="cc-actions">
        <button type="button" class="cc-link" @click="startRename">✎ Rename</button>
        <button type="button" class="cc-link cc-danger" @click="confirming = true">🗑 Delete</button>
      </div>
    </template>

    <div v-else class="mhint cc-center">The whole region is printed. Add a cut to print one part of it at the same scale.</div>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useAppStore } from '../../stores/app';
import { createCutMap } from '../../../modules/export/cut-map.js';
import {
  activeCut, cutBox, cutReadout, cutsWithActive, cutsWithAdded, cutsWithBox, cutsWithRenamed, cutsWithout,
  formatKmDims, newCutId, nextCutName, normalizeCuts, regionBox, setCuts,
} from '../../../modules/export/cut-state.js';

/** The whole-region print: width and depth in mm and ground metres per mm (from ModelContainer's scale). */
const props = defineProps<{ wholeWidthMm: number; wholeDepthMm: number; mPerMm: number }>();

const store = useAppStore();
const cuts = computed(() => normalizeCuts(store.cuts));
const active = computed(() => activeCut(cuts.value));
const region = computed(() => { void store.selectedRegion; return regionBox(); });
const regionName = computed(() => (store.selectedRegion as { name?: string } | null)?.name || '');

const mapEl = ref<HTMLElement | null>(null);
let cmap: ReturnType<typeof createCutMap> | null = null;

const drawing = ref(false);
const draft = ref<ReturnType<typeof cutBox> | null>(null);
const draftName = ref('');
const renaming = ref(false);
const renameText = ref('');
const renameEl = ref<HTMLInputElement | null>(null);
const confirming = ref(false);

const readout = computed(() => (active.value && region.value
  ? cutReadout({ box: cutBox(active.value), region: region.value, wholeWidthMm: props.wholeWidthMm,
    wholeDepthMm: props.wholeDepthMm, mPerMm: props.mPerMm })
  : ''));
const draftReadout = computed(() => (draft.value && region.value
  ? cutReadout({ box: draft.value, region: region.value, wholeWidthMm: props.wholeWidthMm,
    wholeDepthMm: props.wholeDepthMm, mPerMm: props.mPerMm })
  : ''));

function pickWhole() { cancelDraw(); setCuts(cutsWithActive(cuts.value, null)); }
function pickCut(id: string) { cancelDraw(); setCuts(cutsWithActive(cuts.value, id)); }

function startNew() {
  renaming.value = false; confirming.value = false;
  drawing.value = true;
  draft.value = null;
  draftName.value = nextCutName(cuts.value);
}
function cancelDraw() { drawing.value = false; draft.value = null; }
function saveDraft() {
  if (!draft.value) return;
  const item = { id: newCutId(), name: draftName.value.trim() || nextCutName(cuts.value),
    shape: { type: 'rect', ...draft.value } };
  drawing.value = false;
  draft.value = null;
  setCuts(cutsWithAdded(cuts.value, item, true));
}

function startRename() {
  renameText.value = active.value?.name || '';
  renaming.value = true;
  void nextTick(() => renameEl.value?.select());
}
function commitRename() {
  if (!renaming.value) return;
  renaming.value = false;
  if (active.value && renameText.value.trim() && renameText.value.trim() !== active.value.name) {
    setCuts(cutsWithRenamed(cuts.value, active.value.id, renameText.value));
  }
}
function doDelete() {
  confirming.value = false;
  if (active.value) setCuts(cutsWithout(cuts.value, active.value.id));
}

function syncMap() {
  if (!cmap) return;
  cmap.setRegion(region.value);
  cmap.setDrawing(drawing.value);
  if (!drawing.value) cmap.setCut(active.value ? cutBox(active.value) : null);
}

onMounted(() => {
  if (!mapEl.value || !(window as any).L) return;
  cmap = createCutMap(mapEl.value, {
    onEdit: (box: any) => { if (active.value) setCuts(cutsWithBox(cuts.value, active.value.id, box)); },
    onDraw: (box: any) => { draft.value = box; },
    tagText: (box: any) => formatKmDims(box),
  });
  syncMap();
  // The Model panel is display:none until Extrude opens: size the map when it gets a box.
  const ro = new ResizeObserver(() => { if (mapEl.value?.clientWidth) { cmap?.invalidate(); syncMap(); } });
  ro.observe(mapEl.value);
  onBeforeUnmount(() => ro.disconnect());
});
onBeforeUnmount(() => { cmap?.destroy(); cmap = null; });

watch([region, active, drawing], syncMap, { deep: true });
// Another region: nothing half-done carries over.
watch(() => store.selectedRegion, () => { cancelDraw(); renaming.value = false; confirming.value = false; });
</script>

<style scoped>
.mcap {
  display: flex; align-items: center; justify-content: space-between; gap: 6px; margin-bottom: 8px;
  font-size: 11px; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--text-muted);
}
.cc-region { color: var(--text-muted); text-transform: none; letter-spacing: 0; font-weight: 400; }
.cc-seg { display: flex; flex-wrap: wrap; background: #2c2c2e; border-radius: 10px; padding: 3px; gap: 2px; margin-bottom: 10px; }
.cc-seg button {
  flex: 1 1 auto; border: 0; border-radius: 8px; padding: 5px 8px; background: none; color: var(--text-muted);
  font-size: 12px; cursor: pointer; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%;
}
.cc-seg button.on { background: #3a3a3c; color: #f5f5f7; font-weight: 600; }
.cc-map { width: 100%; height: 180px; border-radius: 10px; overflow: hidden; background: #d8d4cc; }
.cc-hint { margin-top: 8px; text-align: center; color: #4ea1ff; font-size: 12px; }
.cc-center { text-align: center; margin-top: 4px; }
.cc-readout { margin-top: 8px; font-size: 13px; font-weight: 600; font-variant-numeric: tabular-nums; }
.cc-actions, .cc-confirm { display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-top: 6px; font-size: 12px; }
.cc-link { background: none; border: 0; padding: 0; font-size: 13px; color: #0a84ff; cursor: pointer; }
.cc-danger { color: #ff6b6b; }
.cc-name { width: 100%; margin-top: 8px; background: #2c2c2e; color: inherit; border: 0; border-radius: 8px; padding: 6px 10px; font-size: 13px; }
.cc-rename { margin-top: 2px; }
.cc-btns { display: flex; gap: 8px; margin-top: 10px; }
.cc-btn { flex: 1; border: 0; border-radius: 10px; padding: 8px 0; background: #2f2f34; color: #f5f5f7; font-size: 13px; cursor: pointer; }
.cc-btn.cc-primary { background: #1f6fd6; font-weight: 600; }
.cc-btn:disabled { opacity: 0.45; cursor: default; }
</style>

<style>
/* Leaflet builds these outside the component's scope. */
.cutmap-handle { background: #fff; border: 2px solid #1f6fd6; border-radius: 2px; box-sizing: border-box; cursor: nwse-resize; }
.cutmap-handle-ne, .cutmap-handle-sw { cursor: nesw-resize; }
.cutmap-body { cursor: move; }
.cutmap-tag { background: none; border: 0; box-shadow: none; color: #0b4a9e; font-size: 10px; font-weight: 700; pointer-events: none; }
.cutmap-tag::before { display: none; }
</style>
