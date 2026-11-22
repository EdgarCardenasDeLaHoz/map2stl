<template>
  <div class="main-header">
    <!-- Short title so the header stays on one line from 1024 px up (UI audit 2026-09-30). -->
    <div class="main-title" title="3D Maps: globe &amp; map selector">3D Maps</div>
    <!-- Context pill: what is open (design guidelines §2). Click: back to the region list. -->
    <button type="button" class="ctx-pill" id="regionContextPill"
            :title="regionPill ? `${regionPill.name}: choose another region` : 'Choose a region'" @click="goExplore">
      <template v-if="regionPill">
        <span aria-hidden="true">📍</span> <b>{{ regionPill.name }}</b>
        <span class="ctx-sub">{{ regionPill.size }}</span>
      </template>
      <template v-else>Choose a region</template>
      <span class="ctx-caret" aria-hidden="true">▾</span>
    </button>
    <div class="tabs">
      <!-- data-view attributes must stay — window.switchView() reads them via querySelector -->
      <button class="tab active" data-view="map" id="tabExplore">
        <span class="tab-step" id="tabStep1" aria-hidden="true"></span>Explore
      </button>
      <span class="tab-arrow" aria-hidden="true">›</span>
      <button class="tab" data-view="dem" id="tabEdit">
        <span class="tab-step" id="tabStep2" aria-hidden="true"></span>Edit
      </button>
      <span class="tab-arrow" aria-hidden="true">›</span>
      <button class="tab" data-view="model" id="tabExtrude">
        <span class="tab-step" id="tabStep3" aria-hidden="true"></span>Extrude
      </button>
    </div>

    <div class="header-actions">
      <!-- Tools: the power tools live here, out of the Beginner view (design guidelines §1).
           Street View heights, Photo solve, Plate align and Benchmark are all built. -->
      <div class="tools-menu">
        <button type="button" id="toolsMenuBtn" class="tools-btn" :class="{ on: TOOL_VIEWS.includes(store.activeView) }"
                aria-haspopup="menu" :aria-expanded="toolsOpen" title="Tools"
                @click.stop="toolsOpen = !toolsOpen; helpOpen = false">Tools <span aria-hidden="true">▾</span></button>
        <div v-if="toolsOpen" class="help-dropdown tools-dropdown" role="menu" @click.stop>
          <button v-for="t in TOOLS" :key="t.label" type="button" role="menuitem" class="help-item"
                  :class="{ soon: !t.view, on: t.view && store.activeView === t.view }"
                  :aria-disabled="!t.view" :title="t.view ? undefined : 'Coming soon'"
                  @click="openTool(t)">
            <span class="help-text"><span class="help-n">{{ t.label }}</span><span class="help-d">{{ t.hint }}</span></span>
            <span v-if="!t.view" class="soon-tag">Soon</span>
          </button>
        </div>
      </div>
      <!-- Region settings save themselves (modules/ui/presets.js, autosave); this says
           whether they have. No Save button: design guidelines §1.5. -->
      <span id="saveSettingsStatus" class="save-status saved" role="status" aria-live="polite">✓ Saved</span>
      <!-- Account & help: keys, diagnostics, guides, results and docs, as one menu (user,
           2026-10-02). Page settings live in each page's right-hand panel. -->
      <div class="help-menu">
        <button type="button" id="helpMenuBtn" class="gear-btn" aria-label="Account and help" title="Account and help"
                aria-haspopup="menu" :aria-expanded="helpOpen" @click.stop="helpOpen = !helpOpen; toolsOpen = false">?</button>
        <div v-if="helpOpen" class="help-dropdown" role="menu" @click.stop>
          <component :is="h.href ? 'a' : 'button'" v-for="h in HELP" :key="h.label" role="menuitem"
                     class="help-item" :href="h.href" :target="h.href ? '_blank' : undefined"
                     :rel="h.href ? 'noopener' : undefined" :type="h.href ? undefined : 'button'"
                     @click="helpOpen = false; h.action?.()">
            <span class="help-ic" aria-hidden="true">{{ h.icon }}</span>
            <span class="help-text"><span class="help-n">{{ h.label }}</span><span class="help-d">{{ h.hint }}</span></span>
          </component>
        </div>
      </div>
    </div>


    <!-- Keys modal -->
    <div v-if="keysOpen" class="keys-overlay" @click.self="keysOpen = false">
      <div class="keys-modal">
        <div class="keys-modal-header">
          <span>🔑 Service Authentication</span>
          <button class="keys-close-btn" aria-label="Close keys dialog" title="Close" @click="keysOpen = false">✕</button>
        </div>

        <div class="keys-modal-body">
          <!-- Earth Engine -->
          <div class="keys-service">
            <div class="keys-service-header">
              <span class="keys-service-name">🌍 Google Earth Engine</span>
              <span v-if="eeStatus === null" class="keys-badge keys-badge-checking">checking…</span>
              <span v-else-if="eeStatus" class="keys-badge keys-badge-ok">✓ Authenticated</span>
              <span v-else class="keys-badge keys-badge-error">✗ Not authenticated</span>
            </div>
            <p class="keys-service-desc">Required for ESA WorldCover land cover and water mask.</p>

            <div v-if="eeStatus === false" class="keys-instructions">
              <!-- Step 1: request an auth URL from the server -->
              <template v-if="!eeAuthUrl">
                <p>Authenticate without leaving the browser — click below, approve access on Google's page, then paste the code back here.</p>
                <button class="btn btn-secondary keys-save-btn" :disabled="eeStarting" @click="startEeAuth">
                  {{ eeStarting ? 'Starting…' : '🌍 Authenticate with Google' }}
                </button>
              </template>
              <!-- Step 2: open the URL, paste the resulting code -->
              <template v-else>
                <p>1. <a :href="eeAuthUrl" target="_blank" rel="noopener" @click="eeUrlOpened = true">Open the Google authorization page</a> and approve access.</p>
                <p>2. Paste the code Google shows you:</p>
                <div class="keys-input-row">
                  <input
                    v-model="eeCode"
                    type="text"
                    class="keys-input"
                    placeholder="Paste authorization code…"
                    @keyup.enter="completeEeAuth"
                  />
                  <button class="btn btn-secondary keys-save-btn" :disabled="!eeCode.trim() || eeCompleting" @click="completeEeAuth">
                    {{ eeCompleting ? 'Verifying…' : 'Submit' }}
                  </button>
                </div>
                <p class="keys-hint">
                  <a href="#" @click.prevent="startEeAuth">Get a new link</a> if this one expired.
                </p>
              </template>
              <p v-if="eeMsg" :class="eeMsgOk ? 'keys-msg-ok' : 'keys-msg-err'">{{ eeMsg }}</p>
              <p class="keys-hint">Don't have an account? <a href="https://earthengine.google.com/signup/" target="_blank" rel="noopener">Sign up free</a> (non-commercial use).</p>
            </div>
          </div>

          <hr class="keys-divider" />

          <!-- OpenTopography -->
          <div class="keys-service">
            <div class="keys-service-header">
              <span class="keys-service-name">🗻 OpenTopography</span>
              <span v-if="otopoStatus === null" class="keys-badge keys-badge-checking">checking…</span>
              <span v-else-if="otopoStatus" class="keys-badge keys-badge-ok">✓ Key configured</span>
              <span v-else class="keys-badge keys-badge-error">✗ No key</span>
            </div>
            <p class="keys-service-desc">Required for downloading SRTM, Copernicus, and ALOS DEM tiles.</p>
            <div class="keys-input-row">
              <input
                v-model="otopoKey"
                type="text"
                class="keys-input"
                placeholder="Paste API key…"
                @keyup.enter="saveOtopoKey"
              />
              <button class="btn btn-secondary keys-save-btn" :disabled="!otopoKey.trim() || otopoSaving" @click="saveOtopoKey">
                {{ otopoSaving ? 'Saving…' : 'Save' }}
              </button>
            </div>
            <p v-if="otopoMsg" :class="otopoMsgOk ? 'keys-msg-ok' : 'keys-msg-err'">{{ otopoMsg }}</p>
            <p class="keys-hint"><a href="https://opentopography.org/developers" target="_blank" rel="noopener">Get a free API key</a></p>
          </div>

          <hr class="keys-divider" />

          <!-- Local SRTM tile folder (the `local` DEM source) -->
          <div class="keys-service">
            <div class="keys-service-header">
              <span class="keys-service-name">🗂 Local SRTM tiles</span>
              <span v-if="tileStore === null" class="keys-badge keys-badge-checking">checking…</span>
              <span v-else-if="tileStore.available" class="keys-badge keys-badge-ok">✓ {{ tileStore.tile_count }} tiles</span>
              <span v-else class="keys-badge keys-badge-error">✗ No tiles</span>
            </div>
            <p class="keys-service-desc">
              The folder of GeoTIFF tiles behind the “Local SRTM Tiles” DEM source. Without it that
              source returns a flat, empty elevation grid.
            </p>
            <p v-if="tileStore && !tileStore.available" class="keys-msg-err">{{ tileStore.note }}</p>
            <div class="keys-input-row">
              <input
                v-model="tilePath"
                type="text"
                class="keys-input"
                placeholder="C:\path\to\srtm_tifs"
                @keyup.enter="saveTilePath"
              />
              <button class="btn btn-secondary keys-save-btn" :disabled="tileBrowsing || tileSaving" @click="browseTilePath">
                {{ tileBrowsing ? 'Picking…' : 'Browse…' }}
              </button>
              <button class="btn btn-secondary keys-save-btn" :disabled="!tilePath.trim() || tileSaving" @click="saveTilePath">
                {{ tileSaving ? 'Checking…' : 'Save' }}
              </button>
            </div>
            <p v-if="tileMsg" :class="tileMsgOk ? 'keys-msg-ok' : 'keys-msg-err'">{{ tileMsg }}</p>
            <p class="keys-hint">
              Pick or paste the folder that holds the <code>.tif</code> files directly. Browse opens
              a dialog on the machine running the server. Saved to <code>config.json</code> as
              <code>ocean_root</code> and applied without a restart.
            </p>
          </div>
        </div>
      </div>
    </div>

    <!-- Diagnostics modal -->
    <div v-if="diagOpen" class="keys-overlay" @click.self="diagOpen = false">
      <div class="keys-modal">
        <div class="keys-modal-header">
          <span>🩺 Diagnostics</span>
          <button class="keys-close-btn" aria-label="Close diagnostics" title="Close" @click="diagOpen = false">✕</button>
        </div>
        <div class="keys-modal-body">
          <p v-if="diag === null" class="keys-service-desc">Loading…</p>
          <template v-else-if="diag">
            <!-- Keys -->
            <div class="keys-service">
              <div class="keys-service-header">
                <span class="keys-service-name">🔑 API keys</span>
              </div>
              <p class="diag-line">OpenTopography key:
                <span :class="diag.auth.opentopo_key ? 'keys-badge keys-badge-ok' : 'keys-badge keys-badge-error'">
                  {{ diag.auth.opentopo_key ? 'configured' : 'missing' }}
                </span>
                <button v-if="!diag.auth.opentopo_key" class="keys-copy-btn" @click="diagOpen=false; openKeys()">Add key</button>
              </p>
            </div>
            <hr class="keys-divider" />
            <!-- DEM sources -->
            <div class="keys-service">
              <div class="keys-service-header"><span class="keys-service-name">🗺️ DEM sources</span></div>
              <p v-for="(s, id) in diag.dem_sources" :key="id" class="diag-line">
                <span :class="s.available ? 'keys-badge keys-badge-ok' : 'keys-badge keys-badge-error'">
                  {{ s.available ? 'ready' : 'unavailable' }}
                </span>
                {{ s.label }}
                <span v-if="s.note" class="keys-hint">— {{ s.note }}</span>
              </p>
            </div>
            <hr class="keys-divider" />
            <!-- Region probe -->
            <div v-if="diag.region_probe" class="keys-service">
              <div class="keys-service-header"><span class="keys-service-name">📐 Selected region</span></div>
              <p class="diag-line">Span: {{ diag.region_probe.span_deg.ns }}° × {{ diag.region_probe.span_deg.ew }}°
                <span :class="diag.region_probe.likely_local_coverage ? 'keys-badge keys-badge-ok' : 'keys-badge keys-badge-error'">
                  {{ diag.region_probe.likely_local_coverage ? 'local coverage likely' : 'too large for local DEM' }}
                </span>
              </p>
              <p class="keys-hint">{{ diag.region_probe.recommendation }}</p>
            </div>
            <div v-else class="keys-service">
              <p class="keys-hint">Select a region to see coverage advice.</p>
            </div>
            <hr class="keys-divider" />
            <!-- Cache -->
            <div class="keys-service">
              <div class="keys-service-header"><span class="keys-service-name">💾 Cache</span></div>
              <p class="diag-line">{{ diag.cache.size_mb }} MB</p>
              <p class="keys-hint keys-code">{{ diag.cache.path }}</p>
            </div>
          </template>
          <p v-else class="keys-msg-err">Failed to load diagnostics.</p>
          <!-- Settings as JSON: the whole Edit panel's settings, for copying or pasting back
               (was the hidden "{ } JSON" strip button, F-UNIFY phase 6b). -->
          <hr class="keys-divider" />
          <div class="keys-service" id="settingsJsonView">
            <div class="keys-service-header"><span class="keys-service-name">{ } Settings as JSON</span></div>
            <p class="keys-hint">Edit the current settings as text, then Apply to update the form.</p>
            <textarea id="settingsJsonEditor" v-model="jsonText" class="diag-json" spellcheck="false"
                      aria-label="Settings JSON editor" @focus="jsonLoadOnce"></textarea>
            <p v-if="jsonError" id="settingsJsonError" class="keys-msg-err">{{ jsonError }}</p>
            <div class="diag-json-btns">
              <button type="button" id="loadJsonSettingsBtn" class="keys-copy-btn" @click="jsonLoad">Reload from the form</button>
              <button type="button" id="applyJsonSettingsBtn" class="keys-copy-btn" @click="jsonApply">Apply</button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { useUiModeStore } from '../../stores/uiMode';
