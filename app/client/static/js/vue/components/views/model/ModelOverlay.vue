<template>
  <template v-if="viewMode === 'model'">
    <div class="vm-toolbar vm-chip" role="toolbar" aria-label="Model style">
      <button type="button" :class="{ on: styleKind === 'height' }" title="Colour by height"
              @click="setStyle('height')"><span class="vm-ic">▲</span>Height</button>
      <button type="button" :class="{ on: styleKind === 'satellite' }" title="Drape the satellite image"
              @click="setStyle('satellite')"><span class="vm-ic">◉</span>Satellite</button>
      <button type="button" :class="{ on: styleKind === 'layers' }" title="One colour per layer, with a legend"
              @click="setStyle('layers')"><span class="vm-ic">○</span>Layers</button>
      <button type="button" :class="{ on: wireOn }" :aria-pressed="wireOn" title="Overlay the mesh wireframe"
              @click="toggleWire"><span class="vm-ic">#</span>Wireframe</button>
    </div>

    <div v-if="styleKind === 'height' && colorbar" class="vm-bar vm-chip" aria-label="Height in mm">
      <div class="vm-bar-grad" :style="{ background: colorbar.css }"></div>
      <div class="vm-bar-labels"><span v-for="(t, i) in colorbar.ticks" :key="i">{{ t }}</span></div>
    </div>

    <div v-if="styleKind === 'layers' && layers.length" class="vm-legend vm-chip" aria-label="Layers legend">
      <div v-for="l in layers" :key="l.label" class="vm-legend-row">
        <span class="vm-legend-dot" :style="{ background: l.color }"></span>
        <span class="vm-legend-name">{{ l.label }}</span>
        <input type="checkbox" class="mswitch" role="switch" :aria-label="'Show ' + l.label"
               :checked="l.visible" @change="setLayer(l.label, ($event.target as HTMLInputElement).checked)">
      </div>
      <button type="button" class="vm-legend-all" @click="showAllLayers">All</button>
    </div>

    <div class="vm-info vm-chip">
      <label v-if="styleKind === 'height'" class="vm-ramp">Ramp
        <select aria-label="Height ramp" :value="lastRamp" @input="onRamp">
          <option value="terrain">Terrain</option>
          <option value="viridis">Viridis</option>
          <option value="gray">Gray</option>
        </select>
      </label>
      <span v-if="scaleText" class="vm-scale">{{ scaleText }}</span>
    </div>
  </template>
</template>
<script setup lang="ts">
import { injectModelView } from './useModelView';
import { injectViewerStyle } from './useViewerStyle';

const { viewMode, scaleText } = injectModelView();
const {
  styleKind, setStyle, wireOn, toggleWire, colorbar, layers, setLayer, showAllLayers, lastRamp, onRamp,
} = injectViewerStyle();
</script>
<style scoped>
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
.vm-chip { background: rgba(44, 44, 46, 0.92); border-radius: 10px; pointer-events: auto; }
.vm-toolbar button {
  border: 0; background: none; color: var(--text-muted, #98989d); cursor: pointer; border-radius: 8px; font-size: 12px;
}
.vm-toolbar button.on { background: #3a3a3c; color: #f5f5f7; font-weight: 600; }
.vm-toolbar { position: absolute; left: 10px; top: 92px; display: flex; flex-direction: column; padding: 4px; gap: 2px; }
.vm-toolbar button { display: flex; align-items: center; gap: 8px; padding: 7px 10px; text-align: left; }
.vm-toolbar button.on { color: #0a84ff; }
.vm-ic { width: 14px; text-align: center; }
.vm-bar { position: absolute; right: 10px; top: 50%; transform: translateY(-50%); display: flex; gap: 8px; padding: 8px; height: 220px; }
.vm-legend { position: absolute; right: 10px; top: 50%; transform: translateY(-50%); display: flex; flex-direction: column; gap: 6px; padding: 8px 10px; min-width: 150px; }
.vm-legend-row { display: flex; align-items: center; gap: 8px; font-size: 12px; }
.vm-legend-dot { width: 10px; height: 10px; border-radius: 50%; flex: none; }
.vm-legend-name { flex: 1; }
.vm-legend-all { align-self: flex-end; background: none; border: 0; padding: 0; font-size: 12px; color: #0a84ff; cursor: pointer; }
.vm-bar-grad { width: 12px; border-radius: 6px; }
.vm-bar-labels { display: flex; flex-direction: column; justify-content: space-between; font-size: 11px; font-variant-numeric: tabular-nums; }
/* Above the preview status box at the bottom left. */
.vm-info { position: absolute; left: 10px; bottom: 72px; display: flex; align-items: center; gap: 10px; padding: 6px 10px; font-size: 11px; max-width: 70%; }
.vm-ramp { display: flex; align-items: center; gap: 6px; }
.vm-ramp select { background: #3a3a3c; color: inherit; border: 0; border-radius: 6px; padding: 2px 6px; font-size: 11px; }
.vm-scale { color: var(--text-muted, #98989d); }
</style>
