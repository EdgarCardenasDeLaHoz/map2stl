<template>
  <!-- F-CUT: "Recreate from export…" in the Download card and the sheet it opens (mockup import.png). -->
  <div class="ri">
    <button id="recipeImportBtn" type="button" class="ri-btn" @click="pick">⤒ Recreate from export…</button>
    <input ref="fileEl" type="file" accept=".json,.3mf,application/json" hidden @change="onFile">
    <div v-if="error" class="ri-error">{{ error }}</div>

    <Teleport to="body"><div v-if="recipe" class="ri-dim" role="presentation" @click.self="close">
      <div class="ri-dlg" role="dialog" aria-label="Recreate from export">
        <div class="ri-title"><span class="ri-ok">✓</span>Loaded {{ title }}</div>
        <div class="ri-file">from {{ fileName }}</div>
        <div class="ri-cap">These settings will be applied</div>
        <div v-for="r in rows" :key="r[0]" class="ri-row"><span>{{ r[0] }}</span><span class="ri-v">{{ r[1] }}</span></div>
        <div v-if="plan && plan.kind === 'conflict'" class="ri-warn">
          A region called “{{ plan.name }}” already exists with a different box. Opening creates a new region
          “{{ plan.createName }}” from the recipe.
        </div>
        <div v-if="failure" class="ri-error">{{ failure }}</div>
        <div class="ri-btns">
          <button type="button" class="ri-btn" @click="close">Cancel</button>
          <button type="button" class="ri-btn ri-primary ri-wide" :disabled="busy" @click="open">{{ openLabel }}</button>
        </div>
      </div>
    </div></Teleport>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue';
import { openRecipe, planImport, summaryRows, uploadRecipe } from '../../../modules/export/recipe-import.js';

const fileEl = ref<HTMLInputElement | null>(null);
const recipe = ref<any>(null);
const plan = ref<any>(null);
const fileName = ref('');
const error = ref('');
const failure = ref('');
const busy = ref(false);

const rows = computed(() => (recipe.value ? summaryRows(recipe.value, plan.value) : []));
const title = computed(() => {
  const r = recipe.value;
  if (!r) return '';
  return r.cut ? `${r.region.name} › ${r.cut.name}` : String(r.region.name || 'region');
});
const openLabel = computed(() => (plan.value?.kind === 'conflict' ? `Create as ${plan.value.createName}` : 'Open in Extrude'));

function pick() { error.value = ''; fileEl.value?.click(); }

async function onFile(e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = '';
  if (!file) return;
  error.value = '';
  failure.value = '';
  try {
    const r = await uploadRecipe(file);
    const regions = (window as any).appState?.coordinatesData || [];
    plan.value = planImport(r, regions);
    fileName.value = file.name;
    recipe.value = r;
  } catch (err) {
    error.value = (err as Error).message;
  }
}

function close() { recipe.value = null; plan.value = null; failure.value = ''; }

async function open() {
  busy.value = true;
  failure.value = '';
  try {
    await openRecipe(recipe.value, plan.value, { useNewName: plan.value.kind === 'conflict' });
    close();
  } catch (err) {
    failure.value = (err as Error).message;
  } finally {
    busy.value = false;
  }
}
</script>

<style scoped>
.ri-btn { display: block; width: 100%; border: 0; border-radius: 10px; padding: 9px; background: #2f2f34; color: #f5f5f7; font-size: 13px; font-weight: 500; cursor: pointer; }
.ri-btn.ri-primary { background: #1f6fd6; font-weight: 600; }
.ri-btn:disabled { opacity: 0.5; cursor: default; }
.ri-error { margin-top: 6px; color: #ff6961; font-size: 12px; }
.ri-dim { position: fixed; inset: 0; z-index: 2000; background: rgba(0, 0, 0, 0.55); display: flex; align-items: center; justify-content: center; }
.ri-dlg { width: 460px; max-width: 92vw; background: #232326; border-radius: 20px; padding: 20px 22px; box-shadow: 0 20px 60px rgba(0, 0, 0, 0.6); color: #e8e8ea; }
.ri-title { font-size: 17px; font-weight: 600; }
.ri-ok { display: inline-block; width: 18px; height: 18px; border-radius: 9px; background: #34c759; color: #000; text-align: center; font-size: 12px; line-height: 18px; font-weight: 700; margin-right: 8px; }
.ri-file { margin: 4px 0 12px 26px; font-size: 12px; color: #9a9aa2; }
.ri-cap { font-size: 11px; letter-spacing: 0.06em; text-transform: uppercase; color: #9a9aa2; margin: 6px 0; }
.ri-row { display: flex; justify-content: space-between; gap: 12px; padding: 7px 0; border-top: 1px solid #2e2e33; font-size: 13px; }
.ri-v { color: #9a9aa2; text-align: right; }
.ri-warn { margin-top: 10px; padding: 8px 10px; border-radius: 10px; background: rgba(255, 159, 10, 0.14); color: #ff9f0a; font-size: 12px; }
.ri-btns { display: flex; gap: 8px; margin-top: 12px; }
.ri-btns .ri-btn { flex: 1; }
.ri-btns .ri-wide { flex: 2; }
</style>
