/**
 * useModelView — the Extrude view's shared readouts: the form values the vanilla modules own
 * (scale, bed fit, size), the city/terrain split switch, the printer bed and the Model | Pieces | Print
 * view mode. ModelContainer.vue creates it once and provides it; the cards inject it (injectModelView).
 */
import { computed, inject, onMounted, provide, ref, watch, type InjectionKey, type Ref } from 'vue';
import { useAppStore } from '../../../stores/app';
import { activeCut, cutPrintMm, cutScaleNote, normalizeCuts, regionBox } from '../../../../modules/export/cut-state.js';
import {
  el as _el, val as _val, num, checked as _checked, setField as _setField, setChecked as _setChecked,
} from '../../../composables/dom-fields';
import {
  DEFAULT_BED, bboxDiagonalKm, defaultPieceMm, formatGroundLength, modelScale, parseBedSize, piecesNeeded,
} from '../../../../modules/export/print-scale.js';
import { CITY_COARSE_MAX_DIAG_KM } from '../../../../modules/core/constants.js';
import { updatePuzzlePreview } from '../../../../modules/export/viewer/pieces.js';

// Ranges of the Vertical & surface fields. The Width and Height sliders write those
// fields, so they use the same ranges: a slider narrower than its field could not
// show (and snapped back on touch) a value the field accepts.
export const FIELD_RANGE = {
  mmPerPx: { min: 0.05, max: 20 },
  exaggeration: { min: 0.1, max: 10, step: 0.1 },
  fitHeight: { min: 1, max: 200, step: 1 },
} as const;
// Defaults shared with the server (app/server/core/export/export_params.py::ExportContext).
export const DEFAULT_FIT_HEIGHT_MM = 20;
export const DEFAULT_BASE_MM = 5;

