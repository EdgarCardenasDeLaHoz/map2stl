# Architecture overview — map2stl

_Last updated: 2026-12-28_

What the pieces are and how a request moves through them. Detail lives in the linked pages;
*why* lives in [decisions/](../decisions/README.md).

- Walkthrough of one export, stage by stage: [pipeline.md](pipeline.md)
- Library modules and what calls them: [packages.md](packages.md)
- Routes and request models: [api.md](api.md) · Python SDK: [sdk.md](sdk.md)
- Browser: [frontend.md](frontend.md), [frontend-modules.md](frontend-modules.md), [layer-system.md](layer-system.md)

## System map

```mermaid
flowchart LR
    UI["Browser<br/>Vue shell + ES modules"] -->|"fetch /api/*"| R["app/server/routers"]
    SDK["app/session<br/>TerrainSession"] -->|HTTP| R
    R --> CORE["app/server/core<br/>registration, dem, city,<br/>export, storage"]
    R --> DEF["app/defaults.py<br/>region defaults"]
    SDK -.->|"fallback"| DEF
    CORE --> SKY["skyline, photo_label<br/>photo and skyline heights"]
    CORE --> C2S["city2stl<br/>city model, heights,<br/>registration, roofs"]
    CORE --> G2S["geo2stl<br/>DEM, OSM, imagery,<br/>water, cache, net.py"]
    SKY --> C2S
    SKY --> G2S
    C2S --> G2S
    C2S --> N2S["numpy2stl<br/>geo-free mesh maths"]
    G2S --> N2S
```

- **Layering is one-way:** `app → city2stl / geo2stl → numpy2stl`.
  - Libraries never import `app.*`; they take keys and paths as parameters.
  - numpy2stl is geo-free: no lat/lon, no fetching. OSM and lidar fetching live in city2stl.
  - Why: [architecture](../decisions/architecture.md) ("numpy2stl is geo-free…", "Both repos install editable…").
- **Both repos install editable** (`numpy2stl/pyproject.toml`, `map2stl/pyproject.toml`); no `sys.path` hacks.
  Declared dependencies are imported unguarded, so a missing one fails loudly.
- **Shared constants have one home:**
  - metres per degree: `geo2stl/geo.py::M_PER_DEG_LAT`, `geo2stl/geo.py::M_PER_DEG_LON_EQ`
  - tag heights (3.2 m/level): `city2stl/heights.py::height_from_tags`
  - raster convention: row 0 = north; code that needs south-up flips at its own boundary.
  - Why: [architecture](../decisions/architecture.md).

## Backend (`app/server/`)

- `app/server/server.py` — FastAPI app, lifespan, router includes; also mounts the built docs
  (`/project-docs`) and Sphinx API reference (`/api-reference`).
- `app/server/schemas.py` — Pydantic request/response models. `app/server/config.py` — paths,
  `OPENTOPO_DATASETS`, API keys, test mode.
- **Rule: request handling in `routers/`, work in `core/` or the libraries.** Blocking work runs
  in an executor; never `os.chdir()`.

### Routers (one line each; full list in [api.md](api.md))

| Router | Role |
|---|---|
| `app/server/routers/terrain.py` | DEM (returns a `dem_id`), water mask, ESA land cover, satellite, hydrology, trails, sources |
| `app/server/routers/export.py` | STL/OBJ/3MF sync routes, preview, preflight, cross-section, puzzle, async `start`/`status`/`download` |
| `app/server/routers/cities.py` | OSM city layers (sync + task), city raster, height enhancement, landmarks, survey sources |
| `app/server/routers/composite.py` | server composite (`city-raster`, `dem-merge`) |
| `app/server/routers/regions.py` | saved regions, their settings blob, per-region landmark overrides |
| `app/server/routers/layers.py` | mesh import (upload / library) → heightmap → registration |
| `app/server/routers/registration.py` | plate-registration packs and tasks, model critic scores |
| `app/server/routers/height.py` | height source listing and fetch |
| `app/server/routers/guides.py` | the user guides page: `docs/guides/*.md` rendered at `/guides` |
| `app/server/routers/reports.py` | report index and files (heights, registration) |
| `app/server/routers/`: `settings`, `cache`, `auth`, `geocode`, `diagnostics` | support |

### Core modules (`app/server/core/`)

Grouped into subpackages (F-CORESPLIT); the root keeps `jobs`, `inflight`, `validation`,
`responses`, `onedrive_check`, `defaults`. Core never imports `app.server.routers`.

