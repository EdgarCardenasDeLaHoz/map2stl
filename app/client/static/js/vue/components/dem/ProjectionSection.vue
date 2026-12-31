<template>
  <CollapsibleSection title="🌍 Projection">

    <!-- Projection + Clip NaNs on one compact row -->
    <div style="display:grid;grid-template-columns:1fr auto;gap:6px;align-items:center;">
      <select id="paramProjection" class="ctrl-select" style="font-size:11px;" aria-label="Projection mode"
              title="Server-side projection applied to all layers before returning.">
        <option value="none">None (Plate Carrée)</option>
        <optgroup label="Cylindrical">
          <option value="cosine" selected>Cosine Correction</option>
          <option value="mercator">Web Mercator (conformal)</option>
          <option value="equidistant">Equidistant Cylindrical</option>
          <option value="lambert">Lambert Equal-Area</option>
          <option value="equal_area">Cylindrical Equal-Area</option>
          <option value="miller">Miller Cylindrical</option>
          <option value="gall">Gall Stereographic</option>
        </optgroup>
        <optgroup label="Azimuthal and conic">
          <option value="laea">Lambert azimuthal (equal-area)</option>
          <option value="lcc">Lambert conic (conformal)</option>
        </optgroup>
        <optgroup label="Pseudocylindrical">
          <option value="sinusoidal">Sinusoidal (equal-area)</option>
        </optgroup>
      </select>
      <label class="check-label" style="font-size:11px;white-space:nowrap;"
             title="Strip all-NaN border rows/columns introduced by projection warping.">
        <input type="checkbox" id="paramClipNans" checked aria-label="Clip projection NaN edges"> Clip edges
      </label>
    </div>
    <button type="button" id="projectionCompareBtn" class="btn btn-secondary"
            style="font-size:11px;margin-top:6px;width:100%;"
            :disabled="!store.selectedRegion"
            title="See the loaded DEM in every projection side by side, with the distortion of each."
            @click="openCompare">
      Compare projections…
    </button>
    <ProjectionCompare :open="compareOpen" :region="store.selectedRegion?.name || ''" :current="compareCurrent"
                       :bbox="compareBbox" :maintain-dimensions="compareMaintain"
                       @close="compareOpen = false" @applied="onApplied" />
    <div id="projectionDescription" style="font-size:11px;color:var(--text-dim);margin-top:3px;">
      Horizontal scaling by cos(latitude). Corrects east-west distances.
    </div>

    <label class="check-label" style="font-size:11px;color:#aaa;margin-top:4px;"
           title="Off (default): output shape reflects the projection's true geographic aspect ratio — switching projections visibly changes the canvas shape. On: output always keeps the DEM's current pixel dimensions (legacy behavior), only the content within that fixed grid warps.">
      <input type="checkbox" id="paramMaintainDimensions" aria-label="Maintain fixed output dimensions across projections"> Keep fixed canvas shape across projections
    </label>
    <div id="noneProjectionNote" style="font-size:11px;color:var(--text-dim);margin-top:3px;">
      Note: "None" is equal-angle (equal degrees lat/lon per pixel), not equal-distance — pixels are only square on the ground near the equator. This is standard Plate Carrée convention, not a bug.
    </div>

    <!-- Auto-reload -->
    <div style="margin-top:6px;">
      <label class="check-label" style="font-size:11px;color:#aaa;"
             title="Automatically reload all layers when bounding box or region changes.">
        <input type="checkbox" id="autoReloadLayers" checked aria-label="Auto reload layers on bbox change"> Auto-reload on bbox change
      </label>
    </div>

    <!-- Map tile / terrain overlay mirrors: View → Canvas (VisualizationSection.vue). -->

  </CollapsibleSection>
</template>
<script setup lang="ts">
import { ref } from 'vue';
import CollapsibleSection from '../shared/CollapsibleSection.vue';
import ProjectionCompare from './ProjectionCompare.vue';
import { useAppStore } from '../../stores/app';

const store = useAppStore();
const compareOpen = ref(false);
const compareCurrent = ref('none');
const compareBbox = ref<{ north: number; south: number; east: number; west: number } | null>(null);
const compareMaintain = ref(false);

/** The view reads the legacy controls (the live state) when it opens. */
function openCompare() {
  const select = document.getElementById('paramProjection') as HTMLSelectElement | null;
  compareCurrent.value = select?.value || 'none';
  compareMaintain.value = !!(document.getElementById('paramMaintainDimensions') as HTMLInputElement | null)?.checked;
  const b = (store.currentDemBbox || store.selectedRegion) as { north: number; south: number; east: number; west: number } | null;
  compareBbox.value = b && Number.isFinite(b.north) ? { north: b.north, south: b.south, east: b.east, west: b.west } : null;
  compareOpen.value = true;
}

/** The choice is already saved; make Edit follow it like a change of the select would. */
function onApplied(id: string) {
  const select = document.getElementById('paramProjection') as HTMLSelectElement | null;
  if (!select) return;
  select.value = id;
  select.dispatchEvent(new Event('change', { bubbles: true }));
}
</script>