import { useAppStore } from '../../stores/app';
import { formatBboxDims } from '../../../modules/regions/region-geometry.js';

const store = useAppStore();
const helpOpen = ref(false);
const ui = useUiModeStore();
// Screenshot and SOP scripts show every section of a page (or all pages) without clicking.
(window as any).setUiTools = (on: boolean, page?: 'edit' | 'extrude') => ui.setAll(on, page);
const toolsOpen = ref(false);
function closeHelp() { helpOpen.value = false; toolsOpen.value = false; }
onMounted(() => document.addEventListener('click', closeHelp));
onBeforeUnmount(() => document.removeEventListener('click', closeHelp));
// Tools menu (F-UNIFY Phase 4). `view` is the page it opens; no view = not built yet.
const TOOLS: { label: string; hint: string; view?: string }[] = [
  { label: 'Street View heights', hint: 'Measure heights from panoramas for this region', view: 'heights' },
  { label: 'Photo solve', hint: 'Place your own photo and read heights from it', view: 'photo' },
  { label: 'Plate align', hint: 'Line a printed plate up with the map', view: 'plate' },
  { label: 'Benchmark', hint: 'Score heights against LiDAR / 3D Tiles', view: 'benchmark' },
];
const TOOL_VIEWS: string[] = TOOLS.map((t) => t.view).filter((v): v is string => !!v);
function openTool(t: { view?: string }) {
  if (!t.view) return;            // "coming soon": the menu stays open, nothing happens
  toolsOpen.value = false;
  (window as any).switchView?.(t.view);
}
const HELP = [
  { icon: '🔑', label: 'Keys & data folders', hint: 'Earth Engine, OpenTopography, local elevation tiles', action: () => openKeys() },
  { icon: '🩺', label: 'Diagnostics', hint: 'Server, keys, elevation sources, cache', action: () => openDiag() },
  { icon: '📘', label: 'Guides', hint: 'Step-by-step guides with screenshots', href: '/guides' },
  { icon: '📊', label: 'Pipeline results', hint: 'Skyline and registration reports', href: '/reports' },
  { icon: '📋', label: 'API docs', hint: 'Swagger UI', href: '/docs' },
  { icon: '📘', label: 'API reference (ReDoc)', hint: 'The same API, as a document', href: '/redoc' },
  { icon: '📚', label: 'Project docs', hint: 'How map2stl works', href: '/project-docs/' },
  { icon: '🐍', label: 'Python API reference', hint: 'numpy2stl, geo2stl, city2stl', href: '/api-reference/' },
];

