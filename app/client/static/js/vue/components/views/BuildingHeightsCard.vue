<template>
  <!-- Extrude: "Building heights" card (mockups 2026-11-21 04, 2026-11-02-pano-heights).
       Street View heights from the city's saved reports; setting in appState.panoHeights, sent as
       `panorama_heights` by the preview fetch and the model build (modules/layers/pano-heights.js). -->
  <section class="bh" id="buildingHeightsCard">
    <div class="bh-cap">Building heights
      <button type="button" class="bh-link" :aria-expanded="what" @click="what = !what">What is this?</button></div>
    <div class="bh-grp">
      <div class="bh-row">
        <div><div class="bh-name">Street View heights</div><div class="bh-hint">{{ summary }}</div></div>
        <input type="checkbox" class="bh-switch" role="switch" aria-label="Street View heights"
               :checked="on" @change="setOn(($event.target as HTMLInputElement).checked)">
      </div>
      <template v-if="on">
        <div v-if="reports.length" class="bh-row">
          <div class="bh-name">Report</div>
          <select class="bh-select" aria-label="Report" :value="pano.report" @change="setReport(($event.target as HTMLSelectElement).value)">
            <option value="">{{ newestLabel }}</option>
            <option v-for="r in reports" :key="r.name" :value="r.name">{{ r.name.replace(/_/g, " ") }}</option>
          </select>
        </div>
        <div v-else class="bh-row"><div class="bh-hint">No Street View report covers this box.</div></div>
        <div class="bh-row">
          <div><div class="bh-name">Include single readings</div><div class="bh-hint">{{ singleHint }}</div></div>
          <input type="checkbox" class="bh-switch" role="switch" aria-label="Include single readings"
                 :checked="pano.singles" @change="setSingles(($event.target as HTMLInputElement).checked)">
        </div>
      </template>
    </div>
    <p v-if="what" class="bh-note">Heights read from Street View panoramas by the height tools. A building seen in two or more
      panoramas that agree is trusted most; one panorama alone is a single reading. Buildings with a tagged or surveyed height keep it.</p>
    <p v-if="on" class="bh-note">Never replaces OSM tags, survey or LiDAR heights<template v-if="kept"> ({{ kept }} buildings kept theirs)</template>.
      <template v-if="unused"> {{ unused }} older {{ unused === 1 ? 'report is' : 'reports are' }} not used.</template>
      <button type="button" class="bh-link" @click="openTools">Tools ›</button></p>
    <p v-else class="bh-note">Off: {{ count }} buildings use the 10 m estimate</p>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { useAppStore } from '../../stores/app';
import { panoAppliedCount, panoKeptCount } from '../../../modules/layers/pano-heights.js';
import { loadCityData } from '../../../modules/layers/city-overlay.js';
import { switchView } from '../../../modules/ui/view-management.js';

const store = useAppStore() as any;
const what = ref(false);
const reportsRaw = ref<any[]>([]);
const pano = computed(() => store.panoHeights);
const on = computed(() => pano.value.mode !== 'off');
const stats = computed<any>(() => (store.osmCityData as any)?.panorama_heights || null);
const count = computed(() => (store.osmCityData as any)?.buildings?.features?.length ?? 0);
const applied = computed(() => panoAppliedCount(stats.value));
const kept = computed(() => panoKeptCount(stats.value));
const reports = computed(() => reportsRaw.value.filter((r) => r.rows_in_bbox > 0 || !r.superseded_by));
const used = computed(() => (stats.value?.reports || []).filter((r: any) => r.applied > 0).length);
const unused = computed(() => Math.max(0, reportsRaw.value.length - Math.max(1, used.value)));
const newestLabel = computed(() => {
  const r = reportsRaw.value.find((x) => !x.superseded_by) || reportsRaw.value[0];
  return r ? `${r.name.replace(/_/g, " ")}, newest` : 'Newest report';
});
const singleCount = computed(() => {
  const f = (store.osmCityData as any)?.buildings?.features || [];
  return f.filter((x: any) => x.properties?.height_source === 'panorama_single' || x.properties?.height_single_off).length;
});
const summary = computed(() => {
  if (!on.value) return 'Off';
  if (!stats.value) return 'Reads the saved Street View reports for this box';
  const n = stats.value.reports?.filter((r: any) => r.applied > 0).length ?? 0;
  return `${applied.value} buildings from ${n} report${n === 1 ? '' : 's'}`;
});
const singleHint = computed(() => (applied.value
  ? `${singleCount.value} of the ${applied.value + (pano.value.singles ? 0 : singleCount.value)} come from one panorama`
  : 'Heights seen in one panorama only'));

let seq = 0;
async function loadReports() {
  const b = store.currentDemBbox || store.selectedRegion;
  if (!b || b.north == null) { reportsRaw.value = []; return; }
  const mine = ++seq;
  try {
    const q = new URLSearchParams({ north: b.north, south: b.south, east: b.east, west: b.west, all: 'true' });
    const res = await fetch(`/api/cities/height-reports?${q}`);
    if (!res.ok) throw new Error(String(res.status));
    const j = await res.json();
    if (mine === seq) reportsRaw.value = j.reports || [];
  } catch { if (mine === seq) reportsRaw.value = []; }
}
watch(() => [store.currentDemBbox, store.selectedRegion], loadReports, { immediate: true, deep: true });

function change(patch: Record<string, unknown>) {
  store.panoHeights = { ...store.panoHeights, ...patch };
  loadCityData();
}
const setOn = (v: boolean) => change({ mode: v ? 'auto' : 'off' });
const setReport = (v: string) => change({ report: v });
const setSingles = (v: boolean) => change({ singles: v });
const openTools = () => switchView('heights');
</script>

<style scoped>
.bh-cap { display: flex; align-items: center; margin: 0 4px 6px; font-size: 11px; font-weight: 600;
  letter-spacing: .06em; text-transform: uppercase; color: var(--text-muted); }
.bh-cap .bh-link { margin-left: auto; font-size: 12px; text-transform: none; letter-spacing: 0; font-weight: 400; }
.bh-grp { background: #2c2c2e; border-radius: 14px; overflow: hidden; }
.bh-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 10px 14px; min-height: 44px; }
.bh-row + .bh-row { border-top: 1px solid #3a3a3c; }
.bh-name { font-weight: 600; font-size: 13px; color: var(--text, #e0e0e0); }
.bh-hint { font-size: 12px; color: var(--text-muted); line-height: 1.4; }
.bh-note { margin: 8px 4px 0; font-size: 12px; color: var(--text-muted); line-height: 1.4; }
.bh-note .bh-link { margin-left: 4px; }
.bh-link { background: none; border: 0; padding: 0; cursor: pointer; color: #0a84ff; font-size: 12px; text-decoration: none; }
.bh-select { background: #3a3a3c; color: inherit; border: 0; border-radius: 10px; padding: 6px 10px; font-size: 13px; max-width: 60%; }
.bh-switch { appearance: none; -webkit-appearance: none; flex: none; position: relative; cursor: pointer;
  width: 40px; height: 24px; border-radius: 999px; background: #48484a; margin: 0; transition: background .15s; }
.bh-switch::after { content: ""; position: absolute; top: 2px; left: 2px; width: 20px; height: 20px;
  border-radius: 50%; background: #fff; transition: left .15s; }
.bh-switch:checked { background: #30d158; }
.bh-switch:checked::after { left: 18px; }
.bh-switch:focus-visible, .bh-select:focus-visible, .bh-link:focus-visible { outline: 2px solid #0a84ff; outline-offset: 2px; }
</style>