export function useModelView(formTick: Ref<number>) {
  const store = useAppStore();

  /** A positive number from a control, else `fallback`. */
  function _num(id: string, fallback: number): number {
    const v = num(id, NaN);
    return v > 0 ? v : fallback;
  }
  function _bed() {
    return parseBedSize(_val('bedSizeSelect'), _val('bedCustomW'), _val('bedCustomH'));
  }

  const dem = computed(() => store.lastDemData as
    { width?: number; height?: number; vmin?: number; vmax?: number; values?: ArrayLike<number> } | null);
  const demCols = computed(() => dem.value?.width || 0);
  const bbox = computed(() => (store.currentDemBbox || store.selectedRegion) as
    { north: number; south: number; east: number; west: number } | null);

  const scale = computed(() => {
    void formTick.value;
    void store.modelPreviewState;
    const d = dem.value;
    if (!d?.width || !d?.height || !bbox.value) return null;
    return modelScale({
      bbox: bbox.value, cols: d.width, rows: d.height,
      mmPerPx: _num('mmPerPixel', 1),
      zMode: (_val('exportZMode') || 'auto') as 'auto' | 'true' | 'fit',
      exaggeration: _num('exportExaggeration', 1),
      fitHeightMm: _num('exportModelHeight', 20),
      elevMin: d.vmin ?? 0,
      elevMax: d.vmax ?? 0,
    });
  });

  const scaleText = computed(() => {
    const s = scale.value;
    if (!s) return '';
    return `1 mm = ${formatGroundLength(s.mPerMm)} · scale 1 : ${s.scaleDenominator.toLocaleString()}`;
  });

  // F-CUT: the active cut, and its printed size at the whole region's scale (null = whole region).
  const activeCutItem = computed(() => activeCut(normalizeCuts(store.cuts)));
  const cutPrint = computed(() => {
    const c = activeCutItem.value;
    const s = scale.value;
    const r = regionBox();
    if (!c || !s || !r) return null;
    return cutPrintMm(s.widthMm, s.depthMm, r, c.shape);
  });
  // Printed size card note: the scale, and for a cut that it matches the full print.
  const printedNote = computed(() => {
    const s = scale.value;
    if (activeCutItem.value && cutPrint.value && s) {
      return cutScaleNote({ wholeWidthMm: s.widthMm, wholeDepthMm: s.depthMm, mPerMm: s.mPerMm });
    }
    return scaleText.value;
  });

  const bedFit = computed(() => {
    void formTick.value;
    const s = scale.value;
    if (!s) return null;
    const bed = _bed();
    const pieceMm = _num('cityPieceMm', defaultPieceMm(bed));
    // F-CUT: with a cut active the print is that piece of the whole region, at the same scale.
    const p = cutPrint.value ?? { widthMm: s.widthMm, depthMm: s.depthMm };
    const fit = piecesNeeded(p.widthMm, p.depthMm, bed, pieceMm);
    return { ...fit, bed, pieceMm, widthMm: p.widthMm, depthMm: p.depthMm };
  });

  const bedName = computed(() => {
    void formTick.value;
    const sel = _el('bedSizeSelect') as HTMLSelectElement | null;
    const b = _bed();
    return sel?.value === 'custom' ? `${b.w} × ${b.h} mm` : (sel?.selectedOptions[0]?.text || '');
  });

  // "3 × 3" grid of the pieces: the terrain grid inputs, or what the city piece size works out to.
  const gridText = computed(() => {
    void formTick.value;
    const f = bedFit.value;
    if (!isCity.value) return `${_val('splitCols') || 3} × ${_val('splitRows') || 3}`;
    return f ? `${f.cols} × ${f.rows}` : '';
  });

  // Printed size card: "180 × 144 × 26 mm". Width/depth follow the inputs live (DEM
  // cols/rows × mm/px); the height is the last preview's z_max (model-viewer.js stores it
  // as generatedModelData.zMaxMm).
  const sizeText = computed(() => {
    const f = bedFit.value;
    if (!f) return '';
    const gm = store.generatedModelData as { zMaxMm?: number } | null;
    const h = Number.isFinite(gm?.zMaxMm) ? ` × ${Math.round(gm!.zMaxMm as number)}` : '';
    return `${Math.round(f.widthMm)} × ${Math.round(f.depthMm)}${h} mm`;
  });

  // ── Split into pieces ────────────────────────────────────────────────────────
  // A city-sized box (≤ CITY_COARSE_MAX_DIAG_KM, 25 km) downloads the City model, whose
  // puzzle is #cityPuzzleEnabled; anything larger is terrain, whose puzzle is #puzzleEnabled.
  const isCity = computed(() => {
    const b = bbox.value;
    if (!b) return false;
    return bboxDiagonalKm(b) <= (CITY_COARSE_MAX_DIAG_KM ?? 25);
  });
  const splitOn = computed(() => {
    void formTick.value;
    return _checked(isCity.value ? 'cityPuzzleEnabled' : 'puzzleEnabled');
  });
  /** Split on or off: drives the hidden puzzle checkbox; terrain also picks the bed-fit grid. */
  function setSplit(on: boolean) {
    _setChecked(isCity.value ? 'cityPuzzleEnabled' : 'puzzleEnabled', on);
    if (on && !isCity.value) useBedGrid();
    formTick.value++;
  }

  function useBedGrid() {
    const f = bedFit.value;
    if (!f) return;
    _setField('splitCols', String(f.cols));
    _setField('splitRows', String(f.rows));
    updatePuzzlePreview();
  }

  // ── Printer bed ──────────────────────────────────────────────────────────────
  // The printer is the viewer's, not the region's: remembered in this browser.
  const BED_KEY = 'map2stl_bed';
  // The bed sets the default City Model piece size (shorter side less 10 mm)
  // until the user types their own; after that a bed change leaves it alone.
  const pieceTouched = ref(false);
  // The select's value as Vue state; #bedCustomRow is shown from it (v-show).
  const bedValue = ref(DEFAULT_BED);
  function onPieceInput(e: Event) {
    if (e.isTrusted) pieceTouched.value = true;
  }

  function onBedChange() {
    bedValue.value = _val('bedSizeSelect') || DEFAULT_BED;
    if (!pieceTouched.value) _setField('cityPieceMm', String(defaultPieceMm(_bed())));
    try {
      localStorage.setItem(BED_KEY, JSON.stringify(
        { value: _val('bedSizeSelect'), w: _val('bedCustomW'), h: _val('bedCustomH') }));
    } catch { /* storage unavailable: the default bed is used next time */ }
  }
  onMounted(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(BED_KEY) || 'null');
      if (saved?.value) {
        if (saved.w) _setField('bedCustomW', String(saved.w));
        if (saved.h) _setField('bedCustomH', String(saved.h));
        _setField('bedSizeSelect', String(saved.value));
      }
    } catch { /* keep DEFAULT_BED */ }
    if (!_val('bedSizeSelect')) _setField('bedSizeSelect', DEFAULT_BED);
    onBedChange();
  });

  // mm/px is saved per region (presets.js, 1 mm per pixel by default). A new DEM keeps it: a
  // model bigger than the bed is split into pieces, not shrunk (user, 2026-10-13); Fill bed
  // shrinks it on request.
  watch(() => store.lastDemData, (d: any) => {
    if (!d?.width || !d?.height || splitOn.value) return;
    const f = bedFit.value;
    if (!f || f.fits) return;
    setSplit(true);
  });

  // ── Model | Pieces | Print views (F-VIEWMODES, phase A: Model) ───────────────────
  // Local state; #modelContainer carries it as data-view-mode. The Model toolbar drives the real
  // #viewerColormap / #viewerWireframe controls (More › 3D view) and fires bubbling `change`
  // events, so the existing listeners run and both places stay in step.
  const VIEW_MODES = [
    { id: 'model', label: 'Model' }, { id: 'pieces', label: 'Pieces' }, { id: 'print', label: 'Print' },
  ] as const;
  const viewMode = ref<'model' | 'pieces' | 'print'>('model');
  watch(viewMode, (m) => _el('modelContainer')?.setAttribute('data-view-mode', m), { immediate: false });
  onMounted(() => _el('modelContainer')?.setAttribute('data-view-mode', viewMode.value));
  const hasMesh = computed(() => store.modelPreviewState === 'ready');
  /* Which cards the side panel shows: no mesh yet means the Model panel. */
  const panelMode = computed(() => (hasMesh.value ? viewMode.value : 'model'));

  const ctx = {
    store, formTick, _num, _bed, dem, demCols, bbox, scale, scaleText, activeCutItem, cutPrint, printedNote,
    bedFit, bedName, gridText, sizeText, isCity, splitOn, setSplit, useBedGrid,
    pieceTouched, bedValue, onPieceInput, onBedChange,
    VIEW_MODES, viewMode, hasMesh, panelMode,
  };
  provide(MODEL_VIEW, ctx);
  return ctx;
}

export type ModelView = ReturnType<typeof useModelView>;
const MODEL_VIEW: InjectionKey<ModelView> = Symbol('modelView');
export function injectModelView(): ModelView {
  return inject(MODEL_VIEW)!;
}
