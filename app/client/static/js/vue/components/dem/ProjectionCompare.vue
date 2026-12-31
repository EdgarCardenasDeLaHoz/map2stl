<template>
  <Teleport to="body">
    <div v-if="open" class="pc-overlay" role="dialog" aria-modal="true" aria-labelledby="pcTitle"
         data-testid="projection-compare" @keydown="trapTab">
      <header class="pc-header">
        <h2 id="pcTitle" class="pc-title">Compare projections — {{ region }}</h2>
        <span class="pc-note">Rendered from the DEM loaded in Edit</span>
        <label class="pc-toggle" title="Draw the latitude/longitude grid on every panel">
          <input type="checkbox" v-model="graticule" data-testid="pc-graticule"> Graticule
        </label>
        <button ref="closeBtn" type="button" class="pc-close" aria-label="Close projection comparison"
                data-testid="pc-close" @click="emit('close')">×</button>
      </header>

      <p v-if="noDem" class="pc-banner" role="status" data-testid="pc-nodem">
        Load the DEM in Edit first, then open this view again.
      </p>
      <p v-else-if="applyError" class="pc-banner pc-bad" role="alert">{{ applyError }}</p>

      <div v-if="!noDem" class="pc-grid" data-testid="pc-grid">
        <article v-for="p in ordered" :key="p.id" class="pc-card" :class="{ current: p.current }"
                :data-projection="p.id" :aria-busy="p.state.status === 'loading'">
          <div class="pc-card-head">
            <span class="pc-name">{{ p.id }}</span>
            <span v-if="p.current" class="pc-badge">Current</span>
            <span v-else-if="same[p.id]" class="pc-same">same as {{ same[p.id] }} here</span>
          </div>
          <div v-if="p.description" class="pc-desc" :title="p.description">{{ p.description }}</div>

          <div class="pc-view" :ref="setViewBox">
            <div v-if="p.state.status === 'ready'" class="pc-frame" :style="frameStyle(p.state.stats)">
              <img :src="p.state.url" :alt="`${p.id} projection of ${region}`" class="pc-img" draggable="false">
              <svg v-if="graticule" class="pc-grat" viewBox="0 0 1 1" preserveAspectRatio="none" aria-hidden="true">
                <polyline v-for="(l, i) in lines(p.id)" :key="i" :points="l" />
              </svg>
            </div>
            <div v-else-if="p.state.status === 'loading'" class="pc-skeleton" role="status">Rendering…</div>
            <div v-else class="pc-error" role="alert">{{ p.state.message }}</div>

            <button v-if="!p.current && p.state.status === 'ready'" type="button" class="pc-use"
                    :disabled="applying" :data-testid="`pc-use-${p.id}`" @click="choose(p)">
              Use this projection
            </button>
          </div>

          <dl class="pc-stats">
            <template v-if="p.state.status === 'ready'">
              <dt>Max scale error</dt><dd :class="errorTone(p.state.stats.scaleErrorMax)">{{ fmtPct(p.state.stats.scaleErrorMax) }}</dd>
              <dt>Area error</dt><dd :class="errorTone(p.state.stats.areaErrorMax)">{{ fmtPct(p.state.stats.areaErrorMax) }}</dd>
              <dt>Printed size</dt><dd>{{ fmtSize(p.state.stats.widthMm, p.state.stats.heightMm) }}</dd>
            </template>
            <template v-else>
              <dt>Max scale error</dt><dd class="pc-dash">—</dd>
              <dt>Area error</dt><dd class="pc-dash">—</dd>
              <dt>Printed size</dt><dd class="pc-dash">—</dd>
            </template>
          </dl>
        </article>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { useEscapeClose } from '../../composables/useEscapeClose';
import { graticuleLines } from '../../../modules/dem/graticule.js';
import {
  applyProjection, errorTone, failureText, fmtPct, fmtSize, orderPanels, parsePreviewHeaders,
  frameSize, previewUrl, pxPerMm, sameAs, type Panel, type PreviewStats, type ProjectionInfo,
} from '../../lib/projection/compare';

const props = defineProps<{
  open: boolean;
  region: string;
  /** The projection the region uses now (the select's value). */
  current: string;
  bbox: { north: number; south: number; east: number; west: number } | null;
  maintainDimensions?: boolean;
}>();
const emit = defineEmits<{ (e: 'close'): void; (e: 'applied', id: string): void }>();

