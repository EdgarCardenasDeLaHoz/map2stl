<template>
  <!-- Pieces view (F-VIEWMODES phase B): the split job's pieces, one colour each. -->
  <template v-if="viewMode === 'pieces'">
    <div v-if="!splitOn" class="vm-placeholder vm-chip vm-card">
      <div>Turn on Split into pieces to see the pieces</div>
      <button type="button" class="vm-btn" @click="setSplit(true)">Turn on Split into pieces</button>
    </div>
    <div v-else-if="splitRunning" class="vm-placeholder vm-chip vm-card">
      <div>Splitting… {{ splitPct }}%</div>
      <div class="vm-prog"><div :style="{ width: splitPct + '%' }"></div></div>
      <div class="vm-note">{{ splitMsg }}</div>
      <button type="button" class="vm-btn" @click="cancelSplit">Cancel</button>
    </div>
    <div v-else-if="!pieces.length" class="vm-placeholder vm-chip vm-card">
      <div>No pieces yet for these settings</div>
      <button type="button" class="vm-btn vm-primary" @click="splitNow">Split now</button>
      <div class="vm-note">Runs the same job as the download, so the download reuses it.</div>
      <div v-if="splitError" class="vm-note vm-err">{{ splitError }}</div>
    </div>
    <template v-else>
      <div class="vm-pieces vm-chip" aria-label="Pieces">
        <div class="vm-pieces-head">
          <b>{{ pieces.length }} pieces · {{ gridLabel }}</b>
          <span><button type="button" class="vm-link" @click="setAllPieces(true)">All</button> ·
            <button type="button" class="vm-link" @click="setAllPieces(false)">None</button></span>
        </div>
        <div class="vm-pieces-list">
          <div v-for="p in pieces" :key="p.key" class="vm-prow" :class="{ sel: selectedPiece === p.key }"
               @click="pickPiece(p.key)">
            <span class="vm-dot" :style="{ background: p.color }"></span>
            <span class="vm-pkey">{{ p.key }}</span>
            <span class="vm-psize">{{ p.sizeText }}</span>
            <input type="checkbox" class="mswitch" role="switch" :aria-label="'Show ' + p.key"
                   :checked="pieceShown[p.key] !== false" @click.stop
                   @change="onPieceSwitch(p.key, $event)">
          </div>
        </div>
        <label class="vm-explode">Explode
          <input type="range" min="0" max="30" step="1" :value="explodeMm" aria-label="Explode in mm"
                 @input="onExplode">
          <span>{{ explodeMm }} mm</span>
        </label>
        <button v-if="selectedPiece" type="button" class="vm-btn" @click="toggleIsolate">
          {{ isolated ? 'Show all' : 'Isolate ' + selectedPiece }}</button>
      </div>
      <div class="vm-info vm-chip">
        <span class="vm-scale">Split in {{ splitSeconds }} s</span>
        <button type="button" class="vm-link" :class="{ 'vm-stale': piecesStale }" @click="splitNow">
          {{ piecesStale ? 'Settings changed — Split again' : 'Split again' }}</button>
      </div>
    </template>
  </template>
</template>
<script setup lang="ts">
import { injectModelView } from './useModelView';
import { injectPieces } from './usePieces';

const { viewMode, splitOn, setSplit } = injectModelView();
const {
  pieces, splitRunning, splitPct, splitMsg, splitError, splitSeconds, selectedPiece, isolated, explodeMm,
  pieceShown, piecesStale, gridLabel, splitNow, cancelSplit, pickPiece, onPieceSwitch, setAllPieces,
  onExplode, toggleIsolate,
} = injectPieces();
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
/* Above the preview status box at the bottom left. */
.vm-info { position: absolute; left: 10px; bottom: 72px; display: flex; align-items: center; gap: 10px; padding: 6px 10px; font-size: 11px; max-width: 70%; }
.vm-scale { color: var(--text-muted, #98989d); }
.vm-placeholder.vm-card { display: flex; flex-direction: column; align-items: center; gap: 10px; text-align: center; pointer-events: auto; }
.vm-note { font-size: 11px; color: var(--text-muted, #98989d); max-width: 260px; }
.vm-err { color: #ff6961; }
.vm-btn { border: 0; background: #3a3a3c; color: #f5f5f7; border-radius: 8px; padding: 6px 12px; font-size: 12px; cursor: pointer; }
.vm-btn.vm-primary { background: #0a84ff; font-weight: 600; }
.vm-link { border: 0; background: none; color: #0a84ff; cursor: pointer; font-size: 12px; padding: 0; }
.vm-stale { color: #ff9f0a; font-weight: 600; }
.vm-prog { width: 220px; height: 6px; border-radius: 3px; background: #3a3a3c; overflow: hidden; }
.vm-prog > div { height: 100%; background: #0a84ff; }
.vm-pieces { position: absolute; right: 10px; top: 56px; width: 250px; max-height: calc(100% - 140px); display: flex; flex-direction: column; gap: 8px; padding: 10px; }
.vm-pieces-head { display: flex; justify-content: space-between; align-items: center; }
.vm-pieces-list { overflow-y: auto; display: flex; flex-direction: column; gap: 2px; }
.vm-prow { display: flex; align-items: center; gap: 8px; padding: 4px 6px; border-radius: 8px; cursor: pointer; }
.vm-prow.sel { background: #3a3a3c; }
.vm-dot { width: 10px; height: 10px; border-radius: 50%; flex: none; }
.vm-pkey { font-weight: 600; width: 38px; }
.vm-psize { flex: 1; color: var(--text-muted, #98989d); font-variant-numeric: tabular-nums; font-size: 11px; }
.vm-explode { display: flex; align-items: center; gap: 8px; }
.vm-explode input { flex: 1; min-width: 0; }
.vm-placeholder { position: absolute; top: 50%; left: 50%; transform: translate(-50%, -50%); padding: 18px 26px; font-size: 14px; pointer-events: none; }
</style>