const regionPill = computed(() => {
  const r = store.selectedRegion as { name: string; north: number; south: number; east: number; west: number } | null;
  return r ? { name: r.name, size: formatBboxDims(r) } : null;
});

function goExplore() {
  (window as any).switchView?.('map');
}

// Keys modal state
const keysOpen = ref(false);
const eeStatus = ref<boolean | null>(null);
const otopoStatus = ref<boolean | null>(null);
const otopoKey = ref('');
const otopoSaving = ref(false);
const otopoMsg = ref('');
const otopoMsgOk = ref(false);

// Local SRTM tile folder state (the `local` DEM source)
const tileStore = ref<{ path: string | null; available: boolean; tile_count: number; note: string } | null>(null);
const tilePath = ref('');
const tileSaving = ref(false);
const tileBrowsing = ref(false);
const tileMsg = ref('');
const tileMsgOk = ref(false);

// Earth Engine OAuth flow state
const eeAuthUrl = ref('');
const eeUrlOpened = ref(false);
const eeCode = ref('');
const eeStarting = ref(false);
const eeCompleting = ref(false);
const eeMsg = ref('');
const eeMsgOk = ref(false);

async function fetchStatus() {
  eeStatus.value = null;
  otopoStatus.value = null;
  try {
    const res = await fetch('/api/auth/status');
    const data = await res.json();
    eeStatus.value = data.earth_engine?.authenticated ?? false;
    otopoStatus.value = data.opentopo?.authenticated ?? false;
  } catch {
    eeStatus.value = false;
    otopoStatus.value = false;
  }
}

