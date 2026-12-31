# Disk caches

Every disk cache map2stl keeps, declared once in `geo2stl/cache_registry.py::CACHES` (owner, TTL, cap, prune rule, region-clear eligibility). Pruning, the region clear and `GET /api/cache` read only that table; add a cache by adding a row.

- **Prune rules:** `ttl_cap` (delete expired, then oldest over the cap), `ttl_only` (expired only), `on_write` (the owner trims; listed, never pruned here), `manual` (listed and sized; deleted only by an explicit clear).
- **Routes:** `GET /api/cache` (inventory, `registry` key), `POST /api/cache/prune?dry_run=true|false`, `DELETE /api/cache/region`.
- **Code:** `app/server/core/storage/cache.py::prune_all_caches`, `::clear_bbox_cache`, `::cache_inventory`; policy lookup `geo2stl/cache_registry.py::spec_for`.

The table below is generated: `python scripts/cache_table.py --write`. `tests/test_cache_table_doc.py` fails when it is stale.

<!-- cache-table:begin -->
| Cache | Kind | TTL | Cap | Prune | Region clear | Location | Owner | What |
|---|---|---|---|---|---|---|---|---|
| `dem` | array | 30 d | 200 | ttl_cap | yes (wsen_list) | CACHE_ROOT/name | `app/server/routers/_terrain/dem.py` | Fetched DEM grids per bbox |
| `dem_handle` | array | 7 d | - | ttl_only | no | CACHE_ROOT/name | `app/server/core/dem/dem_store.py::NAMESPACE` | Grids behind a dem_id; never bbox-cleared |
| `composite` | array | 30 d | 200 | ttl_cap | yes (wsen_list) | CACHE_ROOT/name | `app/server/core/dem/composite.py` | City rasters tied to OSM data |
| `water` | array | 14 d | 200 | ttl_cap | yes (wsen_list) | CACHE_ROOT/name | `app/server/routers/_terrain/layers.py` | Water masks |
| `satellite` | array | 14 d | 200 | ttl_cap | no | CACHE_ROOT/name | `(no writer found)` | Satellite arrays (legacy) |
| `shared_base` | array | 30 d | 200 | ttl_cap | no | CACHE_ROOT/name | `geo2stl/dem.py::shared_base_grid` | Shared base elevation grids |
| `hydrology` | array | 30 d | 200 | ttl_cap | no | CACHE_ROOT/name | `app/server/routers/_terrain/hydrology.py` | River network |
| `trails` | array | 7 d | 200 | ttl_cap | no | CACHE_ROOT/name | `app/server/routers/_terrain/vector.py` | Trail rasters |
| `osm` | json | 7 d | 200 | ttl_cap | yes (dict) | CACHE_ROOT/name | `app/server/core/city/city_data.py, geo2stl/cache.py::write_osm_cache` | Compressed OSM GeoJSON per bbox |
| `opentopo` | files | 90 d | 200 | ttl_cap | no | CACHE_ROOT/name | `geo2stl/opentopo.py::CACHE_PATH` | Raw OpenTopography GeoTIFFs |
| `copernicus_aws` | files | 90 d | 200 | ttl_cap | no | CACHE_ROOT/name | `geo2stl/copernicus_aws.py` | Stitched Copernicus DEM grids |
| `idee_mdt` | files | 90 d | 200 | ttl_cap | no | CACHE_ROOT/name | `geo2stl/idee_mdt.py::CACHE_PATH` | IDEE MDT05 grids |
| `trails_osm` | json | 7 d | 200 | ttl_cap | no | CACHE_ROOT/name | `geo2stl/trails.py::TRAILS_CACHE_NAMESPACE` | Trail FeatureCollections |
| `geocode` | json | 30 d | 200 | ttl_cap | no | CACHE_ROOT/name | `geo2stl/geocode.py` | Nominatim search results |
| `landmarks` | json | 7 d | 200 | ttl_cap | no | CACHE_ROOT/name | `geo2stl/landmarks.py` | Notable OSM features near a bbox |
| `esa_lc` | array | 30 d | 200 | ttl_cap | no | CACHE_ROOT/name | `app/server/routers/_terrain/layers.py` | ESA land cover |
| `hydro_orders` | array | 30 d | 200 | ttl_cap | no | CACHE_ROOT/name | `app/server/routers/_terrain/hydrology.py` | Stream-order grids |
| `borders` | array | 30 d | 200 | ttl_cap | no | CACHE_ROOT/name | `app/server/routers/_terrain/vector.py` | Border rasters |
| `river_carve` | array | 30 d | 200 | ttl_cap | no | CACHE_ROOT/name | `geo2stl/water_layers.py` | River carve stacks |
| `mesh_import` | array | 30 d | 200 | ttl_cap | no | CACHE_ROOT/name | `app/server/core/registration/mesh_import.py` | Imported mesh rasters |
| `city_polygons` | json | 30 d | 200 | ttl_cap | no | CACHE_ROOT/name | `city2stl/model_cache.py::NS_POLYGONS` | Layer polygons after print-scale simplification |
| `city_solids` | array | 30 d | 200 | ttl_cap | no | CACHE_ROOT/name | `city2stl/model_cache.py::NS_SOLIDS` | Finished per-layer union solids |
| `city_terrain` | array | 30 d | 200 | ttl_cap | no | CACHE_ROOT/name | `city2stl/model_cache.py::NS_TERRAIN` | Adaptive terrain TIN solids |
| `city_models` | array | 30 d | 200 | ttl_cap | no | CACHE_ROOT/name | `city2stl/citymodel/on_terrain.py` | Finished models for unchanged inputs |
| `city_canopy` | array | 30 d | 200 | ttl_cap | no | CACHE_ROOT/name | `city2stl/canopy.py::NS_CANOPY` | Finished canopy layers |
| `city_onread` | json | 30 d | 200 | ttl_cap | no | CACHE_ROOT/name | `app/server/core/city/city_data.py::ON_READ_NAMESPACE` | Survey fill applied on read |
| `ndsm` | array | 90 d | 200 | ttl_cap | no | CACHE_ROOT/name | `city2stl/height/providers/ndsm.py` | nDSM heights |
| `copernicus_bh` | array | 90 d | 200 | ttl_cap | no | CACHE_ROOT/name | `city2stl/height/providers/copernicus.py` | Copernicus building heights |
| `gba` | array | 90 d | 200 | ttl_cap | no | CACHE_ROOT/name | `city2stl/height/providers/gba.py` | GBA building heights |
| `open_buildings` | array | 90 d | 200 | ttl_cap | no | CACHE_ROOT/name | `city2stl/height/providers/open_buildings.py` | Open Buildings heights |
| `wsf3d` | array | 90 d | 200 | ttl_cap | no | CACHE_ROOT/name | `city2stl/height/providers/wsf3d.py` | WSF3D heights |
| `co_catastro` | array | 90 d | 200 | ttl_cap | no | CACHE_ROOT/name | `city2stl/height/providers/co_catastro.py` | Colombian cadastre heights |
| `ghsl` | array | 180 d | 200 | ttl_cap | no | CACHE_ROOT/name | `city2stl/height/providers/ghsl.py` | GHSL heights |
| `lidar_3dep` | array | 180 d | 200 | ttl_cap | no | CACHE_ROOT/name | `city2stl/height/providers/lidar_3dep.py` | 3DEP lidar heights |
| `google3d` | array | 30 d | 200 | ttl_cap | no | CACHE_ROOT/name | `city2stl/height/providers/google_3d.py` | Google 3D tiles heights |
| `google_ob25d` | array | 365 d | 200 | ttl_cap | no | CACHE_ROOT/name | `city2stl/height/providers/google_ob25d.py` | Open Buildings 2.5D heights |
| `survey_*` | array | 180 d | 200 | ttl_cap | no | CACHE_ROOT/name | `city2stl/height/providers/_survey.py::cached_ndsm` | Survey nDSM grids (cnig_mdsn, cuzk_dmp_v2, ign_lidarhd, rediam_mdhn, usgs_3dep_copc) |
| `survey_usgs_3dep_ept_*` | array | 180 d | 200 | ttl_cap | no | CACHE_ROOT/name | `city2stl/height/providers/lidar_3dep_ept_laspy.py` | USGS 3DEP EPT nDSM grids, one folder per project |
| `align_terrain` | array | 365 d | 200 | ttl_cap | no | CACHE_ROOT/name | `city2stl/registration/street_place.py::_TERRAIN_CACHE_NS` | Street-place alignment DEM tiles |
| `osm_raster` | array | 90 d | - | ttl_only | no | CACHE_ROOT/name | `city2stl/osm_raster.py::_osm_cache_dir` | Rasterised OSM layers |
| `ndsm_ept` | array | 90 d | - | ttl_only | no | CACHE_ROOT/name | `city2stl/height/providers/lidar_3dep_ept.py` | EPT nDSM grids |
| `terrain_height` | json | - | 60 | on_write | no | CACHE_ROOT/name | `app/server/core/export/terrain_height.py::_CACHE_NS` | Terrain height lookups; the owner keeps the newest 60 |
| `mesh_imports` | uploads | 7 d | - | ttl_only | no | CACHE_ROOT/name | `app/server/core/registration/mesh_import.py` | Uploaded mesh folders (also library_sessions) |
| `library_sessions` | uploads | - | - | manual | no | CACHE_ROOT/name | `app/server/core/storage/cache.py` | Keyed scratch folders, pruned with the uploads |
| `reports` | uploads | - | - | manual | no | CACHE_ROOT/name | `app/server/core/storage/cache.py` | Generated reports |
| `ee` | files | - | - | manual | no | CACHE_ROOT/name | `geo2stl/sat2stl.py::CACHE_DIR` | Earth Engine downloads; DELETE /api/cache clears it |
| `usgs_ept` | files | - | - | manual | no | CACHE_ROOT/name | `city2stl/height/providers/lidar_3dep_ept_laspy.py` | EPT project index (resources.geojson) |
| `net_usage.json` | files | - | - | manual | no | CACHE_ROOT/name | `geo2stl/net.py` | Network usage counters |
| `roof_shapes.sqlite` | sqlite | - | - | manual | no | CACHE_ROOT/name | `city2stl/roof_cache.py::db_path` | Roof shape lookups |
| `tiles` | tiles | - | - | manual | no | CACHE_ROOT/name | `geo2stl/imagery.py::default_tile_cache_dir` | Imagery tiles per provider (or $MAP2STL_IMAGES) |
| `roof_tiles` | tiles | - | - | manual | no | CACHE_ROOT/name | `city2stl/roof_tiles.py::CACHE` | Roof imagery tiles |
| `height_tiles` | tiles | - | - | manual | no | CACHE_ROOT/name | `app/session/_terrain_session/_roof_ml.py` | Height-model imagery tiles |
| `natural_earth` | dir_tree | - | - | manual | no | CACHE_ROOT/name | `geo2stl/borders.py::_cache_dir` | Natural Earth reference shapefiles |
| `hydrorivers` | dir_tree | - | - | manual | no | CACHE_ROOT/name | `geo2stl/hydrology.py::_cache_dir` | HydroRIVERS reference data |
| `ob25d_home` | dir_tree | - | - | manual | no | `~/.cache/ob25d` | `city2stl/height/providers/google_ob25d.py::cache_dir` | Open Buildings 2.5D downloads |
| `align_water_cache` | dir_tree | - | - | manual | no | `$ALIGN_TOOL/data/water_cache` | `city2stl/registration/align_paths.py` | Alignment tool water cache |
| `align_street_place` | dir_tree | - | - | manual | no | `$ALIGN_TOOL/cache/street_place` | `city2stl/registration/align_paths.py` | Alignment tool street-place cache |
| `photo_label_tiles` | tiles | - | - | on_write | no | `$PROJECT/runs/photo_label_tiles` | `photo_label/paths.py::TILES_CACHE_DIR` | Photo-label tiles; trimmed to 2 GB on write |
<!-- cache-table:end -->
