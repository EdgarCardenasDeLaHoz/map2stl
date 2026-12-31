<template>
  <!-- ═══ DOWNLOAD ═══ -->
  <section v-show="panelMode !== 'print'" class="mcard">
    <div class="mcap">Download</div>
    <div v-if="isCity" class="mhint" style="margin-bottom:10px;">Terrain with buildings, roads and water:
      a .zip with one STL and a 3MF with a part per layer{{ splitOn ? ', plus the puzzle pieces' : '' }}.</div>
    <div v-else class="mseg" role="radiogroup" aria-label="File format">
      <button v-for="f in FORMATS" :key="f.id" type="button" role="radio"
              :aria-checked="format === f.id" :class="{ on: format === f.id }"
              :title="f.title" @click="format = f.id">{{ f.label }}</button>
    </div>
    <div class="mhint" style="margin-bottom:10px;">Each download includes a .json recipe (region, cut, settings).</div>
    <button id="modelDownloadBtn" type="button" class="btn btn-primary mdownload" @click="download">
      ⬇ {{ downloadLabel }}
    </button>
    <RecipeImport />
    <!-- The per-format buttons the export modules wire by id; the button above clicks the
         matching one, so enabling, progress and errors stay in export-handlers.js. -->
    <div hidden>
      <button id="downloadSTLBtn" type="button">STL</button>
      <button id="downloadOBJBtn" type="button">OBJ</button>
      <button id="download3MFBtn" type="button">3MF</button>
      <button id="exportCityBtn" type="button">City model</button>
      <button id="exportPuzzle3MFBtn" type="button">Puzzle</button>
    </div>
    <!-- "Check before printing": size vs bed, pieces, filament, time, warnings -->
    <PreflightPanel :form-tick="formTick" />
  </section>
</template>
<script setup lang="ts">
import { computed, ref } from 'vue';
import RecipeImport from '../RecipeImport.vue';
import PreflightPanel from '../PreflightPanel.vue';
import { el as _el } from '../../../composables/dom-fields';
import { injectModelView } from './useModelView';

const { formTick, isCity, splitOn, panelMode } = injectModelView();

// ── Download ─────────────────────────────────────────────────────────────────
const FORMATS = [
  { id: '3mf', label: '3MF', title: '3MF: one file, opens in every slicer', btn: 'download3MFBtn' },
  { id: 'stl', label: 'STL', title: 'STL: the classic mesh format', btn: 'downloadSTLBtn' },
  { id: 'obj', label: 'OBJ', title: 'OBJ: mesh for 3D tools', btn: 'downloadOBJBtn' },
] as const;
const format = ref<'3mf' | 'stl' | 'obj'>('3mf');
const downloadLabel = computed(() => {
  if (isCity.value) return splitOn.value ? 'Download model + pieces (.zip)' : 'Download model (.zip)';
  if (splitOn.value) return 'Download puzzle (.zip)';
  return `Download ${format.value.toUpperCase()}`;
});
function download() {
  const id = isCity.value ? 'exportCityBtn'
    : splitOn.value ? 'exportPuzzle3MFBtn'
      : FORMATS.find((f) => f.id === format.value)!.btn;
  (_el(id) as HTMLButtonElement | null)?.click();
}
</script>
<style scoped>
.mcard { background: var(--panel-card, #232326); border-radius: 18px; padding: 14px 16px; }
.mcap {
  display: flex; align-items: center; gap: 6px; margin-bottom: 8px;
  font-size: 11px; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--text-muted);
}
.mhint { font-size: 12px; color: var(--text-muted); line-height: 1.4; }
.mseg { display: flex; background: #2c2c2e; border-radius: 10px; padding: 3px; gap: 2px; margin-bottom: 10px; }
.mseg button {
  flex: 1; border: 0; border-radius: 8px; padding: 5px 0; background: none; color: var(--text-muted);
  font-size: 12px; cursor: pointer;
}
.mseg button.on { background: #3a3a3c; color: #f5f5f7; font-weight: 600; }
.mdownload { width: 100%; padding: 10px 0; font-size: 14px; font-weight: 600; border-radius: 12px; margin-bottom: 8px; }
</style>
