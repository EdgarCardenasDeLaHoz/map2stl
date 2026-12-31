# F-VUEMIGRATE — Finish moving the legacy client into Vue

_Proposed 2026-12-30 from the architecture review. Status: done 2026-12-31 (first slice, batches 19–22; later phases are the stub plans listed under Roadmap)._

Decisions 2026-12-30 (user): this plan is approved and reverses the 2026-09-30 note that F-FE1 steps 0–6 are "not pursued" (the roadmap now points here); npm devDependencies `@vue/test-utils` and `happy-dom` are approved for component tests (step 0 sets them up). Installed by the main thread **in the worktree on branch `arch-improvements`**, so `package.json` and `package-lock.json` land on the branch; each PC pulls and runs `npm install` in the OneDrive checkout (user step).

Scope: the browser client is two apps, about 25k lines of legacy ES modules in `app/client/static/js/modules/` that fill Vue's containers by element id, beside about 16k lines of Vue in `app/client/static/js/vue/`. This plan sets the target shape (components own their DOM, composables own engines, Pinia owns state), migrates the two least coupled folders as a first slice, and lays out the roadmap for the rest, marking the folders big enough to need their own plan.

## Outcome (2026-12-31)

- `modules/regions/` and `modules/map/` are gone; `events/event-listeners-map.js` holds no bbox or region handlers (`_setupBboxListeners` deleted, `setupGridToggle` deleted).
- New homes: `vue/lib/regions/{continent,region-geometry,viewport-regions,region-links,printed-models}.ts`, `vue/lib/map/{landmarks,bed-preference,bbox-fields}.ts`, `vue/composables/{useRegionSelection,useRegionImportExport,useNewRegionDraw,useBboxEditor,useCompareView,useEscapeClose,dom-fields}.ts`, `vue/components/views/{BboxPanel,CompareView}.vue`; printed-model loading is `stores/regions.ts::loadPrinted`.
- Deviations from the table: step 2 kept `selectCoordinate`/`goToEdit` as a composable the store calls (a store action would make the store tests import the whole legacy graph); the region-form id writes are named functions in `composables/dom-fields.ts` for the dem phase; the box fields are a reactive object (`@vue/reactivity`), not a Pinia store, because legacy modules load them in node tests that stub `document`; step 0's guard (`tests/js/legacy-modules-allowlist.test.js`, `scripts/legacy-js-size.mjs`, conventions in `docs/reference/frontend.md`) was finished in step 5.
- Size: `modules/` 24.1k lines (`node scripts/legacy-js-size.mjs`); the slice moved about 2.0k lines of regions/map code into `vue/` as typed modules and components.
- Dead code dropped on the way: the `.coordinate-item` `selected` toggle (RegionList binds its own state) and the `#regionLabelsList` / `#regionLabelEdit` writes (RegionEditor owns the datalist).

## Evidence

Counts from the working tree, 2026-12-30 (no JS changes are uncommitted). Rough greps; resolve by symbol.

| Folder (`modules/`) | Files | Lines | What it does | Biggest files | `window.*` refs (unique) | id lookups / `innerHTML` |
|---|---|---|---|---|---|---|
| `regions` | 7 | 1064 | region CRUD, geometry, import/export, continent, printed models | `regions.js` 240, `region-geometry.js` 188, `regions-import-export.js` 176 | 41 | 10 / 1 |
| `map` | 5 | 706 | bbox editor, draw a new region, landmarks, compare view, bed preference | `bbox-panel.js` 279, `new-region.js` 221 | 31 | 16 / 0 |
| `core` | 8 | 1472 | API client, `appState`, toasts, usage log | `ui-helpers.js` 569, `api.js` 466 | 51 | 17 / 0 |
| `events` | 4 | 868 | DOM event wiring for every other folder | `event-listeners-map.js` 521 | 83 | 108 / 0 |
| `ui` | 14 | 3463 | presets, curve editor, view switching, format helpers | `presets.js` 948, `curve-editor.js` 527, `view-management.js` 389 | 76 | 83 / 2 |
| `dem` | 11 | 3094 | DEM canvas, loading, gridlines, projection preview | `dem-main.js` 938, `dem-loader.js` 471 | 52 | 77 / 13 |
| `export` | 15 | 5938 | three.js model viewer, export handlers, cut, G-code | `model-viewer.js` 2707, `export-handlers.js` 800 | 74 | 78 / 2 |
| `layers` | 22 | 8626 | stacked layer canvases, city overlay/render, composite DEM, mesh registration | `stacked-layers.js` 1217, `city-overlay.js` 1196, `composite-dem.js` 1195 | 137 | 183 / 17 |

