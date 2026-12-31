<template>
  <!-- ═══ LAYERS (city regions) ═══ -->
  <!-- Every layer's real inputs stay rendered: export-handlers.js::_cityLayerSettings
       queries [id^="cityLayer_"] and event-listeners-export.js listens by id. The segmented
       Mode buttons set the state, then fire `change` on the real (hidden) controls. -->
  <section v-show="isCity && panelMode === 'model'" class="mcard mgroup">
    <div class="mcap">Layers
      <button type="button" class="mcap-link" title="Back to the default layers" @click="resetLayers">Reset</button></div>
    <div v-show="!layerOpen">
      <button v-for="l in topLayers" :key="l.id" type="button" class="grow grow-btn" @click="layerOpen = l.id">
        <span class="lbl"><span class="ic">{{ l.icon }}</span><span class="mname">{{ l.label }}</span></span>
        <span class="chev">{{ layerSummary(l) }} ›</span>
      </button>
      <div class="mhint mnote">Tap a layer for its mode and amount. Buildings also opens
        Fortifications, City walls, Towers and Churches. Built-up area fills the settled land
        (OSM landuse) under the buildings; Auto turns it on for models finer than 1:5000.</div>
    </div>
    <div v-for="l in topLayers" :key="l.id" v-show="layerOpen === l.id">
      <button type="button" class="grow grow-back" @click="layerOpen = null">‹ Layers <span class="grow-title">{{ l.label }}</span></button>
      <div class="grow">
        <div class="mname">Mode</div>
        <div class="mseg mseg-inline mseg-auto" role="radiogroup" :aria-label="l.label + ' mode'">
          <button v-for="m in l.modes" :key="m" type="button" role="radio"
                  :aria-checked="l.enabled && !l.auto && l.mode === m" :class="{ on: l.enabled && !l.auto && l.mode === m }"
                  @click="setLayerMode(l, m)">{{ modeLabel(l, m) }}</button>
          <button v-if="l.auto !== undefined" type="button" role="radio" :aria-checked="!!l.auto"
                  :class="{ on: l.auto }" title="On by itself for models finer than 1:5000"
                  @click="setLayerAuto(l)">Auto</button>
          <button type="button" role="radio" :aria-checked="!l.enabled && !l.auto" :class="{ on: !l.enabled && !l.auto }"
                  @click="setLayerOff(l)">Off</button>
        </div>
        <!-- The real controls: kept in the DOM for the modules, out of sight. -->
        <input :id="'cityLayer_' + l.id + '_enabled'" v-model="l.enabled" type="checkbox" class="vh" tabindex="-1" aria-hidden="true"
               :data-auto="l.auto ? '1' : null">
        <select :id="'cityLayer_' + l.id + '_mode'" v-model="l.mode" class="vh" tabindex="-1" aria-hidden="true">
          <option v-for="m in l.modes" :key="m" :value="m">{{ m }}</option>
        </select>
      </div>
      <!-- Cut-in trails set the same value with the Groove depth slider below. -->
      <div class="grow" :class="{ vh: isTrailCut(l) }">
        <label :for="'cityLayer_' + l.id + '_value'" class="mname">Amount</label>
        <span>
          <input :id="'cityLayer_' + l.id + '_value'" v-model.number="l.value" type="number"
                 :disabled="!l.enabled && !l.auto" :min="isTrailCut(l) ? TRAIL_CUT_MIN : 0"
                 :max="isTrailCut(l) ? TRAIL_CUT_MAX : undefined" step="0.1" class="ctrl-input-sm mnum">
          <span class="mhint">{{ l.mode === 'extrude' ? '× height' : 'mm' }}</span>
        </span>
      </div>
      <!-- Cut-in trails: depth of the groove (the hidden Amount input holds the same value). -->
      <div v-if="isTrailCut(l)" class="mctl">
        <div class="mlbl"><label for="cityLayer_trails_depth">Groove depth</label>
          <span class="mval">{{ Number(l.value).toFixed(1) }} mm</span></div>
        <input id="cityLayer_trails_depth" v-model.number="l.value" type="range" class="mrange"
               :min="TRAIL_CUT_MIN" :max="TRAIL_CUT_MAX" step="0.1" aria-label="Trail groove depth in millimetres"
               @change="_emitChange('cityLayer_trails_value')">
        <div class="mhint">Cut into the ground so the trail shows on the print. Trees are cleared over it.</div>
      </div>
      <template v-if="l.id === 'buildings'">
        <div v-for="s in subLayers" :key="s.id" class="grow">
          <label :for="'cityLayer_' + s.id + '_enabled'" class="mname">{{ s.label }}</label>
          <span class="msub">
            <input :id="'cityLayer_' + s.id + '_value'" v-model.number="s.value" type="number"
                   :disabled="!s.enabled" min="0" step="0.1" class="ctrl-input-sm mnum"
                   :aria-label="s.label + ' amount (× height)'">
            <input :id="'cityLayer_' + s.id + '_enabled'" v-model="s.enabled" type="checkbox"
                   class="mswitch" role="switch">
            <select :id="'cityLayer_' + s.id + '_mode'" v-model="s.mode" class="vh" tabindex="-1" aria-hidden="true">
              <option v-for="m in s.modes" :key="m" :value="m">{{ m }}</option>
            </select>
          </span>
        </div>
        <!-- Regions over 10 km across load the coarse tier; this picks its smallest building. -->
        <div class="grow">
          <label for="cityCoarseBuildings" class="mname">Small buildings</label>
          <select id="cityCoarseBuildings" v-model="coarseBuildings" class="ctrl-input-sm"
                  aria-label="Small buildings in regions over 10 km across" @change="onCoarseBuildings">
            <option value="print">By print size</option>
            <option value="large">Large only</option>
          </select>
        </div>
        <div class="mhint">For regions over 10 km across, which load coarse city data. By print size keeps
          buildings at least 1 mm wide on the print; Large only keeps footprints of 1,200 m² and up.</div>
      </template>
    </div>
  </section>
