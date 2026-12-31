# F-CACHEREG — One registry for every cache

_Proposed 2026-12-30 from the architecture review. Status: approved 2026-12-30 (user)._

Scope: cache policy is scattered over `geo2stl/cache.py::NAMESPACE_TTL`, about 14 import-time `setdefault`/`register_ttl` calls, two lazy registrations and about 17 directories no policy knows about, so the prune, the region clear and the status route each see a different subset. This plan declares every cache once (owner, TTL, cap, prune rule, bbox-clear eligibility, description) and makes `prune_cache`, `prune_all_caches`, `clear_bbox_cache`, `GET /api/cache` and the F-CACHEPRUNE prune route read only that registry.

## Evidence

Inventory of 2026-12-30, working tree including the batch-2 `dem_store`/`cache.py` changes. Paths are post-[F-CORESPLIT](../done/F-CORESPLIT-core-subpackages.md) (`app/server/core/storage/cache.py` → `app/server/core/storage/cache.py`, `dem_store` → `core/dem/dem_store.py`, `city_data` → `core/city/city_data.py`). Line numbers drift; resolve by symbol.

**Policy machinery today**
- `geo2stl/cache.py::NAMESPACE_TTL`: 21 static entries; `_is_stale` falls back to 7 days for anything missing. Providers add theirs with `NAMESPACE_TTL.setdefault` directly or via `city2stl/height/providers/_cache.py::register_ttl(ns, days)`.
- `core/storage/cache.py`: `MAX_ENTRIES_PER_NAMESPACE = 200`, `UNCAPPED_NAMESPACES = {"dem_handle"}`, `ORPHAN_GRACE_SECONDS = 600`. `::prune_cache` deletes `.tmp`/orphans, TTL-expired entries, then oldest over the cap; plain files only, never subdirectories. `::prune_all_caches` walks the *current* keys of `NAMESPACE_TTL`, then `::prune_upload_dirs` (reads `NAMESPACE_TTL['mesh_imports']`, which is never set, so always 7 days). `::clear_bbox_cache` walks the same keys, skips `dem_handle`, reads bbox via `::_entry_bbox`.
- **Bug: region clear never deletes DEM entries.** `_entry_bbox` accepts only a dict bbox (`north/south/east/west`); `routers/_terrain/dem.py` writes `"bbox": [west, south, east, north]` (both `write_array_cache` calls), and `street_place.py` does the same for `align_terrain`, so those entries land in `skipped_no_bbox`.
- **Bug: lazy TTLs are invisible to the startup prune.** `height/providers/_survey.py::cached_ndsm` (all `survey_*` namespaces) and `city2stl/registration/street_place.py::_TERRAIN_CACHE_NS` register on first fetch; a fresh process prunes before that, so they are never pruned. Import-time provider registrations are covered only if the provider module was imported before the prune.
- Routes (`app/server/routers/cache.py`): `GET /api/cache` reports only the Earth Engine `.jbl` folder (`CACHE_DIRS`); `DELETE /api/cache` wipes it; `DELETE /api/cache/region` → `clear_bbox_cache`. `routers/diagnostics.py::diagnostics` reports the cache root size only. Client: no cache panel (removed 2026-09-30, `/api/cache/inventory` deleted 2026-10-05); `api.cache.clearRegion` behind `#clearRegionCacheBtn` (`modules/events/event-listeners-ui.js`). SDK `app/session/_terrain_session/_export.py` calls `GET`/`DELETE /api/cache`.
- [F-CACHEPRUNE](../done/F-CACHEPRUNE-explicit-cleanup.md) adds `prune_all_caches(dry_run)` and `POST /api/cache/prune`; [F-DEMSTORE](../done/F-DEMSTORE-persistent-dem-handles.md) made `dem_handle` a 7-day, uncapped, not-bbox-clearable namespace; [F-DATADIR](F-DATADIR-portable-data-dir.md) plans a byte ceiling, a timer and the Settings cache panel.

**Every cache found** (dirs under `CACHE_ROOT` unless marked; cap 200 unless stated; "pac" = pruned by `prune_all_caches`)

