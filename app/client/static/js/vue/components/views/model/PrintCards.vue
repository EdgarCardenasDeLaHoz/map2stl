<template>
  <!-- ═══ PRINT (Print view only) ═══ -->
  <section v-if="panelMode === 'print'" class="mcard mgroup" aria-label="Print">
    <div class="mcap">Print</div>
    <div class="grow"><div class="mname">Printer</div><span class="mhint">{{ PRINTER_NAME }}</span></div>
    <div class="grow">
      <div class="mname">Piece</div>
      <select v-model="printPiece" class="mselect vm-pselect" aria-label="Piece to slice" :disabled="sliceRunning || !printOptions.length">
        <option v-for="o in printOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
      </select>
    </div>
    <div class="grow">
      <div class="mname">Profile</div>
      <select v-model="printProfile" class="mselect vm-pselect" aria-label="Print profile" :disabled="sliceRunning"
              :title="profileNote">
        <option v-for="p in printProfiles" :key="p.id" :value="p.id">{{ p.label }}</option>
      </select>
    </div>
    <div v-if="profileNote" class="mhint vm-pnote">{{ profileNote }}</div>
    <template v-if="!splitTask">
      <template v-if="splitRunning">
        <div class="vm-prog vm-prog-full"><div :style="{ width: splitPct + '%' }"></div></div>
        <div class="mhint vm-pnote">Preparing the pieces… {{ splitPct }}% · {{ splitMsg }}
          <button type="button" class="mcap-link" @click="cancelSplit">Cancel</button></div>
      </template>
      <template v-else>
        <div v-if="splitError" class="mhint warn vm-pnote">{{ splitError }}</div>
        <div class="mhint vm-pnote">Slicing needs the model cut into pieces first. This can take a minute.</div>
        <button type="button" class="btn btn-secondary mdownload vm-pbtn" @click="splitNow">Prepare print pieces</button>
      </template>
    </template>
    <div v-if="sliceStale" class="mhint warn vm-pnote">The split changed — slice again</div>
    <button type="button" class="btn btn-primary mdownload vm-pbtn" :disabled="!splitTask || !printPiece || sliceRunning"
            @click="sliceNow">{{ slice ? 'Slice again' : 'Slice' }}</button>
    <template v-if="sliceRunning">
      <div class="vm-prog vm-prog-full"><div :style="{ width: slicePct + '%' }"></div></div>
      <div class="mhint vm-pnote">{{ slicePct }}% · {{ sliceMsg }}</div>
    </template>
    <div v-if="sliceError" class="mhint vm-pnote vm-err">{{ sliceError }}</div>
  </section>

  <!-- ═══ RESULT (Print view, after a slice) ═══ -->
  <section v-if="panelMode === 'print' && showSlice" class="mcard mgroup" aria-label="Result">
    <div class="mcap">Result</div>
    <div class="grow"><div class="mname">Print time</div><span class="vm-val">{{ statTime }}</span></div>
    <div class="grow"><div class="mname">Filament</div><span class="vm-val">{{ statFilament }}</span></div>
    <div class="grow"><div class="mname">Layers</div><span class="vm-val">{{ layerCount }}</span></div>
    <div class="vm-print-btns">
      <button type="button" class="vm-btn" :disabled="curaBusy" @click="openInCura">Open in Cura ↗</button>
      <a class="vm-btn vm-dl" :href="gcodeHref" download>⬇ G-code</a>
    </div>
    <div v-if="curaNote" class="mhint vm-pnote" :class="{ 'vm-err': curaFailed }">{{ curaNote }}</div>
  </section>
</template>
<script setup lang="ts">
import { injectModelView } from './useModelView';
import { injectPieces } from './usePieces';
import { injectSlice } from './useSlice';

const { panelMode } = injectModelView();
const { splitTask, splitRunning, splitPct, splitMsg, splitError, splitNow, cancelSplit } = injectPieces();
const {
  PRINTER_NAME, printPiece, slice, sliceRunning, slicePct, sliceMsg, sliceError, layerCount, curaBusy, curaNote,
  curaFailed, printProfiles, printProfile, profileNote, printOptions, sliceStale, gcodeHref, statTime,
  statFilament, showSlice, sliceNow, openInCura,
} = injectSlice();
</script>
<style scoped>
.mcard { background: var(--panel-card, #232326); border-radius: 18px; padding: 14px 16px; }
.mcap {
  display: flex; align-items: center; gap: 6px; margin-bottom: 8px;
  font-size: 11px; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--text-muted);
}
.mcap-link {
  margin-left: auto; background: none; border: 0; padding: 0; cursor: pointer;
  color: #0a84ff; font-size: 12px; font-weight: 400; letter-spacing: 0; text-transform: none; text-decoration: none;
}
.mhint.warn { color: #ff9f0a; }
.mhint { font-size: 12px; color: var(--text-muted); line-height: 1.4; }
.mname { font-weight: 600; font-size: 13px; color: var(--text, #e0e0e0); }
.mselect { background: #2c2c2e; color: inherit; border: 0; border-radius: 10px; padding: 6px 10px; font-size: 13px; }
.mdownload { width: 100%; padding: 10px 0; font-size: 14px; font-weight: 600; border-radius: 12px; margin-bottom: 8px; }
/* Grouped rows (iOS-style): a hairline above every row but the first, chevrons in muted colour. */
.mgroup .grow {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  width: 100%; min-height: 38px; padding: 8px 0; border-top: 1px solid var(--border-color, #2c2c31);
  background: none; border-left: 0; border-right: 0; border-bottom: 0; color: inherit; font: inherit; text-align: left;
}
.vm-err { color: #ff6961; }
.vm-btn { border: 0; background: #3a3a3c; color: #f5f5f7; border-radius: 8px; padding: 6px 12px; font-size: 12px; cursor: pointer; }
.vm-prog { width: 220px; height: 6px; border-radius: 3px; background: #3a3a3c; overflow: hidden; }
.vm-prog > div { height: 100%; background: #0a84ff; }
.vm-prog-full { width: 100%; }
.vm-print-btns { display: flex; gap: 8px; margin-top: 10px; }
.vm-pnote { margin-top: 6px; }
.vm-pselect { flex: 0 1 auto; min-width: 0; max-width: 70%; margin-left: 10px; text-overflow: ellipsis; } /* shrinks in a narrow panel; the full text is in the open list */
.vm-pbtn { margin-top: 10px; margin-bottom: 0; }
.vm-val { font-weight: 600; font-variant-numeric: tabular-nums; }
.mgroup .grow .mhint { text-align: right; }
.vm-print-btns .vm-btn { flex: 1; text-align: center; text-decoration: none; }
</style>
