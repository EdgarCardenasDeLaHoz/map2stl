/**
 * usePieces — the Pieces view's state: the split job's pieces (window.runSplitForView, the viewer's
 * showPieces and friends) and the split task Print needs. Created once by ModelContainer.vue and provided.
 */
import { computed, inject, onBeforeUnmount, onMounted, provide, ref, watch, type InjectionKey } from 'vue';
import { gridOf, piecesStale as piecesStaleCheck, sizeText as pieceSizeText } from '../../../../modules/export/pieces-utils.js';
import type { ModelView } from './useModelView';
import { runSplitForView, cancelSplitForView, splitBodyKey, splitTask as exportedSplitTask } from '../../../../modules/export/export-handlers.js';
import { setPiecesMode, setPieceVisible, setPiecesExplode, isolatePiece, selectPiece } from '../../../../modules/export/viewer/pieces.js';

export function usePieces(mv: ModelView) {
  const { store, formTick, viewMode, hasMesh, splitOn } = mv;

  // ── Pieces view (F-VIEWMODES phase B) ─────────────────────────────────────────
  // Split now runs runSplitForView() (export-handlers.js: the Download button's job); the
  // viewer (model-viewer.js showPieces and friends) draws the pieces, this card and list drive it.
  interface PieceRow { key: string; color: string; sizeText: string }
  const pieces = ref<PieceRow[]>([]);
  const loadedKey = ref('');           // body hash the pieces were built from
  const currentKey = ref('');          // body hash the Download button would send now
  const splitRunning = ref(false);
  const splitPct = ref(0);
  const splitMsg = ref('');
  const splitError = ref('');
  const splitSeconds = ref(0);
  const selectedPiece = ref<string | null>(null);
  const isolated = ref(false);
  const explodeMm = ref(0);
  const pieceShown = ref<Record<string, boolean>>({});
  const piecesStale = computed(() => piecesStaleCheck(loadedKey.value, currentKey.value));
  const gridLabel = computed(() => {
    const { cols, rows } = gridOf(pieces.value.map((p) => p.key));
    return cols && rows ? `${cols} × ${rows}` : `${pieces.value.length}`;
  });
  function refreshCurrentKey() {
    if (pieces.value.length) currentKey.value = splitBodyKey() ?? '';
  }
  function splitNow() {
    splitError.value = '';
    splitRunning.value = true;
    splitPct.value = 0;
    splitMsg.value = 'Starting…';
    runSplitForView();
  }
  function cancelSplit() { cancelSplitForView(); }
  // Print needs the split job's files. Opening Print only looks for an existing result; the job
  // (about a minute when cold) starts from the "Prepare print pieces" button in the Print card.
  const splitTask = ref<{ taskId: string; bodyKey: string } | null>(null);
  function refreshSplitTask() { splitTask.value = exportedSplitTask() ?? null; }
  watch([viewMode, hasMesh], () => { refreshSplitTask(); });
  function onSplitProgress(e: Event) {
    const d = (e as CustomEvent).detail;
    splitPct.value = Math.round(d.pct ?? 0);
    splitMsg.value = d.message ?? '';
  }
  function onSplitLoaded(e: Event) {
    const d = (e as CustomEvent).detail;
    pieces.value = (d.pieces || []).map((p: any) => ({ key: p.key, color: p.color, sizeText: pieceSizeText(p.size) }));
    pieceShown.value = Object.fromEntries(pieces.value.map((p) => [p.key, true]));
    loadedKey.value = d.bodyKey;
    currentKey.value = d.bodyKey;
    splitSeconds.value = Math.round((d.ms || 0) / 100) / 10;
    selectedPiece.value = null;
    isolated.value = false;
    splitRunning.value = false;
    setPiecesExplode(explodeMm.value);
    syncPiecesMode();
  }
  function onSplitFailed(e: Event) {
    splitRunning.value = false;
    const m = (e as CustomEvent).detail?.message;
    splitError.value = m && m !== 'Cancelled' ? m : '';
  }
  function onPiecesSelected(e: Event) {
    selectedPiece.value = (e as CustomEvent).detail?.key ?? null;
    if (!selectedPiece.value && isolated.value) toggleIsolate();
  }
  function pickPiece(key: string) {
    selectedPiece.value = selectedPiece.value === key ? null : key;
    selectPiece(selectedPiece.value);
  }
  function onPieceSwitch(key: string, e: Event) {
    const on = (e.target as HTMLInputElement).checked;
    pieceShown.value = { ...pieceShown.value, [key]: on };
    setPieceVisible(key, on);
  }
  function setAllPieces(on: boolean) {
    pieceShown.value = Object.fromEntries(pieces.value.map((p) => [p.key, on]));
    pieces.value.forEach((p) => setPieceVisible(p.key, on));
  }
  function onExplode(e: Event) {
    explodeMm.value = Number((e.target as HTMLInputElement).value);
    setPiecesExplode(explodeMm.value);
  }
  function toggleIsolate() {
    isolated.value = !isolated.value;
    isolatePiece(isolated.value ? selectedPiece.value : null);
  }
  /** Pieces are drawn in the Pieces view while there are some and Split is on; the model otherwise. */
  function syncPiecesMode() {
    setPiecesMode(viewMode.value === 'pieces' && splitOn.value && pieces.value.length > 0);
  }
  watch([viewMode, splitOn, () => pieces.value.length], syncPiecesMode);
  watch([formTick, viewMode], refreshCurrentKey);
  watch(() => store.modelPreviewState, (st) => {
    if (st !== 'idle') return;          // idle = the region changed: the viewer dropped its pieces
    pieces.value = []; loadedKey.value = ''; currentKey.value = ''; selectedPiece.value = null;
    isolated.value = false; splitRunning.value = false;
  });
  const _pieceEvents: [string, (e: Event) => void][] = [
    ['pieces-loaded', refreshSplitTask],
    ['pieces-progress', onSplitProgress], ['pieces-loaded', onSplitLoaded], ['pieces-failed', onSplitFailed],
    ['pieces-selected', onPiecesSelected], ['puzzle-edges-changed', refreshCurrentKey],
  ];
  onMounted(() => _pieceEvents.forEach(([t, h]) => window.addEventListener(t, h)));
  onBeforeUnmount(() => {
    _pieceEvents.forEach(([t, h]) => window.removeEventListener(t, h));
    setPiecesMode(false);
  });

  watch([viewMode, formTick, () => pieces.value.length], refreshSplitTask, { immediate: true });

  const state = {
    pieces, splitRunning, splitPct, splitMsg, splitError, splitSeconds, selectedPiece, isolated, explodeMm,
    pieceShown, piecesStale, gridLabel, splitNow, cancelSplit, pickPiece, onPieceSwitch, setAllPieces,
    onExplode, toggleIsolate, splitTask, refreshSplitTask,
  };
  provide(PIECES, state);
  return state;
}

export type PiecesState = ReturnType<typeof usePieces>;
const PIECES: InjectionKey<PiecesState> = Symbol('pieces');
export function injectPieces(): PiecesState {
  return inject(PIECES)!;
}
