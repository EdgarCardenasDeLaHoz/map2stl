# Architecture

Package layering (numpy2stl / geo2stl / city2stl / app), where shared constants live, and what is and is not the pipeline. Related: [mesh-pipeline.md](mesh-pipeline.md), [repo-tooling-docs.md](repo-tooling-docs.md).

### 2026-12-31 — Fail loudly: domain errors share one base, and a swallowed exception needs a written reason
- **Decision:** domain errors derive from `geo2stl.errors.Map2stlError` (kinds fix the HTTP status, written on each class); one handler maps them. A fetch or rasterization that fails raises instead of returning `None`, zeros or an empty collection. A broad `except Exception` stays only with `# noqa: BLE001 reason: <why a default is correct>` (ruff `BLE`; tests and `skyline`/`photo_label` are exempt until their pass).
- **Why:** a third of the 338 broad handlers turned a real fault into a value that looked like data (a 403 read as open sea, a failed river burn read as no rivers, a bbox silently `None`).
- **Rejected:** narrowing every handler (many sites cannot name what the library raises); renaming or moving the existing classes (re-parenting by adding a base keeps every `except ValueError`).
- **Source:** user, 2026-12-30; plan F-ERRORS.

### 2026-12-31 — Errors are RFC 9457 problem details; long tasks share one job API; HTTP methods carry their meaning
- **Decision:** every 4xx/5xx answers `application/problem+json` (RFC 9457: `type`, `title`, `status`, `detail`, `instance`, plus a `code` extension and, for one release, the old `error` member). Every long-running start answers 202 with `Location: /api/jobs/{task_id}`, and status, cancel (`DELETE`) and progress events live only there. Reads that are safe to repeat are `GET`, creates answer 201 with `Location`, deletes and cancels answer 204, and paths name nouns, not verbs. Old routes stay one release as deprecated aliases.
- **Why:** a review of the OpenAPI schema on 2026-12-31 found three error body shapes (`{error}`, FastAPI's `{detail}`, and `{error, detail, code}`), four areas with their own start/status/cancel routes beside the shared `/api/jobs`, 21 body-less POSTs (some idempotent downloads), 8 verb path segments, and 202/204 never used.
- **Rejected:** keeping the custom `{error, detail, code}` body (no standard media type, clients and tools cannot recognise it); removing old routes at once (the SDK and saved notebooks call them).
- **Supersedes / superseded by:** supersedes the "one error shape `{error, code}`" decision in F-APICONTRACT.
- **Source:** user, 2026-12-31; plan steps F-APICONTRACT 10, 10a, 10b.

### 2026-11-21 — The photo-label modules live in `photo_label/`; the tool keeps the HTTP layer
- **Decision:** merging `photopano-sattall` (TM) into F-UNIFY moved TM's split server modules
  (`paths`, `footprints`, `latlon`, `regions`, `photos`, `seeds`, `solve`, `screening`, `screen`,
  `depth`, `orient`, `roofwall`, `mask_heights`, `modelapi`, `model_glb`, `register`,
  `register_model`) into the package `photo_label/`, imported relatively, with master's
  public names (`solve`, `project`, `register_candidates`, `get_labels`, `photo_flag`,
  `photos_screen`, `depth_info`, `model_info`, ...). `pano_camera.py` went to
  `skyline/pano_camera.py`. TM's terrain-solve and projection changes (strip camera,
  off-DEM labels, measured heights, cylindrical faces) were ported into `camera_solver.py` /
  `photo_view.py`. Master's `photo_label/candidates.py` is gone: `seeds.py` and
  `solve.py::register_candidates` replace it. `tools/photo_label/` keeps `server.py` (binds the
  package functions as `api_*` routes under their old names), `tiles.py` (Google tile client and
  cache), the `terrain_solve.py` / `auto_pose.py` shims, `regions.json` and the page.
  `app/server/core/registration/photo_solve.py` calls the package for screening too and no longer loads the
  tool server (`tool()` removed).
- **Why:** one tree with TM's features and master's architecture (library logic in the package,
  tools hold only routes and UI). Taking TM's modules as the content and applying master's names
  kept TM's fixes without splitting the server a second time.
- **Rejected:** keeping TM's modules in `tools/photo_label/` imported through `sys.path`: two homes
  for the same logic, and plain-name imports shared across test loads.
