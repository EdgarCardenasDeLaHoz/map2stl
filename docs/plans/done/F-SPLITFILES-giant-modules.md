# F-SPLITFILES — Split the six largest files by concern

_Proposed 2026-12-30 from the architecture review. Status: done 2026-12-31 (batches 8-9, steps 1-16; batch order in [F-ARCH2](../active/F-ARCH2-execution-order.md)).

Scope: split `model-viewer.js`, `ModelContainer.vue`, `city2stl/city_model.py`,
`geo2stl/projections.py`, `geo2stl/dem.py` and `app/server/core/city/city_data.py` into modules by
concern. No behaviour, signature, cache key or route changes; the old file stays as the entry.

## Evidence

Line counts and symbols from `grep '^def |^class |^function |^export '` on 2026-12-30.

| File | Lines | Importers (tests) | Patched by tests |
|---|---|---|---|
| `app/client/static/js/modules/export/model-viewer.js` | 2707 | `main.js` | read as text by 5 vitest files, plus `tests/js/helpers/haversineDiagKm.js` (cites its lines 507–515) |
| `app/client/static/js/vue/components/views/ModelContainer.vue` | 1742 (template 724, script 852) | parent view | read as text by 3 vitest files |
| `city2stl/city_model.py` | 2195 | 29 (19) | `cm.tin_solid`, `feature_polygons`, `build_layer`, `TILED_UNION_MIN` |
| `geo2stl/projections.py` | 1503 | 34 (16) | `"geo2stl.projections.project_grid"`, `projections._sample_grid` |
| `geo2stl/dem.py` | 1159 | 32 (13) | `fetch_opentopo_dem`, `fetch_layer_data`, `fetch_bbox_image`, `_H5_*`, `fetch_h5_dem`, `water_fraction_for_dem`, `fetch_local_dem`, `apply_water_and_depth`, `stitch_tiles_no_rasterio`, `_FALLBACK_FAILED` (6 files, incl. `tests/test_geo2stl/test_dem_sources.py`) |
| `app/server/core/city/city_data.py` | 1081 | 30 (16) | `"…city_data.fetch_osm_data"` ×21, `enhance_city_data`, `with_survey_heights`, `lookup_city_layers`, `fill_layer_heights`, `read_osm_cache`, `with_roof_shapes`, `_candidates`, `with_low_default_heights` (10 files incl. `tests/conftest.py`) |

- **All four Python modules are monkeypatched by tests, so each keeps its path as the public
  entry** with explicit re-exports (`from .x import a, b  # noqa: F401`, no `*`).
- **A re-export does not carry a patch.** `setattr(entry, "f", fake)` only reaches code that
  looks `f` up in the entry's globals. Rule per patched name: if every caller stays in the entry,
  leave the test alone; if a caller moves, retarget the test to the module where the caller
  looks the name up (or have callers use `module.f` so one target serves all).
- Private names imported by other code (must stay importable from the entry):
  `city_model._line_width_m`; `projections._sample_grid` (and routers alias `project_grid` as
  `_project_grid`); `dem._LAYER_SOURCES`, `_VALID_DEM_SOURCES`, `_geo_make_dem_image`.
- **Source-text tests:** `tests/js/cityFullRequest.test.js` (`_fullModelRequest`),
  `previewGate.test.js` (`_createPreviewGate`), `cutState.test.js` (`const body = withCut({`),
  `tabsPerEdgeWiring.test.js` read `model-viewer.js`; `printViewSwitch.test.js`,
  `extrudeSelectInput.test.js`, `viewerControls.test.js` read `ModelContainer.vue`.
  They must follow the code to its new file.
- **Ordering.** F-CORESPLIT moves `city_data.py` to `app/server/core/city/`; split it after.
  F-FETCHLAYER edits neither `dem.py` nor `projections.py` (its Earth Engine check lands in
  `sat2stl`), but shares `tests/test_geo2stl/test_copernicus_aws.py` and `tests/test_geo2stl/test_dem_sources.py` with
  its steps 1–7; the order across plans is in
  [F-ARCH2-execution-order](../active/F-ARCH2-execution-order.md). Steps 13 and 14 move
  `default_dem_source` / `regional_dem_source`, so they run after F-DEFAULTS and retarget its
  patches (`tests/test_server/test_dem_backend_fixes.py`, `tests/test_session/test_session_default_dem_source.py`).
  F-GLOBALS step 11 edits `model-viewer.js`'s window block; all JS steps here (1–8) run
  before F-GLOBALS starts.
- **JS steps need F-UXREVIEW phase 0 baselines first**; the main thread runs `tests/e2e` after.
- **Possible test gap (add to `docs/issues.md`).** Routers (`terrain.py`, `height.py`,
  `_terrain/*`) import `project_grid as _project_grid`, so `patch("geo2stl.projections.project_grid")`
  may not reach them. Check which tests rely on it in step 12.