- **`export/`:** `export.py` (both mesh stages, formats, preview, puzzle), `export_params.py`
  (request → `ExportContext`, DEM resolution), `export_tasks.py` (background tasks),
  `city_model_task.py` (city export), `terrain_height.py`, `puzzle.py` (jigsaw cutting), `cut.py`,
  `recipe.py`, `slicer.py`, `cura_settings.py`, `frame_params.py`, `preflight.py` (what a build
  will produce, before building it).
- **`dem/`:** `dem_store.py` (`dem_id` handles), `dem_cache.py` (the one DEM cache key),
  `composite.py` (the composite DEM pipeline and the `osm_*` layer sources), `tile_store.py`
  (local DEM tile folder), `landcover.py`, `river_lines.py`.
- **`city/`:** `city_data.py` (cached OSM layers; the cache lookup is `city_lookup.py`, roof shapes `roof_shapes.py`), `city_fetch_tasks.py`,
  `landmarks.py` (override specs), `skyline_runs.py`, `benchmark_scores.py`, `height/` (async glue
  over `city2stl.height`).
- **`registration/`:** `mesh_import.py`, `plate_registration.py`, `plate_align.py`, `photo_solve.py`.
- **`storage/`:** `db.py` (SQLite), `cache.py` (pruning, inspector glue over `geo2stl.cache`),
  `region_tags.py`, `printed_models.py`.

## The two-stage mesh pipeline

Every mesh export — terrain STL/OBJ/3MF, 3D preview, puzzle, city model — runs the same two stages.

```mermaid
flowchart LR
    REQ["request<br/>composite spec | dem_values | dem_id"] --> CTX["ExportContext.from_request"]
    CTX --> T["terrain_stage<br/>(raster)"]
    T -->|"z_mm + ModelScale"| F["build_on_terrain<br/>(vector)"]
    F --> OUT["STL / OBJ / 3MF / puzzle zip / city zip"]
```

1. **Terrain stage (raster):** `app/server/core/export/export.py::terrain_stage`
   - DEM source, in priority order (`app/server/core/export/export_params.py::ExportContext`):
     composite spec → inline `dem_values` (edited grids) → `dem_id` handle → rebuilt cache key.
   - `app/server/core/export/export.py::_prepare_dem_array`: NaN fill + 3×3 median
     (`city2stl/citymodel/terrain.py::prepare_dem`), river/lake carve *after* the median, sea-level cap,
     vertical scale (`city2stl/citymodel/scale.py::choose_scale`).
   - Then label engraving and contour lines. Output: `TerrainField` (heightfield in mm, row 0 north).
2. **Feature stage (vector):** `city2stl/citymodel/on_terrain.py::build_on_terrain`
   - Adaptive watertight terrain solid (`city2stl/citymodel/terrain.py::terrain_solid`, via
     `numpy2stl/src/numpy2stl/core/heightfield.py::tin_solid`).
   - OSM layers extruded / draped / cut and merged in 3D with manifold3d; landmark overrides
     swap in uploaded meshes or survey solids.
   - A terrain-only export is this stage with no layers
     (`app/server/core/export/export.py::_prepare_export_mesh`).
- **The composite feeds the terrain stage only.** Its OSM channels (buildings, roads, waterways,
  walls) are 2D preview; `app/server/core/export/export_params.py::mesh_composite_layers` drops them and the
  client filters them again (`app/client/static/js/modules/layers/composite-spec.js::FEATURE_SOURCES`).