async function fetchTileStore() {
  tileStore.value = null;
  try {
    const res = await fetch('/api/auth/tile-store');
    const data = await res.json();
    tileStore.value = data;
    // Prefill with the configured path so a broken one can be corrected in
    // place rather than retyped from scratch.
    if (!tilePath.value && data.path) tilePath.value = data.path;
  } catch {
    tileStore.value = { path: null, available: false, tile_count: 0, note: 'Could not reach the server.' };
  }
}

function openKeys() {
  keysOpen.value = true;
  eeAuthUrl.value = '';
  eeCode.value = '';
  eeMsg.value = '';
  tileMsg.value = '';
  fetchStatus();
  fetchTileStore();
}

async function startEeAuth() {
  eeStarting.value = true;
  eeMsg.value = '';
  eeAuthUrl.value = '';
  eeUrlOpened.value = false;
  eeCode.value = '';
  try {
    const res = await fetch('/api/auth/earth-engine/start', { method: 'POST' });
    const data = await res.json();
    if (res.ok && data.auth_url) {
      eeAuthUrl.value = data.auth_url;
      window.open(data.auth_url, '_blank', 'noopener');
      eeUrlOpened.value = true;
    } else {
      eeMsg.value = data.error || 'Failed to start authentication.';
      eeMsgOk.value = false;
    }
  } catch {
    eeMsg.value = 'Network error starting authentication.';
    eeMsgOk.value = false;
  } finally {
    eeStarting.value = false;
  }
}