- **Supersedes / superseded by:** supersedes the folder layout of the 2026-11-01 photo-label split
  below; its job-state-on-`Config` part still holds. Tests patch
  `sys.modules["photo_label.<mod>"]`. Also supersedes master's 2026-12-23 merge note
  (tool kept its own module copies, folding them in left open): merging master 899c9a9 into this
  line folded them in, porting master's later tool fixes (column-only poses are not saved as a
  camera, strip labels stamped `pano_cylindrical`, non-object label files read as empty, strip
  x residual wrapped at the seam) into `photos.py`, `solve.py` and `camera_solver.py`.
- **Source:** merge of `origin/photopano-sattall` (e940f98) into master's F-UNIFY line.

### 2026-11-01 — Skyline cache paths resolve at call time, reports share one shell, big skyline files split behind façades
- **Decision:**
  - Cache paths from `local_dir()` are functions, not import-time constants: `streetview_io._sv_image_cache_dir()`, `satellite_image._cache_dir()`, `benchmark_geometry.benchmark_runs()`. A per-run `SkylineConfig.local_dir` (`config.use`) reaches them.
  - `skyline/report_render.py` is the shared report shell: `page()` (doctype, head, style, body), `THEME_CSS`, `body_h1_css`, `BREADCRUMB_CSS`, `kv_rows`, `esc`. The skyline HTML report, the benchmark report, the height-diagnostic report, the landing page and the commons photo-groups page use it. The numpy2stl registration report does not (Phase 3).
  - Seven skyline files are split by responsibility into sibling modules; the old file keeps its import path as a re-export façade with the same public names: `_pano/detect`, `html_report`, `benchmark`, `_pano/elevated`, `_report_plots/_pano_plots`, `_core/height`, `_region_render/_pages`.
  - A name that tests or other modules overwrite (`BENCHMARK_ROOT`, `REGIONS`, `survey_ndsm`, `ROOF_FILL_WEIGHT`, ...) lives in one piece and its readers in other pieces go through that module (`_geo.BENCHMARK_ROOT`), so one patch reaches all of them. Patch the piece, not the façade.
- **Why:**
  - Import-time paths ignored the per-request `local_dir`, so two jobs would share one cache.
  - Four report types each carried their own copy of the page shell and CSS; the oversized files (1.2k to 1.9k lines) were hard to navigate and to test.
  - The proof of unchanged output is a before/after render of 30 pages from cached data: 27 byte-identical, 3 whitespace or attribute-quoting only.
- **Rejected:**
  - Pieces importing the façade at call time to keep patches on the façade working: circular and hides where the code is.
  - Splitting `city_model.py`, `routers/terrain.py`, `terrain_session.py`: out of scope for this phase.
  - Moving the numpy2stl registration report onto the shell now: numpy2stl belongs to Phase 3.
- **Supersedes / superseded by:** none.
- **Source:** F-UNIFY Phase 2 part B (`docs/plans/active/F-UNIFY-one-app.md`); `tests/test_skyline/test_skyline_report_render.py`, `tests/test_skyline/test_skyline_local_dirs.py`.

### 2026-11-01 — One camera-solve module and a photo_label package; the align tool keeps only its CLI-specific code
- **Decision:**
  - `skyline/camera_solver.py` holds every camera solve:
    - `solve_pose`: the columns-only solve.
    - `solve_terrain`: the full camera on the DEM with roof-height priors (was `tools/photo_label/terrain_solve.py`).
    - `solve_pnp`: RANSAC PnP over 3D points (was `tools/photo_label/register.py::solve_pose`).
  - `skyline/photo_view.py` holds `cam_from_dict`, `cam_to_dict`, `project_buildings` and `building_height`.
  - The logic of `tools/photo_label/server.py` moved to the package `photo_label/`:
    - `regions.py::Regions`
    - `photos.py`
    - `solve.py::solve` / `project`
    - `candidates.py::register_candidates`
    - `auto_pose.py`
  - Shims and wrappers keep the old names working:
    - `server.py` keeps its HTTP routes and `api_*` names as one-line wrappers, and re-exports the moved names.
    - `terrain_solve.py` is a shim. (The `tools/photo_label/auto_pose.py` shim was deleted by F-PHOTOLABEL.)
  - `app/server/core/registration/photo_solve.py` imports the package. `tool()` remains for the screening job only.
  - Align tool: `eval_registration.invert_affine` is now `city2stl/registration/align_edit.py::invert_affine` (`_invert2x3` kept as an alias).