/** Used when GET /api/settings/projections cannot be read: the ids the server accepts. */
const FALLBACK_IDS = ['none', 'cosine', 'mercator', 'equidistant', 'lambert', 'miller', 'gall',
  'laea', 'lcc', 'sinusoidal', 'equal_area'];
const PANEL_WIDTH = 400;

const panels = ref<Panel[]>([]);
const graticule = ref(false);
const noDem = ref(false);
const applying = ref(false);
const applyError = ref('');
const closeBtn = ref<HTMLButtonElement | null>(null);
let aborter: AbortController | null = null;
const urls: string[] = [];

// Every picture is drawn at one print scale: the largest printed size fills the panel box.
const viewBox = ref({ w: 300, h: 230 });
let observer: ResizeObserver | null = null;
let observed: Element | null = null;
function setViewBox(el: any) {
  if (!el || el === observed || typeof ResizeObserver === 'undefined') return;
  observer?.disconnect();
  observed = el;
  observer = new ResizeObserver(() => {
    const r = (el as HTMLElement).getBoundingClientRect();
    if (r.width > 0 && r.height > 0) viewBox.value = { w: r.width, h: r.height };
  });
  observer.observe(el as Element);
}
const scale = computed(() => pxPerMm(panels.value, viewBox.value.w, viewBox.value.h));
function frameStyle(stats: PreviewStats) {
  const s = frameSize(stats, scale.value);
  return s ? { width: `${s.width}px`, height: `${s.height}px` } : { aspectRatio: String(stats.aspect) };
}

const ordered = computed(() => orderPanels(panels.value));
const same = computed(() => sameAs(ordered.value));

useEscapeClose(computed(() => props.open), () => emit('close'));

function lines(id: string): string[] {
  if (!props.bbox) return [];
  const { lines } = graticuleLines(props.bbox, id, { maintainDimensions: !!props.maintainDimensions, target: 5, segments: 24 });
  return lines.map((l: { pts: { x: number; y: number }[] }) => l.pts.map((q) => `${q.x},${q.y}`).join(' '));
}

async function projectionList(signal: AbortSignal): Promise<ProjectionInfo[]> {
  try {
    const r = await fetch('/api/settings/projections', { signal });
    if (r.ok) {
      const body = await r.json();
      if (Array.isArray(body?.projections) && body.projections.length) return body.projections;
    }
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e;
  }
  return FALLBACK_IDS.map((id) => ({ id }));
}

function setState(id: string, state: Panel['state']) {
  const p = panels.value.find((x) => x.id === id);
  if (p) p.state = state;
}

async function loadOne(id: string, signal: AbortSignal) {
  try {
    const resp = await fetch(previewUrl(props.region, id, PANEL_WIDTH), { signal });
    if (!resp.ok) {
      const f = await failureText(resp);
      if (f.noDem) noDem.value = true;
      setState(id, { status: 'error', ...f });
      return;
    }
    const stats = parsePreviewHeaders(resp.headers);
    if (!stats) { setState(id, { status: 'error', message: 'The server answered without the distortion numbers.', noDem: false }); return; }
    const url = URL.createObjectURL(await resp.blob());
    urls.push(url);
    setState(id, { status: 'ready', url, stats });
  } catch (e) {
    if ((e as Error).name === 'AbortError') return;
    setState(id, { status: 'error', message: `Could not reach the server: ${(e as Error).message}`, noDem: false });
  }
}

async function start() {
  stop();
  noDem.value = false;
  applyError.value = '';
  panels.value = [];
  aborter = new AbortController();
  const { signal } = aborter;
  let list: ProjectionInfo[];
  try { list = await projectionList(signal); } catch { return; }
  panels.value = list.map((p) => ({
    id: p.id, name: p.id, description: p.description || '', current: p.id === props.current,
    state: { status: 'loading' as const },
  }));
  void nextTick(() => closeBtn.value?.focus());
  await Promise.all(list.map((p) => loadOne(p.id, signal)));
}

function stop() {
  aborter?.abort();
  aborter = null;
  while (urls.length) URL.revokeObjectURL(urls.pop() as string);
}

async function choose(p: Panel) {
  if (applying.value) return;
  applying.value = true;
  applyError.value = '';
  const err = await applyProjection(props.region, p.id);
  applying.value = false;
  if (err) { applyError.value = `Could not save the projection: ${err}`; return; }
  emit('applied', p.id);
  emit('close');
}