async function completeEeAuth() {
  const code = eeCode.value.trim();
  if (!code) return;
  eeCompleting.value = true;
  eeMsg.value = '';
  try {
    const res = await fetch('/api/auth/earth-engine/complete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code }),
    });
    const data = await res.json();
    if (res.ok && data.ok) {
      eeMsg.value = '✓ Authenticated — water mask and ESA land cover are ready.';
      eeMsgOk.value = true;
      eeStatus.value = true;
      eeAuthUrl.value = '';
      eeCode.value = '';
    } else {
      eeMsg.value = data.error || 'Invalid or expired code — try again.';
      eeMsgOk.value = false;
    }
  } catch {
    eeMsg.value = 'Network error completing authentication.';
    eeMsgOk.value = false;
  } finally {
    eeCompleting.value = false;
  }
}

// Diagnostics modal state
const diagOpen = ref(false);
const diag = ref<any>(null);

const jsonText = ref('');
const jsonError = ref('');
function jsonLoad() {
  jsonError.value = '';
  jsonText.value = JSON.stringify((window as any).collectAllSettings?.() ?? {}, null, 2);
}
function jsonLoadOnce() { if (!jsonText.value) jsonLoad(); }
function jsonApply() {
  try {
    (window as any).applyAllSettings?.(JSON.parse(jsonText.value));
    jsonError.value = '';
    (window as any).showToast?.('Settings applied from JSON', 'success');
  } catch (e: any) {
    jsonError.value = 'Invalid JSON: ' + e.message;
  }
}

