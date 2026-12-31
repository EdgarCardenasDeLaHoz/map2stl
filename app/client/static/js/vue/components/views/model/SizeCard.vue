<template>
  <!-- ═══ PRINTED SIZE ═══ -->
  <section v-show="panelMode !== 'print'" class="mcard">
    <div class="mcap">Printed size
      <a class="mcap-link" :href="guideLink" target="_blank" rel="noopener"
         title="Open the step-by-step guide (new tab)">? Guide</a></div>
    <div id="modelPrintSize" class="mbig">{{ sizeText || '—' }}</div>
    <div v-if="printedNote" class="mhint">{{ printedNote }}</div>
    <!-- The one fit line: green when it fits, else an amber badge with the two ways out. -->
    <div v-if="bedFit && bedFit.fits" class="mfit ok">✓ Fits the {{ bedName }} bed</div>
    <div v-else-if="bedFit && splitOn" class="mfit">Printed in {{ gridText }} pieces</div>
    <div v-else-if="bedFit" class="mbadge">
      <span>Bigger than the {{ bedName }} bed</span>
      <span class="mbadge-links">
        <button type="button" class="alink" title="Size the model to fill the printer bed" @click="fillBed">Fit bed</button>
        ·
        <button type="button" class="alink" title="Cut the model into pieces that fit the bed"
                @click="setSplit(true)">Split {{ bedFit.cols }} × {{ bedFit.rows }}</button>
      </span>
    </div>
  </section>

  <!-- ═══ CUT (F-CUT) ═══ -->
  <CutCard v-show="panelMode === 'model'" :whole-width-mm="scale?.widthMm ?? 0"
           :whole-depth-mm="scale?.depthMm ?? 0" :m-per-mm="scale?.mPerMm ?? 0" />

  <!-- ═══ SIZE ═══ -->
  <section v-show="panelMode === 'model'" class="mcard">
    <div class="mcap">Size
      <button type="button" class="mcap-link" title="Fill the bed, true-scale height, 5 mm base"
              @click="resetModel">Reset</button></div>

    <div class="mrow">
      <label for="bedSizeSelect" class="mname">Printer</label>
      <select id="bedSizeSelect" class="mselect" @change="onBedChange">
        <option v-for="b in BED_PRESETS" :key="b.value" :value="b.value">{{ b.label }}</option>
        <option value="custom">Custom…</option>
      </select>
    </div>
    <!-- Shown from the select's own value (bedValue), not by a change listener:
         onMounted restores a saved "Custom…" before setupEventListeners attaches,
         so a listener-driven row stayed hidden on reload. -->
    <div v-show="bedValue === 'custom'" id="bedCustomRow" class="mrow">
      <span class="mname">Bed (mm)</span>
      <span>
        <input type="number" id="bedCustomW" class="ctrl-input-sm mnum" @input="onBedChange" value="220" min="50" max="1000" aria-label="Bed width (mm)">
        ×
        <input type="number" id="bedCustomH" class="ctrl-input-sm mnum" @input="onBedChange" value="220" min="50" max="1000" aria-label="Bed depth (mm)">
      </span>
    </div>

    <div class="mctl">
      <div class="mlbl"><label for="modelWidthSlider"
          title="Length of the model's longest side, width or depth">Max size</label>
        <span class="mval">
          <input id="modelSizeInput" type="number" class="ctrl-input-sm mnum" step="1"
                 :min="widthMin" :value="Math.round(widthMm || 0)" :disabled="!demCols"
                 aria-label="Longest side (mm)" @input="onWidthType" @change="onWidthChange" @blur="widthDraft = null"> mm
          <button type="button" class="mlink" title="Size the model to fill the printer bed" @click="fillBed">Fill bed</button></span></div>
      <!-- Writes #mmPerPixel, scaled so the longest side is this size; the exact mm/px is under Vertical & surface. -->
      <input id="modelWidthSlider" type="range" class="mrange" :min="widthMin" :max="widthMax" step="1"
             :value="Math.round(widthMm || 0)" :disabled="!demCols" list="modelSizeTicks"
             @input="onWidthInput" @change="onWidthChange">
      <datalist id="modelSizeTicks"><option v-for="t in widthTicks" :key="t" :value="t"></option></datalist>
    </div>

    <!-- Height drives exaggeration while the vertical scale is true scale, and the
         relief height while it is fit-to-height (Auto picks fit above 20 km). -->
    <div class="mctl">
      <div class="mlbl"><label for="modelHeightSlider">Height</label><span class="mval">{{ heightText }}</span></div>
      <input id="modelHeightSlider" type="range" class="mrange"
             :min="heightRange.min" :max="heightRange.max" :step="heightRange.step"
             :value="heightDraft ?? heightValue" :title="heightRange.title"
             @input="heightDraft = Number(($event.target as HTMLInputElement).value)"
             @change="onHeightChange">
    </div>

    <div class="mctl">
      <div class="mlbl"><label for="exportBaseHeight">Base</label><span class="mval">{{ baseText }}</span></div>
      <input type="range" id="exportBaseHeight" class="mrange" value="5" min="0" max="30" step="0.5"
             title="Solid base plate under the terrain">
    </div>
  </section>
