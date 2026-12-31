# Index — 3D Maps

_Last updated: 2026-12-31_

The one index for developers and agents. Three parts:
1. [Doc map](#1-doc-map) — which document answers which kind of question.
2. [Where to edit](#2-where-to-edit) — task → the files that own it.
3. [Locator](#3-locator) — topic → `file::symbol`, split into the area pages in [index/](index/).

Conventions
- Code paths are relative to `Code/` (the workspace root): `map2stl/...`, `numpy2stl/src/numpy2stl/...`.
- Code is cited as `path::symbol`, never `path:line` (line numbers drift within weeks).
  - Resolve a symbol from `Code/`: `~/.venvs/graphify/Scripts/graphify explain "<symbol>"`, or grep `def <symbol>`.
- A bare name in backticks after a path, e.g. `path` (`a`, `b`), is another symbol in that file.
- Missing a topic? Search for it, then add a bullet here before finishing.

---

## 1. Doc map

Links are relative to `map2stl/docs/`.

**Start here**
- This file — the index.
- [../CLAUDE.md](../CLAUDE.md) — project rules, workflow, editing rules.
- [../../AGENTS.md](../../AGENTS.md) — multi-repo git and OneDrive rules (workspace root).

**Folders**
- [guides/](guides/) — **user** SOPs, served in the app at `/guides` (every `.md` there becomes a guide).
  - [city-stl-and-puzzle-sop.md](guides/city-stl-and-puzzle-sop.md), [large-region-sop.md](guides/large-region-sop.md), [printing-prusaslicer.md](guides/printing-prusaslicer.md)
- [reference/](reference/) — how the code works **now**.
  - [overview.md](reference/overview.md) — architecture, backend layout, two-stage mesh pipeline, external data services (every network source, by package; the `geo2stl/net.py` HTTP layer and `MAP2STL_OFFLINE`), caches.
  - [pipeline.md](reference/pipeline.md) — saved location → printable file, stage by stage.
  - [api.md](reference/api.md) — every route and its Pydantic models.
  - [broad-excepts.md](reference/broad-excepts.md) — generated inventory of every broad `except Exception` by package and site; error kinds and statuses are in [api.md](reference/api.md) (Errors).
  - [sdk.md](reference/sdk.md) — notebooks → `TerrainSession` → routes.
  - [frontend.md](reference/frontend.md) — Vue + ES modules, `window.appState` ↔ Pinia, what is still on `window` and why (`vue-bridge.js`, `test-hooks.js`), control ownership.
  - [frontend-modules.md](reference/frontend-modules.md) — JS/Vue module map and function index.
  - [packages.md](reference/packages.md) — geo2stl / city2stl / numpy2stl boundaries, app → library calls.
  - [layer-system.md](reference/layer-system.md), [projections.md](reference/projections.md) (the Compare projections view: `vue/components/dem/ProjectionCompare.vue`, route in [api.md](reference/api.md)), [composite-dem-design.md](reference/composite-dem-design.md)
  - [height-providers.md](reference/height-providers.md), [survey-sources.md](reference/survey-sources.md), [roof-shape-model.md](reference/roof-shape-model.md), [align-refinement.md](reference/align-refinement.md)
- [decisions/](decisions/README.md) — **why** the code is the way it is; one file per topic, entry format in its README.
- [plans/](plans/README.md) — the roadmap (every open item, one line each); plan files in `plans/active/`, `plans/done/`, `plans/archive/`.
- [research/](research/) — experiments whose findings still matter: [plate-critic.md](research/plate-critic.md), [shadow-heights.md](research/shadow-heights.md), [roof-shape-research.md](research/roof-shape-research.md).
- [issues.md](issues.md) — live bugs and technical debt.
- [proposals.md](proposals.md) — proposal tracker (pending → approved → done).
- [history/](history/README.md) — finished, abandoned or superseded work (audits, refactors, ML height training). Not how the code works now.

**Outside `map2stl/docs/`**
- Skyline (street-view heights): `map2stl/skyline/README.md` (the one skyline doc), `map2stl/skyline/docs/STATUS.md`.
- numpy2stl: `numpy2stl/README.md`, registration usage `numpy2stl/docs/registration.md`, registration design `numpy2stl/src/numpy2stl/registration/docs/ARCHITECTURE.md`.
- Checkpoints on disk and which are live: `map2stl/models/README.md` (only the roof-shape GBM runs; no CNN height model at runtime).
- Session state (unversioned): `claude/memory-bank/activeContext.md`.

---

## 2. Where to edit

Paths in this part are relative to `map2stl/`.

### First decision

| If the task is about... | Start here |
|---|---|
| Route shape, request payloads, validation | [reference/api.md](reference/api.md) (Contract: models, snapshot, TS types, error shape, methods), then `app/server/routers/<family>.py` |
| Typed API: response models, OpenAPI snapshot (`tests/fixtures/openapi.json`), generated TS types, problem+json errors | [reference/api.md](reference/api.md) (Contract, Errors), `app/api_models/`, `app/server/core/errors.py`, `scripts/dump_openapi.py` |
| Job progress (status routes, `/api/jobs/{id}/events` SSE, client `watchJob` with polling fallback) | [reference/api.md](reference/api.md) (Background jobs), `app/server/routers/jobs.py`, `app/server/core/jobs.py`, `app/client/static/js/modules/core/job-stream.js` |
| Processing, caching, export generation, data fetching | `app/server/core/`, or the library below it (`geo2stl/`, `city2stl/`, numpy2stl) |
| The mesh itself (terrain, buildings, roads, water, puzzle) | [reference/pipeline.md](reference/pipeline.md); `app/server/core/export/export.py::terrain_stage` → `city2stl/citymodel/on_terrain.py::build_on_terrain` |
| Notebook / Python SDK | [reference/sdk.md](reference/sdk.md), `app/session/terrain_session.py` (facade), `app/session/_terrain_session/` (mixins) |
| Browser UI | [design-guidelines.md](design-guidelines.md) (how pages look and behave; read first), [reference/frontend.md](reference/frontend.md), [reference/frontend-modules.md](reference/frontend-modules.md) |
| Building heights | [reference/height-providers.md](reference/height-providers.md), `city2stl/height/` |
| Roofs, building parts, landmarks | `city2stl/roofs.py`, `city2stl/landmarks.py`, `city2stl/citymodel/on_terrain.py` (`drop_building_copies`: churches/towers/fortifications copies of buildings; keeps the copy of an `is_open_enclosure`) |
| Plate registration / align tool | [Registration locator](index/numpy2stl-registration.md), `city2stl/registration/`, numpy2stl `registration/` |
| Skyline (street-view heights) | `skyline/README.md` |
| User guides (/guides) | `docs/guides/*.md` (content), `app/server/routers/guides.py` (rendering) |
| Tests | `tests/conftest.py`, the matching `tests/test_*.py`; JS tests in `tests/js/`; while developing `scripts/quicktest.py` (affected tests only) |

### Router or core?
- Edit `app/server/routers/` when the HTTP shape, validation boundary or endpoint orchestration changes.
- Edit `app/server/core/` (or the library) when processing, caching, export or fetch internals change.
- Libraries stay app-free: numpy2stl is geo-free; geo2stl/city2stl never import `app`. [why](decisions/architecture.md)

### Route families (`app/server/routers/`)

| Concern | Router |
|---|---|
| DEM (`dem_id`), water, land cover, satellite, hydrology, trails, sources | `terrain.py` (facade), routes in `_terrain/` (`dem`, `layers`, `hydrology`, `vector`) |
| STL/OBJ/3MF, preview, preflight, puzzle, async export tasks | `export.py` |
| OSM city layers, fetch tasks, city raster, height enhancement, landmarks | `cities.py` |
| Server composite (city raster, DEM merge, hydrology merge) | `composite.py` |
| Saved regions, settings blob, landmark overrides | `regions.py` |
| Region tags, ski-area detection | `core/storage/region_tags.py` |
| Printed flag (files in Final3mf matched to regions, 3MF dims) | `core/storage/printed_models.py::printed_report`, `match_name`, `read_3mf_size`; route `routers/regions.py::printed_regions` |
| Mesh import (upload / library) → heightmap → registration | `layers.py` |
| Plate registration packs + tasks, model critic | `registration.py` |
| Height sources | `height.py` |
| Guides, reports, usage log | `guides.py`, `reports.py`, `usage.py` |
| Settings, cache, API keys / tile folder, place search, diagnostics | `settings.py`, `cache.py`, `auth.py`, `geocode.py`, `diagnostics.py` |

### Frontend by view (`app/client/static/js/`)
- Markup is Vue (`vue/components/{layout,sidebar,views,dem,shared}/`); behaviour is mostly ES modules (`modules/`).
  - Control ids are the interface between them: grep an `id=` before renaming it.
  - every JS/`.vue`/`.ts` edit, `modules/**` included, needs `npm run build` (one bundle: `vue/main-vue.ts` imports `main.js` after mounting).
- Explore: `vue/lib/regions/`, `vue/lib/map/`, `vue/composables/{useRegionSelection,useNewRegionDraw}.ts`, `vue/explore/`, `app/client/static/js/vue/components/views/LandmarkSearch.vue`. Legacy `modules/map/` and `modules/regions/` are gone (F-VUEMIGRATE); new client code goes under `vue/` (`lib/`, `composables/`, `components/`).
  - Region tags / ski filter: list filter `vue/explore/regionList.ts::regionMatchesCategory` (+ `continentPool`; category state `vue/stores/regions.ts::setCategory`, menu `vue/explore/RegionList.vue` `#coordCategoryFilter`), editor chips `vue/explore/RegionEditor.vue` (tags / tags_auto / tags_removed); Printed chip and "differs" test `modules/regions/printed-models.js::printedDiff` (list row in `vue/explore/RegionList.vue`, header chip `vue/components/layout/MainHeader.vue::printedChip`), Find ski areas `vue/components/layout/MainHeader.vue::startDetectSki` ("?" menu > Region tags).
- Edit: `modules/dem/`, `modules/layers/`, `modules/ui/`, `vue/components/dem/`.
  - Layer not applicable to the region (city/trails over the area limit): `vue/components/dem/layerApplicability.ts::notApplicableReason`, used by `EditLayersPanel.vue` and `LayerSettings.vue`; saved view angle `modules/layers/view-rotation.js::storedRotation` (`view.rotation` in region settings, applied in `modules/ui/presets.js`).
  - Rotate the Edit map (display only): `modules/layers/view-rotation.js::stackPoint` (pointer → stack pixels), `::stackLayoutRect` (stack size), control `vue/components/dem/ViewRotateControl.vue`.
- Dialogs, menus, Tools pages: Escape stack `modules/ui/escape-stack.js` (vue wrapper `vue/composables/useEscapeClose.ts`; menus close when a dialog opens), Tools pages open on the header region via `modules/ui/tool-region.js::pickForRegion`, place search states `vue/lib/map/landmarks.ts::searchStatus`.
- Extrude: `modules/export/` (3D viewer: entry `model-viewer.js`, parts in `modules/export/viewer/`), `app/client/static/js/vue/components/views/ModelContainer.vue` (layout; cards, overlays and composables in `views/model/`).
- Shared state: `window.appState` (bridged into the Pinia store `app/client/static/js/vue/stores/app.ts`) — [reference/frontend.md](reference/frontend.md).

### Quick examples

| I want to... | Start here |
|---|---|
| Add a DEM source or option (one adapter file + one `CacheSpec` row: [packages.md](reference/packages.md#adding-a-dem-source)) | `geo2stl/dem_registry.py::DEM_SOURCES` (registry), `geo2stl/dem_adapters/` (one adapter per source), `geo2stl/dem.py`, `geo2stl/dem_sources.py` (default choice, sampling), `geo2stl/dem_h5.py` (SRTM HDF5 store), `app/server/routers/_terrain/dem.py`, `app/client/static/js/modules/dem/dem-main.js` |
| Keyless global DEM (Copernicus 30/90 m from AWS, `COP_AWS`), the no-key default | `geo2stl/copernicus_aws.py::fetch_copernicus_aws` (tiles, bucket choice, cache); routing and huge-box fallback in `geo2stl/dem.py::_fetch_copernicus_aws`; default in `geo2stl/dem_sources.py::default_dem_source`; client source choice `app/client/static/js/modules/dem/dem-source.js::selectedDemSource` (no hard-coded fallback; the server defaults and validates `dem_source`) |
| Spain lidar ground DEM (IDEE MDT 5 m, `IDEE_MDT`) and the best-source default | `geo2stl/idee_mdt.py::fetch_idee_mdt` (coverage choice, whole-metre smoothing, Spain-only checks); default in `geo2stl/dem_sources.py::regional_dem_source`; hint in `_terrain/dem.py::_source_resolution` |
| Change a city layer's geometry in the print | `city2stl/citymodel/geometry.py::feature_polygons`, `city2stl/citymodel/build.py::build_layer` |
| Add an export format | `app/server/core/export/export.py`, `app/server/routers/export.py`, then `modules/export/` |
| Slice a piece / open in Cura (Print view) | `app/server/routers/print.py`, `app/server/core/export/slicer.py::slice_mesh`, Cura V3 SE profile resolved by `cura_settings.py::resolve_settings`, passed by `slicer.py::engine_command` |
| Add a composite layer | `app/server/routers/composite.py`, `app/client/static/js/modules/layers/composite-spec.js`, `app/client/static/js/vue/components/dem/CompositeDemSection.vue` |
| Add a height provider | `city2stl/height/providers/`, register in `city2stl/height/service.py` |
| Fix region save/load | `app/server/routers/regions.py`, `vue/lib/regions/`, `vue/composables/useRegionSelection.ts`, `app/client/static/js/modules/ui/presets.js` |
| Add a notebook helper | `app/session/_terrain_session/` (pick the mixin by concern) |
| Write or fix a user guide | `docs/guides/` (keep file names: they are the `/guides/<slug>` URLs) |

### Before editing
- Rules: [../CLAUDE.md](../CLAUDE.md). Open work: [plans/README.md](plans/README.md), [issues.md](issues.md).
- A significant unrequested feature needs a [proposals.md](proposals.md) entry and a plan first.

---

## 3. Locator

Rows live in one page per area (each opens with a scope line). Pick the area, open that page only.

| Area | Page |
|---|---|
| Two-stage mesh pipeline, export, tasks, puzzle, preflight, caches | [index/mesh-pipeline.md](index/mesh-pipeline.md) |
| city2stl: city model, OSM fetch, building heights, roofs, landmarks | [index/city2stl.md](index/city2stl.md) |
| geo2stl (DEM, imagery, projections, water, trails), server composite, regions, settings | [index/geo2stl-server.md](index/geo2stl-server.md) |
| Frontend, guides and reports pages, Python SDK (function index: [reference/frontend-modules.md](reference/frontend-modules.md)) | [index/frontend-sdk.md](index/frontend-sdk.md) |
| numpy2stl meshes, registration, plates, align tool | [index/numpy2stl-registration.md](index/numpy2stl-registration.md) |
| Skyline (street-view building heights) | [index/skyline.md](index/skyline.md) |
| Photo-label tool: photo pairing, camera solve, Google 3D registration, our model over Google 3D, pano strip camera (`skyline/pano_camera.py::PanoCamera`, `fit_col0_heading`, `seeds.py::_seed_strip_pose`, `_solve_pano`), per-building pipeline heights (`footprints.py::load_heights`, `apply_heights`, `photo_view.py::drawn_height`, `tools/photo_label/static/map2d.js::heightText`) | [index/photo-label.md](index/photo-label.md) |
| Entry points, scripts, tests, tooling | [index/entry-points.md](index/entry-points.md) |

Most-used direct pointers
- Stage 1, DEM to terrain: `map2stl/app/server/core/export/export.py::terrain_stage`; stage 2, city layers on it: `map2stl/city2stl/citymodel/on_terrain.py::build_on_terrain`.
- Export entry points: `map2stl/app/server/core/export/export.py::generate_stl`; request context `map2stl/app/server/core/export/export_params.py::ExportContext`.
- Region cuts client (F-CUT): Cut card `app/client/static/js/vue/components/views/CutCard.vue` (map `modules/export/cut-map.js`), state, geometry, `withCut` request fields, `X-Recipe` decode `modules/export/cut-state.js`, "Recreate from export…" `vue/components/views/RecipeImport.vue` + `modules/export/recipe-import.js::planImport`/`openRecipe`; tests `tests/js/cutState.test.js`
- Region cuts (F-CUT): validation, grid crop, scale rule `map2stl/app/server/core/export/cut.py::parse_cut`, `crop_grid`, `cut_size`, `cut_filename`; hook `map2stl/app/server/core/export/export_params.py::ExportContext.from_request`; city OSM bbox `map2stl/app/server/core/export/city_model_task.py::osm_bbox_for_cut`; tests `tests/test_geo2stl/test_cut.py`; [why](decisions/mesh-pipeline.md)
- Recipes (saved with every export): `map2stl/app/server/core/export/recipe.py::build_recipe`, `embed_in_3mf`, `load_recipe`, `recipe_header`; route `map2stl/app/server/routers/recipes.py::import_recipe`; wiring `map2stl/app/server/core/export/export.py::_recipe_for`; tests `tests/test_server/test_recipe.py`
- Cache registry (every cache: TTL, cap, prune rule, region clear): `map2stl/geo2stl/cache_registry.py::CACHES`; reference table [reference/caches.md](reference/caches.md), regenerate with `map2stl/scripts/cache_table.py --write`; inventory route `map2stl/app/server/core/storage/cache.py::cache_inventory`.
- Bounding boxes (`BBox`, `NSEW`/`WSEN` tuple orders, cache-key tokens, guard `tests/test_bbox_conventions.py`): `map2stl/geo2stl/geo.py::BBox`; [reference/overview.md](reference/overview.md#bounding-boxes); [why](plans/done/F-BBOX-one-bbox-type.md)
- Static types (pyright, per-package baselines, pre-push): [reference/static-types.md](reference/static-types.md); `map2stl/scripts/pyright_baseline.py`, `map2stl/typecheck/baseline/`.
- Environment variables (every `MAP2STL_*` / `STRM2STL_*`: parse rule, default, owner): `map2stl/geo2stl/settings.py::LIBRARY_VARS`, `map2stl/app/server/settings.py::APP_VARS`; generated table [reference/environment.md](reference/environment.md), regenerate with `map2stl/scripts/gen_settings_doc.py --write`; tests use the `settings_override` fixture.
- Terrain-solid warm-up after a preview: `map2stl/app/server/core/export/terrain_warmup.py` (`submit`, `cancel`); export joins an in-flight build `map2stl/city2stl/model_cache.py::wait_for`; timing `map2stl/scripts/perf/export_reuse_timing.py` (`--no-settle`).
- DEM cache key: `map2stl/app/server/core/dem/dem_cache.py::dem_cache_key`.
- Height service: `map2stl/city2stl/height/service.py`; providers `map2stl/city2stl/height/providers/`.