</template>
<script setup lang="ts">
import { computed, nextTick, ref } from 'vue';
import { el as _el } from '../../../composables/dom-fields';
import { injectModelView } from './useModelView';
import { loadCityData } from '../../../../modules/layers/city-overlay.js';
import { registerCityLayerSetter } from '../../../../modules/core/vue-bridge.js';

const { isCity, panelMode } = injectModelView();

// ── City model layers ────────────────────────────────────────────────────────
// Defaults mirror city2stl.city_model.DEFAULT_LAYERS; the export handler reads them back from
// the DOM ids (cityLayer_<id>_enabled/_mode/_value).
// value: extrude -> multiplier on real height; raised -> mm above; engraved/water -> mm deep.
interface CityLayer {
  id: string; label: string; icon: string; enabled: boolean; mode: string; value: number;
  modes: string[]; sub?: boolean;
  /** Left to the server (Built-up): the request leaves `enabled` out, so it turns on by itself on fine models. */
  auto?: boolean;
}
const SURFACE = ['raised', 'engraved'];
const MODE_LABEL: Record<string, string> = {
  extrude: 'Extrude', raised: 'Raised', engraved: 'Engraved', water: 'Cut',
};
// Trails: the engraved mode is "Cut in" (a constant-depth groove, default 0.6 mm, 0.2-3 mm).
const TRAIL_RAISED_MM = 0.3;
const TRAIL_CUT_MM = 0.6;
const TRAIL_CUT_MIN = 0.2;
const TRAIL_CUT_MAX = 3;
const isTrailCut = (l: CityLayer) => l.id === 'trails' && l.mode === 'engraved';
const modeLabel = (l: CityLayer, m: string) => (l.id === 'trails' && m === 'engraved' ? 'Cut in' : MODE_LABEL[m]);
const LAYER_DEFAULTS: CityLayer[] = [
  { id: 'buildings', label: 'Buildings', icon: '🏠', enabled: true, mode: 'extrude', value: 1, modes: ['extrude'] },
  // Listed inside the Buildings drill-in.
  { id: 'fortifications', label: 'Fortifications', icon: '', enabled: true, mode: 'extrude', value: 1, modes: ['extrude'], sub: true },
  { id: 'walls', label: 'City walls', icon: '', enabled: true, mode: 'extrude', value: 1, modes: ['extrude'], sub: true },
  { id: 'towers', label: 'Towers', icon: '', enabled: true, mode: 'extrude', value: 1, modes: ['extrude'], sub: true },
  { id: 'churches', label: 'Churches', icon: '', enabled: true, mode: 'extrude', value: 1, modes: ['extrude'], sub: true },
  { id: 'roads', label: 'Roads', icon: '🛣', enabled: true, mode: 'raised', value: 0.4, modes: SURFACE },
  { id: 'railways', label: 'Rail', icon: '🚆', enabled: true, mode: 'raised', value: 0.3, modes: SURFACE },
  // Off by default: turn on for hiking / mountain models (the Mountain preset does).
  { id: 'trails', label: 'Trails', icon: '🥾', enabled: false, mode: 'raised', value: 0.3, modes: SURFACE },
  { id: 'green', label: 'Parks / green', icon: '🌳', enabled: true, mode: 'raised', value: 0.2, modes: SURFACE },
  // OSM landuse (residential, commercial, retail, industrial) as a flat plateau under the buildings.
  // Auto: on by itself for models finer than 1:5000, where houses are too small to print one by one.
  { id: 'builtup', label: 'Built-up area', icon: '🏘', enabled: false, mode: 'raised', value: 0.5, modes: ['raised'], auto: true },
  { id: 'waterways', label: 'Water', icon: '💧', enabled: true, mode: 'water', value: 1.0, modes: ['water', 'engraved'] },
];
const cityLayers = ref<CityLayer[]>(LAYER_DEFAULTS.map((l) => ({ ...l })));
const topLayers = computed(() => cityLayers.value.filter((l) => !l.sub));
const subLayers = computed(() => cityLayers.value.filter((l) => l.sub));
/** Coarse tier (regions over 10 km across): smallest building by print size, or the fixed large-only floor. */
const coarseBuildings = ref<'print' | 'large'>('print');
async function onCoarseBuildings() {
  const w = window as any;
  if (w.appState?.osmCityDetail !== 'coarse') return;   // a normal-size region has no such cutoff
  await loadCityData();                             // the Edit panel's buildings follow the choice
  _emitChange('cityLayer_buildings_value');             // and the model rebuilds with it
}
/** The layer whose drill-in is open, or null for the list. */
const layerOpen = ref<string | null>(null);