/** Keep Tab inside the dialog. */
function trapTab(ev: KeyboardEvent) {
  if (ev.key !== 'Tab') return;
  const root = (ev.currentTarget as HTMLElement);
  const items = Array.from(root.querySelectorAll<HTMLElement>('button:not([disabled]), input, [tabindex]:not([tabindex="-1"])'));
  if (!items.length) return;
  const first = items[0], last = items[items.length - 1];
  const active = document.activeElement;
  if (ev.shiftKey && active === first) { ev.preventDefault(); last.focus(); }
  else if (!ev.shiftKey && active === last) { ev.preventDefault(); first.focus(); }
}

watch(() => props.open, (v) => { if (v) void start(); else stop(); }, { immediate: true });
onBeforeUnmount(stop);
onBeforeUnmount(() => observer?.disconnect());
</script>

<style scoped>
.pc-overlay { position: fixed; inset: 0; z-index: 3200; background: #1b1b1b; color: #f2f2f2; display: flex; flex-direction: column; font-family: -apple-system, "Segoe UI Variable", "Segoe UI", system-ui, sans-serif; }
.pc-header { display: flex; align-items: center; gap: 16px; padding: 0 24px; height: 56px; flex: none; background: #2a2a2a; border-bottom: 1px solid #333; }
.pc-title { margin: 0; font-size: 20px; font-weight: 700; flex: 1; }
.pc-note { font-size: 13px; color: #a1a1a6; }
.pc-toggle { font-size: 13px; color: #d0d0d3; display: inline-flex; align-items: center; gap: 6px; cursor: pointer; }
.pc-close { background: none; border: 0; color: #a1a1a6; font-size: 28px; line-height: 1; width: 44px; height: 44px; border-radius: 22px; cursor: pointer; }
.pc-close:hover, .pc-close:focus-visible { background: #3a3a3c; color: #fff; }
.pc-banner { margin: 16px 24px 0; padding: 10px 14px; border-radius: 10px; background: #2c2c2e; font-size: 14px; }
.pc-banner.pc-bad { color: #ff7a70; }
.pc-grid { flex: 1; overflow-y: auto; padding: 24px; display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; align-content: start; }
.pc-card { background: #2a2a2a; border: 1px solid #3a3a3a; border-radius: 14px; padding: 12px 14px 10px; display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.pc-card.current { border: 2px solid #0a84ff; padding: 11px 13px 9px; }
.pc-card:hover, .pc-card:focus-within { border-color: #0a84ff; }
.pc-card-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; min-height: 22px; }
.pc-name { font-weight: 700; font-size: 15px; }
.pc-badge { background: #0a64d6; color: #fff; font-size: 12px; font-weight: 700; padding: 2px 10px; border-radius: 999px; }
.pc-same { font-size: 12px; color: #a1a1a6; }
.pc-desc { font-size: 12px; color: #a1a1a6; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.pc-view { position: relative; background: #1e1e1e; border-radius: 10px; height: 230px; display: flex; align-items: center; justify-content: center; overflow: hidden; }
.pc-frame { position: relative; max-width: 100%; max-height: 100%; flex: none; }
.pc-img { display: block; width: 100%; height: 100%; object-fit: contain; }
.pc-grat { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
.pc-grat polyline { fill: none; stroke: rgba(255, 255, 255, 0.55); stroke-width: 1; vector-effect: non-scaling-stroke; }
.pc-skeleton, .pc-error { font-size: 13px; color: #a1a1a6; padding: 16px; text-align: center; }
.pc-error { color: #ff7a70; }
.pc-use { position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%); background: #0a64d6; color: #fff; border: 0; border-radius: 10px; padding: 10px 22px; min-height: 44px; font-size: 14px; font-weight: 700; cursor: pointer; opacity: 0; box-shadow: 0 4px 16px rgba(0, 0, 0, 0.5); }
.pc-view:hover .pc-use, .pc-use:focus-visible { opacity: 1; }
.pc-use:disabled { cursor: wait; }
.pc-stats { margin: 0; display: grid; grid-template-columns: 1fr auto; row-gap: 3px; font-size: 12px; }
.pc-stats dt { color: #a1a1a6; }
.pc-stats dd { margin: 0; text-align: right; font-weight: 700; font-size: 13px; }
.pc-stats .bad { color: #ff6259; }
.pc-stats .good { color: #43c463; }
.pc-stats .pc-dash { color: #6b6b70; }
@media (max-width: 1100px) { .pc-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 700px) { .pc-grid { grid-template-columns: 1fr; } .pc-note { display: none; } }
</style>