- **Why:**
  - The app loaded a tool's HTTP server file with importlib to reach the solve, so the app depended on the tool.
  - photo_label and the skyline photo path each had their own camera code next to `camera_solver`.
  - The moves are code-for-code, so behaviour is unchanged. Checked before and after on real data:
    - The 4 labelled Granada photos (solve + project) and a synthetic PnP: every value identical.
    - `eval_registration` on the 6 ground-truth plates: every value identical.
- **Rejected:**
  - Merging the align tool's near duplicates into the package: `locate_buildings.ncc_surface` (local sums for crop voting), `locate.correlate_with` (whole-frame zero mean), `refine_guess._warp` / `pearson_at` / `iou_at` (support-masked, strict IoU), and `decompose`. Each differs in a way its callers' scores depend on.
  - Moving `screen.py` and the screening jobs now: another session has uncommitted edits to `server.py` / `screen.py`.
  - Folding `solve_pnp` into `skyline_match`: it matches 3D points, not skylines.
- **Supersedes / superseded by:** supersedes the "app loads `tools/photo_label/server.py`" note in the Phase 4 part 3 entry of `docs/index/photo-label.md`.
- **Source:** F-UNIFY Phase 3 (`docs/plans/active/F-UNIFY-one-app.md`). Tests: `tests/test_photo_label_*.py`, `tests/test_skyline/test_skyline_camera_solver.py`, `tests/test_registration_*.py`.

### 2026-10-31 — A skyline run is one library call with one SkylineConfig and a JSON report sidecar
- **Decision:**
  - `skyline/config.py::SkylineConfig` holds every run switch. It is built from site JSON, then env, then request overrides (`SkylineConfig.build`). An unknown override raises.
  - The env vars still override. `config.py::ENV` maps each one to a field and a parser that keeps the old parse, and it is the inventory of the env reads.
  - The active config is a ContextVar (`config.use`, `config.current`), so concurrent jobs do not share switches; `geo2stl/google_usage.py::bind` carries it into thread pools.
  - `skyline/service.py::run_region` -> `RegionResult` (summary, heights rows, report paths, cost = paid / cached counts from `google_usage.tally`, skipped paid fetches).
    - `region_pdf.py::run_region_pdf_report`, `scripts/08_region_skyline_pdf.py` and `app/server/core/city/skyline_runs.py::run_region` are wrappers over it.
  - Each report writes `report_summary.json` (`report_index.py::write_sidecar`, `SCHEMA` 1). `report_index.py::read_sidecar` is read by `app/server/routers/reports.py::_region_entry`, `skyline_runs.py::_header` and `scripts/build_landing_page.py`. A missing, invalid or stale sidecar falls back to the `index.html` parse.
- **Why:**
  - The env vars were read at import time in a dozen modules, so the app could not set them per request, and two jobs in one process would share them.
  - The app needs the cost counters and the skipped paid fetches per job, not from the global usage file.
  - Parsing the report HTML for the stats was fragile.
- **Rejected:**
  - Module-level env constants (the old `region_config._F_SKY*`): fixed at import.
  - A mutable global setter (`ownership.set_site_flags`): it leaks between concurrent jobs.
  - Keeping the stats only in the HTML: every reader has to re-parse it.
- **Supersedes / superseded by:** supersedes `ownership.set_site_flags` and the `region_config` flag constants.
- **Source:** F-UNIFY Phase 2 part A (`docs/plans/active/F-UNIFY-one-app.md`); `tests/test_skyline/test_skyline_service.py`.

### 2026-11-01 — The photo-label server is split into modules; job state lives on Config
- **Decision:** `tools/photo_label/server.py` keeps only the HTTP handler, `make_server` and `main`,
  plus explicit re-exports for its importers (`app/server/core/registration/photo_solve.py`, `claude/scripts`,
  `register_model.py`). The work moved to `paths`, `footprints`, `regions`, `photos`, `seeds`,
  `solve`, `screening`, `depth`, `tiles`, `modelapi` and `latlon` in the same folder. The screen and
  depth job tables and their locks moved from module globals onto `regions.py::Config`. Distance and
  bearing use one flat-earth helper (`latlon.py::dist_m`, `bearing_deg`); the server's bearing was
  great-circle before (user approved the small change). `auto_pose.viewpoints_from_overpass` (no
  callers) was deleted.
