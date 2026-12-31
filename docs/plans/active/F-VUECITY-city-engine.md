# F-VUECITY — Move the city overlay, render and fetch into Vue

_Stub 2026-12-31 from [F-VUEMIGRATE](../done/F-VUEMIGRATE-finish-vue-consolidation.md) phase 6. Status: proposed, not approved._

Scope: `modules/layers/` city side (`city-overlay`, `city-render`, `city-fetch`, `building-heights`): engines as composables, the city panels as components, `osmCityData` stays `markRaw`. Follow the target shape and rules of F-VUEMIGRATE (typed `vue/lib/`, composables own engines with `dispose()`, components own their markup, Pinia owns state; no new file under `modules/`; behaviour and pixels unchanged).

Before approval this needs: a step list, the id/`window.*` evidence for the folder, and the screenshot baselines it depends on. Jobs follow `modules/core/job-stream.js::watchJob`.
