/**
 * useSlice — the Print view's state: slicing the split task (POST /api/print/slice), the parsed gcode
 * handed to the viewer (window.showGcode) and its layer, colour and travel controls.
 * Created once by ModelContainer.vue and provided.
 */
import { computed, inject, onBeforeUnmount, provide, ref, watch, type InjectionKey } from 'vue';
import { formatFilament, formatPrintTime, layerText, parseGcode } from '../../../../modules/export/gcode-view.js';
import { watchJob } from '../../../../modules/core/job-stream.js';
import { PRINT_BED, bedLabel } from '../../../../modules/export/print-scale.js';
import type { ModelView } from './useModelView';
import type { PiecesState } from './usePieces';
import { showGcode, setGcodeLayer, setGcodeTravel, setGcodeColorBy, setGcodeTypeVisible, gcodeLegend, setGcodeMode, clearGcode } from '../../../../modules/export/viewer/gcode.js';

export function useSlice(mv: ModelView, ps: PiecesState) {
  const { store, viewMode, bedFit } = mv;
  const { pieces, splitTask } = ps;

  // ── Print view (F-VIEWMODES phase C) ──────────────────────────────────────────
  // Slice runs POST /api/print/slice on the split task from the Pieces view, polls the job, then
  // parses the gcode (gcode-view.js) and hands it to the viewer (window.showGcode). A result belongs
  // to the task it was sliced from: when the split changes the drawn layers are dropped.
  const PRINTER_NAME = bedLabel(PRINT_BED);
  const printPiece = ref('');
  const slice = ref<{ jobId: string; taskId: string; piece: string } | null>(null);
  const sliceRunning = ref(false);
  const slicePct = ref(0);
  const sliceMsg = ref('');
  const sliceError = ref('');
  const sliceStats = ref<{ print_time_s?: number; filament_mm?: number; filament_g?: number } | null>(null);
  const layerCount = ref(0);
  const layerNo = ref(0);
  const layerZs = ref<number[]>([]);
  const travelOn = ref(false);
  const colorBy = ref('type');
  const legend = ref<any>(null);   // gcodeLegend(): line-type switches or a ramp with min / mid / max
  const curaBusy = ref(false);
  const curaNote = ref('');
  const curaFailed = ref(false);
  // Print profiles come from GET /api/print/profiles (slicer.py::PRINT_PROFILES); the choice is
  // remembered in localStorage. The fallback list keeps the select usable if the request fails.
  const PROFILE_KEY = 'map2stl.printProfile';
  const printProfiles = ref<{ id: string; label: string; note?: string }[]>([
    { id: 'map_open', label: 'Map: fast, open back' }, { id: 'standard', label: 'Standard (Cura)' },
  ]);
  const printProfile = ref<string>(localStorage.getItem(PROFILE_KEY) || '');
  const profileNote = computed(() => printProfiles.value.find((p) => p.id === printProfile.value)?.note ?? '');
  watch(printProfile, (v) => { if (v) localStorage.setItem(PROFILE_KEY, v); });
  fetch('/api/print/profiles').then((r) => (r.ok ? r.json() : null)).then((j) => {
    if (!j?.profiles?.length) { if (!printProfile.value) printProfile.value = 'map_open'; return; }
    printProfiles.value = j.profiles;
    if (!j.profiles.some((p: { id: string }) => p.id === printProfile.value)) printProfile.value = j.default;
  }).catch(() => { if (!printProfile.value) printProfile.value = 'map_open'; });
  let _sliceRun = 0;                   // latest slice request; an older one stops when it sees it moved on

  /** The pieces to pick from, plus "Whole model" when it fits the bed or there is only one piece. */
  const printOptions = computed(() => {
    const opts = pieces.value.map((p) => ({ value: p.key, label: `Piece ${p.key} · ${p.sizeText}` }));
    if (splitTask.value && (pieces.value.length <= 1 || bedFit.value?.fits)) {
      opts.unshift({ value: 'model', label: 'Whole model' });
    }
    return opts;
  });
  watch(printOptions, (o) => {
    if (!o.some((x) => x.value === printPiece.value)) printPiece.value = o[0]?.value ?? '';
  }, { immediate: true });
  const sliceStale = computed(() => !!slice.value && slice.value.taskId !== splitTask.value?.taskId);
  const gcodeHref = computed(() => (slice.value ? `/api/print/gcode/${encodeURIComponent(slice.value.jobId)}?download=1` : '#'));
  const statTime = computed(() => formatPrintTime(sliceStats.value?.print_time_s));
  const statFilament = computed(() => formatFilament(sliceStats.value?.filament_mm, sliceStats.value?.filament_g));
  const layerLabel = computed(() => layerText(layerNo.value, layerCount.value, layerZs.value[layerNo.value - 1]));

  async function _json(r: Response) {
    try { return await r.json(); } catch { return null; }
  }
  function _apiError(r: Response, body: any, fallback: string) {
    if (r.status === 501) return 'Cura 5 is not installed on this PC';
    const e = body?.error ?? body?.detail;
    return typeof e === 'string' && e ? e : `${fallback} (HTTP ${r.status})`;
  }
  function dropGcode() {
    _sliceRun++;
    setGcodeMode(false);
    clearGcode();
    slice.value = null; sliceStats.value = null; layerCount.value = 0; layerNo.value = 0; layerZs.value = []; legend.value = null;
    sliceRunning.value = false; sliceError.value = ''; curaNote.value = '';
  }
  // Follows a slice job (event stream, polling /api/print/status as the fallback) until it is
  // complete: resolves to the final status, or null when a newer run replaced this one. Rejects
  // on an error or a cancel.
  function _followSlice(jobId: string, run: number): Promise<any> {
    return new Promise((resolve, reject) => {
      let over = false;
      let close = () => {};
      const stop = () => { over = true; close(); };
      const see = (st: any) => {
        if (over) return;
        if (run !== _sliceRun) { stop(); resolve(null); return; }
        slicePct.value = Math.round(st.progress ?? 0);
        sliceMsg.value = st.message ?? '';
        if (st.status === 'error') { stop(); reject(new Error(st.error || 'Slicing failed')); return; }
        if (st.status === 'cancelled') { stop(); reject(new Error('Cancelled')); return; }
        if (st.status === 'complete' || st.done) { stop(); resolve(st); }
      };
      const poll = async () => {
        try {
          while (!over) {
            await new Promise((res) => setTimeout(res, 1000));
            if (run !== _sliceRun) { stop(); resolve(null); return; }
            const sr = await fetch(`/api/print/status/${encodeURIComponent(jobId)}`);
            const st = await _json(sr);
            if (!sr.ok || !st) throw new Error(_apiError(sr, st, 'Status failed'));
            see(st);
          }
        } catch (e) { stop(); reject(e); }
      };
      close = watchJob(jobId, { onStatus: see, fallbackPoll: () => { void poll(); } });
    });
  }
  async function sliceNow() {
    const t = splitTask.value;
    if (!t || !printPiece.value || sliceRunning.value) return;
    const run = ++_sliceRun;
    const piece = printPiece.value;
    clearGcode();
    slice.value = null; sliceStats.value = null; layerCount.value = 0; sliceError.value = ''; curaNote.value = '';
    sliceRunning.value = true; slicePct.value = 0; sliceMsg.value = 'Starting…';
    try {
      const r = await fetch('/api/print/slice', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ task_id: t.taskId, piece, profile: printProfile.value }),
      });
      const j = await _json(r);
      if (!r.ok || !j?.job_id) throw new Error(_apiError(r, j, 'Slice failed'));
      const jobId: string = j.job_id;
      {
        const st = await _followSlice(jobId, run);
        if (!st || run !== _sliceRun) return;
        {
          sliceMsg.value = 'Reading the G-code…';
          const gr = await fetch(`/api/print/gcode/${encodeURIComponent(jobId)}`);
          if (!gr.ok) throw new Error(_apiError(gr, await _json(gr), 'G-code download failed'));
          const text = await gr.text();
          if (run !== _sliceRun) return;
          const parsed = parseGcode(text);
          if (!parsed.layerCount) throw new Error('The G-code has no printed layers');
          layerZs.value = parsed.layers.map((l) => l.z);
          layerCount.value = showGcode(parsed) ?? parsed.layerCount;
          layerNo.value = layerCount.value;
          sliceStats.value = st.stats ?? null;
          slice.value = { jobId, taskId: t.taskId, piece };
          setGcodeTravel(travelOn.value);
          setGcodeColorBy(colorBy.value);
          refreshLegend();
        }
      }
    } catch (e: any) {
      if (run === _sliceRun) sliceError.value = e?.message ?? String(e);
    } finally {
      if (run === _sliceRun) sliceRunning.value = false;
    }
  }
  function onLayer(e: Event) {
    layerNo.value = Number((e.target as HTMLInputElement).value);
    setGcodeLayer(layerNo.value);
  }
  function refreshLegend() { legend.value = gcodeLegend() ?? null; }
  function onColorBy() {
    setGcodeColorBy(colorBy.value);
    refreshLegend();
  }
  function onTypeVisible(name: string, e: Event) {
    setGcodeTypeVisible(name, (e.target as HTMLInputElement).checked);
    refreshLegend();
  }
  function onTravel(e: Event) {
    travelOn.value = (e.target as HTMLInputElement).checked;
    setGcodeTravel(travelOn.value);
  }
  async function openInCura() {
    const s = slice.value;
    if (!s || curaBusy.value) return;
    curaBusy.value = true; curaNote.value = ''; curaFailed.value = false;
    try {
      const r = await fetch('/api/print/open-in-cura', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ task_id: s.taskId, piece: s.piece }),
      });
      const j = await _json(r);
      if (!r.ok) throw new Error(_apiError(r, j, 'Could not open Cura'));
      curaNote.value = j?.path ? `Opened ${String(j.path).split(/[\\/]/).pop()} in Cura` : 'Opened in Cura';
    } catch (e: any) {
      curaFailed.value = true;
      curaNote.value = e?.message ?? String(e);
    } finally {
      curaBusy.value = false;
    }
  }
  /** The Print view draws the gcode while there is a fresh slice; otherwise the model or pieces. */
  function syncGcodeMode() {
    setGcodeMode(viewMode.value === 'print' && !!slice.value && !sliceStale.value && !sliceRunning.value);
  }
  watch([viewMode, slice, sliceStale, sliceRunning], syncGcodeMode);
  watch(sliceStale, (stale) => { if (stale) dropGcode(); });
  watch(() => store.modelPreviewState, (st) => { if (st === 'idle') dropGcode(); });

  onBeforeUnmount(() => {
    _sliceRun++;
    setGcodeMode(false);
  });
  /* A finished, current slice: shows the Result card and the floating layer bar and colours. */
  const showSlice = computed(() => !!slice.value && !sliceRunning.value && !sliceStale.value);

  const state = {
    PRINTER_NAME, printPiece, slice, sliceRunning, slicePct, sliceMsg, sliceError, layerCount, layerNo,
    travelOn, colorBy, legend, curaBusy, curaNote, curaFailed, printProfiles, printProfile, profileNote,
    printOptions, sliceStale, gcodeHref, statTime, statFilament, layerLabel, showSlice,
    sliceNow, onLayer, onColorBy, onTypeVisible, onTravel, openInCura,
  };
  provide(SLICE, state);
  return state;
}

export type SliceState = ReturnType<typeof useSlice>;
const SLICE: InjectionKey<SliceState> = Symbol('slice');
export function injectSlice(): SliceState {
  return inject(SLICE)!;
}