- **Vue today** (`vue/`, 70 files): `components/{dem,views,layout,sidebar,shared}`, `explore/` (Explore page is already Vue, decision 2026-11-13 in `docs/decisions/frontend.md`, including the Leaflet map `explore/leafletMap.ts` and the canvas globe `explore/GlobeView.vue`). Vue imports legacy helpers directly (`regions/region-geometry` ×6, `viewport-regions`, `printed-models`, `continent`, `map/landmarks`, `export/cut-state`, `print-scale`, `layers/building-heights`, …); the DOM-heavy legacy files are reached only through `window.*`. Containers filled by legacy code live in `views/DemContainer.vue`, `ModelContainer.vue`, `MapContainer.vue`.
- **State is Pinia already.** `vue/stores/{app,editLayers,editPanel,regions,uiMode}.ts` (`defineStore`). `modules/core/state.js::appState` is a hand-rolled Proxy; `vue/main-vue.ts` snapshots it into `useAppStore` at DOMContentLoaded and replaces `window.appState` with a store-backed Proxy (`RAW_KEYS` kept out of reactivity, e.g. `osmCityData`). No `vue/composables/` folder; composable-like files are `vue/useEscapeClose.ts`, `vue/dom-fields.ts`, `vue/explore/*.ts`.
- **Guards exist.** Vitest `tests/js` (83 files); pytest-playwright `tests/e2e` (69 files) including `test_visual.py` (55 baselines in `tests/e2e/__screenshots__/`) and `test_a11y.py` (axe-core, allowlist `a11y_allowlist.json`): [F-UXREVIEW](../active/F-UXREVIEW-design-review-methods.md) phase 0 is in place.
- **F-FE1** ([F-FE1-vue-consolidation](../active/F-FE1-vue-consolidation.md)): step 0 done 2026-09-30, step 7 done; steps 1–6 marked "not pursued" (roadmap, internal only). Step 1 (one module graph) is now [F-GLOBALS](F-GLOBALS-client-module-wiring.md) step 1; step 6's `window.*` removal is F-GLOBALS 2–14. Steps 2, 4, 5 are what this plan does. Step 3 (typed settings) overlaps [F-DEFAULTS](F-DEFAULTS-server-owned-settings.md) step 8 (`appState.defaults`).

## Target shape

| Legacy piece | Becomes | Where |
|---|---|---|
| Pure logic (geometry, formatting, parsing) | typed TS module, no DOM | `vue/lib/<area>/*.ts` |
| Engine that owns a canvas or three.js scene | composable `useX(canvasRef)` with explicit `dispose()` | `vue/composables/useX.ts` |
| `getElementById` + `innerHTML` writes into a Vue container | template markup in the owning component | `vue/components/...` |
| Shared state, `appState` keys | Pinia store state/actions (existing stores first) | `vue/stores/*.ts` |
| `events/event-listeners-*.js` handler | `@click`/`@change` on the component that owns the element | the component |
| Toasts (`ui-helpers.js`) | one `vue/composables/useNotify.ts` over the existing toast code (PrimeVue is not in `package.json`, despite F-FE1) | core phase |

