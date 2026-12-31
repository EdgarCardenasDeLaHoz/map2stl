# F-DEMSTORE — DEM handles that survive a restart

_Proposed 2026-12-30 from the architecture review. Status: done 2026-12-31 (batch 2, steps 1-6; batch order in [F-ARCH2](../active/F-ARCH2-execution-order.md)).

Scope: persist each `dem_id` handle in the disk array cache (`.npz` plus `.json` sidecar under
`MAP2STL_CACHE`, a new TTL namespace), so an export by `dem_id` works after a restart or on
another worker. The in-memory store becomes a read-through LRU over that cache; `data.db` is
not used (user decision 2026-12-30).

## Evidence

- `app/server/core/dem/dem_store.py::DemStore` keeps `id -> (grid, bbox)` in an `OrderedDict`,
  `MEMORY_LIMIT = 8` resident, spills to `CACHE_ROOT/dem_handles/<id>.npy`, expires after
  `TTL_SECONDS = 3600`. Ids are `uuid4().hex[:16]`. The module docstring says handles do not
  survive a restart; `dem_store.py::purge_spill_dir` (called at startup from
  `app/server/server.py`) deletes old spill files.
- `app/server/core/dem/dem_store.py::DemGone` is mapped to **410** "reload the DEM" by
  `app/server/server.py::_dem_gone`.
- `app/server/core/export/export_params.py::resolve_dem`: on `DemGone` it falls back to rebuilding
  the settings-derived key (`dem_cache.py::dem_cache_key`), reads the `dem` namespace and
  re-projects (`geo2stl.projections.project_grid`); it re-raises `DemGone` only when there
  is no bbox or the cache misses. A second lookup in `ExportContext` construction
  (`export_params.py`, `dem_store.get(...)[1]` for the bbox) swallows `DemGone` and leaves
  `bbox = None`, so after a restart a `dem_id`-only request loses its cut bbox.
- `app/server/routers/_terrain/dem.py` calls `dem_store.put(im, bbox)` twice (test mode and
  the normal path) via `run_sync`, after projection and clipping.
- `geo2stl/cache.py::write_array_cache` writes `.npz` (always `savez_compressed`) then the
  `.json` sidecar, both atomically; `read_array_cache` enforces `NAMESPACE_TTL`, drops
  OneDrive placeholders, and returns `None` on any read error. `_array_dir` is
  `CACHE_ROOT/<namespace>`. `app/server/core/storage/cache.py::prune_all_caches` prunes only
  namespaces in `NAMESPACE_TTL`, and its docstring names `dem_handles` as never pruned.
  `::prune_cache` also caps each namespace at `MAX_ENTRIES_PER_NAMESPACE` (200) by deleting
  the oldest, which would delete live handles.
- Write cost: the server already writes through `app/server/core/storage/cache.py::write_array_cache`,
  which uses `::_savez_fast` (zlib level 1; about 0.22 s for 1360x1600 now). `_savez_fast`
  takes `level=None` to store members uncompressed (about `np.save` speed), but
  `write_array_cache` does not pass it through yet.
- `docs/plans/active/F-FE1-vue-consolidation.md` F-DEMID leftovers: step 2 (edited grids
  registered as derived ids via `POST /api/dem/{id}/values`), step 3's removal of the
  settings-key fallback, step 5 (`_reject_degenerate`). None overlaps with persistence;
  step 3's removal becomes safe after this plan (see open questions).
- `docs/plans/active/F-CLOUD-hosted-multi-user.md`: several web processes and separate
  workers sharing one volume. Per-process memory means a handle made on one worker is
  unknown on another today.
- The client has no 410 handling (`app/client/static/js/modules/export/export-handlers.js`
  shows the generic error).
- Tests: `tests/test_geo2stl/test_dem_store.py` (spill, TTL, sweep) and `tests/conftest.py`, which patches
  `dem_store.STORE_DIR`.

## Design

- **Namespace** `dem_handle` (new; distinct from the old `dem_handles` spill folder) in
  `geo2stl/cache.py::NAMESPACE_TTL`, TTL 7 days. `prune_all_caches` prunes it by TTL;
  F-DATADIR's byte ceiling covers it later. It is **exempt from `MAX_ENTRIES_PER_NAMESPACE`**
  (own cap or none): a busy session must not lose a live handle to the 200-entry cap.
- **`clear_bbox_cache` / `DELETE /api/cache/region` does not delete live handles** (decision):
  the `dem_handle` namespace is skipped there, since an open region's `dem_id` must keep
  working. A test pins this.
- **What is stored:** array `dem` (float32, shape as returned, NaN preserved) via
  the existing `app/server/core/storage/cache.py::write_array_cache(..., keep_dtype=True, compress=False)`; sidecar metadata `bbox`
  (`north/south/east/west`, read by `_entry_bbox`), `shape`, `dem_source`, `projection`,
  `clip_valid_region`, `dim`, `maintain_dimensions`, `dem_cache_key` (provenance, lets a
  reader rebuild if needed) and `format: 1`. `_cached_at` is added by the writer.
- **Id:** keep a random 16-hex id. Content hashing would dedupe reloads, but costs a hash of
  up to ~10 MB per load and makes ids guessable from the grid; revisit if disk use shows
  repeats dominate.
- **Write-through on `put`:** the entry goes into memory, then the `.npy`-speed write runs in
  the caller's thread (`put` is already called through `run_sync`). Add a `compress` flag to
  `app/server/core/storage/cache.py::write_array_cache` (default `True`, unchanged for other callers);
  `False` passes `level=None` to the existing `_savez_fast`. No new writer in `geo2stl/`.
