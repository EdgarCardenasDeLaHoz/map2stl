# F-VUEUI — Move `modules/ui/` into Vue

_Stub 2026-12-31 from [F-VUEMIGRATE](../done/F-VUEMIGRATE-finish-vue-consolidation.md) phase 3. Status: proposed, not approved._

Scope: `modules/ui/` (14 files, ~3.5k lines): `presets.js` behind `PresetsSection.vue`; the curve editor becomes `useCurveEditor` plus a component; `view-management.js` becomes `useUiModeStore` actions. Follow the target shape and rules of F-VUEMIGRATE (typed `vue/lib/`, composables own engines with `dispose()`, components own their markup, Pinia owns state; no new file under `modules/`; behaviour and pixels unchanged).

Before approval this needs: a step list, the id/`window.*` evidence for the folder, and the screenshot baselines it depends on. Needs canvas screenshot baselines for the curve editor.