Rules: no new file under `modules/`; behaviour and pixels unchanged (this is not a redesign, so `design-guidelines.md`'s mockup step does not apply; visual baselines must still match); `appState` keys keep their names until the core phase deletes the bridge.

## Steps (first slice: regions and map)

One agent per step, in order. Every step: `npx vitest run`, `npm run build`, `npm run lint`; Python tests (if any touched) as `~/.venvs/map2stl/Scripts/python -m pytest <files>` from the worktree root. Main thread after each batch: `tests/e2e` including `test_visual.py` and `test_a11y.py`, plus a click-through of Explore, Edit, Extrude, Export.

| # | Step | Files touched |
|---|---|---|
| 0 | **Guard and conventions.** `scripts/legacy-js-size.mjs` prints the folder table above; `tests/js/legacy-modules-allowlist.test.js` fails if a file appears in `modules/` that is not on the list (the list only shrinks). Create `vue/lib/` and `vue/composables/`, move `useEscapeClose.ts` and `dom-fields.ts` into `composables/`. Conventions section on the frontend reference page. **Component test environment:** **before the agent starts, the main thread runs `npm install --save-dev @vue/test-utils happy-dom` in the worktree on `arch-improvements`** (approved 2026-12-30; installs never run in an agent) and commits the two package files on the branch; the agent adds a vitest project or `// @vitest-environment happy-dom` convention for `tests/js/components/**` (default environment stays `node` for the existing 83 files) and one smoke test mounting an existing small component (e.g. `NewRegionCard.vue`) | `scripts/legacy-js-size.mjs`, `tests/js/legacy-modules-allowlist.test.js`, `vue/composables/*`, importers of the two moved files, `vite.config.js` (vitest `test` block), `tests/js/components/` (new), `package.json`, `package-lock.json`, `docs/reference/frontend.md` |
| 1 | **`regions` pure modules to TS.** `region-geometry.js`, `viewport-regions.js`, `continent.js`, `region-links.js` → `vue/lib/regions/*.ts` with types from `vue/stores/types.ts`; every importer (legacy and Vue) retargeted; legacy files deleted; vitest files import the new paths | the four modules, their importers, `tests/js/*region*` |
| 2 | **`regions` state and CRUD into `useRegionsStore`.** `regions.js` (select, load, `.coordinate-item` highlighting, label datalist) and `printed-models.js` become store actions/getters; `regions-import-export.js` → `vue/composables/useRegionImportExport.ts` used by `explore/RegionsMenu.vue`. The region-settings form writes (`regions.js` `_setEl`/`_setChk` by id) go through `appState.defaults`-style store state if F-DEFAULTS 8 added it, else through `composables/dom-fields.ts` as one named function, left for the dem phase | `modules/regions/*` (deleted), `vue/stores/regions.ts`, `vue/composables/useRegionImportExport.ts`, `explore/RegionsMenu.vue`, `components/sidebar/SidebarPanel.vue`, importers, tests |
| 3 | **`map` small modules.** `bed-preference.js`, `landmarks.js` → `vue/lib/map/`; `new-region.js` → `vue/composables/useNewRegionDraw.ts` (uses `explore/leafletMap.ts`), wired from `views/NewRegionCard.vue` and `MapContainer.vue` (the `#floatingDrawBtn` class toggles become a bound class) | those modules (deleted), the two components, `vue/explore/leafletMap.ts`, tests |
| 4 | **`map` panels.** `bbox-panel.js` → `components/views/BboxPanel.vue` (N/S/E/W inputs, mini map, gridline toggles) and `compare-view.js` → `components/views/CompareView.vue` (owns both canvases); their handlers in `events/event-listeners-map.js` move into the components and are deleted there | those modules (deleted), `views/DemContainer.vue` (hosts the panel), `events/event-listeners-map.js`, tests |
| 5 | **Close the slice.** Shrink the allowlist; remove the slice's names from `vue/window.d.ts`; update `docs/reference/frontend-modules.md`, `docs/INDEX.md`; mark F-FE1 steps 2, 4, 5 as superseded by this plan | `tests/js/legacy-modules-allowlist.test.js`, `vue/window.d.ts`, docs, `F-FE1-vue-consolidation.md` |

## Roadmap after the slice

Stub plans (2026-12-31): [F-VUEUI](../active/F-VUEUI-ui-folder.md), [F-VUEDEM](../active/F-VUEDEM-dem-folder.md), [F-VUEVIEWER](../active/F-VUEVIEWER-export-folder.md), [F-VUELAYERS](../active/F-VUELAYERS-layer-canvases.md), [F-VUECITY](../active/F-VUECITY-city-engine.md); phase 7 (`core` + `events` + bridge) is a follow-up step list here.

Order is least coupled first; `events` dissolves folder by folder (each phase moves its own handlers) and its last file goes with `core`.

| Phase | Folder | Lines | Own plan? | Notes |
|---|---|---|---|---|
| 3 | `ui` | 3463 | yes, `F-VUEUI` | `presets.js` behind `PresetsSection.vue`; curve editor → `useCurveEditor` + component; `view-management.js` → `useUiModeStore`. Needs canvas screenshot baselines for the curve editor |
| 4 | `dem` | 3094 | yes, `F-VUEDEM` | DEM canvas engine → `useDemCanvas(canvasRef)` owned by `DemContainer.vue`; the 13 `innerHTML` writes become templates; the `paramDim`/`paramProjection` id reads become store state (F-FE1 step 3) |
| 5 | `export` | 5938 | yes, `F-VUEVIEWER` | starts from the F-SPLITFILES `viewer/` split; `useModelViewer` owned by `ModelContainer.vue` (and its F-SPLITFILES child cards); export handlers → `useExport`. F-TASKS step 6 must land first |
| 6 | `layers` | 8626 | yes, two plans (`F-VUELAYERS` canvases + composite, `F-VUECITY` city overlay/render/fetch) | most coupled (137 globals, 183 id lookups); split by engine |
| 7 | `core` + `events` + bridge | 2340 | no, a step list in this plan's follow-up | `api.js` → `vue/lib/api.ts`; toasts → `useNotify`; delete `state.js`, the `main-vue.ts` bridge, `app.js`, `main.js`, `vue/window.d.ts` down to the F-GLOBALS test hooks |

## Tests

- Per step: vitest files that covered a moved module move with it (same assertions, new import path); composables and `lib/` modules get unit tests; a new component gets a `@vue/test-utils` + `happy-dom` test under `tests/js/components/` (environment set up in step 0), plus `tests/e2e` for wiring.
- `tests/e2e/test_visual.py` baselines unchanged (no `--update-baselines` in this plan); `test_a11y.py` shows no new serious/critical violation (new markup must keep labels the old ids had).
- `tests/e2e/test_region_workflows.py` and `test_interactions.py` after steps 2–4.

## Risks

- **Ids read by other folders.** A container id that `dem` or `layers` code still looks up must survive in the new template until that phase; grep each id across `modules/` before deleting markup.
- **Load order.** Legacy code runs after `app.mount` (F-GLOBALS step 1); a store action called from legacy code at import time must not assume a mounted component.
- **Reactivity cost.** Large arrays (city data, DEM grids) stay `markRaw` (`RAW_KEYS`); moving state into a store must not make them reactive.
- **Component test harness.** `@vue/test-utils` and `happy-dom` were approved 2026-12-30 and are added in step 0; `happy-dom` lacks canvas and WebGL, so engine composables (`useDemCanvas`, `useModelViewer`) stay covered by e2e.
- **Scope creep into redesign.** Any visible change goes through `design-guidelines.md` (mockup first) as a separate item.

## Acceptance

- `modules/regions/` and `modules/map/` are gone; `events/event-listeners-map.js` holds no map/region handlers.
- Legacy line count drops by about 1.8k (script output recorded in the step 5 doc update).
- Vitest, build, lint, `tests/e2e` (visual and a11y included) green; click-through unchanged.
- Roadmap phases 3–6 have plan stubs named in `docs/plans/README.md`.
