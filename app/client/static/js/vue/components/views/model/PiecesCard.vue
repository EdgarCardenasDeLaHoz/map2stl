<template>
  <!-- ═══ PIECES ═══ -->
  <!-- #puzzleControlsSection is the card. The two puzzle checkboxes stay in the DOM for the
       export modules; the Split switch drives them. The Joints drill-in swaps the card body
       (v-show), so every id stays present. -->
  <section v-show="panelMode === 'pieces'" class="mcard mgroup" id="puzzleControlsSection">
    <div class="mcap">Pieces</div>
    <div hidden>
      <input type="checkbox" id="puzzleEnabled">
      <input type="checkbox" id="cityPuzzleEnabled">
    </div>
    <div v-show="!jointsOpen">
      <div class="grow">
        <div class="mname">Split into pieces</div>
        <input type="checkbox" class="mswitch" role="switch" aria-label="Split into pieces"
               :checked="splitOn" @change="onSplitToggle">
      </div>
      <div v-show="splitOn" id="puzzleParams">
        <!-- Terrain grid: #splitCols x #splitRows. City grid: the largest piece, #cityPieceMm. -->
        <div v-show="!isCity" class="grow">
          <div class="mname">Grid</div>
          <span>
            <input type="number" id="splitCols" class="ctrl-input-sm mnum mnum-sm" value="3" min="1" max="20" aria-label="Columns (X)"
                   title="Number of columns in the puzzle grid">
            ×
            <input type="number" id="splitRows" class="ctrl-input-sm mnum mnum-sm" value="3" min="1" max="20" aria-label="Rows (Y)"
                   title="Number of rows in the puzzle grid">
            <button type="button" class="alink" title="Set the grid to the fewest pieces that fit the bed"
                    @click="useBedGrid">Auto</button>
          </span>
        </div>
        <div v-show="isCity" class="grow">
          <label for="cityPieceMm" class="mname" title="Largest piece, tab included (bed less 5 mm by default); the grid and tab depth are chosen so every piece fits">Largest piece</label>
          <span>
            <input id="cityPieceMm" type="number" class="ctrl-input-sm mnum" value="200" min="30" max="1000" step="10"
                   @input="onPieceInput"> mm
            <span v-if="bedFit" class="mhint">→ {{ bedFit.cols }} × {{ bedFit.rows }} pieces</span>
          </span>
        </div>
        <div class="grow">
          <div class="mname">Cut lines</div>
          <div class="mseg mseg-inline" role="radiogroup" aria-label="Cut lines in the preview">
            <button v-for="v in CUT_VIEWS" :key="v.id" type="button" role="radio"
                    :aria-checked="store.cutView === v.id" :class="{ on: store.cutView === v.id }"
                    :title="v.title" @click="setCutView(v.id)">{{ v.label }}</button>
          </div>
        </div>
        <button type="button" class="grow grow-btn" @click="jointsOpen = true">
          <span class="mname">Joints</span>
          <span class="chev">{{ jointSummary }} ›</span>
        </button>
        <div class="grow">
          <label for="puzzleLayout" class="mname"
                 title="Also write one 3MF per print bed with the pieces laid out side by side">Lay out on plates</label>
          <input type="checkbox" id="puzzleLayout" class="mswitch" role="switch" checked>
        </div>
      </div>
    </div>

    <!-- Joints drill-in -->
    <div v-show="jointsOpen">
      <button type="button" class="grow grow-back" @click="jointsOpen = false">‹ Pieces</button>
      <div class="grow">
        <label for="splitKnobShape" class="mname" title="Tongue outline: notched (one wide tab across most of the edge: sturdiest, but it does not lock), dovetail (locks), classic rounded knob, a plain rectangular tab, or the square notch of prints made before 27 Sep 2026 (to reprint or extend one)">Knob shape</label>
        <select id="splitKnobShape" class="mselect">
          <option value="notched" selected>Notched (wide tab)</option>
          <option value="dovetail">Dovetail</option>
          <option value="classic">Classic (rounded)</option>
          <option value="rectangular">Rectangular</option>
          <option value="legacy">Square notch (April 2026)</option>
        </select>
      </div>
      <div v-show="knobShapeVal === 'notched'" class="grow">
        <div class="mstack" title="How many tabs share each edge. Each is capped at 100 mm divided by the count">
          <div class="mname">Tabs per edge</div>
          <div class="mhint">2 grip better and stop sliding along the seam; 1 for small pieces</div>
        </div>
        <div class="mseg mseg-inline mseg-auto" role="radiogroup" aria-label="Tabs per edge">
          <button v-for="n in [1, 2]" :key="n" type="button" role="radio"
                  :aria-checked="tabsVal === n" :class="{ on: tabsVal === n }"
                  @click="setTabs(n)">{{ n }}</button>
        </div>
        <!-- The real control: kept in the DOM for the modules, out of sight. -->
        <input id="splitTabsPerEdge" type="hidden" value="2">
      </div>
      <div class="grow">
        <label for="splitKnobWidth" class="mname" title="Width of the tongue on each shared edge (mm). Blank: 30% of the smallest piece">Knob width</label>
        <span><input type="number" id="splitKnobWidth" class="ctrl-input-sm mnum" value="" placeholder="Auto" min="0" max="200" step="1"> mm</span>
      </div>
      <div class="grow">
        <label for="splitKnobDepth" class="mname" title="How far the tongue reaches into the neighbouring piece (mm). Blank: 15% of the smallest piece">Knob depth</label>
        <span><input type="number" id="splitKnobDepth" class="ctrl-input-sm mnum" value="" placeholder="Auto" min="0" max="50" step="0.5"> mm</span>
      </div>
      <div class="grow">
        <label for="splitClearance" class="mname" title="Gap taken off the groove side so printed pieces fit (mm). 0.45 suits a 0.4 mm nozzle; print the fit test to check yours">Clearance</label>
        <span><input type="number" id="splitClearance" class="ctrl-input-sm mnum" value="0.45" min="0" max="2" step="0.05"> mm</span>
      </div>
      <div class="grow">
        <label for="splitCornerRadius" class="mname" title="Rounds every outside corner of a piece outline (mm), so corners do not snag or split. 0: sharp corners">Corner radius</label>
        <span><input type="number" id="splitCornerRadius" class="ctrl-input-sm mnum" value="0.5" min="0" max="5" step="0.1"> mm</span>
      </div>
      <div class="grow">
        <label for="splitChamfer" class="mname" title="45 degree bevel on the bottom edge of each piece (mm), against elephant's foot. 0 = square bottom edge">Bottom bevel</label>
        <span><input type="number" id="splitChamfer" class="ctrl-input-sm mnum" value="0.4" min="0" max="5" step="0.1"> mm</span>
      </div>
      <div class="grow">
        <label for="puzzleEngrave" class="mname"
               title="Engrave the piece id (r1c2) and a north arrow into each piece's underside, 0.6 mm deep">Engrave ids + north arrow</label>
        <input type="checkbox" id="puzzleEngrave" class="mswitch" role="switch" checked>
      </div>
      <div class="grow">
        <button id="puzzleFitTestBtn" type="button" class="alink"
                title="Download an STL with one two-piece joint per clearance (0.2 to 0.5 mm), each labelled underneath">Print a fit-test joint</button>
      </div>
      <div class="grow grow-note">
        <span class="mhint">{{ store.cutView === 'edit' ? 'Drag a red line in the preview to move that cut.'
          : 'Choose Move under Cut lines to drag the cuts in the preview.' }}</span>
        <button type="button" class="alink" title="Back to equal pieces" @click="resetCuts">Reset dragged cuts</button>
      </div>
    </div>
  </section>