- **Read-through on `get`:** memory hit as today; on a miss, `read_array_cache("dem_handle",
  id)`, put the result in the LRU, return it. Missing, stale or unreadable means `DemGone`
  (so `resolve_dem`'s fallback and the 410 still apply).
- **In-memory layer:** an LRU of `MEMORY_LIMIT` grids; eviction simply drops the array (the
  disk copy is the source of truth). This deletes spill files, `purge_spill_dir`, the
  `spilling` flag and the per-entry I/O lock. Memory entries carry the disk `_cached_at`,
  so in-memory expiry matches disk TTL.
- **Concurrency:** writes are atomic and the sidecar goes last, so a reader on another worker
  sees either nothing or a complete entry. Ids are unique, so no two writers race on one key.
  The store lock still guards the `OrderedDict`; disk I/O stays outside it.
- **Multi-user (F-CLOUD):** handles are not user-scoped. Note in F-CLOUD that the namespace
  needs a tenant prefix when accounts arrive; out of scope here.

## Steps

1. **`compress` flag on the array cache.** Add `compress: bool = True` to
   `app/server/core/storage/cache.py::write_array_cache` (passes `level=None` to `_savez_fast` when
   false); add `"dem_handle"` to `geo2stl/cache.py::NAMESPACE_TTL`; exempt it from
   `MAX_ENTRIES_PER_NAMESPACE` in `prune_cache`, and skip it in `clear_bbox_cache`.
   Files: `app/server/core/storage/cache.py`, `geo2stl/cache.py`, `tests/test_geo2stl/test_cache.py` (one test per
   flag value; handles survive the entry cap; handles survive `clear_bbox_cache`).
2. **Persist in `DemStore`.** `put(grid, bbox, meta=None)` writes through; `get` reads
   through; replace spill with drop-on-evict; remove `STORE_DIR`, `purge_spill_dir`,
   `_spill`, `spilling`; rewrite the module docstring.
   Files: `app/server/core/dem/dem_store.py`, `app/server/server.py` (drop the startup purge;
   replace with a one-time `shutil.rmtree` of the old `dem_handles` folder if present, behind
   `MAP2STL_CACHE_PRUNE` like every other startup deletion, see F-CACHEPRUNE),
   `app/server/core/storage/cache.py::prune_all_caches` docstring,
   `tests/test_server/test_startup_cache_maintenance.py` (the rmtree runs only with the switch).
3. **Pass metadata from the route.** Both `dem_store.put` calls send the source, projection,
   clip, dim, maintain_dimensions and the `dem_cache_key` already computed in the handler.
   Files: `app/server/routers/_terrain/dem.py`.
4. **Keep the bbox after a restart.** The `ExportContext` bbox lookup in
   `export_params.py` now succeeds via read-through; leave the `DemGone` branch but log it.
   Files: `app/server/core/export/export_params.py`.
5. **Tests.** Rewrite `tests/test_geo2stl/test_dem_store.py`: put then get; restart simulation (new
   `DemStore()` instance, same cache root) returns an equal grid and bbox; stale sidecar
   (`_cached_at` old) raises `DemGone`; truncated `.npz` raises `DemGone`; LRU eviction then
   get reloads from disk; NaN survives. Add an API test: load a DEM in TEST_MODE, replace the
   module's `dem_store` with a fresh instance, export by `dem_id` only, expect 200 and the
   same shape; unknown id with no bbox still answers 410. Drop the `STORE_DIR` patch from
   `tests/conftest.py` (the `CACHE_ROOT` redirect covers the new namespace).
   Files: `tests/test_geo2stl/test_dem_store.py`, `tests/conftest.py`, a test in the export API tests.
   Steps 1–5 run in one agent, in order. Batch order:
   [F-ARCH2-execution-order](../active/F-ARCH2-execution-order.md); tests run with
   `~/.venvs/map2stl/Scripts/python -m pytest` from the worktree root.
6. **Docs.** Update `docs/decisions/terrain-dem.md` (record the decision and TTL),
   `docs/reference/pipeline.md`, `overview.md`, `packages.md`, `docs/index/mesh-pipeline.md`,
   and mark the persistence item in `F-FE1-vue-consolidation.md`'s F-DEMID section.

## Tests

Step 1 and 5 test files (`tests/test_geo2stl/test_cache.py`, `tests/test_geo2stl/test_dem_store.py`), plus `tests/test_server/test_terrain_height_cache.py` and the city export tests
that pass `dem_id` (`tests/test_server/test_city_model.py`, `test_city_preview_only.py`). Full suite and
the e2e export test once at the end, in the main thread.

## Risks

- **Disk growth.** Every region open writes one uncompressed grid (up to ~10 MB at 1600^2).
  Seven days of heavy use could reach GBs; prune runs at startup only. Mitigation: TTL is one
  constant; measure the folder after a week.
- **Write on the request path** adds ~10 ms; a slow or full disk logs a warning and the
  handle still works from memory (write failure is non-fatal, as in `write_array_cache`).
- **OneDrive cache root** can dehydrate entries; `read_array_cache` already treats a
  placeholder as a miss, which falls back to the settings key, then 410.
- **Path move:** if F-CORESPLIT lands first, `dem_store.py` is at `app/server/core/dem/`.

## Acceptance

- After a server restart, an export that sends only `dem_id` (from before the restart, within
  the TTL) succeeds with the same grid and the same cut bbox.
- No spill folder, spill code or startup purge remains; `prune_all_caches` prunes
  `dem_handle`.
- Unknown or expired ids still answer 410 when no fallback applies.