</template>
<script setup lang="ts">
import { computed, ref } from 'vue';
import CutCard from '../CutCard.vue';
import { guideHref } from '../../../../modules/ui/guide-links.js';
import { BED_PRESETS, fillBedMmPerPx } from '../../../../modules/export/print-scale.js';
import { val as _val, setField as _setField } from '../../../composables/dom-fields';
import { DEFAULT_BASE_MM, DEFAULT_FIT_HEIGHT_MM, FIELD_RANGE, injectModelView } from './useModelView';

// City SOP step 5 covers the model settings and step 6 the download.
const guideLink = guideHref('city-stl-and-puzzle-sop', 'step-5');
const {
  formTick, _num, _bed, dem, demCols, scale, printedNote, bedFit, bedName, gridText, sizeText, splitOn, setSplit,
  bedValue, onBedChange, panelMode,
} = injectModelView();
// ── Max size: the longest side, width or depth (writes mm/px) ────────────────
// The user asked for the size control to mean the largest dimension, typed or slid
// (2026-12-01): a tall region set by width alone came out deeper than expected.
const longestMm = computed(() => Math.max(scale.value?.widthMm ?? 0, scale.value?.depthMm ?? 0));
const widthDraft = ref<number | null>(null);
const widthMm = computed(() => widthDraft.value ?? longestMm.value);
// mm of longest side per mm/px: both sides are linear in mm/px.
const longestPerMmPx = computed(() => {
  const mmPx = _num('mmPerPixel', 1);
  return mmPx > 0 ? longestMm.value / mmPx : 0;
});
// The smallest model the mm/px field allows.
const widthMin = computed(() => Math.max(1, Math.ceil(FIELD_RANGE.mmPerPx.min * longestPerMmPx.value)));
const widthMax = computed(() => {
  const b = _bed();
  return Math.max(4 * Math.max(b.w, b.h), Math.ceil(longestMm.value));
});
// Slider snap points: whole beds (1x, 2x, 3x... the longest bed side) are where the piece
// count changes, so the slider sticks to them; elsewhere it moves in 10 mm steps.
const widthTicks = computed(() => {
  const side = Math.max(_bed().w, _bed().h);
  const ticks: number[] = [];
  for (let k = 1; side > 0 && k * side <= widthMax.value; k++) {
    if (k * side >= widthMin.value) ticks.push(k * side);
  }
  return ticks;
});
function snapWidth(v: number): number {
  const near = widthTicks.value.find(t => Math.abs(t - v) <= 0.02 * (widthMax.value - widthMin.value));
  if (near != null) return near;
  return Math.min(widthMax.value, Math.max(widthMin.value, Math.round(v / 10) * 10));
}
function onWidthInput(e: Event) {
  const el = e.target as HTMLInputElement;
  const v = snapWidth(Number(el.value));
  el.value = String(v);
  widthDraft.value = v;
}
// Typing: keep the typed number as the draft. Vue rewrites an input's value on every
// re-render, so without a draft any re-render mid-typing (e.g. "Saving…") put the old size back.
function onWidthType(e: Event) {
  const v = Number((e.target as HTMLInputElement).value);
  widthDraft.value = Number.isFinite(v) && v > 0 ? v : widthDraft.value;
}
function onWidthChange(e: Event) {
  const el = e.target as HTMLInputElement;
  const size = el.type === 'range' ? snapWidth(Number(el.value)) : Number(el.value);
  widthDraft.value = null;
  const k = longestPerMmPx.value;
  if (!(k > 0) || !(size > 0)) return;
  const mmPx = Math.min(FIELD_RANGE.mmPerPx.max, Math.max(FIELD_RANGE.mmPerPx.min, size / k));
  _setField('mmPerPixel', String(Math.round(mmPx * 10000) / 10000));
}
function fillBed() {
  const d = dem.value;
  if (!d?.width || !d?.height) return;
  const mm = fillBedMmPerPx(d.width, d.height, _bed());
  if (mm > 0) _setField('mmPerPixel', String(mm));
}

