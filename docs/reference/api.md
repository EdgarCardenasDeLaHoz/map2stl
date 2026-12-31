# Backend API Routes — map2stl

_Last updated: 2026-12-31_

- Routers: `app/server/routers/` — `auth`, `cache`, `cities`, `composite`, `diagnostics`, `export`, `geocode`, `guides`, `height`, `layers`, `regions`, `registration`, `reports`, `settings`, `terrain`, `usage`. Logic lives in `app/server/core/`.
- Page routes (`app/server/server.py`): `GET /` (app), `GET /reports`, `GET /guides`, `GET /guides/{slug}`, `GET /static/{file_path}`.
- Python SDK over these routes: [sdk.md](sdk.md) (method → route map); examples in `../../notebooks/Session_API_Reference.ipynb`, end-to-end in `../../notebooks/API_Terrain.ipynb`.
- Design context: [overview.md](overview.md), [pipeline.md](pipeline.md).

## Errors

Domain errors derive from `geo2stl/errors.py::Map2stlError`; one handler (`app/server/core/errors.py::install_error_handlers`) answers each with its class's `http_status`. Every class writes `http_status` itself, never inherits it (`UploadTooLarge` is 413 though its parent is 400).

| Kind | Status | Meaning | Examples |
|---|---|---|---|
| `InputError` | 400 | the request cannot be served as asked | `FrameError`, `OutsideCoverage`, `MeshImportError`, `LandmarkError` |
| `NotFoundError` | 404 | the named thing does not exist | `UnknownRegion` |
| `GoneError` | 410 | it existed and is gone; reload, do not retry | `DemGone` |
| `TooLargeError` | 413 | the area or upload is over the limit | `TooManyTiles`, `UploadTooLarge`, `CityAreaTooLarge` |
| `CancelledByUser` | 499 | the user cancelled | `JobCancelled`, `FetchCancelled` |
| `UpstreamError` | 502 | a remote service failed | `OverpassUpstreamError`, `TrailsUpstreamError` |
| `UnavailableError` | 503 | a capability is not available now | `NetworkDisabled`, `HydroRiversUnavailable`, `SlicerError` |