- **Why:** an audit found a ~1500-line server with three copies of the distance helper and two of
  the camera-from-dict code. Tests load `server.py` by file path for fresh state; sibling modules
  imported by plain name are shared across those copies, so per-module job tables would have leaked
  between test files. On `Config` each test's region gets its own.
- **Rejected:** keeping the job tables in `server.py` — every route module would then reach back
  into the handler module. Re-exporting the patched names (`urlopen`, the job tables) — a patch on a
  re-export does not reach the module that looks the name up, so tests patch the owning module and
  `server` deliberately does not re-export them.
- **Supersedes / superseded by:** —
- **Source:** photo-label audit 2026-11-01. Merge note: branch `tools-pages` adds
  `google_usage.record("tiles_root")` in `LabelHandler._proxy_tiles`; that call is now `tiles.urlopen`.

### 2026-10-28 — Dead code removed in F-UNIFY step 7
- **Decision:** removed, each off by default or with no user:
  - the `shadow_height` height provider and `tools/eval/eval_shadow_heights.py` (deprecated 2026-08-28; `satellite/measure.shadow_height()` stays);
  - the `clip_nans` saved-settings rename, server (`regions.py`) and browser (`settings-compat.js`): 0 of 87 `region_settings` rows used it;
  - the city-model request aliases `mm_per_px`, `fit_height_mm`, `base_mm`: nothing sends them;
  - `migrate_osm_plain_json`: `osm_raw_cache` holds no plain-JSON files;
  - `skyline/scripts/demos/` (4 research probes, 2,827 lines);
  - triangulation, `sat_joint` and `lowrise_prior`, all refused on their pre-registered marks (building-heights.md).
- **Kept:**
  - `city2stl/roads.py` and `maintain_dimensions`: live.
  - F-SKY5: on by default since 2026-10-06; the README said off and is fixed.
  - The F-SKY12 / F-SKY11.1 flags: they gate live modules.
  - The pre-sidecar OSM cache probe: cache entries depend on it, and cache changes wait for the user.
  - F-SKY17 `_estimate_ms_osm_offset`: kept on after the 2026-10-28 comparison (`building-heights.md` 2026-10-29).
- **Why:** less code to read and fewer `SKYLINE_*` switches; the records stay in decisions and git history.
- **Rejected:** moving the demos to `docs/history`; git history already keeps them.
- **Supersedes / superseded by:** —

### 2026-10-28 — Atomic writes and cross-process locks live in geo2stl/cache.py
- **Decision:**
  - `map2stl/geo2stl/cache.py` holds `atomic_write` (a temp file beside the target, then `os.replace`, retried while Windows holds the target open), `atomic_write_json`, `file_lock` (a blocking lock on `<path>.lock`) and `try_lock_fd` / `unlock_fd`.
  - Their users:
    - the geo2stl caches and `app/server/core/storage/cache.py`;
    - the skyline benchmark: `bm.file_lock` and `bm.write_json_atomic` are now names for these helpers;
    - satellite readings and the imagery tile cache;
    - `city2stl/resources.py`'s GPU lock;
    - the photo-label server and screen.
- **Why:** there were seven hand-rolled temp-and-rename writes and three msvcrt/fcntl lock copies. Only the benchmark copy retried a rename that Windows refused, and two copies used a fixed `.tmp` name that two writers would share.
- **Kept:** `skyline/_pano/stage_cache.py::write_entry` keeps its own write. It fsyncs before the rename, and when Windows refuses the rename it keeps the existing entry, which holds the same bytes, instead of raising.
- **Supersedes / superseded by:** —
- **Source:** [F-UNIFY plan](../plans/active/F-UNIFY-one-app.md) Phase 1 step 6.

### 2026-10-28 — numpy2stl.raster.burn_polygons is the one rasteriser; the wrappers stay
- **Decision:** no new rasteriser. F-UNIFY Phase 1 step 5 closes with no code change.
  - `city2stl/rasterize.py::rasterize_city_data`, `app/server/routers/composite.py::_rasterize_buildings`, `city2stl/osm_raster.py::_rasterize_buildings`, `city2stl/registration/osm_water.py::_rasterize` and `tools/ml/data/collect_osm_tiles.py::_rasterize_buildings` already burn through `numpy2stl.raster.burn_polygons`.
  - What differs between them is policy, not the burn. Missing heights become 10 m on `None` or on `0`, or the feature is skipped. `osm_raster` supersamples 4x and keeps cells with 30 % coverage as NaN-backed means. Registration uses `all_touched` and row 0 = south.