// ── Height (exaggeration, or relief height when fitting) ─────────────────────
const fitting = computed(() => scale.value?.zMode === 'fit');
const heightDraft = ref<number | null>(null);
const heightRange = computed(() => (fitting.value
  ? { ...FIELD_RANGE.fitHeight, title: 'Height of the relief (highest minus lowest point) in mm' }
  : { ...FIELD_RANGE.exaggeration, title: 'Vertical exaggeration: 1 = true scale' }));
const heightValue = computed(() => {
  void formTick.value;
  return fitting.value ? _num('exportModelHeight', DEFAULT_FIT_HEIGHT_MM) : _num('exportExaggeration', 1);
});
const heightText = computed(() => {
  const v = heightDraft.value ?? heightValue.value;
  if (fitting.value) return `${Math.round(v)} mm of relief`;
  return Math.abs(v - 1) < 0.05 ? 'true scale ×1.0' : `×${v.toFixed(1)}`;
});
function onHeightChange(e: Event) {
  const v = (e.target as HTMLInputElement).value;
  heightDraft.value = null;
  _setField(fitting.value ? 'exportModelHeight' : 'exportExaggeration', v);
}

const baseText = computed(() => {
  void formTick.value;
  return `${parseFloat(_val('exportBaseHeight') ?? String(DEFAULT_BASE_MM))} mm`;
});

function resetModel() {
  _setField('mmPerPixel', '1');
  _setField(fitting.value ? 'exportModelHeight' : 'exportExaggeration',
    fitting.value ? String(DEFAULT_FIT_HEIGHT_MM) : '1');
  _setField('exportBaseHeight', String(DEFAULT_BASE_MM));
}
</script>
<style scoped>
.mcard { background: var(--panel-card, #232326); border-radius: 18px; padding: 14px 16px; }
.mcap {
  display: flex; align-items: center; gap: 6px; margin-bottom: 8px;
  font-size: 11px; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--text-muted);
}
.mcap-link, .mlink {
  margin-left: auto; background: none; border: 0; padding: 0; cursor: pointer;
  color: #0a84ff; font-size: 12px; font-weight: 400; letter-spacing: 0; text-transform: none; text-decoration: none;
}
.mlink { margin-left: 8px; }
.mbig { font-size: 24px; font-weight: 700; letter-spacing: -0.01em; font-variant-numeric: tabular-nums; }
.mfit { font-size: 13px; margin-top: 4px; }
.mfit.ok, .mhint.ok { color: #30d158; }
.mhint { font-size: 12px; color: var(--text-muted); line-height: 1.4; }
.mrow { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin: 6px 0 10px; }
.mname { font-weight: 600; font-size: 13px; color: var(--text, #e0e0e0); }
.mselect { background: #2c2c2e; color: inherit; border: 0; border-radius: 10px; padding: 6px 10px; font-size: 13px; }
.mnum { width: 60px; }
.mctl { margin: 12px 0; }
.mlbl { display: flex; justify-content: space-between; align-items: baseline; font-size: 13px; margin-bottom: 4px; }
.mlbl label { font-weight: 600; }
.mval { font-variant-numeric: tabular-nums; }
.mrange { width: 100%; accent-color: #0a84ff; }
.alink { background: none; border: 0; padding: 0; cursor: pointer; color: #0a84ff; font-size: 13px; }
.mbadge {
  display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-top: 8px;
  padding: 8px 10px; border-radius: 10px; background: rgba(255, 159, 10, 0.14); color: #ff9f0a; font-size: 12px;
}
.mbadge-links { white-space: nowrap; font-weight: 600; }
.mbadge .alink { font-size: 12px; font-weight: 600; }
</style>