/** Row summary: "Off", "× 1.0 height", "raised 0.4 mm", "cut 1.0 mm". */
function layerSummary(l: CityLayer): string {
  if (l.auto) return 'Auto';
  if (!l.enabled) return 'Off';
  const v = Number(l.value) || 0;
  if (l.mode === 'extrude') return `× ${v.toFixed(1)} height`;
  return `${l.mode === 'water' || isTrailCut(l) ? 'cut' : l.mode} ${v} mm`;
}
/** Tell the export modules (document-level listeners by id) that a real control changed. */
function _emitChange(id: string) {
  _el(id)?.dispatchEvent(new Event('change', { bubbles: true }));
}
async function setLayerMode(l: CityLayer, mode: string) {
  const wasOn = l.enabled && !l.auto;
  l.mode = mode;
  l.enabled = true;
  l.auto = false;
  if (l.id === 'trails') {   // each mode keeps its own usual amount
    if (mode === 'engraved' && l.value === TRAIL_RAISED_MM) l.value = TRAIL_CUT_MM;
    else if (mode === 'raised' && l.value === TRAIL_CUT_MM) l.value = TRAIL_RAISED_MM;
  }
  await nextTick();
  _emitChange(`cityLayer_${l.id}_mode`);
  if (l.id === 'trails') _emitChange('cityLayer_trails_value');
  if (!wasOn) _emitChange(`cityLayer_${l.id}_enabled`);
}
async function setLayerOff(l: CityLayer) {
  l.enabled = false;
  if (l.auto) l.auto = false;
  await nextTick();
  _emitChange(`cityLayer_${l.id}_enabled`);
}
/** Back to "the server decides" (Built-up). */
async function setLayerAuto(l: CityLayer) {
  l.enabled = false;
  l.auto = true;
  await nextTick();
  _emitChange(`cityLayer_${l.id}_enabled`);
}
/** Set one layer's row from outside (a saved region's settings, presets.js, via vue-bridge.js). */
registerCityLayerSetter(async (id: string, patch: Partial<CityLayer>) => {
  const l = cityLayers.value.find((x) => x.id === id);
  if (!l) return;
  if (typeof patch.mode === 'string' && l.modes.includes(patch.mode)) l.mode = patch.mode;
  if (typeof patch.enabled === 'boolean') { l.enabled = patch.enabled; if (l.auto !== undefined) l.auto = false; }
  if (typeof patch.auto === 'boolean' && l.auto !== undefined) {
    l.auto = patch.auto;
    if (patch.auto) l.enabled = false;
  }
  if (Number.isFinite(patch.value)) l.value = Number(patch.value);
  await nextTick();
  for (const part of ['enabled', 'mode', 'value']) _emitChange(`cityLayer_${id}_${part}`);
});
async function resetLayers() {
  for (const d of LAYER_DEFAULTS) {
    const l = cityLayers.value.find((x) => x.id === d.id);
    if (l) Object.assign(l, d);
  }
  await nextTick();
  for (const l of cityLayers.value) {
    for (const part of ['enabled', 'mode', 'value']) _emitChange(`cityLayer_${l.id}_${part}`);
  }
}
</script>
<style scoped>
.mcard { background: var(--panel-card, #232326); border-radius: 18px; padding: 14px 16px; }
.mcap {
  display: flex; align-items: center; gap: 6px; margin-bottom: 8px;
  font-size: 11px; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--text-muted);
}
.mcap-link {
  margin-left: auto; background: none; border: 0; padding: 0; cursor: pointer;
  color: #0a84ff; font-size: 12px; font-weight: 400; letter-spacing: 0; text-transform: none; text-decoration: none;
}
.mhint { font-size: 12px; color: var(--text-muted); line-height: 1.4; }
.mname { font-weight: 600; font-size: 13px; color: var(--text, #e0e0e0); }
.mnum { width: 60px; }
.mctl { margin: 12px 0; }
.mlbl { display: flex; justify-content: space-between; align-items: baseline; font-size: 13px; margin-bottom: 4px; }
.mlbl label { font-weight: 600; }
.mval { font-variant-numeric: tabular-nums; }
.mrange { width: 100%; accent-color: #0a84ff; }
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
.mseg { display: flex; background: #2c2c2e; border-radius: 10px; padding: 3px; gap: 2px; margin-bottom: 10px; }
.mseg button {
  flex: 1; border: 0; border-radius: 8px; padding: 5px 0; background: none; color: var(--text-muted);
  font-size: 12px; cursor: pointer;
}
.mseg button.on { background: #3a3a3c; color: #f5f5f7; font-weight: 600; }
.mseg-inline { width: 168px; margin-bottom: 0; }
.mseg-inline button { padding: 5px 8px; }
/* Grouped rows (iOS-style): a hairline above every row but the first, chevrons in muted colour. */
.mgroup .grow {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  width: 100%; min-height: 38px; padding: 8px 0; border-top: 1px solid var(--border-color, #2c2c31);
  background: none; border-left: 0; border-right: 0; border-bottom: 0; color: inherit; font: inherit; text-align: left;
}
.grow-btn { cursor: pointer; }
.mgroup .grow-back { border-top: 0; cursor: pointer; color: #0a84ff; font-size: 13px; font-weight: 600; }
.grow-title { margin-left: 8px; color: var(--text, #e0e0e0); }
.chev { color: var(--text-muted); font-size: 13px; }
.lbl { display: flex; align-items: center; gap: 9px; }
.ic { width: 22px; text-align: center; font-size: 13px; }
.msub { display: flex; align-items: center; gap: 8px; }
.mnote { margin-top: 8px; }
.mseg-auto { width: auto; }
/* Real controls that buttons drive: out of sight, still in the DOM and the tab order is skipped. */
.vh { position: absolute; width: 1px; height: 1px; opacity: 0; overflow: hidden; clip: rect(0 0 0 0); pointer-events: none; }
.mgroup .grow .mhint { text-align: right; }
</style>