- **Why:** a shared `burn_height_grid` would wrap a single `burn_polygons(..., mode="max")` call and still need every policy as a parameter. That is one more layer and no fewer lines.
- **Left as is:** `tools/align_tool/plate_vectors.py::polygons_to_heightmap` fills with `cv2.fillPoly` on rounded vertices, so its edges differ from the cell-centre rule, and it has no test. Moving it onto `burn_polygons` changes plate pixels. It needs a golden test and a registration check first (`docs/issues.md`).
- **Supersedes / superseded by:** —
- **Source:** [F-UNIFY plan](../plans/active/F-UNIFY-one-app.md) Phase 1 step 5.

### 2026-10-28 — The three OSM water modules stay separate: they do different jobs
- **Decision:** no merge. F-UNIFY Phase 1 step 4 closes with no code change.
  - `map2stl/geo2stl/water_layers.py` turns lake and river features (fetched by `city2stl/fetch.py`) into DEM depth grids. It fetches nothing and has no coastline logic; its only sea is the DEM-based `ocean_mask`.
  - `map2stl/skyline/osm_water.py` picks coastline and water features out of an already fetched layer and samples keypoints for pano heading scores, in lon/lat.
  - `map2stl/city2stl/registration/osm_water.py::osm_water` is the only one that fetches (through `geo2stl.osm.overpass_query`). It fills the sea side of the coastline and rasterises water for plate registration.
- **Why:** the plan assumed one builder existed three times. A survey found no shared fetch, closure or sea-side code to fold together. The tag sets also differ on purpose (reservoirs for lakes, `place=sea` for skyline, wetlands and docks for registration), so unifying them would change every output.
- **Rejected:** moving the registration coastline fill into geo2stl. Its users (`registration`, `street_place`, align_tool `locate`) all sit in city2stl and tools, so the move would add a layer hop and no second user. Its `_rasterize` is folded into the one rasteriser in step 5.
- **Supersedes / superseded by:** —
- **Source:** [F-UNIFY plan](../plans/active/F-UNIFY-one-app.md) Phase 1 step 4.

### 2026-10-28 — The leftover geo constants import from geo2stl.geo, with no numeric change
- **Decision:**
  - `map2stl/geo2stl/geo.py` also holds `M_PER_DEG_SPHERE` (111 320 m for latitude, the older convention), `EARTH_RADIUS_M` (6 371 000 m) and `EARTH_CIRCUMFERENCE_M`. `geo2stl/projections.py::EARTH_RADIUS` and `geo2stl/imagery.py` take them from there.
  - About 30 skyline, height, photo-label and tools files that re-declared or inlined these numbers import them instead. Where a file kept a local name (`M_PER_DEG_LAT = 111_320.0` in skyline), it now imports `M_PER_DEG_SPHERE as M_PER_DEG_LAT`, so the rest of the file is unchanged.
  - `map2stl/geo2stl/geo.py::lonlat_to_local_m` (moved from `skyline/_core/projection.py`, which imports it) is the one local metric projection.
  - One bug fix: `skyline/scripts/17_photo_pipeline.py` measured longitude with a flat 100 000 m per degree; it now uses `m_per_deg_lon(lat)`.
- **Why:** each copy could drift on its own, and a reader could not tell a deliberate 111 320 latitude from a mistake. Naming the convention keeps every output identical while showing which modules still use it.
- **Rejected:**
  - A shared `BBox` type: `RegionBBox`, `BboxQueryParams` and `schemas.BoundingBox` already agree on north/south/east/west, and a common base would only add an import.
  - A shared tile/quadkey helper: quadkeys exist only in `satellite_footprints.py`.
  - Moving these modules to 110 574 m in the same commit. Skyline scores, survey fills and plate registrations were tuned with 111 320 (about 0.7 % apart); that is a separate change with a before/after benchmark.
