/**
 * useViewerStyle — the Model view's style: the 3D view colours choice (#viewerColormap), the height
 * ramp, the wireframe switch, and the colour bar and Layers legend read back from the viewer.
 * Created once by ModelContainer.vue and provided.
 */
import { computed, inject, nextTick, onBeforeUnmount, onMounted, provide, ref, watch, type InjectionKey } from 'vue';
import { el as _el, checked as _checked } from '../../../composables/dom-fields';
import { colorbarTicks, rampToCss } from '../../../../modules/export/colorbar-utils.js';
import type { ModelView } from './useModelView';
import { viewerColorbar, viewerLayers, setViewerLayerVisible } from '../../../../modules/export/viewer/colors.js';

export function useViewerStyle(mv: ModelView) {
  const { store, formTick } = mv;

  // 3D view: the Colours choice shows the "Satellite image on roofs" switch under it.
  const viewerCmap = ref('terrain');
  const RAMPS = ['terrain', 'viridis', 'gray'];
  const lastRamp = ref('terrain');
  watch(viewerCmap, (c) => { if (RAMPS.includes(c)) lastRamp.value = c; }, { immediate: true });
  const styleKind = computed(() => (RAMPS.includes(viewerCmap.value) ? 'height'
    : viewerCmap.value === 'satellite' ? 'satellite' : 'layers'));
  function _setCmap(v: string) {
    const sel = _el('viewerColormap') as HTMLSelectElement | null;
    if (!sel || sel.value === v) return;
    sel.value = v;
    sel.dispatchEvent(new Event('change', { bubbles: true }));
  }
  function setStyle(k: 'height' | 'satellite' | 'layers') {
    _setCmap(k === 'height' ? lastRamp.value : k === 'satellite' ? 'satellite' : 'none');
  }
  // Read on `input` as well as guarded by onFormInput: see there.
  function onRamp(e: Event) {
    lastRamp.value = (e.target as HTMLSelectElement).value;
    _setCmap(lastRamp.value);
  }
  // formTick bumps on every change inside the view, including the wireframe checkbox.
  const wireOn = computed(() => { void formTick.value; return _checked('viewerWireframe'); });
  function toggleWire() {
    const cb = _el('viewerWireframe') as HTMLInputElement | null;
    if (!cb) return;
    cb.checked = !cb.checked;
    cb.dispatchEvent(new Event('change', { bubbles: true }));
  }

  // Colour bar: ramp and mm range from viewerColorbar() (model-viewer.js), re-read when the
  // viewer says it recoloured or rebuilt.
  const colorbar = ref<{ css: string; ticks: string[] } | null>(null);
  function refreshColorbar() {
    const d = viewerColorbar();
    colorbar.value = d ? { css: rampToCss(d.ramp), ticks: colorbarTicks(d.minMm, d.maxMm, 5) } : null;
  }
  // Layers legend: viewerLayers() (model-viewer.js), re-read with the colour bar.
  type LayerRow = { name: string; label: string; color: string; visible: boolean; count: number };
  const layers = ref<LayerRow[]>([]);
  function refreshLayers() {
    layers.value = viewerLayers() ?? [];
  }
  function setLayer(label: string, on: boolean) {
    setViewerLayerVisible(label, on);
  }
  function showAllLayers() {
    layers.value.forEach(l => { if (!l.visible) setLayer(l.label, true); });
  }
  function refreshViewerColors() { refreshColorbar(); refreshLayers(); }
  onMounted(() => window.addEventListener('viewer-colors-changed', refreshViewerColors));
  onBeforeUnmount(() => window.removeEventListener('viewer-colors-changed', refreshViewerColors));
  watch([viewerCmap, () => store.modelPreviewState], () => nextTick(refreshViewerColors));

  const state = {
    viewerCmap, lastRamp, styleKind, setStyle, onRamp, wireOn, toggleWire, colorbar, layers, setLayer,
    showAllLayers,
  };
  provide(VIEWER_STYLE, state);
  return state;
}

export type ViewerStyle = ReturnType<typeof useViewerStyle>;
const VIEWER_STYLE: InjectionKey<ViewerStyle> = Symbol('viewerStyle');
export function injectViewerStyle(): ViewerStyle {
  return inject(VIEWER_STYLE)!;
}
