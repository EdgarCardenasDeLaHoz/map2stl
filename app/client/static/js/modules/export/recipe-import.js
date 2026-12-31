/**
 * modules/export/recipe-import.js — F-CUT: "Recreate from export…" (RecipeImport.vue).
 *
 * A recipe (.json, or a .3mf that embeds one) is read by POST /api/recipes/import, then
 * opened: the region is selected (created when missing), the settings and the cut applied,
 * and the app goes to Extrude. recipe = {schema, region:{name,bbox}, cut, settings, export}.
 *
 * Pure (tested): planImport, summaryRows, uniqueName. Browser: uploadRecipe, openRecipe.
 */
import { bboxEqual, formatKmDims, formatMm, mergeRecipeCuts, setCuts } from './cut-state.js';
import { formatGroundLength } from './print-scale.js';
import { api } from '../core/api.js';
import { selectCoordinate } from '../../vue/composables/useRegionSelection';
import { applyAllSettings, scheduleSettingsAutoSave } from '../ui/presets.js';
import { loadCoordinates } from '../core/vue-bridge.js';

/** The recipe in `file`; throws Error(message) when the server refuses it. */
export async function uploadRecipe(file) {
    const form = new FormData();
    form.append('file', file, file.name);
    const resp = await fetch('/api/recipes/import', { method: 'POST', body: form });
    const js = await resp.json().catch(() => ({}));
    if (!resp.ok || !js.recipe) throw new Error(js.error || js.detail || `Import failed (HTTP ${resp.status})`);
    return js.recipe;
}

/** `name`, or "name (2)", "name (3)"... the first one `taken` does not hold. */
export function uniqueName(name, taken) {
    const used = new Set(taken.map((n) => n.toLowerCase()));
    if (!used.has(name.toLowerCase())) return name;
    let n = 2;
    while (used.has(`${name} (${n})`.toLowerCase())) n++;
    return `${name} (${n})`;
}

/**
 * What opening the recipe does with the regions in `regions` ([{name, north, ...}]):
 *  - exists   a region with the recipe's name and the same box (±1e-6), or any region with that box: select it;
 *  - missing  none of that name: create it;
 *  - conflict the name exists with another box: offer `createName` ("name (2)").
 */
export function planImport(recipe, regions) {
    const bbox = recipe?.region?.bbox;
    const name = String(recipe?.region?.name || 'Imported region');
    const list = Array.isArray(regions) ? regions : [];
    const same = list.find((r) => r.name === name);
    if (same) {
        return bboxEqual(same, bbox)
            ? { kind: 'exists', name, target: same.name }
            : { kind: 'conflict', name, createName: uniqueName(name, list.map((r) => r.name)) };
    }
    const byBox = list.find((r) => bboxEqual(r, bbox));
    if (byBox) return { kind: 'exists', name, target: byBox.name };
    return { kind: 'missing', name, createName: name };
}

const LAYER_LABELS = { buildings: 'Buildings', roads: 'Roads', waterways: 'Water', water: 'Water', trails: 'Trails', trees: 'Trees', builtup: 'Built-up' };

/** Rows of the import sheet: [label, value]. */
export function summaryRows(recipe, plan) {
    const rows = [];
    const bbox = recipe?.region?.bbox;
    const regionName = plan?.kind === 'missing' ? `${plan.name} (new)` : plan?.kind === 'conflict' ? `${plan.name} (different box)` : plan?.name;
    rows.push(['Region', `${regionName || 'Region'}${bbox ? ` · ${formatKmDims(bbox)}` : ''}`]);
    const cut = recipe?.cut;
    rows.push(['Cut', cut ? `${cut.name} · ${formatKmDims(cut.shape)}` : 'Whole region']);
    const exp = recipe?.export || {};
    const [w, d] = Array.isArray(exp.size_mm) ? exp.size_mm : [];
    if (w > 0 && d > 0) {
        const m = exp.mm_per_m > 0 ? ` · 1 mm = ${formatGroundLength(1 / exp.mm_per_m)}` : '';
        rows.push(['Printed size', `${formatMm(w, d)}${m}`]);
        rows.push(['Max size', `${Math.round(Math.max(w, d))} mm`]);
    }
    const layers = recipe?.settings?.layers || recipe?.settings?.city?.layers;
    const names = Array.isArray(layers) ? layers : layers && typeof layers === 'object' ? Object.keys(layers) : [];
    if (names.length) rows.push(['Layers', names.map((n) => LAYER_LABELS[n] || n).join(' · ')]);
    return rows;
}

function _regionList() {
    return window.appState?.coordinatesData || [];
}

/**
 * Open the recipe: region (selected or created), settings, cut, then the Extrude tab.
 * `plan` is planImport's answer; `useNewName` takes the conflict's "Create as <name>" route.
 * Resolves to the region name; throws Error(message) on a failure the sheet shows.
 */
export async function openRecipe(recipe, plan, { useNewName = false } = {}) {
    let target = plan.target;
    if (plan.kind === 'missing' || (plan.kind === 'conflict' && useNewName)) {
        const b = recipe.region.bbox;
        const name = plan.kind === 'conflict' ? plan.createName : plan.name;
        const { data, error } = await api.regions.create({
            name, north: b.north, south: b.south, east: b.east, west: b.west,
        });
        if (error) throw new Error(data?.error || data?.detail || error);
        await loadCoordinates();
        target = name;
    }
    if (!target) throw new Error('Choose how to open this region.');
    const i = _regionList().findIndex((r) => r.name === target);
    if (i < 0) throw new Error(`Region "${target}" was not found.`);
    await selectCoordinate(i, { skipEditReload: true });

    // The region's own saved settings are in the form now: the recipe's replace them.
    const settings = recipe.settings || {};
    applyAllSettings(settings);
    setCuts(mergeRecipeCuts(settings.cuts, recipe.cut), { rebuild: false, save: false });
    scheduleSettingsAutoSave();
    document.getElementById('tabExtrude')?.click();
    return target;
}
