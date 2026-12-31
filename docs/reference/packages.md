# Packages: app, geo2stl, city2stl, skyline, photo_label, numpy2stl

_Last updated: 2026-09-28_

What each library owns, what the app calls in it, and where the caches live. Paths are relative
to `map2stl/`; numpy2stl paths are under `numpy2stl/src/numpy2stl/`.

---

## Layering

Package dependencies (an arrow means "imports"; the contracts below are the forbidden directions):

```mermaid
flowchart TD
    TOOLS["tools"] --> SDK
    TOOLS --> PATHS["app/paths.py"]
    TOOLS --> LIBS
    SDK["app/session SDK"] --> DEF["app/defaults.py"]
    SDK --> LIBS
    SDK -. "HTTP" .-> R
    R["app/server/routers"] --> CORE["app/server/core"]
    R --> DEF
    R --> LIBS
    CORE --> DEF
    CORE --> PATHS
    CORE --> LIBS
    subgraph LIBS ["libraries, never import app"]
        PL["photo_label"] --> SKY["skyline"]
        PL --> C2S
        SKY --> C2S["city2stl"]
        SKY --> G2S
        C2S --> G2S["geo2stl"]
        C2S --> N2S["numpy2stl"]
        G2S --> N2S
    end
```

- **One-way.** `app → city2stl / geo2stl → numpy2stl`; a library never imports `app`, and
  numpy2stl never imports map2stl.
  - Why → [architecture.md](../decisions/architecture.md), "Both repos install editable,
    layering is one-way, and shims were removed".
- **numpy2stl is geo-free.** No lat/lon, no fetching: it takes arrays, polygons and reference
  sources. Each capability that used to be duplicated has one home.
  - Why → [architecture.md](../decisions/architecture.md), "numpy2stl is geo-free, and each
    duplicated capability gets one home".
- **Both repos install editable** (`pip install -e`), so `import numpy2stl` resolves to the
  sibling checkout; the old `core/*` re-export shims are removed. Routers import library code
  directly; `app/server/core/` keeps only server concerns (tasks, caches, DB, responses).
- **`app/server/core/` subpackages** (empty `__init__.py`; import the module, e.g.
  `app.server.core.export.export_tasks`). Dependency order: `storage <- registration <- city <- export`
  and `storage <- dem <- export`; the root modules are shared by all.

  | Subpackage | Modules |
  |---|---|
  | root | `jobs`, `inflight`, `validation`, `responses`, `onedrive_check` |
  | `storage/` | `db`, `cache`, `region_tags`, `printed_models` |
  | `dem/` | `dem_store`, `dem_cache`, `tile_store`, `landcover`, `river_lines`, `composite` |
  | `registration/` | `mesh_import`, `plate_registration`, `plate_align`, `photo_solve` |
  | `city/` | `city_data`, `city_fetch_tasks`, `landmarks`, `skyline_runs`, `benchmark_scores`, `height/` |
  | `export/` | `export`, `export_params`, `export_tasks`, `preflight`, `puzzle`, `cut`, `recipe`, `slicer`, `cura_settings`, `frame_params`, `city_model_task`, `terrain_height` |
- **Layer contracts** are enforced by `lint-imports` (`[tool.importlinter]` in `pyproject.toml`;
  pre-push hook and the CI "Layers" step). Root packages: app, city2stl, geo2stl, numpy2stl,
  skyline, photo_label, tools.

  | # | Contract | Type |
  |---|---|---|
  | 1 | geo2stl, city2stl, numpy2stl, skyline, photo_label do not import `app` | forbidden |
  | 2 | `app.server.routers` above `app.server.core` | layers |
  | 3 | city2stl does not import skyline or photo_label | forbidden |
  | 4 | geo2stl does not import city2stl | forbidden |
  | 5 | numpy2stl does not import app, city2stl, geo2stl, skyline, photo_label | forbidden |
  | 6 | tools do not import `app.server` or `app.client` | forbidden |
