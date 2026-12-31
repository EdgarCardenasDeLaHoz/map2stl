# F-VUEVIEWER — Move `modules/export/` into Vue

_Stub 2026-12-31 from [F-VUEMIGRATE](../done/F-VUEMIGRATE-finish-vue-consolidation.md) phase 5. Status: proposed, not approved._

Scope: `modules/export/` (24 files, ~6.1k lines, `model-viewer` and `viewer/` from F-SPLITFILES): `useModelViewer` owned by `ModelContainer.vue` and its child cards; export handlers become `useExport`. Follow the target shape and rules of F-VUEMIGRATE (typed `vue/lib/`, composables own engines with `dispose()`, components own their markup, Pinia owns state; no new file under `modules/`; behaviour and pixels unchanged).

Before approval this needs: a step list, the id/`window.*` evidence for the folder, and the screenshot baselines it depends on. F-TASKS step 6 must land first; the viewer is covered by e2e only (happy-dom has no WebGL).
