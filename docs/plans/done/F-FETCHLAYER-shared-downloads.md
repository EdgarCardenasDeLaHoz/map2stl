# F-FETCHLAYER — Shared downloads and one HTTP layer

_Proposed 2026-12-30 from the architecture review. Status: done 2026-12-31 (batches 0-8, steps 1-35; batch order in [F-ARCH2](../active/F-ARCH2-execution-order.md)).

Scope: make the city nDSM provider read Copernicus DEM through `geo2stl.copernicus_aws` instead of its own tile downloader, and route the external HTTP calls of `geo2stl/`, `city2stl/` and `app/` (not `app/session/`) through one module with per-host timeouts, retries, rate limits, budgets and an offline switch. Library-driven network access (GDAL, osmnx, Earth Engine, PDAL, laspy, s3fs) only gets the offline and budget checks. Earth Engine calls made after `initialize_earth_engine` bypass the offline check (the one check sits in the initialiser), so offline mode does not cover them.

## Evidence

Line numbers drift; resolve each item by symbol.

### A. Two Copernicus GLO-30 readers

- `city2stl/height/providers/ndsm.py::_tile_url_glo30` points at `copernicus-dem-30m.s3.eu-central-1.amazonaws.com`; `::_download_tile` streams the whole 1-degree COG (tens of MB) to a temp file; `::_get_tile` caches it as `cache/ndsm/tiles/glo30_*.npz`; `::_crop_to_bbox`, `::_span` and `::_stitch_tiles` then crop, resample and stitch. A missing tile is a 404 and becomes NaN.
- `geo2stl/copernicus_aws.py::fetch_copernicus_aws` reads only the box by HTTP range (`::_read_block`, `/vsicurl/`), from the overviews for large boxes, 16 tiles in parallel (`::_stitch`). It falls back to GLO-90 when a tile is withheld from GLO-30 (`::_read_tile`, Armenia `N40_00_E044_00`), treats only 404 as sea (`::_tile_exists`), and versions its cache (`::CACHE_VERSION`). The nDSM reader has none of the three, so an Armenian city gets no nDSM.
- What nDSM needs: a DSM grid over the box at about the 30 m native pitch, aligned with the SRTM DTM it subtracts (`ndsm.py::NdsmProvider.fetch_heights` resamples the DTM to the DSM shape, then the difference to `dim`). It never needs the raw tile. `fetch_copernicus_aws` takes only `dim` and picks the bucket itself (`::bucket_for`), so it can return 90 m for a large box; it has no way to ask for a given shape and the 30 m bucket.
- The DTM comes from `geo2stl/opentopo.py::request_geotiff` (`ndsm.py::_fetch_srtm_opentopo`, `SRTMGL1`), which counts against the OpenTopography budget below.

### B. Raw HTTP calls (grep `requests\.(get|post|head|Session)|httpx\.|urlopen\(`, tests and skyline excluded)

| File | Calls |
|---|---|
| `geo2stl/borders.py` | 2 GET |
| `geo2stl/copernicus_aws.py` | 1 HEAD (`::_tile_exists`) + GDAL `/vsicurl/` |
| `geo2stl/geocode.py` | 1 GET, Nominatim, limiter `::_wait_turn` (`MIN_INTERVAL_S = 1.0`, lock + monotonic clock) |
| `geo2stl/hydrology.py` | 2 GET (one streamed) |
| `geo2stl/idee_mdt.py` | 1 GET (WCS) |
| `geo2stl/imagery.py` | per-thread `requests.Session` (tile fetch) |
| `geo2stl/opentopo.py` | 1 GET (`::request_geotiff`) |
| `geo2stl/osm.py` | 1 GET probe (`::healthy_overpass_endpoints`), 1 POST (`::overpass_query`, `total_timeout_s`) |
| `geo2stl/sat2stl.py` | 1 GET + Earth Engine |
| `geo2stl/trails.py` | 1 GET (USFS) + osmnx |
| `geo2stl/water_layers.py` | 1 GET |
| `geo2stl/worldcover.py` | 1 HEAD + GDAL `/vsicurl/` |
| `city2stl/height/providers/copernicus.py` | 1 GET (EU WCS) |
| `city2stl/height/providers/co_catastro.py` | 1 GET + Session |
| `city2stl/height/providers/ghsl.py` | 1 GET (WMS) |
| `city2stl/height/providers/google_3d.py` | 3 Sessions (metered by `geo2stl/google_usage.py`) |
| `city2stl/height/providers/google_ob25d.py` | 1 `urlopen` |
| `city2stl/height/providers/lidar_3dep_copc.py` | 1 POST, 1 GET + laspy COPC reader |
| `city2stl/height/providers/lidar_3dep_ept.py` | 1 GET + PDAL |
| `city2stl/height/providers/lidar_3dep_ept_laspy.py` | 3 GET |
| `city2stl/height/providers/ndsm.py` | 1 streamed GET (removed by part A) |
| `city2stl/height/providers/open_buildings.py` | 2 GET + Session + pyarrow/s3fs |
| `city2stl/height/providers/wsf3d.py` | 1 GET |
| `city2stl/height/providers/wsf3d_global.py` | Session (range reads) |
| `city2stl/height/providers/_survey.py` | 1 GET |
| `city2stl/height/satellite/scene.py` | 2 `urlopen` |
| `app/server/core/registration/photo_solve.py` | 1 GET |