async function openDiag() {
  diagOpen.value = true;
  diag.value = null;
  jsonLoad();
  // Include the selected region's bbox so the server can add a coverage probe.
  let qs = '';
  try {
    const r = (window as any).appState?.selectedRegion;
    if (r && r.north != null) {
      qs = `?north=${r.north}&south=${r.south}&east=${r.east}&west=${r.west}`;
    }
  } catch { /* no selection */ }
  try {
    const res = await fetch('/api/diagnostics' + qs);
    diag.value = res.ok ? await res.json() : false;
  } catch {
    diag.value = false;
  }
}

async function saveOtopoKey() {
  const key = otopoKey.value.trim();
  if (!key) return;
  otopoSaving.value = true;
  otopoMsg.value = '';
  try {
    const res = await fetch('/api/auth/opentopo-key', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ key }),
    });
    const data = await res.json();
    if (res.ok) {
      otopoMsg.value = data.applied
        ? '✓ Key saved and applied — OpenTopography DEM sources are ready.'
        : '✓ Key saved — restart the server to apply.';
      otopoMsgOk.value = true;
      otopoStatus.value = true;
      otopoKey.value = '';
    } else {
      otopoMsg.value = data.error || 'Failed to save key.';
      otopoMsgOk.value = false;
    }
  } catch {
    otopoMsg.value = 'Network error saving key.';
    otopoMsgOk.value = false;
  } finally {
    otopoSaving.value = false;
  }
}

async function browseTilePath() {
  // The dialog opens on the server's desktop, not in this page: a browser is not
  // allowed to report an absolute path, and the path is exactly what config.json
  // needs. Same machine, so the two are equivalent from the user's side.
  tileBrowsing.value = true;
  tileMsg.value = '';
  try {
    const res = await fetch('/api/auth/tile-store/browse', { method: 'POST' });
    const data = await res.json();
    if (res.status === 501) {
      tileMsg.value = `${data.error || 'No folder dialog on the server.'} Type the path instead.`;
      tileMsgOk.value = false;
      return;
    }
    if (!res.ok) {
      tileMsg.value = data.error || 'Could not open the folder dialog.';
      tileMsgOk.value = false;
      return;
    }
    if (data.cancelled || !data.path) return;
    tilePath.value = data.path;
    // Picking a folder is the whole gesture; making the user press Save
    // afterwards would only be a second chance to change nothing.
    await saveTilePath();
  } catch {
    tileMsg.value = 'Network error opening the folder dialog.';
    tileMsgOk.value = false;
  } finally {
    tileBrowsing.value = false;
  }
}