## Steps

One agent each. Python steps run `ruff check` and the listed tests as
`~/.venvs/map2stl/Scripts/python -m pytest ...` from the worktree root; JS steps run
`npx vitest run`, `npm run build`, `npm run lint`.

**model-viewer.js → `modules/export/viewer/`** (entry keeps `initModelViewer`,
`clearViewerModel`, the `window.*` block and auto-rebuild, ~400 lines)

1. `viewer/state.js`: the shared `let`s (lines 113–169: scene, camera, renderer, meshes,
   groups, mode flags) become fields of one exported object `V` (importers cannot reassign a
   `let` export). Camera/orbit/zoom (`_setupOrbitControls` … `resetViewerCamera`) →
   `viewer/camera.js`. Tests: the vitest files that read `model-viewer.js`
   (`viewerControls.test.js` reads only `ModelContainer.vue`, so it is not one of them).
2. Overlays and HUD (`_makeTextSprite`, `_niceInterval`, `_updateSceneOverlays`,
   `updateBedOutline`, `_renderHud`, `_updateHud`) → `viewer/overlays.js`; preview build
   (`_readBuildParams`, `_createPreviewGate`, `previewModelIn3D`, `_buildMeshFromPreview`,
   `_topSurfaceGrid`, `_paintWater`) → `viewer/preview.js`. Tests: `previewGate.test.js` path.
3. City model and quick view (`_isCityBox` … `_removeCityQuick`, `cityFullModelRun`,
   `refreshCityLayers`) → `viewer/city.js`; colours, layers legend, satellite, view modes
   (`_elevColor` … `setViewerWireframe`) → `viewer/colors.js`. Tests:
   `cityFullRequest.test.js`, `cutState.test.js` paths (`cutState.test.js` belongs to this
   step, where the cut body in `cityFullModelRun` moves); update the cited lines in
   `tests/js/helpers/haversineDiagKm.js` if its function moves.
4. Pieces, puzzle edges and cut drag (`_puzzleGrid` … `_pickPiece`, `_cutDrag` …
   `resetPuzzleEdges`) → `viewer/pieces.js`; G-code (`_bedCentre`, `showGcode` …
   `clearGcode`) → `viewer/gcode.js`. Tests: `tabsPerEdgeWiring.test.js`.

**ModelContainer.vue → `vue/components/views/model/`** (parent keeps layout, view switch,
`formTick`, shared refs via a `useModelView.ts` composable)

5. `SizeCard.vue` (template "PRINTED SIZE" + "SIZE"; script `scale` … `resetModel`) and
   `DownloadCard.vue`. Legacy modules find inputs by id: keep every `id` and `v-show`.
   Tests: `extrudeSelectInput.test.js`.
6. `PiecesCard.vue` + `usePieces.ts` (template "PIECES", Pieces view overlay; script
   `isCity` … `useBedGrid`, `pieces` … `onBeforeUnmount`). Tests: `tabsPerEdgeWiring.test.js`.
7. `PrintCards.vue` + `useSlice.ts` (template "PRINT", "RESULT", Print view overlay; script
   `splitTask` … `onTypeVisible`). Tests: `printViewSwitch.test.js`.
8. `CityLayersCard.vue` ("LAYERS", `cityLayers` … `resetLayers`) and `MoreSection.vue`
   ("MORE", viewer toggles, colourbar, layers legend). Tests: `viewerControls.test.js`;
   e2e `tests/e2e/test_ui_correctness.py`.

**city2stl/city_model.py → `city2stl/citymodel/`**

9. `scale.py` (constants 66–92, `ModelScale`, `choose_scale`), `layers.py` (`LayerStyle`,
   `LAYER_PRIORITY`, `is_downhill_piste`, `trail_kind`, `filter_trail_kinds`,
   `resolve_layers`), `terrain.py` (`Terrain`, `prepare_dem`, `terrain_tin`, `terrain_solid`,
   `terrain_tolerance`). Retarget `cm.tin_solid` (looked up by `terrain_solid`).
   Tests: `tests/test_server/test_city_model.py`, `test_vector_rivers.py`.
10. `geometry.py` (466–1063: `_widths` … `assemble_parts`), `trails.py` (`filter_trails`),
    `meshops.py` (`_manifold` … `lossless_simplify`). Retarget `cm.feature_polygons` if its
    callers moved. Tests: as step 9.
11. `build.py` (`_polygon_constants` … `viewer_parts`, `union_polygons`, canopy) and
    `on_terrain.py` (`CityModel`, `build_city_model`, copies, pads, `build_on_terrain`,
    `assemble_model`, `_read_model`, `_write_model`). Retarget `cm.build_layer`,
    `cm.TILED_UNION_MIN`. Check `_polygons_key`/`_polygon_constants` hash the same values.
    Tests: `test_city_model_reduce_cache.py`, city export tests.