About 31 calls in 27 files. `app/session/_terrain_session/_lifecycle.py` polls the local server and stays out. Library-only access: GDAL `/vsicurl/` in `city2stl/height/providers/rediam_mdhn.py`; osmnx in `city2stl/fetch.py` and `city2stl/osm_raster.py`; Earth Engine in `geo2stl/sat2stl.py`, `geo2stl/dem.py`, `geo2stl/hydrology.py` and `app/server/routers/auth.py`.

Existing policy code the layer must reuse, not copy: the Nominatim limiter (`geo2stl/geocode.py::_wait_turn`); Overpass mirror health, failure memory, min gap and backoff (`geo2stl/osm.py::healthy_overpass_endpoints`, `::mark_overpass_failure`, `::overpass_wait`, `::overpass_backoff`, `::overpass_query`); Google's monthly caps and cache-only mode (`geo2stl/google_usage.py::CAPS`, `::paid_allowed`, `::note_blocked`, surfaced by `app/server/routers/usage.py::usage_google`).

## Design

New module `geo2stl/net.py` (not `http.py`: a script run from `geo2stl/` would shadow the standard library's `http`).

- `HostPolicy`: `timeout` (connect, read), `retries`, `backoff_s`, `retry_on` (status codes, default 429/502/503/504), `min_interval_s`, `daily_budget`, `budget_action` (`"warn"` or `"block"`). `POLICIES` maps host to policy, with a default for unlisted hosts.
- `request(method, url, **kw)` wraps one `requests.Session` per thread, sets the project User-Agent unless given, applies the policy, and returns the `requests.Response`. `session(host)` returns a session with the same policy for streaming and range reads (imagery, wsf3d_global, google_3d).
- `check(url)` runs only the offline and budget steps, for calls a library makes.
- Offline: `MAP2STL_OFFLINE=1` makes `request` and `check` raise `NetworkDisabled` (a `RuntimeError` subclass) naming the host and the variable. Cache reads are untouched, so a warm cache still works offline.
- Budgets: a rolling 24 h count per host in `cache/net_usage.json` (atomic write, like `google_usage.usage_path`). OpenTopography (`portal.opentopography.org`): 50 per 24 h, **warn only** (user decision): the 51st call logs a warning, is recorded for `budget_warnings()`, and is still sent. A 401 after the budget is passed is logged as "probably the rate limit" (see the 401 note in `geo2stl/opentopo.py`).
- Rate limit: `min_interval_s` replaces `geocode._wait_turn` (Nominatim 1.0 s).
- Overpass: policy with `retries=0`. `osm.py` keeps mirror choice, health probes, backoff and `total_timeout_s`; the layer adds timeout defaults and the offline check only.
- Google: no budget in `net`. `google_usage` stays the only authority on paid calls; `net` adds timeouts and offline.

## Steps

Each step is one agent's work. Files listed per step; steps on disjoint files can run in parallel (at most two at once). Batch order across all plans: [F-ARCH2-execution-order](../active/F-ARCH2-execution-order.md). Test commands: `~/.venvs/map2stl/Scripts/python -m pytest ...` from the worktree root, never bare `pytest`.

| # | Step | Files touched |
|---|---|---|
| 1 | Add `geo2stl/copernicus_aws.py::fetch_copernicus_grid(north, south, east, west, shape, bucket="30m")`: the cached body of `fetch_copernicus_aws` with shape and bucket given. `fetch_copernicus_aws` keeps its signature and calls it. Cache key unchanged, so no `CACHE_VERSION` bump | `geo2stl/copernicus_aws.py`, `tests/test_geo2stl/test_copernicus_aws.py` (also touched by the F-SPLITFILES dem steps; order per the execution plan) |
| 2 | nDSM: fetch the SRTM DTM first; if it fails, return empty as today (saves a DSM download when there is no key). Then read the DSM with `fetch_copernicus_grid(*bbox, dtm.shape, "30m")`. Treat an all-zero grid as no data. Delete `_tile_name_glo30`, `_tile_url_glo30`, `_tiles_for_bbox`, `_tile_cache_dir`, `_download_tile`, `_get_tile`, `_crop_to_bbox`, `_span`, `_stitch_tiles` | `city2stl/height/providers/ndsm.py` (class `NDSMProvider`), `tests/test_city2stl/test_height/test_ndsm.py`, plus a one-time delete of `cache/ndsm/tiles/` (see step 3) |
| 3 | Note in the cache docs that `cache/ndsm/tiles/` is dead. `prune_cache` skips directories, so the TTL prune never removes `cache/ndsm/tiles/`: step 2 deletes it once at startup behind `MAP2STL_CACHE_PRUNE`, or the docs tell the user to delete it by hand | `docs/reference/overview.md` (External data) |
| 4 | Create `geo2stl/net.py` (policy table, `request`, `session`, `check`, offline, budgets, `budget_warnings`) with its tests. No callers yet | `geo2stl/net.py`, `tests/test_geo2stl/test_net.py` |
| 5 | Add `GET /api/usage/net` (budget counts and warnings), beside `usage_google` | `app/server/routers/usage.py`, `tests/test_server/test_usage_router.py` |
| 6 | Migrate `geocode.py`: `requests.get` becomes `net.request`; `_wait_turn` and `MIN_INTERVAL_S` move into the Nominatim policy | `geo2stl/geocode.py`, `tests/test_geo2stl/test_geocode.py` |
| 7 | Migrate `opentopo.py::request_geotiff` (OpenTopography budget, warn only) | `geo2stl/opentopo.py`, `tests/test_geo2stl/test_opentopo.py` |
| 8–18 | One step per file, simplest first: `borders`, `idee_mdt`, `water_layers`, `hydrology`, `trails` (USFS GET), `sat2stl` (HTTP GET), `copernicus_aws` (HEAD), `worldcover` (HEAD), `imagery` (session), then `osm` as two steps: the health probe (17) and the POST (18, `retries=0`) | that file in `geo2stl/` and the tests that patch its `requests` |
| 19–32 | One step per file: `copernicus`, `ghsl`, `wsf3d`, `_survey`, `lidar_3dep_ept_laspy`, `lidar_3dep_ept`, `lidar_3dep_copc`, `co_catastro`, `open_buildings`, `google_ob25d`, `wsf3d_global` (session), `google_3d` (session; keep `google_usage` calls), then `satellite/scene.py` (31) and `app/server/core/registration/photo_solve.py` (32). Steps 31–35 run after F-CORESPLIT and F-SKYLINEPKG (both move files these steps touch) | that file and its tests (`tests/test_city2stl/test_height/`, `tests/test_city2stl/test_survey_providers.py`, `tests/test_city2stl/test_provider_audit_fixes.py`) |
| 33 | Library calls get `net.check(url)` before they start: GDAL `/vsicurl/` (`copernicus_aws::_read_block`, `worldcover`, `rediam_mdhn`), osmnx (`osm.configure_osmnx`, which `trails`, `city2stl/fetch.py` and `city2stl/osm_raster.py` call), Earth Engine (one check in `sat2stl`'s initialiser), PDAL, laspy COPC, pyarrow/s3fs. GDAL timeouts keep their `rasterio.Env` settings, read from the host policy | the files named, one agent |
| 34 | Add a grep guard test over `geo2stl/`, `city2stl/` and `app/` minus `app/session/`: no `requests.get/post/head`, `urlopen` or `httpx` outside `geo2stl/net.py`. Named `tests/test_net_guard.py`, distinct from the existing `tests/test_network_guard.py` | `tests/test_net_guard.py` |
| 35 | Document the layer and `MAP2STL_OFFLINE` | `docs/reference/overview.md` (External data), `docs/reference/packages.md`, `docs/INDEX.md` |

## Tests

- `tests/test_geo2stl/test_net.py`: timeout default applied; retry on 503 then success; no retry on 404; `min_interval_s` spacing (fake clock); budget counts roll after 24 h; the 51st OpenTopography call warns and still sends; `MAP2STL_OFFLINE=1` raises `NetworkDisabled` before any socket (transport patched to fail if reached); `check` respects offline.
- Copernicus: `fetch_copernicus_grid` returns the asked shape; a withheld 30 m tile reads from the 90 m bucket (patch `_tile_exists`, `_read_block`).
- nDSM: patch `copernicus_aws.fetch_copernicus_grid` and `_fetch_srtm_opentopo`; DSM shape equals DTM shape; no DTM means no DSM call.
- Per migrated module: tests that patch `<module>.requests.get` move to patching `geo2stl.net.request`. Grep `requests` in the test files listed in the step before starting.

## Risks

- Changing patch targets in about 20 test files: each migration step updates its own tests. `conftest.py::_block_network` already blocks sockets, so a missed patch fails loudly rather than reaching the network. Steps 8–32 must not set `MAP2STL_OFFLINE` in `conftest.py` until all are done.
- nDSM values move slightly: range reads with bilinear resampling to the DTM grid, instead of whole-tile crop and stitch. Re-score one nDSM city against the skyline benchmark before and after step 2.
- Retries can multiply load on Overpass and OpenTopography; both get `retries=0` or 1 and keep their own logic. Retries happen only on HTTP status codes (`retry_on`), never on `ConnectionError`, and `retries` is 0 under pytest.
- A budget file shared by two processes (server and a CLI) can lose a count on a race; acceptable for a warn-only budget.

## Acceptance

- `ndsm.py` has no download or tile-cache code; an nDSM over Armenia (`N40 E044`) returns data.
- Step 34's guard passes.
- `MAP2STL_OFFLINE=1` with a warm cache opens a cached region; with a cold cache the error names the host and the variable.
- After 50 OpenTopography calls in 24 h, `/api/usage/net` shows the warning and the 51st call is still made.