- **Kept:** `city2stl/osm_raster.py::_M_PER_DEG` (its comment ties it to registration tuning), the WGS84 ellipsoid maths (6 378 137 m), `geo2stl/opentopo.py`'s 6 371.0088 km, and the edge-convention pixel helpers (`composite._make_geo_to_px`, `plate_height_truth.lonlat_to_px`), which are not a swap for `GeoGrid`.
- **Supersedes / superseded by:** extends the 2026-09-26 entry below.
- **Source:** [F-UNIFY plan](../plans/active/F-UNIFY-one-app.md) Phase 1 step 3.

### 2026-10-28 — Every Overpass caller goes through geo2stl/osm.py
- **Decision:**
  - New `map2stl/geo2stl/osm.py::configure_osmnx`. It picks the first healthy mirror, then applies `use_overpass_endpoint`: bounded timeouts, the rate limiter only on overpass-api.de, and the host pin.
  - Its callers are `city2stl/osm_raster.py::_ox`, `tools/align_tool/locate.py::tune_osmnx` (which still turns the limiter off for every mirror), `tools/ml/data/collect_osm_tiles.py` and `tools/eval/eval_roof_tags.py`.
  - `city2stl/registration/osm_water.py::OVERPASS_URLS` is now `OVERPASS_INTERPRETER_URLS`, which adds maps.mail.ru.
  - The raw-QL callers already used `overpass_query`.
- **Why:**
  - osm_raster kept osmnx's default mirror with no health check.
  - The two tools used bare osmnx.
  - `tune_osmnx` had its own probe and turned the host pin off entirely, where `install_dns_pin` keeps an address that connects.
  - There was a second hand-kept mirror list.
- **Rejected:** moving `city2stl/fetch.py`'s layer loop into geo2stl. It owns cancellation and per-layer retry for the app and has no second user.
- **Supersedes / superseded by:** —
- **Source:** [F-UNIFY plan](../plans/active/F-UNIFY-one-app.md) Phase 1 step 2.

### 2026-10-28 — Background jobs share one runner, app/server/core/jobs.py
- **Decision:**
  - `map2stl/app/server/core/jobs.py::Job` holds the lifecycle every job shares: id, params, status, progress, message, error, result, timestamps, cancel event, worker thread. `map2stl/app/server/core/jobs.py::JobRegistry` holds start / join-identical / get / cancel and the TTL sweep, and runs each job in a thread named `<kind>-<id>`.
  - `ExportTask`, `CityFetchTask` and `PlateTask` became subclasses of `Job`. Each keeps its own status words (exports end `complete`, the others `done`), its snapshot and its endpoints, so the client is unchanged.
  - A cancel ends the job at once. A worker that finishes later cannot overwrite it, because `Job.finish` ignores a cancelled job.
  - `GET /api/jobs/{id}` and `POST /api/jobs/{id}/cancel` (`map2stl/app/server/routers/jobs.py`) find a job of any kind. The Tools pages use them.
- **Why:** before this, three copies of a dict + lock + uuid + TTL sweep + thread had drifted apart. Only exports had a heartbeat, only city fetches had a cancel event, and plates had their own cancel race guard. Skyline runs and benchmarks (F-UNIFY Phase 4) would have added two more copies.
- **Rejected:**
  - One status vocabulary: it would have changed three client pollers for no gain.
  - A process pool: jobs share in-memory caches and the GPU lock.
- **Supersedes / superseded by:** —
- **Source:** [F-UNIFY plan](../plans/active/F-UNIFY-one-app.md) Phase 1 step 1.

### 2026-09-30 — One-release shims were removed and library progress goes through logging
- **Decision:**
  - Removed with their last callers re-pointed: `skyline/pipeline.py` (star-import façade), `skyline/height/` shim, `app/server/core/city/height/service.py` (re-export plus an uncalled cached fetch), `tools/align_tool/{osm_model,street_place}.py` `sys.modules` aliases, numpy2stl `applications/{cities,lidar}.py` tombstones and `registration/align/segmentation.py`, `geo2stl/__init__.py` re-exports (import the submodule).
  - Library code logs (`logger = logging.getLogger(__name__)`; info for progress, warning for problems) instead of printing: skyline, `geo2stl/tiles.py`, `numpy2stl/src/numpy2stl/core/solid.py::validate_object`, and the SDK `app/session/terrain_session.py` (report methods such as `settings_table`, `check_alignment`, `verify` still print). CLIs under `tools/` and `scripts/` keep `print` and call `logging.basicConfig` where they drive library code.
  - Remaining inline metres-per-degree copies in app / registration code call `geo2stl.geo` (shifts ≤ 0.7 %: the old code used a 6371 km sphere, 111 000 or 111 320 m for latitude where `M_PER_DEG_LAT` is 110 574 m).