async function saveTilePath() {
  const path = tilePath.value.trim();
  if (!path) return;
  tileSaving.value = true;
  tileMsg.value = '';
  try {
    const res = await fetch('/api/auth/tile-store', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path }),
    });
    const data = await res.json();
    if (res.ok && data.saved) {
      tileStore.value = data;
      tileMsg.value = `✓ ${data.tile_count} tiles found — the Local SRTM Tiles source is ready.`;
      tileMsgOk.value = true;
      // The source list is built from availability, so refresh it: the option
      // was disabled a moment ago and is selectable now.
      (window as any).populateDemSources?.();
    } else {
      tileMsg.value = data.error || 'Could not use that folder.';
      tileMsgOk.value = false;
    }
  } catch {
    tileMsg.value = 'Network error saving the folder.';
    tileMsgOk.value = false;
  } finally {
    tileSaving.value = false;
  }
}

</script>

<style scoped>
.header-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-left: auto;
  flex-shrink: 0;
}

.save-status {
  font-size: 12px;
  color: var(--text-muted);
  white-space: nowrap;
  margin-right: 4px;
}
.save-status.saved   { color: var(--text-muted); }
.save-status.pending { color: var(--text-muted); }
.save-status.failed  { color: #ff6b6b; }

.ctx-pill {
  display: inline-flex; align-items: center; gap: 6px; flex-shrink: 1; min-width: 0;
  background: #2c2c2e; color: #f5f5f7; border: 0; border-radius: 999px; padding: 6px 12px;
  font-size: 13px; cursor: pointer; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.ctx-pill:hover { background: #3a3a3c; }
.ctx-caret { font-size: 10px; color: var(--text-muted); }
.ctx-sub { color: var(--text-muted); }
.gear-btn {
  width: 32px; height: 32px; border-radius: 999px; border: 0; cursor: pointer;
  background: #2c2c2e; color: var(--text-muted); font-size: 14px;
}
.gear-btn:hover { background: #3a3a3c; color: #f5f5f7; }
.help-menu, .tools-menu { position: relative; }
.tools-btn {
  height: 32px; padding: 0 12px; border-radius: 8px; border: 0; cursor: pointer;
  background: #2c2c2e; color: #f5f5f7; font-size: 13px; white-space: nowrap;
}
.tools-btn:hover { background: #3a3a3c; }
.tools-btn.on { outline: 2px solid #0a84ff; }
.tools-btn:focus-visible { outline: 2px solid #0a84ff; }
.tools-dropdown { width: 310px; }
.help-item.soon { opacity: 0.55; cursor: default; }
.help-item.soon:hover { background: none; }
.help-item.on { background: #3a3a3c; }
.soon-tag { margin-left: auto; font-size: 10px; color: var(--text-muted); border: 1px solid #3a3a3c; border-radius: 999px; padding: 1px 7px; }
#helpMenuBtn { font-weight: 700; font-size: 15px; }
.help-dropdown {
  position: absolute; right: 0; top: 40px; z-index: 9000; width: 300px; padding: 6px;
  background: #2c2c2e; border-radius: 14px; box-shadow: 0 8px 30px rgba(0, 0, 0, 0.55);
}
.help-item {
  display: flex; align-items: center; gap: 10px; width: 100%; padding: 8px 10px; border: 0;
  border-radius: 10px; background: none; color: #f5f5f7; text-align: left; text-decoration: none;
  font: inherit; cursor: pointer;
}
.help-item:hover, .help-item:focus-visible { background: #3a3a3c; outline: none; }
.help-ic { width: 26px; height: 26px; border-radius: 8px; background: #3a3a3c; display: grid; place-items: center; flex: none; }
.help-text { display: flex; flex-direction: column; min-width: 0; }
.help-n { font-weight: 600; font-size: 13px; }
.help-d { color: var(--text-muted); font-size: 12px; }

/* Keys modal overlay */
.keys-overlay {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.6);
  z-index: 9000;
  display: flex;
  align-items: center;
  justify-content: center;
}

.keys-modal {
  background: #2a2a2a;
  border: 1px solid #444;
  border-radius: 8px;
  width: 480px;
  max-width: 95vw;
  box-shadow: 0 8px 32px rgba(0, 0, 0, 0.6);
}

.keys-modal-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px 16px;
  border-bottom: 1px solid #444;
  font-weight: 600;
  font-size: 14px;
  color: #e0e0e0;
}

.keys-close-btn {
  background: none;
  border: none;
  color: #aaa;
  cursor: pointer;
  font-size: 16px;
  padding: 0 4px;
}
.keys-close-btn:hover { color: #fff; }

.keys-modal-body {
  padding: 16px;
}

.keys-service {
  padding: 4px 0 8px;
}

.keys-service-header {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 4px;
}

.keys-service-name {
  font-weight: 600;
  font-size: 13px;
  color: #ddd;
}

.keys-badge {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 10px;
  font-weight: 500;
}
.keys-badge-ok      { background: #1a4a1a; color: #6fcf6f; }
.keys-badge-error   { background: #4a1a1a; color: #cf6f6f; }
.keys-badge-checking { background: #333; color: var(--text-dim); }

.keys-service-desc {
  font-size: 12px;
  color: var(--text-dim);
  margin: 4px 0 8px;
}

.keys-instructions {
  background: #1e1e1e;
  border-radius: 6px;
  padding: 10px 12px;
  margin-top: 6px;
  font-size: 12px;
  color: #ccc;
}
.keys-instructions p { margin: 4px 0; }

.keys-code {
  flex: 1;
  background: #111;
  border: 1px solid #333;
  border-radius: 4px;
  padding: 5px 8px;
  font-size: 11px;
  color: #a0d0ff;
  word-break: break-all;
}

.keys-copy-btn {
  background: #404040;
  border: 1px solid #555;
  color: #ccc;
  border-radius: 4px;
  padding: 4px 10px;
  font-size: 11px;
  cursor: pointer;
  white-space: nowrap;
}
.keys-copy-btn:hover { background: #505050; }

.keys-hint {
  font-size: 11px;
  color: var(--text-dim);
  margin-top: 6px;
}
.keys-hint a { color: #6aacff; }

.keys-input-row {
  display: flex;
  gap: 8px;
  margin-top: 6px;
}

.keys-input {
  flex: 1;
  background: #1e1e1e;
  border: 1px solid #444;
  border-radius: 4px;
  color: #e0e0e0;
  padding: 5px 8px;
  font-size: 12px;
}
.keys-input:focus { outline: none; border-color: #6aacff; }

.keys-save-btn {
  padding: 4px 14px;
  font-size: 12px;
}

.keys-divider {
  border: none;
  border-top: 1px solid #383838;
  margin: 12px 0;
}

.keys-msg-ok  { font-size: 12px; color: #6fcf6f; margin-top: 6px; }
.keys-msg-err { font-size: 12px; color: #cf6f6f; margin-top: 6px; }

.diag-line {
  font-size: 12px;
  color: #ccc;
  margin: 6px 0;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.diag-line .keys-badge { margin: 0; }
.diag-json { width: 100%; min-height: 160px; box-sizing: border-box; background: #1c1c1e; color: #ddd;
  border: 1px solid #3a3a3c; border-radius: 8px; padding: 8px; font: 11px/1.4 monospace; resize: vertical; }
.diag-json-btns { display: flex; gap: 8px; margin-top: 6px; }
</style>