- **Where new work goes:** terrain modifiers → terrain stage; new features → city model.
- **Why:** one route keeps scale, watertightness and simplification consistent; rasterised
  buildings in the terrain *and* the city model would print twice.
  [mesh-pipeline](../decisions/mesh-pipeline.md) ("Every mesh export runs the terrain stage, then
  the city model", "The city model is 1 px per mm…").

### Export entry points

| Output | Entry | Notes |
|---|---|---|
| STL / OBJ / 3MF | `app/server/core/export/export.py::_run_export_pipeline` | async; sync twins `generate_stl` / `generate_obj` / `generate_3mf` share `_prepare_export_mesh` |
| 3D preview | `app/server/core/export/export.py::generate_mesh_preview` | terrain stage, meshed as a capped grid for speed |
| Puzzle | `app/server/core/export/export.py::generate_puzzle` | mask path cuts the heightfield directly; boolean path cuts the built model (`app/server/core/export/puzzle.py::cut_to_zip`) |
| City model | `app/server/core/export/city_model_task.py::run_city_model` | terrain stage + OSM layers + landmarks → zip with STL, 3MF, optional puzzle, `report.json` |
| Preflight | `app/server/core/export/preflight.py::preflight` | runs the terrain stage and `city2stl/citymodel/build.py::layer_preflight` only; OSM from cache only |

- Async tasks: `POST /api/export/start {format}` → `app/server/core/export/export_tasks.py::start_export_task`
  (daemon thread; formats `stl | obj | 3mf | puzzle | city`) → poll `status` → `download`
  (temp file deleted after send). Output files are not kept.

### How the DEM reaches the export

- The pipeline is **client-orchestrated**: the DEM request and the export are separate HTTP calls.
  1. `GET /api/terrain/dem` (`app/server/routers/terrain.py::get_terrain_dem`) fetches, projects,
     caches, and returns a `dem_id` from `app/server/core/dem/dem_store.py::DemStore`.
  2. The client stores it in `appState.lastDemRequest`; export sends it back
     (`app/client/static/js/modules/export/export-handlers.js::_demSettings`).
  3. `app/server/core/export/export_params.py::resolve_dem` reads the grid by id; an expired id raises
     `DemGone` (HTTP 410, "reload the DEM"), after trying the disk cache.
- Fallback: rebuild the key with `app/server/core/dem/dem_cache.py::dem_cache_key` — the only
  definition, shared with the terrain router. Never copy the key.
- Why: two drifted key copies caused "Missing DEM data"; a handle names the exact grid the user saw.
  [terrain-dem](../decisions/terrain-dem.md) ("The DEM cache key has exactly one definition"),
  [architecture](../decisions/architecture.md) ("…client-orchestrated [superseded]").

## External data

Every network fetch happens in geo2stl or city2stl; numpy2stl and the app's core never fetch.
Results land in the disk cache (next section), so a region opened before mostly stays offline.

All HTTP goes through `geo2stl/net.py` (`request`, `get`, `post`, `head`, `session`): per-host timeouts,
retries on 429/502/503/504 only, a minimum gap per host (Nominatim 1 s), and a rolling 24 h budget per host
in `cache/net_usage.json` (OpenTopography: 50, warn only; see `GET /api/usage/net`). Library-driven reads
(GDAL `/vsicurl/`, osmnx, Earth Engine init, PDAL, laspy COPC, pyarrow/s3fs) call `net.check(url)` first.
`MAP2STL_OFFLINE=1` makes both raise `NetworkDisabled`, naming the host and the variable; cache reads are
unaffected, so a warm cache still opens. Earth Engine calls made after `initialize_earth_engine` bypass the
check. `tests/test_net_guard.py` fails on any raw `requests.get/post/head`, `urlopen` or `httpx` outside `net.py`.

```mermaid
flowchart LR
    G2S["geo2stl<br/>net.py: every download"] --> DEM["Elevation<br/>Copernicus DEM on AWS (default)<br/>OpenTopography (key)<br/>IDEE MDT (Spain)"]
    G2S --> MAP["Map features<br/>Overpass / OpenStreetMap<br/>Nominatim (place search)"]
    G2S --> WAT["Water and borders<br/>HydroSHEDS, Natural Earth"]
    G2S --> IMG["Imagery and land cover<br/>Esri World Imagery<br/>ESA WorldCover (AWS)<br/>Earth Engine (sign-in)"]
    G2S --> TRL["Trails<br/>US Forest Service"]
    C2S["city2stl"] --> G2S
    C2S --> HGT["Building heights<br/>Overture Maps, GlobalBuildingAtlas<br/>EEA building height, DLR WSF3D, JRC GHSL<br/>nDSM: Copernicus DEM minus SRTM"]
    C2S --> LID["Survey lidar<br/>USGS 3DEP (AWS EPT, Planetary Computer)<br/>IGN LiDAR HD (FR), CNIG and REDIAM (ES)<br/>ČÚZK (CZ), Colombian cadastre"]
    C2S --> GOO["Google<br/>Photorealistic 3D Tiles (key)<br/>Open Buildings 2.5D (public)"]
```

| Package | Service | Module | Key |
|---|---|---|---|
| geo2stl | Copernicus DEM 30/90 m (AWS S3) | `geo2stl/copernicus_aws.py::fetch_copernicus_aws` | none |
| geo2stl | OpenTopography | `geo2stl/opentopo.py::request_geotiff` | OpenTopography |
| geo2stl | IDEE MDT (Spain) | `geo2stl/idee_mdt.py::fetch_idee_mdt` | none |
| geo2stl | Overpass mirrors (OpenStreetMap) | `geo2stl/osm.py::overpass_query` | none |
| geo2stl | Nominatim | `geo2stl/geocode.py::search_places` | none |
| geo2stl | HydroSHEDS, Natural Earth | `geo2stl/hydrology.py`, `geo2stl/water_layers.py`, `geo2stl/borders.py` | none |
| geo2stl | ESA WorldCover (AWS S3) | `geo2stl/worldcover.py::fetch_worldcover` | none |
| geo2stl | Esri World Imagery | `geo2stl/imagery.py::fetch_rgb` | none |
| geo2stl | Google Earth Engine | `geo2stl/sat2stl.py::initialize_earth_engine` | Earth Engine sign-in |
| geo2stl | US Forest Service trails | `geo2stl/trails.py` | none |
| city2stl | OpenStreetMap footprints and roads (through geo2stl's Overpass client) | `city2stl/fetch.py` | none |
| city2stl | Raster height providers (Overture, GBA, EEA, WSF3D, GHSL, nDSM) | `city2stl/height/providers/`, see [height-providers.md](height-providers.md) | OpenTopography for nDSM |
| city2stl | Survey lidar and cadastre (3DEP, IGN, CNIG, REDIAM, ČÚZK, Colombia) | `city2stl/height/providers/`, see [survey-sources.md](survey-sources.md) | none |
| city2stl | Esri Wayback imagery for satellite scenes | `city2stl/height/satellite/scene.py` | none |
| city2stl | Google Photorealistic 3D Tiles, Open Buildings 2.5D | `city2stl/height/providers/google_3d.py::Google3DProvider`, `city2stl/height/providers/google_ob25d.py` | `GOOGLE_MAPS_API_KEY` for 3D Tiles; Open Buildings is a public bucket |

- `cache/ndsm/tiles/` is dead: nDSM now reads Copernicus through `geo2stl/copernicus_aws.py`. The TTL prune
  skips directories and never removes it, so delete that folder by hand to free the space.
- The skyline tool (`skyline/`) has its own sources (Street View, Open-Meteo, Wikimedia,
  Flickr) and is not on the app's export path.

## Bounding boxes

- **Type:** `geo2stl/geo.py::BBox` is a frozen value (`north, south, east, west`, degrees). It is not iterable: pick an order by name with `as_nsew()` or `as_wsen()`. Build with `from_dict`, `from_nsew`, `from_wsen` or `coerce` (a `BBox` or an NSEW-keyed dict; bare tuples are rejected).
- **Validation:** latitude in [-90, 90], longitude in [-180, 180], `north > south`. `east > west` is not checked, so an antimeridian box constructs and reaches `geo2stl/frame.py::AntimeridianError`; only `app/server/core/validation.py::validate_bbox` (route boundary) also requires `east > west`.
- **Tuple orders:** a bare `tuple[float, float, float, float]` says nothing about order. Annotate `geo2stl/geo.py::NSEW` (north, south, east, west; projections, city, storage) or `::WSEN` (west, south, east, north; shapely, GeoPandas, hydrology, borders, `polygon_fill`, the `"bbox"` JSON of the terrain routes). `tests/test_bbox_conventions.py` fails on a bbox, bounds, extents or view parameter annotated with the bare tuple.
- **Cache keys:** `BBox.cache_token()` and `osm_token()` reproduce the strings `make_cache_key` and `osm_cache_key` hash (`.4f`, no rounding first), so no key moves; `tests/test_geo2stl/test_cache_keys_pinned.py` pins them.
- **Boundaries:** `schemas.py::BoundingBox.bbox` and `validation.py::BboxQueryParams.to_bbox()` produce a `BBox`; `skyline/region_types.py::RegionBBox.bbox` too. Library internals keep positional floats.

## Caches and storage

- **Disk cache primitives:** `geo2stl/cache.py`
  - Array cache (`.npz` + `.json`) per namespace (`dem/`, `water/`, `satellite/`, …); OSM cache
    (`.json.gz` + params sidecar); JSON cache (`geocode/`, `landmarks/`); raw GeoTIFFs (`opentopo/`).
  - Key: `geo2stl/cache.py::make_cache_key` = MD5(namespace + bbox to 4 dp + sorted extra params);
    OSM shorthand `geo2stl/cache.py::osm_cache_key`.
  - TTL per namespace: `geo2stl/cache.py::NAMESPACE_TTL`. Root: `geo2stl/cache.py::CACHE_ROOT`
    (`map2stl/cache/` or `$MAP2STL_CACHE`).
- **App-side:** `app/server/core/storage/cache.py::prune_all_caches`; per-bbox clearing. Startup prune is
  opt-in: it runs only with `MAP2STL_CACHE_PRUNE=1` (`scripts/start.ps1` sets it);
  `MAP2STL_NO_CACHE_MAINTENANCE=1` skips all startup maintenance. `POST /api/cache/prune?dry_run=true`
  (the default) returns what a prune would delete, per namespace and reason (`orphan`, `ttl`, `count_cap`).
- **DEM handles:** `dem_id` grids persist in the `dem_handle` namespace (7-day TTL, not entry-capped, kept by
  region clears), so an export by `dem_id` works after a restart.
- **City model caches:** `city2stl/model_cache.py` — layer polygons, layer solids, terrain TIN,
  keyed by content digests plus `city2stl/model_cache.py::MODEL_CACHE_VERSION` (bump on any
  geometry change). Disabled with `MAP2STL_CITY_CACHE=0`.
  - Why the library owns them: [mesh-pipeline](../decisions/mesh-pipeline.md) ("City builds are fast…").
- **OSM layers at other panel settings** are derived locally from a finer cached entry
  (`app/server/core/city/city_lookup.py::lookup_city_layers`).
- **SQLite (`data.db`):** tables `regions`, `region_settings` (settings JSON blob, cascade delete),
  `region_landmarks` (per-building overrides) — `app/server/core/storage/db.py::init_db`, WAL mode.

## Frontend (summary)

- **Two layers, one state:** a Vue 3 + Pinia shell (`app/client/static/js/vue/`) renders the
  layout and panels; the legacy ES modules (`app/client/static/js/modules/`) own the canvases,
  map and pipeline calls and coordinate through `window.appState` / `window.events`.
  Details: [frontend.md](frontend.md). Why Vue: [frontend](../decisions/frontend.md) ("Standardise on Vue and retire v2").
- **Views:** three header tabs drive `window.switchView`
  (`app/client/static/js/modules/ui/view-management.js`); the `data-view` attributes on the tabs
  in `app/client/static/js/vue/components/layout/MainHeader.vue` must stay.

```mermaid
stateDiagram-v2
    [*] --> Explore
    Explore --> Edit : switchView('dem')
    Edit --> Extrude : switchView('model')
    Extrude --> Explore : switchView('map')
    state Edit {
        [*] --> layers
        layers --> combined : switchDemSubtab
        layers --> compare
        combined --> layers
        compare --> layers
    }
```

- Explore (`map`): Leaflet map + globe, region list, bbox drawing.
- Edit (`dem`): DEM canvas and the stacked layer view ([layer-system.md](layer-system.md)); the
  Composite panel builds the terrain spec.
- Extrude (`model`): Three.js preview (vertices from `POST /api/export/preview`), preflight panel,
  exports, puzzle and city model.
- **Guides page:** `/guides` (`app/client/templates/guides.html`, `app/client/static/js/guides.js`)
  renders every `.md` in `docs/guides/`, so only user-facing docs belong there.

## Features that cross layers

- **Landmark overrides:** replace one OSM building with an uploaded mesh or a surveyed nDSM solid.
  - Stored per region (`/api/regions/{name}/landmarks/…`, `app/server/core/city/landmarks.py`).
  - Client: `app/client/static/js/modules/layers/landmark-overrides.js::overridesForBuild`.
  - Build: `city2stl/landmarks.py::resolve_overrides` → `build_on_terrain(landmark_overrides=…)`.
  - Why: [roofs-landmarks](../decisions/roofs-landmarks.md).
- **Survey providers:** per-country lidar / nDSM behind one `ndsm_for_bbox` contract
  (`city2stl/height/providers/survey.py`). Sources: [survey-sources.md](survey-sources.md);
  providers overview: [height-providers.md](height-providers.md); why: [survey-lidar](../decisions/survey-lidar.md).
- **Building heights:** `city2stl/height/` merges providers per pixel; no CNN runs at request time
  ([height-providers.md](height-providers.md), [building-heights](../decisions/building-heights.md)).
- **Plate registration / critic:** `city2stl/registration/` + `app/server/core/registration/plate_registration.py`;
  scoring in `city2stl/registration/critic.py` ([research/plate-critic.md](../research/plate-critic.md)).

## Python SDK

- `app/session/terrain_session.py::TerrainSession` is a `requests` client over the same routes the
  browser uses. It is **not** the pipeline — trace through the routers and [pipeline.md](pipeline.md).
  Why: [architecture](../decisions/architecture.md) ("TerrainSession is an SDK, not the pipeline").
- Notebook → method → route map: [sdk.md](sdk.md).