- **Why:** the shims had outlived their one release with no callers; the `tools/align_tool/street_place.py` alias could not be imported under `python -m`, and a broad `except` in `export_align_data.py` turned that into street placement silently off.
- **Supersedes / superseded by:** closes the one-release shims of the 2026-09-26 / 2026-09-27 entries below.

### 2026-09-27 — numpy2stl registration takes a reference source, and the old geo modules raise
- **Decision:**
  - `register_city_stl` takes a `numpy2stl/src/numpy2stl/registration/reference.py::ReferenceSource` (`StaticReference` for in-memory arrays). map2stl's `city2stl/registration/__init__.py::OSMReference` implements it over `city2stl/osm_raster.py`.
  - For one release, `numpy2stl.applications.cities` / `lidar` raise an ImportError naming `city2stl.osm_raster` / the 3DEP EPT provider (removed 2026-09-30, with the `registration.align.segmentation` alias). `numpy2stl/tests/test_geo_free.py` fails on any osmnx / requests / pdal / map2stl import.
  - The OSM raster maths (111 320 m/degree, 3.5 m/level) stays as it was so registrations do not move.
- **Why:** numpy2stl must not fetch or know lon/lat, yet registration needs the OSM raster at three resolutions, a tight frame sized from the STL, masks, an nDSM and a centre-search ring.
- **Rejected:** precomputed arrays only — loses the multi-resolution fetch and centre search; lazy numpy2stl → map2stl import — forbidden by the layering rule; forwarding shims — numpy2stl cannot import map2stl.
- **Open:** switching the OSM raster to `geo2stl.geo` / `height_from_tags` is a separate, measurable change.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-09-27 entry; [F-ARCH plan](../plans/active/F-ARCH-consolidation.md) step 13.

### 2026-09-26 — Metres per degree are defined once, in geo2stl.geo
- **Decision:** `map2stl/geo2stl/geo.py::M_PER_DEG_LAT` = 110 574 m and `map2stl/geo2stl/geo.py::M_PER_DEG_LON_EQ` = 111 320 m × cos φ (WGS84, spherical-cos approximation), plus bbox helpers and `map2stl/geo2stl/geo.py::GeoGrid`.
- **Why:** ~70 inline `111_320·cos(lat)` copies (some 111 000), 6 transform helpers and 4 bbox-size helpers disagreed.
- **Exceptions kept:** `city2stl/osm_raster.py` and the survey provider keep 111 320 so registrations do not move (see entry above).
- **Supersedes / superseded by:** —
- **Source:** [F-ARCH plan](../plans/active/F-ARCH-consolidation.md) "Defaults taken without asking".

### 2026-10-28 — Google paid requests are counted at the send point
- **Decision:** `geo2stl/google_usage.py` counts each paid Google request, per calendar month, in a git-ignored JSON file under `output/usage/`.
  - What counts: Street View image requests (cap 10,000) and 3D Tiles root requests (cap 1,000). Street View metadata requests are free and tiles below a root are not billed, so neither counts.
  - Where: immediately before each actual send (`streetview_io._streetview_get`, the 3D Tiles root fetch, the photo-label tiles proxy, the pano manifest fetch), so cache hits are never counted and retries are.
  - Why at the send point and not at the callers: one place per API cannot be bypassed by a new caller, and a cache-only run can refuse to send there (`cache_only()`), which is how the Heights page enforces "no paid fetches without an OK".
