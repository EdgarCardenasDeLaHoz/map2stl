# F-DEMSOURCES — One registry for DEM sources

_Proposed 2026-12-30 from the design comparison. Status: approved 2026-12-30 (user)._

Scope: DEM sources are dispatched by string in `geo2stl/dem.py::fetch_dem` and `::fetch_layer_data`, and described in three hand-written lists (the metadata dict, the `/api/terrain/sources` route, the diagnostics route), while building-height providers already have a registry. This plan adds a `DemSource` protocol and one registry that the fetch, the default choice, the sources route and diagnostics all read, with one adapter per source moved out of `dem.py`.

## Evidence

Read 2026-12-30 on the working tree. Line numbers drift; resolve by symbol. Paths are pre-[F-SPLITFILES](../done/F-SPLITFILES-giant-modules.md) / pre-[F-CORESPLIT](../done/F-CORESPLIT-core-subpackages.md); after them the metadata and `register_layer_source` live in `geo2stl/dem_sources.py` (SPLITFILES 13), the h5 store in `geo2stl/dem_h5.py` (SPLITFILES 14), and `app/server/core/dem/dem_cache.py` is `core/dem/dem_cache.py`.

- **Dispatch by string, twice.** `dem.py::fetch_dem` tests `source in OPENTOPO_DATASETS or source == copernicus_aws.SOURCE_ID` (shared-base path), then `source in ("h5_local", idee_mdt.SOURCE_ID, copernicus_aws.SOURCE_ID, *OPENTOPO_DATASETS)` (to `fetch_layer_data`), else `fetch_local_dem` with a zero-grid fallback. `dem.py::fetch_layer_data` repeats an `if/elif` over `water_esa`, `h5_local` (OpenTopography SRTMGL3 fallback on `FileNotFoundError`), `IDEE_MDT`, `COP_AWS`, `OPENTOPO_DATASETS`, else local. Unknown ids silently become `local`.
- **Metadata in three places.** `dem.py::DEM_SOURCE_INFO` (label, arcsec, `native_resolution_m`; feeds `::native_resolution_m`, `::dem_sampling`, and serves as the valid-id set in `routers/_terrain/dem.py`); `routers/_terrain/layers.py::get_terrain_sources` rebuilds the list by hand with its own labels ("Local SRTM Tiles" vs "Local tile store (GEBCO 2025)"), `provider`, `requires_api_key`, `available`, `note`, `coverage`; `routers/diagnostics.py::_dem_sources` hand-picks keyless sources. `app/session/_terrain_session/_constants.py::_VALID_DEM_SOURCES` is a fourth hard-coded id list.
- **Default choice.** `dem.py::regional_dem_source` iterates `REGIONAL_SOURCES = (idee_mdt,)` (module duck type: `SOURCE_ID`, `RESOLUTION_M`, `covers_whole_box`, `relief_m`); `::default_dem_source` falls to `"SRTMGL1"` with a key, else `copernicus_aws.SOURCE_ID`. [F-DEFAULTS](../done/F-DEFAULTS-server-owned-settings.md) routes every caller through `app/defaults.py::region_defaults`.
- **Shared base.** `dem.py::is_shared_base_source` / `::shared_base_grid` decode one GeoTIFF per box for OpenTopography and `COP_AWS`.
- **Caches per source.** `opentopo`, `copernicus_aws`, `idee_mdt` namespaces (90 d) declared in [F-CACHEREG](../done/F-CACHEREG-one-cache-registry.md)'s `geo2stl/cache_registry.py::CACHES`.
- **Precedent.** `city2stl/height/service.py::_REGISTRY` is a list of `RegisteredProvider` (name, instance with `covers(bbox)`), read by `::provider_infos` and `::_select_providers`; `geo2stl/dem.py::register_layer_source` already inverts dependencies for server-side layer sources (OSM rasters), and must stay one dict (`_LAYER_SOURCES`).
- Tests today (flat in `tests/`): `test_dem_sources.py`, `test_idee_mdt.py`, `test_copernicus_aws.py`, `test_opentopo.py`, `test_opentopo_budget_note.py`, `test_session_default_dem_source.py`, `test_dem_backend_fixes.py`, `test_registration_street_place.py` (patches the DEM fetch for `align_terrain`). **Post-[F-TESTLAYOUT](../done/F-TESTLAYOUT-tests-mirror-packages.md) folders** (its manifest has the final say, step 1 records it): `tests/test_geo2stl/` for `test_dem_sources.py`, `test_idee_mdt.py`, `test_copernicus_aws.py` (subject is `geo2stl.copernicus_aws`, TESTLAYOUT's ambiguous list), `test_opentopo.py`, `test_opentopo_budget_note.py`, `test_dem_backend_fixes.py`; `tests/test_session/` for `test_session_default_dem_source.py`; `tests/test_city2stl/` for `test_registration_street_place.py`. Steps below name the post-layout paths.

## Decisions

- **Decided 2026-12-30 (user):** a saved region whose stored DEM source no longer exists opens with the default source plus a note naming the replaced source. API requests with an unknown id still get 400.

## Design

`geo2stl/dem_registry.py`, dependency-free apart from numpy:

```python
class DemSource(Protocol):
    id: str; label: str; provider: str
    resolution_m: float; arcsec: float
    needs_key: bool              # OpenTopography only
    regional: bool               # beats global models where it covers the box
    cache_namespace: str | None  # must be declared in cache_registry.CACHES
    shared_base: bool            # served through shared_base_grid
    def coverage(self, bbox) -> Coverage: ...   # "global" | "partial" | "whole", plus extents for the client
    def available(self) -> tuple[bool, str | None]: ...  # key present, store has tiles; note
    def fetch(self, bbox, dim, *, api_key=None, notes=None) -> np.ndarray: ...  # raw metres, no water
```

`DEM_SOURCES: dict[str, DemSource]`, `register_dem_source(src)`, `get_dem_source(id)` (raises `UnknownDemSource`, no silent `local`). Adapters in **`geo2stl/dem_adapters/`** (a package; the SPLITFILES `dem_sources.py` stays a module, so no module-to-package rename and no import break): `local.py`, `h5.py` (wraps `dem_h5.py`, keeps the SRTMGL3 fallback), `opentopo.py` (one instance per `OPENTOPO_DATASETS` key), `copernicus_aws.py`, `idee_mdt.py`. Layer sources (`water_esa`, OSM rasters) stay in `register_layer_source`; `fetch_layer_data` asks `DEM_SOURCES` first for elevation ids.

`DEM_SOURCE_INFO` and `REGIONAL_SOURCES` become views derived from the registry, so old imports keep working until step 5 retires them. The session's `_VALID_DEM_SOURCES` frozenset (a snapshot taken at import) becomes a function, `valid_dem_sources()`, or a live view over `DEM_SOURCES`, so a source registered after import (a test adapter) is accepted.

## Steps

One agent per step, in order. Tests as `~/.venvs/map2stl/Scripts/python -m pytest <files>` from the worktree root; new tests go in the [F-TESTLAYOUT](../done/F-TESTLAYOUT-tests-mirror-packages.md) mirrored folder (`tests/test_geo2stl/`, `tests/test_server/`).

| # | Step | Files touched |
|---|---|---|
| 1 | **Protocol and registry.** `DemSource`, `Coverage`, `DEM_SOURCES`, `register_dem_source`, `get_dem_source`; adapters for all current ids wrapping today's functions unchanged; `DEM_SOURCE_INFO` and `REGIONAL_SOURCES` rebuilt from the registry (same keys and values; a test pins them). Labels: keep `DEM_SOURCE_INFO`'s; the route's differing labels move to step 4 | `geo2stl/dem_registry.py` (new), `geo2stl/dem_adapters/` (new package), `geo2stl/dem_sources.py` (reads the registry; stays a module), `geo2stl/dem.py` (imports), `tests/test_geo2stl/test_dem_registry.py` (new) |
| 2 | **Fetch reads the registry.** `fetch_dem`: shared-base path when `src.shared_base`; else `src.fetch(...)`; the zero-grid fallback stays local-only. `fetch_layer_data`: `_LAYER_SOURCES` first, then `water_esa`, then `DEM_SOURCES`. Unknown id raises (callers already validate; the route returns 400). Retarget patches in tests that hit `dem.fetch_opentopo_dem` / `dem._fetch_copernicus_aws` to the adapter module | `geo2stl/dem.py`, `geo2stl/dem_adapters/*.py`, `geo2stl/dem_h5.py` (import only), `tests/test_geo2stl/test_dem_sources.py`, `test_dem_backend_fixes.py`, `test_copernicus_aws.py`, `test_idee_mdt.py`, `test_opentopo.py`, `tests/test_city2stl/test_registration_street_place.py` (the last two also patch the OpenTopography fetch; retarget there too) |
| 3 | **Default choice reads the registry.** `regional_dem_source` iterates `src.regional` sources by `resolution_m`; `default_dem_source` picks the finest available non-regional source by a declared `default_rank` (`SRTMGL1` with key, else `COP_AWS`: same result as today, pinned by `test_session_default_dem_source.py`). Drop the dead `h5_available` argument (F-DEFAULTS 6 dropped it at the route) | `geo2stl/dem_registry.py`, `geo2stl/dem_sources.py`, `tests/test_session/test_session_default_dem_source.py`, `tests/test_geo2stl/test_dem_registry.py` |
| 4 | **Routes and SDK read the registry.** `/api/terrain/sources` = one row per `DEM_SOURCES` entry (`id`, `label`, `provider`, `resolution_m`, `native_resolution_m`, `requires_api_key`, `available`, `note`, `coverage`), same JSON keys as today; `default_source` from `region_defaults()`. `diagnostics._dem_sources` lists every source's `available()`. `routers/_terrain/dem.py` validates with `get_dem_source`. `_VALID_DEM_SOURCES` becomes `valid_dem_sources()` (live, see Design) | `app/server/routers/_terrain/layers.py`, `app/server/routers/diagnostics.py`, `app/server/routers/_terrain/dem.py`, `app/session/_terrain_session/_constants.py`, `tests/test_server/` route tests for sources and diagnostics |
| 4a | **Stale stored id opens with the default (decision above).** On region load, a saved region whose stored `dem_source` is not in `DEM_SOURCES` gets `region_defaults()`'s source and a note naming the replaced id: server side in `routers/regions.py::get_region_settings` (`note` in the response, stored value untouched until the user saves); SDK side in `app/session/_terrain_session/_regions.py::select` (log a warning, set the default, keep the note on the session). Explicit API requests with an unknown id still get 400 from `routers/_terrain/dem.py`. Test: a saved region with id `"REMOVED_DEM"` loads with the default source and the note through both paths; the same id in a `/api/terrain/dem` request is 400 | `app/server/routers/regions.py`, `app/session/_terrain_session/_regions.py`, `tests/test_server/test_region_stale_dem_source.py` (new), `tests/test_session/test_session_stale_dem_source.py` (new) |
| 5 | **Retire the views and document.** Callers of `DEM_SOURCE_INFO` / `REGIONAL_SOURCES` move to the registry; both names deleted. Adding a source = one adapter file + one `CacheSpec` row; `docs/reference/` DEM page gains "Adding a DEM source"; `docs/INDEX.md` locator rows; decision note in `docs/decisions/terrain-dem.md` | `geo2stl/dem.py`, `app/server/routers/_terrain/dem.py`, `layers.py`, `diagnostics.py`, docs |

## Tests

- Registry: every id in today's `DEM_SOURCE_INFO` and `OPENTOPO_DATASETS` is registered; every `cache_namespace` is declared in `cache_registry.CACHES`; `DEM_SOURCE_INFO` view equals the pinned dict (step 1).
- Fetch: for each id, `fetch_dem` calls exactly that adapter's `fetch` (adapters patched); `h5_local` with a missing store falls back to SRTMGL3; unknown id raises; `local` failure still returns the bbox-aspect zero grid.
- Default: key / no key / Spanish box / flat Spanish box give the same ids as today.
- Route: `/api/terrain/sources` JSON keys and ids unchanged for the client (snapshot of ids and key sets, not labels); diagnostics lists every source.
- Main thread after the batch: full suite and `tests/e2e` DEM-loading tests (the client reads `/api/terrain/sources`).

## Risks

- **Silent `local` fallback removal.** A stored region with a stale id (e.g. a removed OpenTopography dataset) would now 400 instead of rendering GEBCO. Mitigation: step 4a maps unknown stored ids to `region_defaults()`'s source with a note at region load (server and SDK); only explicit API requests get 400.
- **Patch targets move.** Many tests patch `geo2stl.dem.fetch_opentopo_dem` and `_fetch_copernicus_aws`; step 2 retargets them in the same commit.
- **Import cost and cycles.** `dem_registry.py` must not import provider modules at import time beyond the adapters; `app` registers nothing here (layer sources stay in `register_layer_source`).
- **Collision with F-SPLITFILES / F-DEFAULTS.** This plan runs after SPLITFILES 13–14 and DEFAULTS 2–8 and builds on `dem_sources.py`, `dem_h5.py` and `defaults.py` rather than re-splitting `dem.py`.

## Acceptance

- `grep -n "OPENTOPO_DATASETS\|SOURCE_ID ==\|== \"h5_local\"" geo2stl/dem.py` finds no dispatch branches.
- `/api/terrain/sources`, diagnostics and `_VALID_DEM_SOURCES` list the same ids, all from `DEM_SOURCES`.
- A test adapter registered in a test appears in all three and is fetched by `fetch_dem` with no other edit.
- Full suite and e2e green.
