<template>
  <!-- Extrude viewport: quick buttons, Street View height legend and hover card
       (mockups 2026-11-21 04). Colours are painted by model-viewer.js (colour by source),
       the hover card comes from appState.heightHover. -->
  <div class="vh-quick">
    <button type="button" class="vh-btn" title="Fit the model in view" @click="resetView">&#x27F2; Reset view</button>
    <div class="vh-wrap">
      <button type="button" class="vh-btn" aria-haspopup="menu" :aria-expanded="menu" title="Colour the buildings"
              @click.stop="menu = !menu">&#x25D0; Colours &#x25BE;</button>
      <div v-if="menu" class="vh-menu" role="menu" @click.stop>
        <button type="button" role="menuitemradio" :aria-checked="mode === 'source'" @click="setMode('source')">
          {{ mode === 'source' ? '✓' : '' }} By height source</button>
        <button type="button" role="menuitemradio" :aria-checked="mode === 'plain'" @click="setMode('plain')">
          {{ mode === 'plain' ? '✓' : '' }} Plain</button>
      </div>
    </div>
  </div>

  <div v-if="hasSv" class="vh-legend" aria-label="Height source">
    <div class="vh-lh">Height source
      <div class="vh-seg" role="radiogroup" aria-label="Colour by">
        <button type="button" role="radio" :aria-checked="mode === 'source'" :class="{ on: mode === 'source' }" @click="setMode('source')">Source</button>
        <button type="button" role="radio" :aria-checked="mode === 'plain'" :class="{ on: mode === 'plain' }" @click="setMode('plain')">Plain</button>
      </div>
    </div>
    <div v-for="r in rows" :key="r.key" class="vh-li">
      <i :style="{ background: r.colour }"></i><span>{{ r.label }}</span><b>{{ r.n.toLocaleString() }}</b>
    </div>
  </div>

  <div v-if="hover" class="vh-card" :style="{ left: hover.x + 16 + 'px', top: hover.y + 12 + 'px' }">
    <div class="vh-cn">{{ hover.name }}</div>
    <div class="vh-ch">{{ hover.height }}</div>
    <div class="vh-cs"><i :style="{ background: hover.colour }"></i>{{ hover.label }}</div>
    <div v-if="hover.prev" class="vh-cp">{{ hover.prev }}</div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { useAppStore } from '../../stores/app';
import { HEIGHT_CLASS_COLOURS, heightClassCounts } from '../../../modules/layers/pano-heights.js';
import { refreshCityQuickColours } from '../../../modules/export/viewer/city.js';
import { resetViewerCamera } from '../../../modules/export/viewer/camera.js';

const store = useAppStore() as any;
const menu = ref(false);
const mode = computed(() => store.heightColours);
const hover = computed<any>(() => store.heightHover);
const counts = computed(() => heightClassCounts((store.osmCityData as any)?.buildings?.features));
const hasSv = computed(() => counts.value.corroborated + counts.value.single + counts.value.photo > 0
  && !!store.modelPreviewState && store.modelPreviewState === 'ready');
const rows = computed(() => [
  { key: 'c', label: 'Street View, 2+ panoramas agree', colour: HEIGHT_CLASS_COLOURS.corroborated, n: counts.value.corroborated + counts.value.photo },
  { key: 's', label: 'Street View, one panorama', colour: HEIGHT_CLASS_COLOURS.single, n: counts.value.single },
  { key: 'o', label: 'OSM height or floors', colour: HEIGHT_CLASS_COLOURS.osm, n: counts.value.osm },
  { key: 'e', label: 'Estimate', colour: HEIGHT_CLASS_COLOURS.estimate, n: counts.value.estimate },
]);

const resetView = () => resetViewerCamera();
function setMode(m: 'source' | 'plain') {
  store.heightColours = m;
  menu.value = false;
  refreshCityQuickColours();
}
const close = () => { menu.value = false; };
onMounted(() => document.addEventListener('click', close));
onBeforeUnmount(() => document.removeEventListener('click', close));
</script>

<style scoped>
/* Left of the Model / Pieces / Print switch (ModelContainer .vm-switch, ~200 px), not under it. */
.vh-quick { position: absolute; top: 10px; right: 222px; display: flex; gap: 6px; z-index: 5; }
.vh-wrap { position: relative; }
.vh-btn { background: rgba(28, 28, 30, .85); color: #f5f5f7; border: 1px solid #3a3a3c; border-radius: 10px;
  padding: 6px 10px; font-size: 12px; cursor: pointer; backdrop-filter: blur(6px); }
.vh-btn:hover { background: rgba(58, 58, 60, .95); }
.vh-btn:focus-visible { outline: 2px solid #0a84ff; outline-offset: 2px; }
.vh-menu { position: absolute; right: 0; top: 34px; min-width: 160px; background: #2c2c2e; border-radius: 10px;
  padding: 4px; box-shadow: 0 8px 24px rgba(0, 0, 0, .5); }
.vh-menu button { display: block; width: 100%; text-align: left; background: none; border: 0; color: #f5f5f7;
  padding: 7px 10px; font-size: 12px; border-radius: 7px; cursor: pointer; }
.vh-menu button:hover { background: #3a3a3c; }
/* Above the Ramp chip (.vm-info, bottom 72 px) and the caption, not on them. */
.vh-legend { position: absolute; left: 10px; bottom: 118px; z-index: 5; background: rgba(28, 28, 30, .92);
  border-radius: 12px; padding: 10px 12px; font-size: 12px; color: #f5f5f7; min-width: 250px; }
.vh-lh { display: flex; align-items: center; justify-content: space-between; font-weight: 700; margin-bottom: 6px; }
.vh-seg { display: flex; background: #3a3a3c; border-radius: 7px; padding: 2px; }
.vh-seg button { border: 0; background: none; color: #a1a1a6; font-size: 11px; padding: 2px 8px; border-radius: 5px; cursor: pointer; }
.vh-seg button.on { background: #636366; color: #fff; }
.vh-li { display: flex; align-items: center; gap: 8px; padding: 2px 0; }
.vh-li i, .vh-cs i { width: 10px; height: 10px; border-radius: 3px; flex: none; display: inline-block; }
.vh-li span { flex: 1; }
.vh-li b { font-weight: 400; color: #a1a1a6; font-variant-numeric: tabular-nums; }
.vh-card { position: absolute; z-index: 6; pointer-events: none; max-width: 260px; background: rgba(28, 28, 30, .95);
  border-radius: 12px; padding: 10px 12px; color: #f5f5f7; box-shadow: 0 8px 24px rgba(0, 0, 0, .5); }
.vh-cn { font-weight: 700; font-size: 13px; }
.vh-ch { font-size: 20px; font-weight: 700; margin: 2px 0; }
.vh-cs { display: flex; align-items: center; gap: 6px; font-size: 12px; }
.vh-cp { font-size: 11px; color: #a1a1a6; margin-top: 4px; }
</style>
