<template>
  <!-- Rotate the Edit map (display only: the model and every export stay north-up).
       A compass dial whose red arrow is north: drag it, or use the slider, to turn the view.
       Snaps to 15 degrees; hold Shift for any angle. Behaviour: modules/layers/view-rotation.js. -->
  <div id="viewRotateControl" class="vr-control" role="group" aria-label="Rotate the view"
       title="Rotate the view. Snaps to 15°; hold Shift for any angle. The model stays north-up.">
    <svg id="viewRotateDial" class="vr-dial" viewBox="-24 -24 48 48" role="slider" tabindex="0"
         aria-label="View rotation" aria-valuemin="-180" aria-valuemax="180" :aria-valuenow="angle"
         :aria-valuetext="`${angle} degrees`"
         @pointerdown="onDialDown" @pointermove="onDialMove" @pointerup="onDialUp"
         @pointercancel="onDialUp" @keydown="onDialKey">
      <circle r="22" class="vr-ring" />
      <!-- North arrow: turns with the view. The red tip is north, the grey tail is south. -->
      <g :transform="`rotate(${angle})`">
        <polygon points="0,-19 5,0 -5,0" class="vr-north" />
        <polygon points="0,19 5,0 -5,0" class="vr-south" />
        <text y="-7" x="0" class="vr-n" text-anchor="middle">N</text>
      </g>
    </svg>
    <div class="vr-side">
      <div class="vr-row">
        <output id="viewRotateReadout" class="vr-readout" for="viewRotateSlider">{{ angle }}°</output>
        <button id="viewRotateResetBtn" type="button" class="vr-reset" :disabled="angle === 0"
                title="Turn the view back so north is up" @click="reset">Reset north</button>
      </div>
      <input id="viewRotateSlider" class="vr-slider" type="range" min="-180" max="180" step="1"
             :value="angle" aria-label="View rotation in degrees" @input="onSlider" />
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import {
  ROTATE_SNAP_DEG, angleFromPointer, resetViewRotation, restoreViewRotation, setViewRotation, snapAngle,
} from '../../../modules/layers/view-rotation.js';
import { useAppStore } from '../../stores/app';

const store = useAppStore();
const angle = computed(() => Math.round(store.viewRotation || 0));

// Shift = free angle. Tracked on the window because a range input's `input` event has no modifiers.
const shiftHeld = ref(false);
function trackShift(e: KeyboardEvent) { shiftHeld.value = e.shiftKey; }

onMounted(() => {
  restoreViewRotation();
  window.addEventListener('keydown', trackShift);
  window.addEventListener('keyup', trackShift);
});
onBeforeUnmount(() => {
  window.removeEventListener('keydown', trackShift);
  window.removeEventListener('keyup', trackShift);
});

function onSlider(e: Event) {
  setViewRotation(snapAngle(Number((e.target as HTMLInputElement).value), shiftHeld.value));
}

let dragging = false;
function fromPointer(e: PointerEvent) {
  const r = (e.currentTarget as SVGElement).getBoundingClientRect();
  const a = angleFromPointer(e.clientX - (r.left + r.width / 2), e.clientY - (r.top + r.height / 2));
  setViewRotation(snapAngle(a, e.shiftKey));
}
function onDialDown(e: PointerEvent) {
  dragging = true;
  (e.currentTarget as SVGElement).setPointerCapture?.(e.pointerId);
  fromPointer(e);
}
function onDialMove(e: PointerEvent) { if (dragging) fromPointer(e); }
function onDialUp() { dragging = false; }

function onDialKey(e: KeyboardEvent) {
  const step = e.shiftKey ? 1 : ROTATE_SNAP_DEG;
  if (e.key === 'ArrowRight' || e.key === 'ArrowUp') setViewRotation(snapAngle(angle.value + step, e.shiftKey));
  else if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') setViewRotation(snapAngle(angle.value - step, e.shiftKey));
  else if (e.key === 'Home' || e.key === '0') resetViewRotation();
  else return;
  e.preventDefault();
}

function reset() { resetViewRotation(); }
</script>

<style scoped>
.vr-control {
  position: absolute;
  top: 8px;
  right: 8px;
  z-index: 30;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  background: color-mix(in srgb, var(--bg-mid) 88%, transparent);
  border: 1px solid var(--border);
  border-radius: 8px;
  font-size: 11px;
  color: var(--text-dim);
  user-select: none;
}
.vr-dial { width: 44px; height: 44px; cursor: grab; touch-action: none; flex-shrink: 0; }
.vr-dial:active { cursor: grabbing; }
.vr-dial:focus-visible { outline: 2px solid var(--text-muted); outline-offset: 2px; border-radius: 50%; }
.vr-ring { fill: var(--bg-dark); stroke: var(--border-light); stroke-width: 1.5; }
.vr-north { fill: #e5484d; }
.vr-south { fill: var(--text-muted); opacity: 0.6; }
.vr-n { font-size: 8px; font-weight: 700; fill: #fff; pointer-events: none; }
.vr-side { display: flex; flex-direction: column; gap: 4px; }
.vr-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.vr-readout { font-family: monospace; min-width: 4ch; color: var(--text-muted); }
.vr-reset {
  padding: 2px 8px;
  font-size: 11px;
  color: inherit;
  background: var(--bg-light);
  border: 1px solid var(--border);
  border-radius: 4px;
  cursor: pointer;
}
.vr-reset:disabled { opacity: 0.45; cursor: default; }
.vr-slider { width: 120px; margin: 0; }
</style>
