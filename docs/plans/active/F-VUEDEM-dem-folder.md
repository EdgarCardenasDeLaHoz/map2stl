# F-VUEDEM — Move `modules/dem/` into Vue

_Stub 2026-12-31 from [F-VUEMIGRATE](../done/F-VUEMIGRATE-finish-vue-consolidation.md) phase 4. Status: proposed, not approved._

Scope: `modules/dem/` (11 files, ~3.1k lines): the DEM canvas engine becomes `useDemCanvas(canvasRef)` owned by `DemContainer.vue`; the `innerHTML` writes become templates; the `paramDim` / `paramProjection` id reads become store state (F-FE1 step 3); the region-form writes in `composables/dom-fields.ts` go here. Follow the target shape and rules of F-VUEMIGRATE (typed `vue/lib/`, composables own engines with `dispose()`, components own their markup, Pinia owns state; no new file under `modules/`; behaviour and pixels unchanged).

Before approval this needs: a step list, the id/`window.*` evidence for the folder, and the screenshot baselines it depends on. After F-VUEUI.