**geo2stl/projections.py → `geo2stl/proj/`** (entry keeps `project_coordinates`,
`_project_cosine`, `proj_map_geo_to_2D`, `project_grid`, `project_water_arrays`,
`project_rgb_image`)

12. `grid.py` (`_clip_nan_borders` … `largest_valid_rect`, `projected_shape` …
    `verify_layer_alignment`), `info.py` (`get_projection_info`, `expected_aspect_ratio`),
    `sampling.py`, `cylindrical.py`, `conic.py`. Cylindrical/conic call
    `sampling._sample_grid` by module attribute; retarget the `_sample_grid` patch there.
    Tests: `tests/test_projection*.py`, `test_projections_*.py`, `test_cities.py`, `test_e2e_projection_pipeline.py`.

**geo2stl/dem.py** (entry keeps `fetch_layer_data`, `fetch_dem`, `fetch_local_dem`,
water helpers and the re-imported `fetch_opentopo_dem`/`fetch_bbox_image`, which most patches hit)

13. `dem_sources.py` (metadata 77–210, registry 211–263; `_LAYER_SOURCES` must stay one dict)
    and `dem_payload.py` (`make_dem_payload`, `compute_raw_dem`, `create_dem_model`,
    `process_region`). Tests: `test_dem_sources.py`, `test_idee_mdt.py`.
14. `dem_h5.py` (config 51–76, `_h5_fill_source`, `_fetch_h5_with_fallback`,
    `_FALLBACK_FAILED`, tile constants, `_geo_to_tile_pixel`, `fetch_h5_dem`,
    `fetch_esa_water_layer`). Retarget `_H5_*`, `_FALLBACK_FAILED`,
    `stitch_tiles_no_rasterio`, `fetch_h5_dem` patches to wherever the callers now look them up.
    Tests: `test_dem_backend_fixes.py`, `test_dem_water_subtraction.py`,
    `test_copernicus_aws.py`, `test_dem_sources.py` (patches `dem._H5_*` and
    `_FALLBACK_FAILED`; retarget to `dem_h5`), `test_registration_street_place.py`.

**app/server/core/city/city_data.py** (after F-CORESPLIT; entry keeps `get_city_layers`,
enrichment `with_*` and `_memoised`, so the `fetch_osm_data`/`enhance_city_data`/
`with_survey_heights`/`with_roof_shapes`/`fill_layer_heights` patches keep working)

15. `roof_shapes.py` (`roof_shapes_mode` … `_classify_buildings`, except `with_roof_shapes`,
    which stays). Tests: `test_roof_shapes_server.py`, `test_low_default_heights.py`.
16. `city_lookup.py` (`_serve_stale_or_raise` … `read_city_layers_any_tolerance`, the cache
    lookup). `lookup_city_layers` is imported back into the entry; retarget `read_osm_cache`
    and `_candidates` patches to `city_lookup`. The moved `read_city_layers_any_tolerance`
    calls `with_low_default_heights` and `with_survey_heights`, and `tests/conftest.py`
    (`_no_live_height_enhancement`) patches `city_data.with_survey_heights` to keep the call
    offline, so the move must not let it escape that patch. Callers in the new module reach
    `read_osm_cache` through the `cache` module attribute; `with_low_default_heights` (also
    string-patched) moves into `city_lookup.py` or a shared module both import; the conftest
    patch and the `tests/test_server/test_survey_fill.py` patches (~lines 421–423) are retargeted to where
    the callers now look the names up. Tests: `test_city_data_cache.py`,
    `test_city_data_memo.py`, `test_cities.py`, `test_city_fetch_tasks.py`.

Every step updates `docs/INDEX.md` locators and runs `graphify update .`.

## Tests

- Listed per step; agents run only those. Main thread after each batch: full `pytest`,
  `npx vitest run`, `npm run build`, Playwright `tests/e2e`.
- A test that fails only because a patch target moved is retargeted, never deleted.
## Risks

- **Silent patch loss:** a test that still passes may now patch nothing. Each Python step greps
  its moved names in `tests/` and checks each patch's lookup site by hand.
- **Cache keys** in `city_model._polygons_key`, `city_data._params` must not change, or every
  cached model rebuilds.
- **Import cycles:** new submodules import the shared constants module, never the entry.
- **Vue:** a moved child must keep ids and `v-show`; `v-if` would detach inputs the legacy
  modules hold.

## Acceptance

- No file in the six groups over ~800 lines; entries re-export every previously importable
  name; every test patch reaches its target; all suites green; no route, cache key or UI change.
