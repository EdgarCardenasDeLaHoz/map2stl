# F-VUELAYERS — Move the layer canvases and composite DEM into Vue

_Stub 2026-12-31 from [F-VUEMIGRATE](../done/F-VUEMIGRATE-finish-vue-consolidation.md) phase 6. Status: proposed, not approved._

Scope: `modules/layers/` canvas side (stacked layers, composite DEM, mesh registration; most coupled folder, ~137 `window.*` refs, ~183 id lookups). Split by engine. Follow the target shape and rules of F-VUEMIGRATE (typed `vue/lib/`, composables own engines with `dispose()`, components own their markup, Pinia owns state; no new file under `modules/`; behaviour and pixels unchanged).

Before approval this needs: a step list, the id/`window.*` evidence for the folder, and the screenshot baselines it depends on. Runs with or before F-VUECITY.