- **Library and app code log; only CLIs print.** Modules use `logger = logging.getLogger(__name__)`.
  `print` is allowed in CLI `main()`s, scripts (`tools/`, `scripts/`, `city2stl/registration/scripts/`),
  tests, and the SDK display methods marked `# noqa: T201` (`viz.plot_data`, `verify`,
  `settings_table`). Ruff rule `T20` enforces it (`ruff.toml` per-file ignores); `skyline/` and
  `photo_label/` keep their prints until their own passes.
- **Metres per degree are defined once**, in `geo2stl/geo.py::M_PER_DEG_LAT` and
  `geo2stl/geo.py::m_per_deg_lon`.
  - Why → [architecture.md](../decisions/architecture.md), "Metres per degree are defined once,
    in geo2stl.geo".
- **Raster row 0 is north by default.** Mesh-derived and registration rasters that keep
  row 0 = south say so and flip at their boundary (e.g. `city2stl/osm_raster.py`,
  `numpy2stl/src/numpy2stl/stl2numpy/heightmap.py::mesh_to_heightmap` with `row0="south"`).
  - Why → [architecture.md](../decisions/architecture.md), "Raster row 0 is north by default"
    (supersedes the old row 0 = south rule).

---

## geo2stl — lat/lon bbox → rasters