| Namespace / dir | Owner path::symbol | TTL | Cap | Pruned | Bbox-clear today | Format |
|---|---|---|---|---|---|---|
| `dem` | `routers/_terrain/dem.py` | 30 d | 200 | pac | no (list bbox) | npz+json |
| `dem_handle` | `core/dem/dem_store.py::NAMESPACE` | 7 d | none | pac, TTL only | exempt (by design) | npz (raw)+json |
| `composite` | `routers/composite.py::_composite_cache_key` | 30 d | 200 | pac | no | npz+json |
| `water`, `satellite` (no writer found), `shared_base`, `hydrology`, `trails` | `routers/_terrain/layers.py`, —, `geo2stl/dem.py`, `routers/_terrain/hydrology.py`, `routers/_terrain/vector.py` | 14/14/30/30/7 d | 200 | pac | no | npz+json |
| `osm` | `core/city/city_data.py`, `geo2stl/cache.py::write_osm_cache` | 7 d | 200 | pac | **yes** (`.params.json`) | json.gz |
| `opentopo`, `copernicus_aws`, `idee_mdt` | `geo2stl/opentopo.py::CACHE_PATH`, `copernicus_aws.py`, `idee_mdt.py::CACHE_PATH` | 90 d | 200 | pac | no | tif/npy |
| `trails_osm`, `geocode`, `landmarks` | `geo2stl/trails.py`, `geocode.py`, `landmarks.py` | 7/30/7 d | 200 | pac | no | json.gz |
| `city_polygons`, `city_solids`, `city_terrain` | `city2stl/model_cache.py::NS_*` | 30 d | 200 | pac | no | json.gz/npz |
| `city_models`, `city_canopy`, `city_onread` | `city2stl/city_model.py` (`citymodel/on_terrain.py` after F-SPLITFILES), `canopy.py::NS_CANOPY`, `core/city/city_data.py::ON_READ_NAMESPACE` | 30 d | 200 | pac | no | npz/json.gz |
| height providers: `ndsm`, `copernicus_bh`, `gba`, `open_buildings`, `wsf3d`, `co_catastro` (90 d); `ghsl`, `lidar_3dep` (180 d); `google3d` (30 d); `google_ob25d` (365 d) | `city2stl/height/providers/*.py` | as listed | 200 | pac if imported first | no | npz |
| `survey_cnig_mdsn`, `survey_cuzk_dmp_v2`, `survey_ign_lidarhd`, `survey_rediam_mdhn`, `survey_usgs_3dep_copc`, `survey_usgs_3dep_ept_<project>` | `providers/_survey.py::cached_ndsm` (lazy) | 180 d | 200 | **only after first fetch** | no | npz+json |
| `align_terrain` | `city2stl/registration/street_place.py::_TERRAIN_CACHE_NS` (lazy) | 365 d | 200 | **only after first fetch** | no (list bbox) | npz+json |
| `esa_lc`, `hydro_orders`, `borders`, `river_carve`, `mesh_import` | `routers/_terrain/layers.py`, `hydrology.py`, `vector.py`, `geo2stl/water_layers.py`, `core/registration/mesh_import.py` | none (reads assume 7 d) | — | **never** | no | npz+json |
| `mesh_imports/` uploads, `library_sessions`, `reports/` | `core/registration/mesh_import.py`; `cache.py::UPLOAD_NAMESPACE` | 7 d | — | `prune_upload_dirs` | no | folders |
| `terrain_height` | `core/export/export/terrain_height.py::_CACHE_NS` | none | newest 60 (`MAX_CACHE_ENTRIES`) | on write | no | json.gz |
| `ee` | `geo2stl/sat2stl.py::CACHE_DIR`, `config.py::EE_CACHE_DIR` | none | 100 reported, never enforced | `DELETE /api/cache` | no | jbl+meta |
| `osm_raster`, `ndsm_ept` | `city2stl/osm_raster.py::_osm_cache_dir`, `providers/lidar_3dep_ept.py` | none | none | never | no | npz |
| `usgs_ept/resources.geojson`, `net_usage.json` | `providers/lidar_3dep_ept_laspy.py`, `geo2stl/net.py` | refresh 30 d / — | — | overwrite | — | json |
| `roof_shapes.sqlite` | `city2stl/roof_cache.py::db_path` | none | none | never | no | sqlite |
| `tiles/<provider>`, `roof_tiles`, `height_tiles` | `geo2stl/imagery.py::default_tile_cache_dir` (or `$MAP2STL_IMAGES`), `city2stl/roof_tiles.py::CACHE`, `app/session/_terrain_session/_roof_ml.py` | none | none | never | no | jpg |
| `natural_earth`, `hydrorivers` | `geo2stl/borders.py::_cache_dir`, `geo2stl/water_layers.py`, `geo2stl/hydrology.py::_cache_dir` | none | none | never | no | shp/parquet |
| outside the root: `~/.cache/ob25d`, `ALIGN_TOOL/data/water_cache`, `ALIGN_TOOL/cache/street_place`, `runs/photo_label_tiles` | `providers/google_ob25d.py::cache_dir`, `registration/align_paths.py`, `photo_label/paths.py::TILES_CACHE_DIR` | none / none / none / 2 GB trim | — | never / on write | no | mixed |

