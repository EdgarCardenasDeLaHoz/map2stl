# F-PREVIEWREUSE — Export reuses the terrain stage the preview built

_Proposed 2026-12-30 from the architecture review. Status: approved 2026-12-30 (user); step 4 (background warm-up) still needs a separate user yes once step 2's timing numbers are in._

Scope: `POST /api/export/start` re-runs the raster terrain stage and meshes the terrain from scratch even when `POST /api/export/preview` has just run the same stage for the same request. This plan measures what that costs first, then (only if the numbers justify it) caches the shared stage under a key both paths compute identically.

## Evidence

Traced 2026-12-30 on the working tree (batch-2 changes included). Line numbers drift; resolve by symbol. Paths are pre-[F-CORESPLIT](../done/F-CORESPLIT-core-subpackages.md) / pre-[F-SPLITFILES](../done/F-SPLITFILES-giant-modules.md); after them `app/server/core/export/export.py` is `app/server/core/export/export/export.py` (this plan runs after CORESPLIT and cites the new path below) and `terrain_solid`/`tin_solid` live in `city2stl/citymodel/terrain.py`.

**Verdict: no reuse of anything the preview computes.** Only upstream disk caches are shared.

| Stage | Preview | Export (stl/obj/3mf, city) | Shared today |
|---|---|---|---|
| DEM fetch | `export_params.py::resolve_dem` / `dem_store` | same | yes (`dem_handle`, `dem` namespace) |
| Composite grid | `routers/composite.py::compute_composite_dem` | same | yes (`composite` namespace, single-flight) |
| Projection of a cached raw grid | `resolve_dem` → `geo2stl.projections.project_grid` when no `dem_id` | same | no, re-run per call |
| Raster terrain stage | `export.py::terrain_stage(p, data)` (always `vector_rivers=False`) | `export.py::mesh_terrain_stage` → `terrain_stage(..., vector_rivers=p.vector_rivers)` | **no cache at all** |
| Terrain mesh | `export.py::_preview_mesh` (stride to `PREVIEW_MAX_PIXELS` 250k, `heightfield_tin_budget` to `PREVIEW_MAX_FACES` 150k, pixel units, simplified walls) | `city2stl/city_model.py::build_on_terrain` → `terrain_solid(cache=True)` → `tin_solid` (every pixel, fixed tolerance) | no, and cannot be: different resolution and solid by design |
| City layers / full model | not built | `city_model_task.py::run_city_model` → `build_on_terrain` | only with an earlier city build (`city_polygons`, `city_solids`, `city_models`) |

- `city2stl/model_cache.py::terrain_key` = digest of `MODEL_CACHE_VERSION`, `"terrain"`, `z` bytes, `max_error`, `mm_per_px`. Only `build_on_terrain` writes `city_terrain`; the preview never does.
- With `level_ground=True` (city export) `z` is the padded field from `level_pads`, so city and plain exports of the same region already key differently.
- With `p.vector_rivers` the export's `z` differs from the preview's (lakes only vs raster rivers), so any key on `z` cannot match in that mode.
- Timing hooks: `geo2stl/perf.py::perf_step` wraps composite, `river_carve`, `shared_base`, downloads; not `terrain_stage`, `_preview_mesh` or `build_on_terrain`. `build_on_terrain` reports `report["seconds"]` (terrain / assemble / simplify); the preview returns `info["seconds"]`.
- Tests: `tests/test_server/test_city_model_reduce_cache.py` (model cache hit, version bump), `tests/test_server/test_export.py`, `tests/test_server/test_preflight.py`, `tests/e2e/test_export_pipeline.py` (preview then start). None checks preview-then-export reuse.

## What can be shared

1. **The `terrain_stage` output** (`TerrainField`: `z_mm`, `scale`, `water`, `river_ref_m`) when `vector_rivers` is off: same function, same inputs.
2. **The full-resolution terrain solid** (`city_terrain`), only by doing extra work after the preview (a background warm-up). That spends CPU on every preview whether or not the user exports, so it is a user decision (below), not a default.
3. **The projected grid** for requests without `dem_id`: [F-DEMSTORE](../done/F-DEMSTORE-persistent-dem-handles.md) makes `dem_id` survive restarts, so most requests skip this already; not worth a cache.

## Steps

One agent per step; steps run in order. Tests always as `~/.venvs/map2stl/Scripts/python -m pytest <files>` from the worktree root. This plan runs after [F-CORESPLIT](../done/F-CORESPLIT-core-subpackages.md), [F-SPLITFILES](../done/F-SPLITFILES-giant-modules.md) and [F-TESTLAYOUT](../done/F-TESTLAYOUT-tests-mirror-packages.md), so paths below are final: `app/server/core/export/export/export.py`, `city2stl/citymodel/terrain.py`, tests in `tests/test_server/` and `tests/test_city2stl/`.