| Module | Owns | Key symbols |
|---|---|---|
| geo | Metres per degree, bbox size, pixel grids | `geo2stl/geo.py::m_per_deg_lon`, `geo2stl/geo.py::bbox_size_m`, `geo2stl/geo.py::bbox_diagonal_km`, `geo2stl/geo.py::GeoGrid` |
| cache | Namespaced disk cache (array `.npz`, OSM `.json.gz`, JSON) shared by libraries and app | `geo2stl/cache.py::make_cache_key`, `geo2stl/cache.py::read_array_cache`, `geo2stl/cache.py::write_array_cache`, `geo2stl/cache.py::read_osm_cache`, `geo2stl/cache.py::read_json_cache`, `geo2stl/cache.py::NAMESPACE_TTL` |
| net | The one HTTP layer: host policies, retries, rate limits, 24 h budgets, `MAP2STL_OFFLINE` | `geo2stl/net.py::request`, `geo2stl/net.py::session`, `geo2stl/net.py::check`, `geo2stl/net.py::budget_warnings`, `geo2stl/net.py::NetworkDisabled` |
| osm | Overpass mirrors, health probe, osmnx settings, raw-QL client | `geo2stl/osm.py::healthy_overpass_endpoints`, `geo2stl/osm.py::overpass_query` |
| imagery | Web Mercator tile math, ESRI World Imagery fetch and stitching | `geo2stl/imagery.py::choose_zoom`, `geo2stl/imagery.py::fetch_tile`, `geo2stl/imagery.py::stitch_tiles`, `geo2stl/imagery.py::fetch_rgb` |
| copernicus_aws | Keyless Copernicus DEM 30/90 m from AWS (`COP_AWS`, the no-key default): tile names, bucket choice, stitching, cache | `geo2stl/copernicus_aws.py::fetch_copernicus_aws`, `geo2stl/copernicus_aws.py::bucket_for`, `geo2stl/copernicus_aws.py::TooManyTiles` |
| opentopo | OpenTopography key, dataset table, cached GeoTIFF fetch | `geo2stl/opentopo.py::get_api_key`, `geo2stl/opentopo.py::set_api_key`, `geo2stl/opentopo.py::request_geotiff`, `geo2stl/opentopo.py::fetch_opentopo_dem` |
| dem | DEM source dispatch (Copernicus on AWS / local / h5 / OpenTopography / IDEE), layer-source registry, payloads | `geo2stl/dem.py::fetch_dem`, `geo2stl/dem.py::fetch_layer_data`, `geo2stl/dem_sources.py::register_layer_source`, `geo2stl/dem_registry.py::DEM_SOURCES`, `geo2stl/dem_payload.py::compute_raw_dem`, `geo2stl/dem_payload.py::make_dem_payload` |
| water_layers | Rivers and lakes as terrain-relative composite sources (relative depth, blended with `add`) | `geo2stl/water_layers.py::register_water_layer_sources`, `geo2stl/water_layers.py::rasterize_river_depth`, `geo2stl/water_layers.py::resize_relative` |
| hydrology | HydroRIVERS (default) and Natural Earth river rasters | `geo2stl/hydrology.py::HYDROLOGY_LAYER`, `geo2stl/hydrology.py::fetch_and_rasterize_hydrology`, `geo2stl/hydrology.py::merge_rivers_with_dem` |
| trails | Ski and hiking trails (OSM, USFS) rasterized per category | `geo2stl/trails.py::TRAILS_LAYER`, `geo2stl/trails.py::fetch_and_rasterize_trails`, `geo2stl/trails.py::OsmTrailsLayer` |
| worldcover | ESA WorldCover 10 m land cover read from ESA's public AWS COGs (no key) | `geo2stl/worldcover.py::fetch_worldcover`, `geo2stl/worldcover.py::tiles_for_bbox` |
| borders | Natural Earth country and state borders as a view-only grid; land share by country | `geo2stl/borders.py::borders_grid`, `geo2stl/borders.py::land_share_by_country` |
| idee_mdt | Spain lidar ground model, 5 m, from the IDEE WCS (`IDEE_MDT`, no key) | `geo2stl/idee_mdt.py::fetch_idee_mdt`, `geo2stl/idee_mdt.py::covers_whole_box` |
| projections | Map projections and cross-layer alignment; see [projections.md](projections.md) | `geo2stl/projections.py::project_coordinates`, `geo2stl/projections.py::project_grid`, `geo2stl/projections.py::project_water_arrays`, `geo2stl/projections.py::project_rgb_image`, `geo2stl/proj/info.py::get_projection_info` |
| raster | GeoTIFF reading | `geo2stl/raster.py::read_geotiff` |
| tiles | Local SRTM tile discovery, cropping, stitching | `geo2stl/tiles.py::get_tile_files`, `geo2stl/tiles.py::stitch_tiles_no_rasterio` |
| geocode | Nominatim place search (1 req/s, cached) | `geo2stl/geocode.py::search_places` |
| landmarks | Named landmarks near a region box edge | `geo2stl/landmarks.py::edge_landmarks`, `geo2stl/landmarks.py::fetch_edge_features` |
| processing | Pure raster ops: clip / smooth / blend / upsample | `geo2stl/processing.py::apply_layer_processing`, `geo2stl/processing.py::blend_layers`, `geo2stl/processing.py::upsample_dem` |
| sat2stl | Satellite bbox JPEG, water mask (ESA/JRC), Earth Engine | `geo2stl/sat2stl.py::fetch_satellite_tiles`, `geo2stl/sat2stl.py::fetch_water_mask`, `geo2stl/sat2stl.py::fetch_sat_overlay`, `geo2stl/sat2stl.py::initialize_earth_engine` |
| write | Notebook-era save helper; not on the app path | `geo2stl/write.py::savefile` |

---

### Adding a DEM source

One adapter file and one cache row; no other edit.

1. `geo2stl/dem_adapters/<name>.py`: subclass `BaseDemSource` (`id`, `label`, `provider`, `resolution_m`, `arcsec`, optional `needs_key`, `regional`, `shared_base`, `default_rank`, `cache_namespace`), implement `fetch(bbox, dim, *, api_key, notes)` (raw metres, no water), and `available()` / `coverage()` if not always usable or global. A regional source also gives `covers_whole_box` and `relief_m`.
2. Register it in `geo2stl/dem_adapters/__init__.py` (`register_dem_source(SOURCE)`).
3. If it caches, add a `CacheSpec` row to `geo2stl/cache_registry.py::CACHES` for its `cache_namespace`.