## Decision

**One declarative table, `geo2stl/cache_registry.py::CACHES`, of `CacheSpec` rows**, imported by everything that prunes, clears or reports. `geo2stl` because it is the lowest layer that `city2stl` and `app` both import.

`CacheSpec(name, owner, kind, ttl_s, max_entries, prune, bbox_clear, bbox_format, location, description)`:
- `kind`: `array` (npz+json), `json`, `files`, `dir_tree`, `sqlite`, `tiles`, `uploads`.
- `prune`: `ttl_cap` (today's rule), `ttl_only` (`dem_handle`), `on_write` (owner trims, e.g. `terrain_height`, photo-label tiles), `manual` (listed and sized, deleted only by an explicit clear: reference data, tiles, sqlite).
- `bbox_clear`: bool; `bbox_format`: `dict` or `wsen_list`.
- `location`: relative to `CACHE_ROOT`, or an absolute resolver for the outside-root rows (reported, never pruned).
- `name` may end in `*` for families (`survey_usgs_3dep_ept_*`).

`NAMESPACE_TTL` stays as a view derived from `CACHES` (existing readers keep working). **Until step 3 it holds only the `ttl_cap` and `ttl_only` rows**, so the old `prune_all_caches` (which walks its keys) never reaches a `manual` or `on_write` row: the registry can land in step 1 without new deletions. **It stays a mutable `dict` until step 2**, because three `setdefault` callers still write to it (`city2stl/height/providers/google_3d.py:104`, `wsf3d.py:42`, `_cache.py:45` via `register_ttl`); step 2 turns those into `assert_declared(ns)` and only then may the view become read-only.

## Steps

One agent per step, in order. Tests as `~/.venvs/map2stl/Scripts/python -m pytest <files>` from the worktree root. This plan runs after [F-TESTLAYOUT](../done/F-TESTLAYOUT-tests-mirror-packages.md), so every test path below is the mirrored folder: library tests in `tests/test_geo2stl/`, `app/server` tests in `tests/test_server/`.

| # | Step | Files touched |
|---|---|---|
| 1 | **Registry.** `CacheSpec`, `CACHES` with every row of the table above (policies as today, plus the user's 2026-12-30 choices below for the "never" rows), `spec_for(ns)` with wildcard match, `NAMESPACE_TTL` rebuilt from it in `geo2stl/cache.py`. Test: every namespace string passed to `write_array_cache`/`write_json_cache`/`register_ttl` in the source has a spec. The AST scan resolves **module-level string constants** (`_NAMESPACE`, `NAMESPACE`, `_TERRAIN_CACHE_NS`, `_CACHE_NS`, `NS_*`, `ON_READ_NAMESPACE`) to their values, and special-cases the `survey_*` family built from a variable in `_survey.py::cached_ndsm` (checked against the `survey_*` wildcard row) | `geo2stl/cache_registry.py` (new), `geo2stl/cache.py`, `tests/test_geo2stl/test_cache_registry.py` (new) |
| 2 | **Retire scattered registrations.** `register_ttl` and every `NAMESPACE_TTL.setdefault` → `assert_declared(ns)`; lazy ones in `_survey.py` and `street_place.py` disappear (the static table covers them, fixing the startup gap) | `city2stl/height/providers/_cache.py`, `providers/*.py` that set TTLs, `providers/_survey.py`, `city2stl/registration/street_place.py`, `city2stl/model_cache.py`, `city2stl/canopy.py`, `core/city/city_data.py`, `geo2stl/trails.py`, **`app/server/core/dem/dem_store.py`** (`TTL_SECONDS = NAMESPACE_TTL[NAMESPACE]` is read at import: either read it from `spec_for(NAMESPACE).ttl_s` or exempt it explicitly in the test; the agent picks one and says which), `tests/test_geo2stl/test_cache_registry.py` |
| 3 | **Prune reads the registry.** `prune_all_caches(dry_run)` iterates `CACHES` (wildcards expanded by listing `CACHE_ROOT`); per-spec `max_entries` replaces `MAX_ENTRIES_PER_NAMESPACE`/`UNCAPPED_NAMESPACES`; `prune_upload_dirs` takes the `uploads` spec's TTL; `manual` and `on_write` rows are reported in the dry run with size, never deleted. **Sizing a `manual` tile tree (jpg tiles, shapefiles) walks every file, so it happens only in the dry run and the inventory route, never in the startup prune.** F-CACHEPRUNE's dry-run split by reason is kept | `app/server/core/storage/cache.py`, `tests/test_server/test_cache.py`, `tests/test_server/test_startup_cache_maintenance.py` |
| 4 | **Region clear reads the registry.** `clear_bbox_cache` walks specs with `bbox_clear=True`; `_entry_bbox` handles `wsen_list` and **treats an all-zero bbox as "no bbox"** (skipped, counted in `skipped_no_bbox`): `routers/_terrain/dem.py` writes `[west or 0.0, south or 0.0, east or 0.0, north or 0.0]` for bbox-less test-mode entries, and a `[0,0,0,0]` box would otherwise match nothing or everything near the origin. `dem` (and `composite`, `water`, … if their sidecars carry a bbox; check each writer and add the bbox to the sidecar where cheap) become clearable; `dem_handle` stays `bbox_clear=False` per F-DEMSTORE | `app/server/core/storage/cache.py`, writers whose sidecar gains a bbox (`routers/_terrain/layers.py`, `routers/composite.py`), `tests/test_server/test_cache.py` |
| 5 | **Inventory route.** `GET /api/cache` returns one row per spec: name, owner, description, policy, entry count, bytes, oldest/newest age, `bbox_clear`; the old Earth Engine keys stay at the top level for the SDK. `POST /api/cache/prune` (F-CACHEPRUNE) and `DELETE /api/cache/region` report per-spec names from the registry. The Settings panel stays F-DATADIR's; this route is what it reads | `app/server/routers/cache.py`, `app/session/_terrain_session/_export.py` (only if its keys move), `tests/test_server/test_cache_routes.py` |
| 6 | **Docs.** Cache reference page generated from `CACHES` (`scripts/cache_table.py` prints the markdown table; a test, `tests/test_cache_table_doc.py` (flat doc-freshness guard, on TESTLAYOUT's root allow-list), fails if the page is stale); `docs/INDEX.md` row; note in F-DATADIR that its byte ceiling is a `CacheSpec` field | `scripts/cache_table.py` (new), `docs/reference/` cache page, `docs/INDEX.md`, `docs/plans/active/F-DATADIR-portable-data-dir.md` |

## Tests

- Registry completeness (AST scan) and no duplicate names; wildcard lookup.
- Prune: a temp `CACHE_ROOT` with a `survey_cnig_mdsn` entry older than 180 d is deleted in a fresh process without importing `_survey.py`; a `manual` dir is untouched and reported; `dem_handle` over 200 entries keeps all.
- Region clear: a `dem` entry with a `[w,s,e,n]` sidecar inside the box is deleted; outside kept; `dem_handle` kept.
- Route: `GET /api/cache` lists every spec with counts on a seeded root; SDK keys still present.
- Region clear skips an all-zero-bbox `dem` entry and counts it in `skipped_no_bbox`.
- Existing `tests/test_server/test_cache.py`, `test_dem_store.py`, `test_startup_cache_maintenance.py` green.

## Risks

- **New deletions.** Giving TTLs to the five "never" namespaces and making `dem` bbox-clearable deletes data that survived before. Both were accepted by the user on 2026-12-30 (below); the dry run shows the effect first.
- **Wildcard namespaces** (`survey_usgs_3dep_ept_<project>`) must match by prefix only on directory names, not partial words of other namespaces.
- **Import cost.** `geo2stl/cache_registry.py` must stay dependency-free (no provider imports), or the registry pulls heavy modules into every caller.

## Acceptance

- `grep -rn "NAMESPACE_TTL\[\|NAMESPACE_TTL.setdefault\|register_ttl(" --include=*.py` finds only `geo2stl/cache.py` and `cache_registry.py`.
- `POST /api/cache/prune?dry_run=true` lists every row of the table, including the outside-root ones as `manual`.
- Region clear deletes DEM entries for the box.
- Full suite green.

## User decisions (2026-12-30, accepted as proposed)

1. `esa_lc`, `hydro_orders`, `borders`, `river_carve`, `mesh_import`: TTL 30 d, cap 200, `ttl_cap`.
2. `osm_raster`, `ndsm_ept`: TTL 90 d. `tiles`, `roof_tiles`, `height_tiles`, `roof_shapes.sqlite`, `natural_earth`, `hydrorivers` and the other reference data: `manual` (listed and sized, deleted only by an explicit clear).
3. `dem` entries (and other array namespaces given a bbox) are clearable by region: `bbox_clear=True`, with `_entry_bbox` fixed to read the `[west, south, east, north]` list sidecar (`bbox_format="wsen_list"`), step 4.