</template>
<script setup lang="ts">
import { computed, ref } from 'vue';
import { el as _el, val as _val } from '../../../composables/dom-fields';
import { injectModelView } from './useModelView';
import { updatePuzzlePreview, resetPuzzleEdges } from '../../../../modules/export/viewer/pieces.js';

const { store, formTick, isCity, splitOn, setSplit, bedFit, useBedGrid, onPieceInput, panelMode } = injectModelView();
// Joints drill-in of the Pieces card.
const jointsOpen = ref(false);
const jointSummary = computed(() => {
  void formTick.value;
  const sel = _el('splitKnobShape') as HTMLSelectElement | null;
  const shape = (sel?.selectedOptions[0]?.text || 'Notched').replace(/\s*\(.*\)/, '');
  const tabs = knobShapeVal.value === 'notched' ? ` · ${tabsVal.value} tab${tabsVal.value === 1 ? '' : 's'}` : '';
  return `${shape} · ${_val('splitClearance') || '0.45'} mm${tabs}`;
});
const knobShapeVal = computed(() => { void formTick.value; return _val('splitKnobShape') || 'notched'; });
const tabsVal = computed(() => { void formTick.value; return parseInt(_val('splitTabsPerEdge'), 10) === 1 ? 1 : 2; });
/** Segmented Tabs per edge: sets the hidden #splitTabsPerEdge and fires change so the preview redraws. */
function setTabs(n: number) {
  const el = _el('splitTabsPerEdge') as HTMLInputElement | null;
  if (!el) return;
  el.value = String(n);
  el.dispatchEvent(new Event('change', { bubbles: true }));
}