- Every 4xx/5xx is RFC 9457 problem details, `Content-Type: application/problem+json`: `{type, title, status, detail, instance, code}` (`type` is `/problems/<code-kebab>`, `about:blank` for a plain HTTP error; `code` is the domain class name or `HttpError`; `instance` is the request path). A 422 is `code: ValidationError` and adds `errors: [{loc, msg, type}]`. `error` repeats `detail` for one release; read `detail` first. Models: `app/api_models/errors.py` (`Problem`, `ValidationProblem`); the three handlers and `ProblemDetailsMiddleware` (which converts the routers' plain `{"error": ...}` returns and adds `instance`) are in `app/server/core/errors.py`.
- A failed fetch or rasterization raises one of these instead of returning an empty result. A broad `except Exception` that stays carries `# noqa: BLE001 reason: ...`; the inventory is [broad-excepts.md](broad-excepts.md).

## Contract

- **Models** live in `app/api_models/` (Pydantic only, one module per route group; `app.session` imports them without the server). Request models stay in `app/server/schemas.py`. An import-linter contract keeps `api_models` to pydantic and the standard library.
- **`extra="allow"`:** every response model keeps unknown fields; a group tightens to `forbid` only once a test shows the route emits nothing else. Numbers are `int | float` so `3` stays `3`. Routes whose payload is large or can hold NaN return `JSONResponse` and declare the model in `responses=`; the rest use `response_model` with `response_model_exclude_unset=True`.
- **Snapshot:** `tests/fixtures/openapi.json` is `app.openapi()` normalised (`scripts/dump_openapi.py`, sorted keys, no `info.version`). `tests/test_server/test_openapi_snapshot.py` fails on any drift and prints the regenerate command. `info.version` is bumped on a breaking change.
- **TypeScript:** `npm run gen:api` writes `app/client/static/js/vue/api/schema.d.ts` from the snapshot (`openapi-typescript`); `tests/js/api-schema.test.ts` fails if the committed file differs. Store types alias the generated schemas.
- **SDK:** `_base.py::_check(model, payload)` validates a response and only warns on a mismatch (the contract tests turn the warning into an error); an error response raises `HTTPError` carrying `detail`.
- **Auth:** the API has no access control and no security scheme (localhost desktop app); revisit with [F-CLOUD](../plans/active/F-CLOUD-hosted-multi-user.md).
- **Methods:** reads are `GET` (a finished export task's files are `GET /api/export/{task_id}/{download|pieces|model-parts}`); creates answer 201 with `Location` (`POST /api/regions`, mesh upload); deletes answer 204 (region, landmark, mesh, job); state changes with no body take a noun path (`POST /api/cache/prunes`). The verb-segment routes still to rename are frozen in `tests/test_server/test_http_semantics.py::KNOWN_VERB_PATHS`; the list may only shrink. Old paths stay one release, marked `deprecated` in the schema.

## Region Routes (`app/server/routers/regions.py`)

Primary `TerrainSession` touchpoints:

- `regions()` reads `GET /api/regions`
- `select()` reads `GET /api/regions` and `GET /api/regions/{name}/settings`
- `create_region()` / `update_region()` / `delete_region()` use `POST` / `PUT` / `DELETE`; `save_settings()` uses `PUT .../settings`
- Landmark overrides are stored via `app/server/core/city/landmarks.py::load_region_overrides` / `save_region_override` / `delete_region_override` (spec checked by `validate_spec`)

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/regions` | List all regions. Each has `tags`, `tags_auto` (subset of `tags`, found by detection), `tags_removed` (never re-added): lists of lowercase strings, always present |
| POST | `/api/regions` | Create region (body: `RegionCreate`), 201 |
| PUT | `/api/regions/{name}` | Update region bbox + metadata; optional `tags`, `tags_auto`, `tags_removed` (None = unchanged; stripped, lowercased, deduped, `tags_auto` clipped to `tags`; POST accepts them too). A body `name` different from the path **renames** the region; its settings and landmark overrides move with it (`regions.py::_rename_region_rows`). 404 unknown, 409 name taken, 400 blank name |
| GET | `/api/regions/printed` | Printed models: `{status: scanning\|done, regions: {name: {files: [{name, kind, mtime, size_mm: [w,d,h]\|null}], primary}}, unmatched: [file]}`. Scans the folders in `MAP2STL_PRINTED_DIRS` (default `3D Maps/Final3mf`) for .3mf/.stl/.gcode in a background thread (the first scan reads ~60 files and takes minutes; `scanning` until done), matches stems to region names (`_RTP`, trailing digits, Final, Emboss, Cut, Base, Turned, -uncut, _Split suffixes). Also adds one `gcode` entry (`tiles: n`, no size) per `Map_files/<folder>` holding G-code (`MAP2STL_GCODE_DIRS`), matched by folder name. `core/storage/printed_models.py::printed_report` |
| POST | `/api/regions/detect-ski` | Start (or join the running) ski-area detection → `{task_id}`. Regions with diagonal <= 50 km and no `ski` in `tags_removed`; cached trails first, else an Overpass piste count (>= 3 tags `ski` + `tags_auto`). `core/storage/region_tags.py::start_detect_ski` |
| GET | `/api/regions/detect-ski/status/{task_id}` | `{task_id, status: running\|done\|error, checked, total, found, skipped, message, error}`; 404 unknown id |
| DELETE | `/api/regions/{name}` | Delete region + cascade settings |
| GET | `/api/regions/{name}/settings` | Get saved panel settings (200 + `{}` if none) |
| PUT | `/api/regions/{name}/settings` | Save panel settings |
| GET | `/api/regions/{name}/landmarks` | Stored landmark overrides → `{name, overrides: {osm_id: spec}}` (table `region_landmarks`, F-LANDMARK §3) |
| PUT | `/api/regions/{name}/landmarks/{osm_id}` | Store one override; `osm_id` like `way/123` (path); body `{kind: "osm"\|"mesh"\|"ndsm"\|"height"\|"parts", ...}` (see City Routes; `height`: `{kind: "height", height_m: 0 < h < 1000, source?: "note"}`, stored with `height_m` as a number; `parts`: `{kind: "parts", source?, parts: {"way/<id>": {height_m?, min_height?, roof:shape?, roof:height?}}}`, non-empty, numbers >= 0, unknown keys rejected by `validate_spec`). 400 bad spec, 404 unknown region |
| DELETE | `/api/regions/{name}/landmarks/{osm_id}` | Remove one override (404 if none) |

## DEM / Terrain Routes (`app/server/routers/terrain.py`)

Primary `TerrainSession` touchpoints:

- `fetch_dem()` uses `/api/terrain/dem`
- `fetch_water_mask()` and `fetch_esa_landcover()` both use `/api/terrain/water-mask`
- `fetch_satellite()` uses `/api/terrain/satellite`
- `fetch_hydrology()` uses `/api/terrain/hydrology`
- `merge_dem()` uses `/api/composite/dem-merge`

Terrain bbox parsing is centralized in `app/server/core/validation.py::parse_bbox_query`, so
every endpoint keeps the same query-string semantics and 400 error shapes.

The two `/api/composite/*` merge rows below are served by `app/server/routers/composite.py` (listed here
because they operate on the terrain DEM). DEM previews are under Export Routes.

| Method | Path | Description |
|--------|------|-------------|
| GET/POST | `/api/terrain/dem` | Fetch processed DEM. `projection` also accepts `laea` (Lambert azimuthal equal-area) and `lcc` (Lambert conformal conic). `dim` is the longest side **after projection**: the grid returned is exactly `geo2stl.projections.projected_shape` (SanFranciso cosine dim 600: 541 × 600), and every layer route below projects onto the same grid ([projections.md](projections.md), "Output size"). `source_dimensions` is the plate-carrée grid it was sampled on (`source_shape`). Also returns `source_resolution: {source, native_resolution_m, native_samples: [rows, cols], grid: [rows, cols], upsample}` — the real samples of the chosen source across the box vs the grid returned (`geo2stl.dem.dem_sampling`; shown in the Edit tab by `DemSamplingInfo.vue`, warning above 4×). `subtract_water` (default true) lowers water on every source (`geo2stl.dem.apply_water_and_depth`); when ESA WorldCover is unavailable only the sea is lowered and `source_note` says so (that response is not cached). |
| GET/POST | `/api/terrain/water-mask` | Fetch water mask + ESA land cover. **Scale param:** `dim` (int, pixels per side, default 600) — server computes resolution and returns `resolution_m` in response. |
| GET/POST | `/api/terrain/esa-land-cover` | Fetch ESA WorldCover classification raster. **Scale param:** `dim` (pixels per side, default 600) — same server-side resolution computation; returns `resolution_m`. `refine` (default true): satellite-guided class edges and OSM land-use polygons on the output grid (`app/server/core/dem/landcover.py::refine_land_cover`); the response's `refined` says what each step did (`osm: "pending: ..."` while Overpass is still fetching). |
| GET | `/api/terrain/satellite` | Fetch satellite imagery (ESRI tiles): base64 JPEG `image`, `bbox`, `dimensions` `[h, w]` |
| GET | `/api/terrain/projection-preview` | One projection of the DEM Edit has loaded, for the Compare projections view (F-PROJCOMPARE). Query `region`, `projection`, `width` (px, default 400). 200 `image/png` (hillshade, transparent outside the footprint) with headers `X-Scale-Error-Max`, `X-Area-Error-Max` (fractions), `X-Print-Width-Mm`, `X-Print-Height-Mm`, `X-Aspect`; 404 unknown region, 409 no DEM cached yet, 422 unknown projection. The client (`vue/components/dem/ProjectionCompare.vue`, `vue/lib/projection/compare.ts`) sends one GET per projection from `GET /api/settings/projections`, and applies a choice with the settings GET, merge, PUT |
| GET | `/api/terrain/sources` | List DEM data sources; each has `native_resolution_m` (from `geo2stl.dem_registry.DEM_SOURCES`). `default_source` is `SRTMGL1` when an OpenTopography key is configured, else `h5_local` / `local` (`default_dem_source`); the client selects it until a preset, saved settings or the user choose. |
| GET | `/api/terrain/hydrology` | River depression grid for the bbox, united with the open water (sea, lakes; `water_surface`). HydroRIVERS also returns `order_grid_b64` (Strahler order per pixel, `order_water_code` = open water) and `order_counts`; its order grid and water mask are cached without `min_order` / depth / exponent, so changing those is a lookup (`_hydrorivers_payload`) |
| GET | `/api/terrain/river-lines` | HydroRIVERS reaches as polylines for the Edit map's River lines (view only; `app/server/core/dem/river_lines.py::river_lines_payload`). **Params:** bbox, `min_order` (default 3, the Rivers size), `view_north/south/east/west` (part on screen, clipped to the bbox; default the bbox), `width_px`, `height_px` (screen px the view covers, 16–8192). Reaches crossing the view and at least 2 px long, simplified to 1 px; at most `MAX_LINES` 20,000 lines (the order floor rises, `order_floor`; `truncated` past the top order) and `MAX_POINTS` 400,000 points. Returns `count`, `order_floor`, `truncated`, `tolerance_deg`, `view`, `coords_b64` (float32 lon, lat), `offsets_b64` (uint32, n + 1), `orders_b64` (uint8). Reaches cached per region, payloads per request. |
| GET | `/api/terrain/trails` | Fetch ski and hiking trail relief grids for bbox. **Params:** `dim` (default 600), `relief_m` (default -2.0, negative engraves), `width_m` (default 8, clamped 1–500), `source` (`osm` \| `usfs` \| `all`), `categories` (comma-separated subset of `ski,hiking`). Returns **both** grids (`ski_grid_values_b64`, `hiking_grid_values_b64`) in one response so client-side category toggles need no refetch. Also returns `ski_area_grid_values_b64` and `hiking_area_grid_values_b64`: display-only 0/1 masks of the interiors of features mapped as closed ways (piste and ski-area polygons). The relief grids carry only linework, boundaries included, so an areal feature can never engrave a filled region into the DEM. Also returns `ski_difficulty_grid_values_b64` - the piste grade per pixel as a 1-based index into `difficulty_classes` (0 means no usable `piste:difficulty` tag), sent as float32 like the other grids because the values are small integers and survive the cast exactly. A reader must treat it as class indices and never interpolate it; the server reprojects it nearest-neighbour for the same reason. Where two pistes cross, the harder grade wins. On an Overpass outage the response is HTTP 200 with null grids, `upstream_error: true`, and an `error` naming the failure - distinct from a region that genuinely holds no trails, which returns null grids with `feature_count: 0` and no `upstream_error`. Nothing is cached in either failure case. |
| GET | `/api/terrain/borders` | Country and state/province borders over the bbox (view only, Edit map's Borders layer). **Params:** `dim` (default 600, the longer side), `projection`, `clip_valid_region`, `maintain_dimensions`. Returns `grid_values_b64` (float32 codes: 0 none, 1 state/province line, 2 country border), `grid_dimensions` [h, w], `codes`, `counts` (line features per kind in the box). Natural Earth 10 m, downloaded once to `cache/natural_earth/`; the raw grid is cached per box and size, the projection applied per request nearest-neighbour. |
| POST | `/api/composite/dem-merge` | Merge multiple DEM layers (`MergeRequest`). Layers are an ordered list: each names a source, a blend mode (`add` raises, `rivers` cuts), a weight and a processing pipeline. Sources are geo2stl's built-ins plus anything the server registered — `osm_buildings`, `osm_roads`, `osm_waterways`, `osm_walls`, and the terrain-relative water sources `hydrorivers`, `natural_earth_rivers`, `lakes` (F-REGION, `geo2stl/water_layers.py`: negative metres below the ground on the base DEM grid, blend `add`; options `min_order`, `width_scale`, `snap` (default true: re-route onto the DEM valley floor) for rivers, `depth_m`, `min_area_m2`, `smooth` (default 3) for lakes). The same spec is what an export sends as `composite_layers`; there the river/lake carve is added after the median filter. A layer after the first whose source fails (ESA water without Earth Engine, an Overpass outage) is skipped and named in the response's `warnings` list; the base layer failing is an error. The grid is the projected base grid, the same one `/api/terrain/dem` returns. |

## Export Routes (`app/server/routers/export.py`)

Every mesh export (sync STL/OBJ/3MF, async `/start`, puzzle, city) runs the same two stages:
`app/server/core/export/export.py::terrain_stage` (raster heightfield) →
`city2stl/citymodel/on_terrain.py::build_on_terrain` (vector features; none for terrain-only).
`/api/export/preview` runs only the terrain stage (`app/server/core/export/export.py::generate_mesh_preview`), then an
adaptive TIN, so the preview's scale, label and contours match the file.
Why: one path keeps scale, watertightness and simplification consistent — see
[mesh-pipeline decisions](../decisions/mesh-pipeline.md).

- Async dispatch: `app/server/core/export/export_tasks.py::start_export_task` → `app/server/core/export/export.py::_run_export_pipeline` (`stl`/`obj`/`3mf`), `app/server/core/export/export.py::generate_puzzle` (`puzzle`), `app/server/core/export/city_model_task.py::run_city_model` (`city`)
- Request fields → `app/server/core/export/export_params.py::ExportContext`; `dem_id` (from `/api/terrain/dem`) is resolved by `app/server/core/export/export_params.py::resolve_dem`
- Preflight: `app/server/core/export/preflight.py::preflight`; puzzle cutting: `app/server/core/export/puzzle.py` (`plan_grid`, `cut_pieces`, `cut_to_zip`); landmark overrides: `app/server/core/city/landmarks.py::resolve` (city task) and `app/server/core/city/landmarks.py::preview` (`/api/cities/landmarks/preview`)

Primary `TerrainSession` touchpoints:

- `export_puzzle()` posts `format="puzzle"` to `/api/export/start`, polls status, downloads the zip; `verify()` then checks the pieces locally
- `export_city_model()` posts `format="city"` the same way
- No SDK wrapper for the sync routes or `/preview`

| Method | Path | Description |
|--------|------|-------------|
| — | all `/api/export/*` | An inline `dem_values` grid must be `height` x `width` values with each side ≤ `MAX_DIM` (2000); otherwise 400 (`app/server/core/export/export_params.py::check_dem_grid`; the async routes answer before queuing a task) |
| POST | `/api/export/stl` | Generate + download STL (sync) |
| POST | `/api/export/obj` | Generate + download OBJ (sync) |
| POST | `/api/export/3mf` | Generate + download 3MF (sync) |
| POST | `/api/export/crosssection` | Generate cross-section OBJ |
| POST | `/api/export/preview` | Adaptive preview mesh for Three.js → `{vertices [col,row,z_mm], faces, face_count, cols, rows, z_min, z_max, …, preview: {adaptive, stride, tolerance_mm, max_error_mm, seconds}, water_idx, water_pct, scale: {z_mm_per_m, elev_min_m, base_mm, sea_level_cap}}` (water vertices and relative carve depth %, 200 = open sea; only with a river/lake carve). Body `river_depth_mm` carves rivers and lakes in print mm (main river that deep, ≥ 0.5 mm wide). ≤ 150 k faces: `heightfield_tin_budget` from the export tolerance, raised until it fits; DEMs over 250 k px are strided first (preview only) |
| POST | `/api/export/preflight` | Same body as `/start` (`format` = `city` \| `puzzle` \| …), nothing built → `{size_mm, bed_mm, fits_bed, scale, vertical_exaggeration, puzzle: {cols, rows, method, col_edges_mm, row_edges_mm, largest_piece_mm, knob_mm}, layers: {name: {polygons, widened, thin, clamped, dropped, thinnest_mm, tallest_mm, …}}, thinnest_feature_mm, tallest_spike_mm, faces_est, estimate: {filament_g, print_hours, printed_cm3, formula}, warnings, seconds}`. OSM layers from the cache only (uncached ones are a warning). `app/server/core/export/preflight.py::preflight` |
| POST | `/api/export/terrain-height` | Same body as the city export (`window.cityExportBody()`). Runs the raster terrain stage (water subtracted, rivers carved into the grid, sea cap) and, when `layers.trees.enabled`, adds the lidar canopy (a canopy failure is a note, never an error). → `{values_b64 (float32 mm, row 0 north), rows, cols, min_mm, max_mm, notes, cached}`; 400 without a DEM. Cached on disk (`CACHE_ROOT/terrain_height/`, sha256 of the normalized body; a canopy-skipped result is not stored). Feeds the Edit tab's Final height layer. `app/server/core/export/terrain_height.py::terrain_height` |
| POST | `/api/export/fit-test` | Puzzle fit-test coupon STL: one two-piece joint per clearance (0.2–0.5 mm); body: `knob_shape`, optional `corner_radius_mm`, `chamfer_mm` |
| POST | `/api/export/puzzle` | Start async puzzle export → `{task_id}` (same as `/start` with `format="puzzle"`) |
| POST | `/api/recipes/import` | multipart `file` (a recipe `.json`, or a `.3mf` that embeds one) -> `{recipe}`; 400 `{error}` for bad JSON, wrong schema, no region bbox, or a 3MF without a recipe. `app/server/routers/recipes.py::import_recipe`, `app/server/core/export/recipe.py::load_recipe` |
| - | F-CUT body fields | Every export body (`/api/export/stl\|obj\|3mf\|preview\|preflight\|terrain-height\|puzzle\|start`, any `format`) may carry top-level `cut`: `{id, name, shape: {type: "rect", north, south, east, west}}`, null or absent = whole region. The grid is cropped to the rectangle at the region's scale (same mm per metre; `app/server/core/export/cut.py`), the file name becomes `<Region>_<Cut>`, 400 `{error}` if the cut is outside the region or under 4 x 4 cells. Optional `region_name` (else `name`) and `region_settings` (else the body's own settings) go into the recipe. Every export carries its recipe (`app/server/core/export/recipe.py::build_recipe`): sync stl/obj/3mf and async stl/obj/3mf downloads send header `X-Recipe` (base64url JSON, exposed to CORS) for the client's sidecar `.json`; every 3MF embeds `Metadata/map2stl_recipe.json`; city and puzzle zips hold `<name>.json` |
| POST | `/api/export/start` | Start async export → `{task_id}`; body `"format"` is one of `stl`, `obj`, `3mf`, `puzzle`, `city` (default `stl`; others 400). `format="city"` takes `panorama_heights: "<report name|folder|heights.json>"` (corroborated + single skyline heights replace default / raster heights by footprint overlap; report.json `panorama_heights` counts them) and `landmark_overrides: {osm_id: {kind: "mesh", upload_id, fit?, rotation_deg?, scale?, offset_m?, vertical?: "true"\|"fit", height_m?, up_axis?} \| {kind: "ndsm", provider?: "auto"\|name, resolution_m?} \| {kind: "height", height_m, source?} \| {kind: "parts", source?, parts: {"way/<id>": {height_m?, min_height?, roof:shape?, roof:height?}}}}` (the stored `data/landmarks/*_parts.json` patches whose outline is in the city data are added first; a request entry on the same id wins) — resolved before the build (bad mesh / no survey data fails the task naming the landmark), applied by `build_on_terrain`; `report.json` `landmarks` = `{osm_id: {kind, source, status: applied\|failed\|missing, reason?, replaced_features, faces}}` (kind `height`: `{kind, source, status, height_m, osm_height_m, scaled_features}`; kind `parts`: `{kind, source, status: applied\|missing, matched, missing, patched_features}`). `format="city"` fails with a clear message when city layers (trails included) are enabled on a bbox over 25 km diagonal, unless the body sets `"allow_large_city": true` (`app/server/core/city/city_data.py::check_city_area`) `format="city"` also takes `preview_only` (bool, default false): the Extrude viewer's background build; it writes only the `.parts` file for `/api/export/model-parts` (no STL/3MF zip, no puzzle cut, no `report.json`), completes with no download (`/api/export/download` answers 404), reports 30-75 % layer by layer, and stops between layers when `POST /api/jobs/{id}/cancel` cancels it (`app/server/core/export/city_model_task.py::run_city_model`); the model cache is still written. `format="city"` `layers.trails` takes `mode` `"raised"` (default) or `"engraved"` (cut in: a groove `offset_mm` deep, 0.2-3 mm in the UI, following the terrain; trees are cleared over it; the printed model keeps one terrain body, and the `.parts` file for the viewer splits the cut faces into `trails` / `water` parts). `layers.trails.kinds` `{ski, hiking, areas}` (bools, default true; unknown keys ignored) picks the trail features built: ski off drops pistes, ski routes and ski-area polygons, hiking off drops footpaths, areas off drops Polygon/MultiPolygon features (line-mapped runs stay); ski off also stops the auto-enable of trails over pistes. `format="city"` also takes `level_ground` (bool, default true, F-PLINTH): each building stands on a level terrace at its lowest ground and its top is that level + height; false keeps the old seating (top from the highest ground, buried skirt). `report.json` `level_ground` `{candidates, pads, capped, mean_drop_mm, max_drop_mm}` (`city2stl/citymodel/on_terrain.py::level_pads`) |
| | | **Vector rivers** (`stl`, `obj`, `3mf`, `puzzle`, `city`, with a river layer in `composite_layers`): `vector_rivers` (`"auto"` default \| `true` \| `false`; strings `on`/`off` too) cuts the river reaches as solids along the terrain instead of the raster carve; `"auto"` is on when the bbox's longest ground side is ≥ 200 km (`app/server/core/export/export_params.py::VECTOR_RIVERS_AUTO_MIN_SIDE_KM`). Each reach is cut to its raster print depth (same reference, `river_depth_mm`) in 0.05 mm classes; reaches shallower than `vector_rivers_min_depth_mm` (default 0.1) are left out. Lakes and the sea keep the raster carve; previews always do. A projection other than `none` / `cosine` without `maintain_dimensions` falls back to the raster carve. Downloads carry `X-Vector-Rivers`: `vector: N reaches`, `raster`, or `raster river carve: <reason>`; `format="city"` writes it to `report.json` `vector_rivers`. A puzzle with vector rivers is cut by `boolean`. |
| GET | `/api/export/status/{task_id}` | Poll async task → `{status, progress, message, alive, elapsed_s, idle_s, pieces, piece_info?}` (`pieces` true when a puzzle job wrote a pieces file; then `piece_info: [{key, bbox_mm: [w, d, h]}]`) (`alive` = worker heartbeat; the client gives up only after 3 min with no status change and no heartbeat) |
| GET | `/api/export/model-parts/{task_id}` | A finished city build's parts for the Extrude viewer, binary: uint32 header length, JSON header `{parts: [{name, vertices, faces}]}`, then per part float32 vertices (model mm, x east, y north, z up) and uint32 faces (`numpy2stl.io.write_parts_file`). Keeps the task for the download. |
| GET | `/api/export/pieces/{task_id}` | A finished puzzle job's (terrain `puzzle` or city with `puzzle`) cut pieces as ONE parts file (same binary layout as `model-parts`; `application/octet-stream`), part names = bare piece keys `r<row>c<col>` (0-based, as in the zip's OBJ names). The final geometry (after engraving) in the model frame: x east, y north, min corner at x = y = 0, z up, base at 0 (same frame as `model-parts`). Keeps the task (fetch it before the download, which drops the task). 404 `{error}` when the task, completion or pieces are missing. `app/server/core/export/export_tasks.py::get_task_pieces_file`, written by `app/server/core/export/puzzle.py::write_pieces_file` |
| POST | `/api/print/slice` | `{task_id, piece, profile?}` (`piece` = a key like `r0c0` or `"model"`: all city parts merged, else the one piece; `profile` = a `GET /api/print/profiles` id, blank = the default) -> `{job_id}`; slices the mesh of a finished export task in CuraEngine as a job. 404 `{error}` unknown/unfinished task, 400 unknown piece, no whole model or unknown profile, 501 Cura not installed. `app/server/routers/print.py::print_slice`, `app/server/core/export/slicer.py::slice_mesh` |
| GET | `/api/print/profiles` | `{default, profiles: [{id, label, note}]}`: the print profiles (`slicer.py::PRINT_PROFILES`): `map_open` (lightning infill, open back, default) and `standard` (Cura's V3 SE profile). `app/server/routers/print.py::print_profiles` |
| GET | `/api/print/status/{job_id}` | `{status (running/complete/error/cancelled), progress, message, done, error, piece, alive, elapsed_s, stats}`; `stats` (when done) = `{print_time_s, filament_mm, filament_g, layer_count, seconds}`; `print_time_s` is CuraEngine's "Print time (s)". 404 unknown/swept job (TTL 300 s) |
| GET | `/api/print/gcode/{job_id}` | The gcode, `text/plain`; the job stays. `?download=1` adds `Content-Disposition: attachment; filename="<name>_<piece>.gcode"`. 404 unknown job, 409 not complete |
| POST | `/api/print/open-in-cura` | `{task_id, piece}` -> `{path}`: writes the piece/model as 3MF to the git-ignored `exports/cura/` and starts `UltiMaker-Cura.exe <file>` (detached). 403 unless the request comes from localhost, 404/400 as for slice, 501 no Cura app. Cura is found in `C:/Program Files/UltiMaker Cura *` or `MAP2STL_CURA_DIR` |
| GET | `/api/export/download/{task_id}` | Download result of completed async task (file auto-deleted after send) |

> **Puzzle fields** (`format="puzzle"`, flat; the city build takes the same keys under `puzzle`, see `app/server/core/export/puzzle.py`): `split_cols`/`split_rows` or `piece_mm`, or `col_edges_mm`/`row_edges_mm` (cut positions from the west / south edge, `[0, …, size]`, strictly increasing, ends within max(0.5 mm, 1 %) of the model size), `knob_width_mm`, `knob_depth_mm`, `knob_shape` (`notched` default \| `classic` \| `dovetail` \| `rectangular` \| `legacy`: the square notch of prints made before 2026-09-27, slot = edge length - 2 x `knob_margin_mm` per edge, tab 2 x clearance narrower, `knob_depth_mm` default 10, `knob_width_mm` ignored), `knob_margin_mm` (`legacy` only, default 50), `clearance_mm`, `corner_radius_mm` (default 0.5), `chamfer_mm` (bottom bevel, default 0.4; 0 = square edge), `puzzle_method` (`auto` \| `mask` \| `boolean`; auto = mask for terrain-only models), `engrave_ids` (default true: id + north arrow 0.6 mm into the underside), `layout` + `bed_mm` (adds `<name>_plate<N>.3mf`). The download carries `X-Puzzle-Info` (grid, method, timings). The city `report.json` gains `puzzle` and `check` (size vs bed, faces, watertight, widened/clamped, filament and time estimate).

> **Sync vs async export:** Sync endpoints (`/stl`, `/obj`, `/3mf`) block until the file is ready and stream it directly. Async endpoints (`/start`, `/puzzle`) start a background thread and return a `task_id` for polling. The async path is preferred for large DEMs and puzzle exports. Finished tasks are cleaned up after 300 s (`app/server/core/export/export_tasks.py::_TASK_TTL`).

There are no split-export, OBJ-inspection or slicer routes; `/api/export/*` is exactly the table above.

## City Routes (`app/server/routers/cities.py`)

Primary `TerrainSession` touchpoints:

- `fetch_cities()` uses `/api/cities`
- city raster and export helpers should be traced through this router module

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/cities/cached` | Is an OSM request at these `simplify_tolerance` / `min_area` served from cache? `{cached, cache_key, source_key}`: true also when an entry with finer-or-equal settings (the raw entry, same or enclosing bbox) can be derived from; `source_key` is that entry |
| POST | `/api/cities` | Fetch OSM data (rejects >15 km diagonal); cached as `.json.gz`. Blocking; kept for the SDK — the browser uses the background variant below. Where a validated survey covers the bbox the payload carries `survey_fill` `{source, fallback, resolution_m, defaults, filled, unmeasured, by_source, layers: {name: {defaults, filled}}, skipped?, error?}` (`app/server/core/city/city_data.py::with_survey_heights`); absent when no survey covers it. `format="city"` exports copy it into `report.json`, and their `layer_data` is merged onto the server's layers (`city_data.merge_layer_data`), not swapped in. A city export builds the lidar tree canopy only with `layers: {trees: {enabled: true, preview?: bool}}` (`city_model_task.py::wants_trees`); `report.json` `layers.trees` has `solids`, `faces`, `provider`, `canopy_ha`, or `off` with the reason. Body `roof_shapes: "auto"\|"off"` (default auto, a bool is accepted; also on `/api/cities/start`) classifies untagged roofs on read from the roof checkpoint, never overwriting an OSM `roof:shape` (`city_data.py::with_roof_shapes`); the payload and `report.json` carry `roof_shapes` `{mode, total, classified, unchanged, skipped, by_shape, reason?}`. Layer `builtup` (OSM landuse residential / commercial / retail / industrial as a raised plateau under the buildings, `layers.builtup {enabled, offset_mm}` on `format="city"`): off by default, switched on by itself on models finer than 1:5000 unless the request sets `layers.builtup.enabled`; `report.json` `builtup` `{enabled, auto, features}`; fetched by name through the same cache as `green`. Body `detail: "coarse"` keeps buildings at least `coarse_min_area(mm_per_m, coarse_buildings)` m² (`city_data.py`): optional `mm_per_m` (model scale, print mm per ground metre) with `coarse_buildings: "print"` (default) keeps those at least 1 mm wide on the print, `"large"` or no `mm_per_m` the fixed 1200 m²; the payload carries `coarse_min_area_m2`; `format="city"` exports take the same two fields (`mm_per_m` is the model's own). Body `reference_landmarks: true` (default false) swaps the Alhambra's buildings for the stored reference raster (`city2stl/landmarks.py::reference_landmarks`; no effect outside its bbox; a `landmark_overrides` entry on the same id wins); `report.json` `landmarks_reference` `{enabled, units, labels, reason}` |
| POST | `/api/cities/start` | Same body and size guard as `POST /api/cities`, run as a background task (`app/server/core/city/city_fetch_tasks.py`); returns the status shape below. An identical fetch still running is joined |
| GET | `/api/cities/status/{task_id}` | `{task_id, status: running\|done\|error\|cancelled, layers: [{name, state}], mirror, message, error, elapsed_s, diagonal_km}`; layer state `pending\|fetching\|done\|failed\|cached\|cancelled` (plus a `heights` row for building-height enhancement). 404 once expired (5 min after finishing) |
| GET | `/api/cities/result/{task_id}` | The finished payload (same body as `POST /api/cities`); 409 unless `done` |
| POST | `/api/cities/cancel/{task_id}` | Cancel: layers not yet started are skipped; Overpass queries in flight finish in the worker and are discarded. Returns the status |
| POST | `/api/cities/raster` | Rasterize OSM buildings/roads/waterways to a DEM-format height map on the DEM's grid (`projected_shape` for `dim`, also for projection `none`; not a `dim` × `dim` square) (`values_b64` little-endian float32, `width`, `height`, `vmin`, `vmax`, `bbox`) — used by `loadCityRaster()` in `city-render.js`. Features come from `city_task_id` (a city fetch task; 409 if unknown/expired) or the `buildings`/`roads`/`waterways` body (or the OSM disk cache when empty); the cache key includes a digest of them |
| POST | `/api/cities/export3mf` | Generate 3MF with terrain + building prisms |
| GET | `/api/cities/google3d-available` | Check if Google 3D Tiles are available for the current bbox |
| POST | `/api/cities/enhance-heights` | Refine building heights using an alternative height provider (e.g. Google 3D Tiles) |
| POST | `/api/cities/landmarks` | `LandmarksRequest {buildings, tallest_n=10, region?}` → `{landmarks: [{osm_id, index, name, category (worship\|civic\|historic\|attraction\|tallest), building, height_m, height_source, parts, roof_shapes, area_m2, centroid, bbox}], survey_sources: [{name, label, resolution_m, available, note}], overrides, ids_missing}` (`city2stl.landmarks.list_landmarks`; `ids_missing` = data cached before OSM ids were kept) |
| GET | `/api/cities/survey-sources?north&south&east&west` | Surveyed nDSM providers and whether each covers the bbox (`city2stl.height.providers.survey`, no network). The Edit panel's Trees row reads it: an `available` provider in the canopy's `TREE_PROVIDERS` means covered (`city-detail.js::coversTrees`) |
| POST | `/api/cities/landmarks/preview` | `LandmarkPreviewRequest {buildings, osm_id, override?}` → `{vertices, faces (flat lists, mm), size_mm, mm_per_m, report: {landmarks, buildings, watertight}}` — that landmark alone, true scale, no slenderness cap, on a 2 mm plinth, built by `build_on_terrain`. 400 with the reason for a bad mesh / no survey data / unknown id |

> **Two city rasterization endpoints exist:**
> - `/api/cities/raster` — returns a flat height map in DEM format (direct canvas rendering via `city-render.js`)
> - `/api/composite/city-raster` — returns per-feature height-delta arrays used by the composite DEM pipeline
>
> They serve different consumers: the first is for the CityRaster layer view; the second feeds `composite-dem.js`.

## Geocode Routes (`app/server/routers/geocode.py`)

Landmark search and the POI-near-edge warning (F-UX batch 2). Both results are cached
on disk (`geocode` / `landmarks` namespaces of `geo2stl.cache`); tests mock the network.

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/geocode?q=&limit=5` | Nominatim search (`geo2stl.geocode.search_places`: `format=jsonv2`, identifying User-Agent, ≤ 1 request/s process-wide, cached 30 days). Returns `{query, results: [{name, display_name, lat, lon, bbox: {north, south, east, west} \| null, class, type, osm_type, osm_id}]}`; 502 on upstream failure. The client searches on submit only (the usage policy forbids autocomplete) |
| GET | `/api/geocode/edge-landmarks?north&south&east&west[&warn_m=200&band_m=400]` | Named notable OSM features (place of worship, town hall, castle / historic=*, tourism attraction / museum / viewpoint) in a `band_m` band centred on the box edge — one Overpass query over the four edge strips (`geo2stl.landmarks`, cached 7 days) — reported when within `warn_m` of the edge, inside or outside: `{landmarks: [{name, class, type, lat, lon, position: inside\|outside\|crosses, edge, distance_m, message}], warn_m, band_m}`, nearest first (crossings first). `message` reads "Alhambra is 120 m outside the east edge". Boxes over 60 km diagonal return `skipped` without a query; 502 on upstream failure |

## Composite Routes (`app/server/routers/composite.py`)

Primary `TerrainSession` touchpoints:

- `composite_city_raster()` uses `/api/composite/city-raster`

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/composite/city-raster` | Rasterize OSM features to height-delta arrays (PIL, ~50× faster than JS). Supports `projection` and `clip_valid_region` for uniform pipeline alignment. Optional `dim` (the DEM's longest side after projection): the output is then exactly the DEM's grid (`projected_shape`) whatever `width` × `height` was rasterised — used by `composite-dem.js` |

## Cache & Settings (`app/server/routers/cache.py`, `app/server/routers/settings.py`)

Primary `TerrainSession` touchpoints:

- `server_settings()` reads the settings route family
- `cache_status()` uses `/api/cache`
- `clear_cache()` uses `DELETE /api/cache`

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/cache` | Cache statistics |
| DELETE | `/api/cache` | Clear server cache |
| DELETE | `/api/cache/region` | Clear cache for a specific region bbox |
| POST | `/api/cache/prune` | Prune by policy; `dry_run=true` (default) only reports counts per namespace and reason |
| GET | `/api/cache/check` | Check if specific bbox is cached |
| GET | `/api/settings/projections` | Available projections (`none`, `cosine`, `mercator`, `equidistant`, `lambert`, `sinusoidal`, `miller`, `gall`, `laea`, `lcc`; `lcc` behaves as `equidistant` when the bbox straddles the equator) |
| GET | `/api/settings/colormaps` | Available colormaps |
| GET | `/api/settings/datasets` | Available DEM datasets |
| GET | `/api/settings/default` | Grouped browser-client defaults; `dem.dem_source` is `SRTMGL1` with an OpenTopography key, else the local store |
| GET | `/api/settings` | Combined settings payload for SDK/bootstrap clients |

## Diagnostics (`app/server/routers/diagnostics.py`)

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/diagnostics` | Status snapshot for the Diagnostics panel: `{ok, auth, dem_sources, cache: {path, size_mb}}`; optional `north/south/east/west` add a `region_probe` (DEM coverage check for the selected region) |

## Auth & Data Sources (`app/server/routers/auth.py`)

Backs the 🔑 Keys panel in the header. Everything here writes to
`map2stl/config.json` and re-binds the running process, so no restart is needed.

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/auth/status` | Earth Engine and OpenTopography authentication state |
| POST | `/api/auth/opentopo-key` | Save an OpenTopography API key |
| GET | `/api/auth/tile-store` | Where the local `.tif` tiles are, and how many there are |
| POST | `/api/auth/tile-store` | Repoint `ocean_root` at a folder of `.tif` tiles |
| POST | `/api/auth/tile-store/browse` | Open a native folder picker on the server's desktop |
| POST | `/api/auth/earth-engine/start` | Begin the EE OAuth flow; returns a URL to open |
| POST | `/api/auth/earth-engine/complete` | Exchange the pasted code for credentials |

`POST /api/auth/tile-store` returns 400 unless the folder exists and holds at least
one `.tif` directly inside it, so a typo cannot replace a working store with a broken
one; when tiles are one level down the error names the subfolder that has them. On
success it resets geo2stl's memoized tile list, so the `local` source becomes usable
immediately. See `app/server/core/dem/tile_store.py`.

`POST /api/auth/tile-store/browse` raises a `tkinter.filedialog.askdirectory()` dialog
on the machine running the server, because a browser cannot report an absolute
filesystem path (`webkitdirectory` yields only relative names) and an absolute path is
exactly what `ocean_root` needs. This is sound only because the app is a localhost
desktop tool. The dialog blocks, so it runs through `app/server/core/validation.py::run_sync`; a server
with no display returns **501** and the client falls back to typing the path. Returns
`{"supported": true, "cancelled": true}` when the user dismisses the dialog.

## Height Routes (`app/server/routers/height.py`)

Building height rasters from multiple providers. Router prefix `/api/height`; request models
`HeightSourcesRequest` / `HeightFetchRequest` live in the router, which imports the provider
registry from `city2stl/height/service.py` (`provider_infos`, `select_providers`).

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/height/sources` | List height providers and whether each covers the bbox (`provider_infos`) |
| POST | `/api/height/fetch` | Fetch and merge building heights from the selected provider(s) (`city2stl.height::merge_height_rasters`) |

- `TerrainSession.fetch_building_heights()` does **not** use these routes; it runs the providers in-process ([sdk.md](sdk.md)).
- Providers: [height-providers.md](height-providers.md); history: [height-pipeline-plan.md](../plans/done/height-pipeline-plan.md).

## Pipeline Report Routes (`app/server/routers/reports.py`)

Browse the skyline pipeline's rendered artifacts. The page itself is `GET /reports`
(template `app/client/templates/reports.html`, behaviour in `app/client/static/js/reports.js`).

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/reports/index` | Inventory of every region report, height report, trace and PDF on disk, with per-seed rows and artifact URLs |
| GET | `/api/reports/heights/{region_dir}` | Summary of one region's `heights.json` (source counts and height percentiles, not the building list) |
| GET | `/api/reports/registration` | Plate-registration reports and align-tool packs (F-REGION §5): `{roots, reports, packs, totals}` |
| GET | `/reports/files/{root}/{path}` | One artifact file. `root` is `region`, `height`, `trace`, or a registration root (below); paths are resolved and checked for containment, and only viewable extensions are served |

The inventory is rebuilt by scanning directories on every request rather than read from
`build_landing_page.py`'s static `index.html`, which has to be re-run after each batch.

Registration roots (`app/server/routers/reports.py::_REG_ROOTS`, read-only; override the whole set with
`MAP2STL_REGISTRATION_REPORT_ROOTS="key=path;key=path"`, relative to `Code/`):

- `registration` — `Code/_reports/` (numpy2stl batch reports, `index.html` + `summary.html`)
- `registration_regen` — `Code/_reports_regen/` (skipped when absent)
- `micropolitan` — `Cities/micropolitan/reports/`
- `mesh_import` — `cache/mesh_imports/reports/` (the app's per-import auto-register reports)
- `align` — `tools/align_tool/data/`: one entry per pack from its `meta.json` (placement
  source, refinement, street placement, tile-consensus verdict, thumbnails); `.npy` arrays
  are never served

The page shows them under a **Registration** tab and in the sidebar.

## Benchmark Routes (`app/server/routers/benchmark.py`)

Backs the Benchmark page (Tools menu). Logic in `app/server/core/city/benchmark_scores.py`; scoring
is `skyline/scripts/10_benchmark.py::score_report`. Score history is kept in
`runs/benchmark/scores/` (`MAP2STL_BENCHMARK_SCORES_DIR` moves it).

| Method | Path | Description |
|---|---|---|
| GET | `/api/benchmark/regions` | Regions with name, truth label, building count and final-heights MAE of the newest score |
| GET | `/api/benchmark/regions/{id}` | Current and previous score, `delta_mae_m`, per-tier rows, history, the `heights_from` choices |
| GET | `/api/benchmark/regions/{id}/gap?heights_from=` | How many truth buildings are not cached and the 3D Tiles fetch estimate |
| POST | `/api/benchmark/score` | Job `{region, heights_from, allow_paid_fetches=false}`; returns `{task_id, ...}`, poll `GET /api/jobs/{id}`. Cached truth only unless `allow_paid_fetches`; with no cached truth it ends in `error` with the fetch count |
| GET | `/api/benchmark/usage` | `{value, cap: 1000}` 3D Tiles root requests this month, from the Google usage counter |
| GET | `/api/usage/google` | Per-kind monthly counts and caps `{month, kinds: {streetview_image, tiles_root}: {count, cap}}` |
| GET | `/api/skyline/regions/{region}/reports` | Region reports for the Heights page: dir, version, title, mtime, n_buildings, tier_counts, index_url (newest version first); plus `next_report` |
| GET | `/api/skyline/reports/{dir}/map` | Footprints with tier, height, panoramas and OSM tag for the map, plus tier colours and counts |
| GET | `/api/skyline/estimate?region=` | Panoramas and cached vs paid Street View images: seeds plus auto points, floored at the newest report's panoramas (unverifiable ones count as paid); `basis`, `rough`, `basis_report`, `note`, month count, cap, `over_warn` (past 80 %) |
| POST | `/api/skyline/runs` | Job `{region, allow_paid_fetches=false}`; cache-only unless the flag is set; 409 while another region runs; poll `GET /api/skyline/runs/{id}` (step 1-4, done/total, gpu) or cancel with `POST /api/jobs/{id}/cancel` (stops at the next stage boundary). The finished job's `result` is `{report, summary, skipped_paid, cost}`; `cost` (2026-10-31) = `{paid_images, cached_hits, paid, cached, skipped_paid}` |

Env overrides: `MAP2STL_REGION_REPORTS_DIR` (region reports root), `MAP2STL_GOOGLE_USAGE_FILE` (usage counter file).

Report files are served under `/reports/files/benchmark/...`.
## Photo solve and Plate align (`app/server/routers/photo.py`, `app/server/routers/plate.py`)
Photo solve (`/api/photo/regions/{r}/...`; region `r` from `GET /api/photo/regions`):
- `GET photos`, `POST photos?name=` (raw image bytes; JPG/PNG/WebP, 40 MB), `GET image?path=`.
- `GET labels?path=`, `POST labels` (pairs and solved camera), `POST flag` (unusable).
- `POST solve` (camera fit and heights table), `POST project` (buildings in view),
  `GET footprints?lat&lon&radius_m` (for the map, nearest first, max 4000).
- `POST register` (auto start camera, job), `POST commons` (search, job), `POST commons/add`
  (`upload.wikimedia.org` URLs only), `POST screen` / `GET screen` (screen photos).
- `GET heights`, `POST heights` (keep the heights read from a photo; sidecar, source `photo`).
- `GET /api/photo/jobs/{id}`: snapshot plus `result` when done. No Google request is made.

Plate align (`/api/plate/...`):
- `GET plates`, `GET plates/{slug}` (shapes, window, guess, saved placement), `GET plates/{slug}/image/{name}`.
- `POST plates/{slug}/score` (`{matrix}` to overlap and edge gap), `POST plates/{slug}/save`
  (`{payload}`), `POST plates/{slug}/refine` and `POST plates/{slug}/refetch` (jobs; refetch also
  takes `margin`, `center`).
- `GET /api/plate/jobs/{id}`. The Auto tab uses `/api/registration/plate/start` and `.../status/{id}`.

## Usage log (`app/server/routers/usage.py`)

Local-only record of how the app is used (F-USAGE), written by
`app/client/static/js/modules/core/usage-log.js`.

| Method | Path | Description |
|---|---|---|
| POST | `/api/usage` | `{session, events: [...]}` (≤ 1000 events, ≤ 512 kB): each event appended as one line to `output/usage/<YYYY-MM-DD>.jsonl` with `session`. A `value` whose control id / name / label mentions pass, key, token, secret, auth or credential is stored as `[redacted]`. `MAP2STL_USAGE_LOG=0` makes it a no-op, `MAP2STL_USAGE_DIR` moves the folder |
| GET | `/api/usage/status` | `{enabled, dir, files: [{name, bytes}]}` |

## Guides (`app/server/routers/guides.py`)

The SOPs in `docs/guides/*.md` ([guides/](../guides/)), rendered in the app. The page is `GET /guides` (and
`GET /guides/{slug}`, which opens that guide first; 404 for an unknown slug) in `app/server/server.py`,
template `app/client/templates/guides.html`, behaviour in `app/client/static/js/guides.js`. Deep links:
`/guides#<slug>/<anchor>` or `/guides/<slug>#<anchor>`; anchors are heading ids and `step-N`.

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/guides` | `[{slug, title, summary}]` for every `docs/guides/*.md` (title = first `# ` heading, summary = first paragraph, plain text); a new file appears without registration |
| GET | `/api/guides/{slug}` | `{slug, title, html, toc: [{id, text, level}]}`. `toc`: `##`/`###` headings plus the numbered steps of the "process" section (`step-N`, level 3) |
| GET | `/guides/img/{path}` | A screenshot from `docs/guides/img/` (images only, traversal-guarded, read-only) |

Rendered server-side with `markdown` (tables, fenced_code, toc with permalinks, attr_list,
sane_lists; `tab_length=3` because the SOPs indent step continuations by three spaces).
Relative `img/...` URLs become `/guides/img/...` and `other-sop.md#x` links become
`/guides/other-sop#x`. Slugs must match `[A-Za-z0-9][A-Za-z0-9_-]*` and name a file directly
in `docs/guides/`. Renders are cached per file mtime, so an edited SOP shows without a restart.

## Background jobs (`app/server/routers/jobs.py`, `app/server/core/jobs.py`)

Every long job runs on a `JobRegistry` (kinds: `export`, `city-fetch`, `print`, `benchmark`, `skyline`, `photo`, `plate-align`, `plate-reg`, `ski-detect`; finished jobs are swept after the kind's TTL, only when another job of that kind starts). `core/jobs.py::find` looks an id up across all of them.

| Method | Path | Description |
|---|---|---|
| GET | `/api/jobs/{id}` | `{kind, ...}` in the kind's own status body (result included); 404 when no registry knows the id |
| GET | `/api/jobs/{id}/events` | Server-sent events: one `status` event per change, carrying the same body (`routers/jobs.py::status_body`); `: keepalive` comment every 15 s while idle; the stream ends after a terminal state; 404 for an unknown id |
| DELETE | `/api/jobs/{id}` | Cancel a job of any kind; 204 |
| POST | `/api/jobs/{id}/cancel` | Deprecated alias of the DELETE |

Every job start (`/api/export/start`, `/api/export/puzzle`, `/api/cities/start`, `/api/skyline/runs`, `/api/benchmark/score`, `/api/registration/plate/start`, plate refine and refetch, photo register and commons, `/api/regions/detect-ski`) answers **202 Accepted** with `Location: /api/jobs/{task_id}`. The per-area status and cancel routes (`/api/cities/status/{id}`, `/api/export/status/{id}`, `/api/registration/plate/status/{id}`, `/api/skyline/runs/{id}`, `/api/plate/jobs/{id}`, `/api/regions/detect-ski/status/{id}`, ...) are deprecated aliases for one release.

Clients use `modules/core/job-stream.js::watchJob`, which opens the stream and falls back to polling `/api/jobs/{id}` when `EventSource` is missing or the stream fails before its first event. `/events` URLs are kept out of the usage log like `/status`.

## Mesh Import and Plate Registration (`app/server/routers/layers.py`, `app/server/routers/registration.py`)

Mesh import (`/api/layers/mesh/*`, F-MESHIMPORT): upload, heightmap, manual point-pair
register, library browse and per-city location sidecars.

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/layers/mesh/upload` | Store an uploaded mesh (`.stl`, `.obj`, `.glb`, `.gltf` with embedded buffers; glTF is for landmark meshes) → `upload_id` |
| POST | `/api/layers/mesh/{upload_id}/heightmap` | Convert the upload to a heightmap for a bbox (`MeshHeightmapRequest`) |
| POST | `/api/layers/mesh/{upload_id}/register` | Fit a 2D affine from clicked point pairs and warp the heightmap (`MeshRegisterRequest`) |
| DELETE | `/api/layers/mesh/{upload_id}` | Remove a stored upload |
| POST | `/api/layers/mesh/{upload_id}/auto-register` | Geocode + OSM registration. Response adds `scores` (`rmse_m, mae_m, bias_m, pearson_r, spearman_r, coverage_pct, footprint_iou, match_score, n_buildings, building_p95_abs_m, building_median_abs_m, height_scale_used`) and `report_url` / `report_dir` (numpy2stl HTML report in `cache/mesh_imports/reports/<city>_<hash>/`; body `write_report: false` skips the ~10 s report) |
| GET | `/api/layers/mesh/library` | Mesh-library files grouped by city |
| POST | `/api/layers/mesh/library/{rel_path}/heightmap` | Heightmap for a library file + bbox (cached) |
| POST | `/api/layers/mesh/library/{rel_path}/register` | Point-pair register, for a library file |
| POST | `/api/layers/mesh/library/{rel_path}/auto-register` | Same as auto-register, for a library file |
| POST | `/api/layers/mesh/library/{rel_path}/location` | Save the sidecar bbox; optional `placement` object is stored beside it (the panel saves pack, centre, turn, size, verdict) |

Plate registration and the model critic (`/api/registration/*`, F-REGION §5 / F-LANDMARK §6):

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/registration/packs` | Align-tool packs: `{slug, city, region, window, placeable, scorable, surveyed, verdict}` |
| GET | `/api/registration/match?rel_path=` | The pack a mesh-library file depicts (city-name match, miniature-aware), or `null` |
| POST | `/api/registration/plate/start` | `{slug, place=true, fix=true, rel_path?}` → task snapshot; an identical running task is joined |
| GET | `/api/registration/plate/status/{task_id}` | `{status: running/done/error/cancelled, stage, progress, message, elapsed_s, result}`; `result` = `{placement, verdict{status, reasons, lead, endorsing, voting, corrected_m, ...}, geometry{center, corners, turn_deg, width_m, height_m, bbox}, matrix, window}` |
| POST | `/api/registration/plate/cancel/{task_id}` | Mark cancelled (a running placement finishes in its thread; its result is discarded) |
| GET | `/api/registration/critic/references?north&south&east&west` | Packs overlapping the bbox (best overlap first) plus the 3DEP nDSM option |
| POST | `/api/registration/critic/score` | `{reference: {kind: pack, slug} or {kind: ndsm, bbox, resolution}, model: {kind: buildings, features} or {kind: stl, upload_id, bbox, up_axis, m_per_unit?}}` → `{buildings{n, median_abs_error_m, p90_abs_error_m, mean_error_m, within_2m_pct, within_5m_pct}, footprint{iou, precision, recall}, cells{mae_m, rmse_m, bias_m, pearson_r}, roofs{median_shape_error_m, median_relief_ref_m, median_relief_model_m, resolvable, note}, scale, reference, model}` |

Nothing under `tools/align_tool/data/` is written by these routes; the placement is saved
only when the client posts it to the location route above.

## Key Pydantic Models (`app/server/schemas.py`)

- `BoundingBox` — `{north, south, east, west}`
- `RegionCreate(BoundingBox)` — `+ name, label?, description?`
- `CityRequest(BoundingBox)` — `+ layers: list[str], simplify_tolerance, min_area`
- `MergeRequest` — `{bbox, dim, layers: list[MergeLayerSpec]}`
- `MergeLayerSpec` — `{source, blend_mode, weight, processing: ProcessingSpec, options}` (river/lake sources: `blend_mode: "add"`, see `/api/composite/dem-merge`)
- `ProcessingSpec` — `{clip_min, clip_max, smooth_sigma, sharpen, normalize, invert, extract_rivers, river_max_width_px}`
- `MeshAutoRegisterRequest` — `{filename_hint?, resolution, min_region_iou, write_report}`
- `PlateRegistrationStartRequest` — `{slug, place, fix, rel_path?}`
- `CriticScoreRequest` — `{reference: CriticReference, model: CriticModel}`
- `LandmarksRequest` — `{buildings, tallest_n, region?}`; `LandmarkPreviewRequest` — `{buildings, osm_id, override?}`
- Also defined there: `EnhanceHeightsRequest`, `CityRasterRequest`, settings item models (`ProjectionInfo`, `ColormapInfo`, `DatasetInfo`), mesh-import request models (`MeshHeightmapRequest`, `MeshRegisterRequest`, `MeshLibrarySetLocationRequest`, `MeshLibraryHeightmapRequest`, …), `CriticReference` / `CriticModel`
- Only request models are declared: responses are plain dicts / `JSONResponse` (the unused response and terrain/export models were deleted 2026-09-30). The saved-settings blob is free-form JSON.
- Most export routes take a raw JSON body (`await request.json()`), parsed by `app/server/core/export/export_params.py::ExportContext`, not a Pydantic model.

## DEM Sources

OpenTopography keys come from `geo2stl/opentopo.py::OPENTOPO_DATASETS` (re-exported by
`app/server/config.py`); native resolutions for every source are in `geo2stl/dem_registry.py::DEM_SOURCES`.

| Key | Description |
|-----|-------------|
| `SRTMGL1` | SRTM 30m global |
| `SRTMGL3` | SRTM 90m global |
| `AW3D30` | ALOS World 3D 30m |
| `COP30` | Copernicus DSM 30m |
| `COP90` | Copernicus DSM 90m |
| `SRTM15Plus` | SRTM15+ bathymetry + land |
| `local` | Local tile store (`config.json` `ocean_root`, via `geo2stl/dem.py::make_dem_image`); the project's store is GEBCO 2025, 15″ ≈ 460 m |
| `h5_local` | Local SRTM3 HDF5 store, 3″ ≈ 90 m |
| `water_esa` | ESA WorldCover water mask band (merge layer source, not a terrain DEM) |