`fetch_dem`, `default_dem_source`, `/api/terrain/sources`, `/api/diagnostics`, the `dem_source` validation of `/api/terrain/dem` and the session's `valid_dem_sources()` all read `DEM_SOURCES`. An unknown id raises `UnknownDemSource` (400 from the route); a saved region holding a removed id opens with the default source and a note (`GET /api/regions/{name}/settings` returns `note`; `TerrainSession.select` sets `dem_source_note`).

## city2stl — OSM city model, heights, registration

- **City model** — `city2stl/city_model.py` (entry; code in `city2stl/citymodel/`): terrain + OSM layers merged into one printable
  solid (vector layers, manifold3d booleans, one scale for all layers).
  - `city2stl/citymodel/on_terrain.py::build_on_terrain` (the export entry), `city2stl/citymodel/on_terrain.py::build_city_model`,
    `city2stl/citymodel/scale.py::ModelScale`, `city2stl/citymodel/scale.py::choose_scale`,
    `city2stl/citymodel/terrain.py::Terrain`, `city2stl/citymodel/terrain.py::prepare_dem`,
    `city2stl/citymodel/layers.py::resolve_layers`, `city2stl/citymodel/on_terrain.py::CityModel`.
  - Why one pipeline → [mesh-pipeline.md](../decisions/mesh-pipeline.md), "Every mesh export runs
    the terrain stage, then the city model"; overview in [pipeline.md](pipeline.md).
- **Heights** — `city2stl/height/`; providers and the merge are in
  [height-providers.md](height-providers.md).
  - `city2stl/height/__init__.py::HeightResult`, `city2stl/height/__init__.py::merge_height_rasters`,
    `city2stl/height/__init__.py::resolution_priority`.
  - `city2stl/height/service.py::enhance_city_data` (registry, selection, per-building fill).
  - `city2stl/height/infill.py::infill_idw`, `city2stl/height/stl_import.py::stl_to_heightmap`.
  - `city2stl/height/predict.py::predict`, `city2stl/height/train.py::train` — ML tooling, not
    wired at runtime (see [height-providers.md](height-providers.md)).
- **OSM heights** — `city2stl/heights.py::height_from_tags` (the one tag rule),
  `city2stl/heights.py::enhance_buildings_with_raster`.
- **Fetch** — `city2stl/fetch.py::fetch_osm_data` (buildings, roads, water, POIs via osmnx),
  `city2stl/fetch.py::fetch_osm_lakes`; Overpass mirrors come from `geo2stl/osm.py`.
- **Cache policy** — `city2stl/cache_policy.py::CITY_PIPELINE_VERSION`,
  `city2stl/cache_policy.py::city_cache_missing_height_source` (when a cached OSM payload is stale).
- **Rasters** — `city2stl/rasterize.py::rasterize_city_data` (row 0 = north, via
  `numpy2stl/src/numpy2stl/raster/burn.py::burn_polygons`);
  `city2stl/osm_raster.py::get_osm_building_heightmap` (registration rasters, row 0 = south).
- **Roads** — `city2stl/roads.py::get_road_width_m` (total width by `highway` tag).
- **Roofs**
  - `city2stl/roofs.py::building_solids` — pitched-roof solids (hipped / gabled).
  - `city2stl/roof_classifier.py::classify_roof_shapes` — satellite-signal cascade.
  - `city2stl/roof_model.py::RoofShapeModel` — trained flat-vs-pitched call; details in
    [roof-shape-model.md](roof-shape-model.md).
  - `city2stl/roof_features.py::extract`, `city2stl/roof_tiles.py::crop_for_ring` (zoom-18
    crops).
- **Landmarks** — `city2stl/landmarks.py::list_landmarks`, `city2stl/landmarks.py::resolve_overrides`
  (replace one building by mesh or survey nDSM).