- **Consequence:** `cache_only` is per job (a ContextVar set in the job's own thread), so a cache-only Heights run and a paid Benchmark score run side by side, each enforced at the send point. Work handed to a `ThreadPoolExecutor` loses the context, so submit `google_usage.bind(fn)` (done in `benchmark.py` and `survey_heights.py`); there is no process pool on a send path. Skipped sends are counted in the job's own scope (`run_region` returns `skipped_paid`).
- **Supersedes / superseded by:** —

### 2026-09-26 — Raster row 0 is north by default
- **Decision:** rasters use the image convention (row 0 = north). Mesh and registration code flips explicitly at its boundary: `numpy2stl/src/numpy2stl/stl2numpy/heightmap.py::mesh_to_heightmap` defaults to `row0="north"`; the registration pipeline, `building_simplify` and the align tool pass `row0="south"`.
- **Why:** one default across libraries; the flip is visible at the one place that needs it instead of implied by a module's history.
- **Supersedes / superseded by:** supersedes [2026-08-06 — Rasters are row 0 = south everywhere](projections-raster.md#2026-08-06--rasters-are-row-0--south-everywhere-and-the-satellite-layer-was-flipped-superseded).
- **Source:** decisions.md 2026-09-26 F-ARCH entry; F-ARCH step 12.

### 2026-09-26 — numpy2stl is geo-free, and each duplicated capability gets one home
- **Decision:** (user)
  - Dependency rule: `app → city2stl / geo2stl → numpy2stl`; nothing lower imports higher; libraries never import `app.*`.
  - OSM and lidar fetching move to `city2stl`; registration takes rasters/polygons as input.
  - Tag heights: 3.2 m per level, plus one level for the roof when `roof:levels` is absent (`city2stl/heights.py::height_from_tags`, replacing copies at 3.0 / 3.4 / 3.5 m).
  - Migrate in small steps with one-release shims at old paths, tests and a commit per step; city-model fixes first.
  - Defaults taken without asking: keep both mesh→heightmap methods (`method="bin"|"raycast"`); retire v2; delete the notebook-only city2stl buildings.py.
- **Why:** a read-only audit found 11 polygon burns, 4 tag-height copies, 5 Overpass clients and libraries importing `app.*`.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-09-26 F-ARCH entry; [F-ARCH plan](../plans/active/F-ARCH-consolidation.md) (lists what was consciously left).

### 2026-09-25 — Both repos install editable, layering is one-way, and shims were removed
- **Decision:**
  - numpy2stl uses a `src/` layout with `pyproject.toml`; map2stl's `pyproject.toml` declares `app`, `geo2stl`, `city2stl`. No `sys.path` bootstraps; tools run as `python -m tools.x.y`.
  - Paths defined once: `map2stl/app/paths.py::REPO_ROOT`, `numpy2stl/src/numpy2stl/_paths.py`, `map2stl/tools/align_tool/paths.py`.
  - numpy2stl never imports map2stl; libraries take keys as parameters instead of importing `app`.
  - No import guards for declared dependencies; guards only for genuinely optional ones (torch, transformers, mobile_sam, napari).
  - Internal skyline code imports the defining module, never the pipeline.py façade.
  - Launch logic in `map2stl/scripts/`; `.bat` files are one-line wrappers; hooks in `map2stl/.githooks/`.
- **Why:**
  - Imports depended on the working directory and a sibling-folder hack.
  - ~40 `.parent`-counted roots silently broke when tools/ml was split.
  - A missing declared package must fail loudly.
  - A star-import façade drops private names and snapshots mutable globals — it silently disabled multi-res SegFormer refinement.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-09-25 entry.

### 2026-08-26 — TerrainSession is an SDK, not the pipeline
- **Decision:** `map2stl/app/session/terrain_session.py::TerrainSession` is a `requests` client that starts a uvicorn subprocess and calls the same REST routes as the browser. Trace the pipeline through the routers and [pipeline reference](../reference/pipeline.md), not this file. SDK docs: [sdk.md](../reference/sdk.md).
- **Why:** its size (~3100 lines, rechecked 2026-09-28) and name make it look like the core. It imports only `geo2stl.geo` helpers, not the mesh code, and nothing on the browser render path touches it.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-08-26 entry.

### 2026-08-26 — The saved-location render pipeline is client-orchestrated [superseded]
- **Decision (then):** there is no server-side "render this region" call. `POST /api/terrain/dem` caches the DEM under a key from bbox + DEM settings; `POST /api/export/start` rebuilt that key by hand. Any key change had to touch both places.
- **Why:** the hand-rebuilt key had drifted twice (`dim` 200 vs 600; `maintain_dimensions`), giving "Missing DEM data".
- **Supersedes / superseded by:** the key drift is closed by [one DEM cache key](terrain-dem.md#2026-08-26--the-dem-cache-key-has-exactly-one-definition); since F-DEMID (2026-09-27) exports send the `dem_id` returned by the DEM request. The two-request, client-orchestrated shape remains.
- **Source:** decisions.md 2026-08-26 entry; [pipeline audit](../history/audits/pipeline-audit-2026-08-26.md).