const CUT_VIEWS = [
  { id: 'hidden', label: 'Hide', title: 'No cut lines in the preview' },
  { id: 'show', label: 'Show', title: 'Show where the pieces are cut; dragging only turns the view' },
  { id: 'edit', label: 'Move', title: 'Show the cuts and drag one to move it' },
] as const;
function setCutView(v: 'hidden' | 'show' | 'edit') {
  store.cutView = v;
  updatePuzzlePreview();
}

function onSplitToggle(e: Event) {
  setSplit((e.target as HTMLInputElement).checked);
}
function resetCuts() {
  resetPuzzleEdges();
}
</script>
<style scoped>
.mcard { background: var(--panel-card, #232326); border-radius: 18px; padding: 14px 16px; }
.mcap {
  display: flex; align-items: center; gap: 6px; margin-bottom: 8px;
  font-size: 11px; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--text-muted);
}
.mhint { font-size: 12px; color: var(--text-muted); line-height: 1.4; }
/* Label with a hint under it, beside a control (Joints: Tabs per edge). */
.mstack { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; text-align: left; }
.mstack .mname { flex: none; }
.mstack .mhint { text-align: left; }
.mname { font-weight: 600; font-size: 13px; color: var(--text, #e0e0e0); }
.mselect { background: #2c2c2e; color: inherit; border: 0; border-radius: 10px; padding: 6px 10px; font-size: 13px; }
.mnum { width: 60px; }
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
.mseg { display: flex; background: #2c2c2e; border-radius: 10px; padding: 3px; gap: 2px; margin-bottom: 10px; }
.mseg button {
  flex: 1; border: 0; border-radius: 8px; padding: 5px 0; background: none; color: var(--text-muted);
  font-size: 12px; cursor: pointer;
}
.mseg button.on { background: #3a3a3c; color: #f5f5f7; font-weight: 600; }
.mseg-inline { width: 168px; margin-bottom: 0; }
.mseg-inline button { padding: 5px 8px; }
/* Grouped rows (iOS-style): a hairline above every row but the first, chevrons in muted colour. */
.mgroup .grow {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  width: 100%; min-height: 38px; padding: 8px 0; border-top: 1px solid var(--border-color, #2c2c31);
  background: none; border-left: 0; border-right: 0; border-bottom: 0; color: inherit; font: inherit; text-align: left;
}
.grow-btn { cursor: pointer; }
.mgroup .grow-back { border-top: 0; cursor: pointer; color: #0a84ff; font-size: 13px; font-weight: 600; }
.grow-note { flex-wrap: wrap; }
.chev { color: var(--text-muted); font-size: 13px; }
.alink { background: none; border: 0; padding: 0; cursor: pointer; color: #0a84ff; font-size: 13px; }
.mnum-sm { width: 44px; }
.mseg-auto { width: auto; }
.mgroup .grow .mhint { text-align: right; }
</style>