- **Model cache** — `city2stl/model_cache.py` (see [Caches](#caches)).
- **Registration** — `city2stl/registration/`: the OSM side of STL and plate registration.
  - `city2stl/registration/__init__.py::OSMReference`, `city2stl/registration/__init__.py::register_city_stl`.
  - `city2stl/registration/street_place.py::place_plate`, `city2stl/registration/consensus.py::verdict`,
    `city2stl/registration/critic.py::score_model`.
- **Skyline** — moved out to the top-level `skyline/` package (below).

---

## skyline and photo_label — street-view height pipeline and photo labelling

Top-level package `skyline/` (moved out of `city2stl/` by F-SKYLINEPKG, 2026-12-30), a peer of
`city2stl/` and `geo2stl/`. The app reaches it through `app/server/core/city/skyline_runs.py` and
`app/server/routers/reports.py`; see the [skyline README](../../skyline/README.md).

- **Edges.** `skyline` imports `city2stl.height`, `city2stl.resources`, `city2stl.heights`,
  `city2stl.fetch` and `geo2stl`; `city2stl` imports nothing from `skyline` (the agreement rule
  lives in `city2stl/height/agreement.py`, the report sidecar reader in
  `city2stl/report_sidecar.py`; `skyline._core.tiers` and `skyline.report_index` re-export them).
  `photo_label -> skyline -> city2stl`, none back.
- **photo_label** — top-level `photo_label/` (moved out of `city2stl/` by F-PHOTOLABEL): the
  photo-labelling library behind `tools/photo_label/server.py` and the app's Photo solve page
  (`app/server/core/registration/photo_solve.py`). The `tools/photo_label/auto_pose.py` shim is gone.
- **No shim** for the old `city2stl.skyline` / `city2stl.photo_label` paths. Runs and sites live in `skyline/runs/` and
  `skyline/sites/` (git-ignored); `geo2stl/repo_paths.py::skyline_dir` finds them.

---

## numpy2stl — geo-free meshes

Brief map; detail in [numpy2stl README](../../../numpy2stl/README.md).

- **core** — `numpy2stl/src/numpy2stl/core/extrude.py::prism` (indexed watertight prisms),
  `numpy2stl/src/numpy2stl/core/heightfield.py::tin_solid`, `numpy2stl/src/numpy2stl/core/solid.py::Solid`,
  `numpy2stl/src/numpy2stl/core/polygon.py::triangulate_polygon`,
  `numpy2stl/src/numpy2stl/core/generate.py::array_to_mesh` (grid solid).
- **processing**
  - `numpy2stl/src/numpy2stl/processing/decimate.py::heightfield_tin`,
    `numpy2stl/src/numpy2stl/processing/decimate.py::heightfield_tin_budget`,
    `numpy2stl/src/numpy2stl/processing/decimate.py::decimate_to_tolerance`.
  - `numpy2stl/src/numpy2stl/processing/boolean.py::union`, `numpy2stl/src/numpy2stl/processing/boolean.py::cut_jigsaw`.
  - `numpy2stl/src/numpy2stl/processing/simplify.py::simplify_mesh_surfaces` (lossless flat-region simplify).
  - `numpy2stl/src/numpy2stl/processing/building_simplify/__init__.py::simplify_building_mesh`.
- **raster** — `numpy2stl/src/numpy2stl/raster/burn.py::burn_polygons`,
  `numpy2stl/src/numpy2stl/raster/fill.py::fill_nan`, `numpy2stl/src/numpy2stl/raster/segment.py::building_mask`,
  `numpy2stl/src/numpy2stl/raster/vectorize.py::vectorize_buildings`.
- **stl2numpy** — `numpy2stl/src/numpy2stl/stl2numpy/heightmap.py::mesh_to_heightmap` (the one
  mesh → heightmap; `row0="north"` default).
- **io** — `numpy2stl/src/numpy2stl/io/writers.py::writeSTL`, `numpy2stl/src/numpy2stl/io/writers.py::write3MF`,
  `numpy2stl/src/numpy2stl/io/writers.py::writeOBJ`, `numpy2stl/src/numpy2stl/io/readers.py::load_mesh`.
- **registration** — `numpy2stl/src/numpy2stl/registration/`: city STL ↔ reference heightmap;
  takes a reference source, fetches nothing (city2stl supplies `OSMReference`).

---

## App capability → library call

| App capability | App module | Library call |
|---|---|---|
| DEM fetch | `app/server/routers/terrain.py` | `geo2stl/dem.py::fetch_dem`, `geo2stl/dem_payload.py::make_dem_payload`, `geo2stl/processing.py::upsample_dem` |
| DEM sources list | `app/server/routers/terrain.py`, `app/server/routers/settings.py` | `geo2stl/dem_registry.py::DEM_SOURCES`, `geo2stl/dem_sources.py::default_dem_source` |
| Composite DEM | `app/server/routers/composite.py` | `geo2stl/dem.py::fetch_layer_data`, `geo2stl/water_layers.py::register_water_layer_sources`, `city2stl/fetch.py::fetch_osm_lakes`, `numpy2stl/src/numpy2stl/raster/burn.py::burn_polygons` |
| Projection | `app/server/routers/terrain.py`, `app/server/core/export/export_params.py` | `geo2stl/projections.py::project_grid`, `geo2stl/projections.py::project_water_arrays`, `geo2stl/projections.py::project_rgb_image` |
| Projection metadata | `app/server/routers/settings.py` | `geo2stl/proj/info.py::get_projection_info` |
| Satellite / water mask | `app/server/routers/terrain.py` | `geo2stl/sat2stl.py::fetch_satellite_tiles`, `geo2stl/sat2stl.py::fetch_water_mask`, `geo2stl/sat2stl.py::fetch_sat_overlay` |
| Earth Engine auth | `app/server/routers/auth.py` | `geo2stl/sat2stl.py::initialize_earth_engine`, `geo2stl/sat2stl.py::reset_earth_engine_status_cache` |
| OpenTopography key | `app/server/config.py`, `app/server/routers/settings.py` | `geo2stl/opentopo.py::set_api_key` |
| Hydrology / trails | `app/server/routers/terrain.py` | `geo2stl/hydrology.py::fetch_and_rasterize_hydrology`, `geo2stl/trails.py::fetch_and_rasterize_trails` |
| Place search, edge landmarks | `app/server/routers/geocode.py` | `geo2stl/geocode.py::search_places`, `geo2stl/landmarks.py::edge_landmarks` |
| City OSM fetch | `app/server/core/city/city_data.py` | `city2stl/fetch.py::fetch_osm_data`, `city2stl/cache_policy.py::city_cache_missing_height_source` |
| City raster overlay | `app/server/routers/cities.py` | `city2stl/rasterize.py::rasterize_city_data` |
| Height fetch / sources | `app/server/routers/height.py` | `city2stl/height/service.py::provider_infos`, `city2stl/height/__init__.py::merge_height_rasters` |
| City height enhancement | `app/server/core/city/city_data.py`, `app/server/routers/cities.py` | `city2stl/height/service.py::enhance_city_data`, `city2stl/heights.py::enhance_buildings_with_raster` (Google 3D) |
| Mesh export (terrain + city) | `app/server/core/export/export.py`, `app/server/core/export/city_model_task.py` | `city2stl/citymodel/on_terrain.py::build_on_terrain`, `numpy2stl/src/numpy2stl/processing/decimate.py::heightfield_tin_budget`, `numpy2stl/src/numpy2stl/io/writers.py::write3MF`, `numpy2stl/src/numpy2stl/io/writers.py::writeOBJ` |
| Export pre-flight | `app/server/core/export/preflight.py` | `city2stl/citymodel/build.py::layer_preflight`, `numpy2stl/src/numpy2stl/processing/decimate.py::heightfield_tin` |
| Landmarks | `app/server/core/city/landmarks.py` | `city2stl/landmarks.py::resolve_overrides`, `city2stl/height/providers/survey.py::PROVIDERS` |
| STL import / registration | `app/server/core/registration/mesh_import.py` | `city2stl/height/stl_import.py::stl_to_heightmap`, `city2stl/height/infill.py::infill_idw`, `city2stl/registration/__init__.py::register_city_stl` |
| Plate registration | `app/server/core/registration/plate_registration.py`, `app/server/routers/registration.py` | `city2stl/registration/street_place.py::place_plate`, `city2stl/registration/consensus.py::score_export`, `city2stl/registration/critic.py::score_model` |
| Puzzle | `app/server/core/export/puzzle.py` | `numpy2stl/src/numpy2stl/processing/boolean.py::cut_jigsaw`, `numpy2stl/src/numpy2stl/io/writers.py::write3MF` |
| Height model training (offline) | — (`app/server/core/city/height/train.py` deleted 2026-10-05) | `city2stl/height/train.py::train` |

- The provider registry, selection and `enhance_city_data` live in `city2stl/height/service.py`;
  the app imports it directly. `app/server/core/city/height/service.py` (an unused async fetch with a
  per-provider cache, plus a re-export) was deleted 2026-09-30; `/api/height/fetch` fetches
  uncached in `app/server/routers/height.py::height_fetch`.

---

## Caches

- **`geo2stl/cache.py`** — the storage primitives; root `map2stl/cache/` or `$MAP2STL_CACHE`.
  - Key: `make_cache_key(namespace, bbox, extra_params)` → MD5 hex; TTL per namespace in
    `geo2stl/cache.py::NAMESPACE_TTL` (default 7 days).
  - Namespaces in `NAMESPACE_TTL`: `dem`, `water`, `satellite`, `osm`, `composite`,
    `opentopo`, `hydrology`, `trails`, `trails_osm`, `geocode`, `landmarks`, and the four
    city-model namespaces below.
  - Every namespace is declared in `geo2stl/cache_registry.py::CACHES` ([caches.md](caches.md));
    a provider's namespace is checked by `assert_declared` (`ndsm`, `lidar_3dep`, `copernicus_bh`,
    `open_buildings`, `gba`, `ghsl`, `wsf3d`, `google3d`; `shadow_height` removed 2026-10-28); the app writes
    `esa_lc` (terrain router); Earth Engine joblib files go to `ee/`
    (`geo2stl/sat2stl.py::CACHE_DIR`, `app/server/config.py::EE_CACHE_DIR`);
    `city2stl/fetch.py::fetch_osm_lakes` writes `osm_lakes`.
- **`city2stl/model_cache.py`** — content-keyed city builds: `city_polygons`, `city_solids`,
  `city_terrain`, `city_models`. Each key digests everything the result depends on plus
  `MODEL_CACHE_VERSION`, so a hit is exactly what a rebuild would produce;
  `MAP2STL_CITY_CACHE=0` disables it.
  - Why → [mesh-pipeline.md](../decisions/mesh-pipeline.md), "City builds are fast through
    print-layer merging, content-keyed caches and no Triangle in draped slabs".
- **`app/server/core/storage/cache.py`** — app-side policy only: `app/server/core/storage/cache.py::prune_cache`,
  `app/server/core/storage/cache.py::prune_all_caches`, `app/server/core/storage/cache.py::clear_bbox_cache`.
- **DEM key and handles** — `app/server/core/dem/dem_cache.py::dem_cache_key` is the single
  definition of the DEM key (projection excluded; projected per request);
  `app/server/core/dem/dem_store.py::DemStore` hands export the exact grid the client saw, by id.
  - Why → [terrain-dem.md](../decisions/terrain-dem.md), "The DEM cache key has exactly one
    definition" and "DEM cache defaults live in exactly one module".
