<template>
  <!-- Print view (F-VIEWMODES phase C): the controls are the Print and Result cards in the
       side panel; only what belongs on the 3D view floats here (layer bar, colours, legend). -->
  <template v-if="viewMode === 'print' && showSlice">
    <div class="vm-printbar vm-chip" aria-label="Layer bar">
      <label class="vm-explode vm-layer-row">Layer
        <input type="range" min="1" :max="layerCount" step="1" :value="layerNo" aria-label="Layer"
               @input="onLayer">
        <span class="vm-layer-text">{{ layerLabel }}</span>
      </label>
    </div>
    <div class="vm-pieces vm-print vm-chip" aria-label="Print colours">
      <label class="vm-explode">Colour by
        <select v-model="colorBy" aria-label="Colour the layers by" @change="onColorBy">
          <option v-for="m in COLOR_MODES" :key="m.id" :value="m.id">{{ m.label }}</option>
        </select>
      </label>
      <div v-if="legend" class="vm-glegend" aria-label="Legend">
        <template v-if="legend.mode === 'type'">
          <label v-for="it in legend.items" :key="it.name" class="vm-leg-row">
            <i class="vm-leg-sw" :style="{ background: it.color }"></i>
            <span>{{ it.label }}</span>
            <input type="checkbox" class="mswitch" role="switch" :aria-label="'Show ' + it.label"
                   :checked="it.visible" @change="onTypeVisible(it.name, $event)">
          </label>
        </template>
        <template v-else>
          <div class="vm-leg-bar" :style="{ background: legend.gradient }"></div>
          <div class="vm-leg-vals"><span>{{ legend.minText }}</span><span>{{ legend.midText }}</span><span>{{ legend.maxText }}</span></div>
          <div class="vm-note">{{ legend.label }} ({{ legend.unit }}), 2nd to 98th percentile</div>
        </template>
      </div>
      <label class="vm-explode vm-switch-row">Show travel
        <input type="checkbox" class="mswitch" role="switch" aria-label="Show travel moves"
               :checked="travelOn" @change="onTravel">
      </label>
    </div>
  </template>
</template>
<script setup lang="ts">
import { injectModelView } from './useModelView';
import { injectSlice } from './useSlice';
import { COLOR_MODES } from '../../../../modules/export/gcode-view.js';

const { viewMode } = injectModelView();
const {
  showSlice, layerCount, layerNo, layerLabel, colorBy, legend, travelOn, onLayer, onColorBy, onTypeVisible, onTravel,
} = injectSlice();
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
.vm-note { font-size: 11px; color: var(--text-muted, #98989d); max-width: 260px; }
.vm-pieces { position: absolute; right: 10px; top: 56px; width: 250px; max-height: calc(100% - 140px); display: flex; flex-direction: column; gap: 8px; padding: 10px; }
.vm-explode { display: flex; align-items: center; gap: 8px; }
.vm-explode input { flex: 1; min-width: 0; }
.vm-print select { flex: 1; min-width: 0; background: #3a3a3c; color: inherit; border: 0; border-radius: 6px; padding: 3px 6px; font-size: 12px; }
.vm-layer-row input, .vm-switch-row input { flex: 1; min-width: 0; }
.vm-switch-row { justify-content: space-between; }
/* Not .vm-legend: that class is the Model view's floating layers legend (absolute, right). */
.vm-glegend { display: flex; flex-direction: column; gap: 4px; font-size: 12px; }
.vm-leg-row { display: flex; align-items: center; gap: 8px; }
.vm-leg-row span { flex: 1; }
.vm-leg-sw { width: 14px; height: 14px; border-radius: 3px; flex: none; }
.vm-leg-bar { height: 10px; border-radius: 5px; }
.vm-leg-vals { display: flex; justify-content: space-between; font-variant-numeric: tabular-nums; }
.vm-switch-row input { flex: none; }
.vm-layer-text { font-variant-numeric: tabular-nums; max-width: none; }
.vm-printbar { position: absolute; left: 50%; bottom: 64px; /* above the preview status box at the bottom-left */ transform: translateX(-50%); width: min(420px, calc(100% - 40px)); padding: 8px 14px; }
.vm-layer-text { font-variant-numeric: tabular-nums; color: var(--text-muted, #98989d); white-space: nowrap; }
</style>