| # | Step | Files touched |
|---|---|---|
| 1 | **Measure.** Wrap `terrain_stage`, `_preview_mesh`, `terrain_solid` and `build_on_terrain`'s assemble in `perf_step` (log only, no behaviour change). Add an offline timing script: `MAP2STL_OFFLINE=1`, in-process `TestClient`, a region already in the cache (default: the e2e fixture region; `--region` to pick another); runs preview, then export start + poll, three times cold-process and warm; prints a per-stage table (median of 3) and the share of export wall time spent in stages the preview already ran | `app/server/core/export/export/export.py`, `city2stl/citymodel/terrain.py`, `scripts/perf/export_reuse_timing.py` (new; a measurement script, not a user-facing tool, so `scripts/perf/` and not `tools/`), `tests/test_server/test_export_perf_steps.py` (new: the perf lines appear with the expected step names) |
| 2 | **Decide from numbers** (main thread, no agent). Proceed to step 3 only if `terrain_stage` is at least 0.5 s or 10% of export wall time on the user's typical region; step 4 does not start until the main thread has shown the user the step 2 table and the user has said yes (CPU cost on every preview; user decision 2026-12-30). Record the table and verdict in `docs/decisions/mesh-pipeline.md` | docs only |
| 3 | **Cache the terrain stage.** `terrain_stage_key(p, data, vector_rivers)` = digest of the **bytes** of `p.dem_values`, `p.carve_m` and `p.still_water`, plus every scalar `ExportContext` field `_prepare_dem_array` reads, the label/contour fields of `data`, and `vector_rivers`. **Not `p.dem_id` (a `uuid4`, different on every request) and not `dem_cache_key`** (it names the upstream fetch, not the array the stage consumes), so two requests with equal arrays share an entry. Write through `write_array_cache` to a new `terrain_field` namespace (TTL 1 day, `compress=False`, capped by its `CacheSpec`); `terrain_stage` reads it first. Built from an explicit field list, not `asdict(p)`, so transient fields (`vector_rivers_report`) do not poison the key | `app/server/core/export/export/export.py` (or `core/export/export/terrain_cache.py` if export.py is still over its size budget), `geo2stl/cache_registry.py` (a `terrain_field` `CacheSpec` row: kind `array`, TTL 1 day, `max_entries` ~20 because each entry is ~9 MB, prune `ttl_cap`, `bbox_clear` false; [F-CACHEREG](F-CACHEREG-one-cache-registry.md) has landed by then, and its completeness test fails without the row), `tests/test_server/test_terrain_stage_cache.py` (new) |
| 4 | **Optional, needs an explicit user yes after step 2's timing table (decision 2026-12-30; plan approval does not cover it): warm the full terrain solid after a preview.** After `generate_mesh_preview` returns, submit `terrain_solid(field.z_mm, tolerance, cache=True)` to a single-slot background executor (newest request wins, cancelled if an export starts); export then hits `city_terrain`. Plain exports only (city exports pad `z`) | `app/server/core/export/export/export.py`, `tests/test_server/test_terrain_stage_cache.py` |
| 5 | **Docs.** Pipeline page: which stages are cached and under which key; `docs/INDEX.md` locator rows for `terrain_stage_key` and the timing script | `docs/index/mesh-pipeline.md`, `docs/reference/pipeline.md`, `docs/INDEX.md` |

## Tests

- Step 1: the new perf lines carry `terrain_stage`, `preview_mesh`, `terrain_solid` step names; no output change (existing `tests/test_server/test_export.py` green).
- Step 3: same request twice → second `terrain_stage` is a cache hit (patch `_prepare_dem_array` and assert one call); any one changed input (exaggeration, base height, label text, contours, `vector_rivers`, one byte of `dem_values`, `carve_m` or `still_water`) → miss; a different `dem_id` with equal arrays → hit; cached and fresh `TerrainField` arrays equal bit for bit; corrupted entry → recompute, no error.
- Step 3: preview then export start for the same body → export's `terrain_stage` is a hit (counter on `_prepare_dem_array`).
- Step 4: preview then export → `city_terrain` hit in the export report; a second preview cancels a pending warm-up.
- Main thread after the batch: full suite and `tests/e2e/test_export_pipeline.py`.

## Risks

- **Key drift is a wrong model, not a slow one.** A missed input in the key serves a stale heightfield. Mitigation: the key is built from the same field list `_prepare_dem_array` reads, plus a test that flips every field once and expects a miss.
- **Disk volume.** A `z_mm` float32 for a 1360x1600 grid is about 8.7 MB uncompressed; TTL 1 day and the count cap bound it.
- **Benefit may be small.** If step 1 shows meshing (`tin_solid`) dominates and `terrain_stage` is cheap, step 3 is skipped and only step 4 (a user decision) helps. The plan then ends at the measurement and its test.

## Acceptance

- Step 1: the timing script runs offline in under 2 minutes on a cached region and prints the per-stage table; the numbers are recorded in the decision file.
- If step 3 runs: on the measured region, export start after preview spends under 5% of its previous `terrain_stage` time in that stage, and the output STL is byte-identical to one built without the cache.
- If step 4 runs: export of a plain region after a preview (warm-up finished) shows `terrain` seconds under 10% of the cold value in `build_on_terrain`'s report.
- Full suite and e2e green.
