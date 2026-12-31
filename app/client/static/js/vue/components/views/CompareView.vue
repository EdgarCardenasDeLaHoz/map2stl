<template>
  <!-- Inline side-by-side layer compare in the Edit view. Shown and hidden by
       view-management.js through the `hidden` class on this root (static class: Vue leaves it). -->
  <div class="compare-inline-container hidden" id="compareInlineContainer">
    <div class="compare-inline-panels">
      <div class="compare-inline-panel">
        <div class="compare-inline-header">
          <select id="compareInlineLeft" class="compare-inline-select" v-model="left" @change="render('left')">
            <option v-for="o in OPTIONS" :key="o.value" :value="o.value">{{ o.label }}</option>
          </select>
        </div>
        <canvas id="compareInlineLeftCanvas" ref="leftCanvas" class="compare-inline-canvas"></canvas>
      </div>
      <div class="compare-inline-panel">
        <div class="compare-inline-header">
          <select id="compareInlineRight" class="compare-inline-select" v-model="right" @change="render('right')">
            <option v-for="o in OPTIONS" :key="o.value" :value="o.value">{{ o.label }}</option>
          </select>
        </div>
        <canvas id="compareInlineRightCanvas" ref="rightCanvas" class="compare-inline-canvas"></canvas>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue';
import { useCompareView } from '../../composables/useCompareView';

const OPTIONS = [
  { value: 'dem', label: 'DEM (Elevation)' },
  { value: 'water', label: 'Water Mask' },
  { value: 'sat', label: 'Satellite / Land Cover' },
  { value: 'combined', label: 'Combined' },
];
const left = ref('dem');
const right = ref('sat');
const leftCanvas = ref<HTMLCanvasElement | null>(null);
const rightCanvas = ref<HTMLCanvasElement | null>(null);

const { render, register, unregister } = useCompareView(
  { left, right }, { left: leftCanvas, right: rightCanvas },
);
onMounted(register);
onBeforeUnmount(unregister);
</script>
